"""Command line used by the Airflow DAGs: python -m services.dma_pipeline.src.ais_dma.cli ..."""

from __future__ import annotations

import argparse
import json
import logging
import subprocess
import sys
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta

import sqlalchemy as sa

from services.dma_pipeline.src.ais_dma import pipeline, risk, sanctions_job, serving, source
from services.dma_pipeline.src.ais_dma.config import DmaSettings
from services.dma_pipeline.src.ais_dma.io import open_store
from services.dma_pipeline.src.ais_dma.manifest import Manifest, to_sync_url


def _yesterday() -> date:
    return datetime.now(UTC).date() - timedelta(days=1)


def _day(value: str) -> date:
    return date.fromisoformat(value)


class ChildProcessDayRunner:
    """Process a day with each group of layers in a fresh Python process.

    Like a test with its own set-up, every group starts from nothing: the child builds its
    own context (settings, store, database) from the environment, runs one group of
    ``pipeline.STEP_GROUPS`` and exits, which gives all its memory back to the system. Steps
    share nothing but the manifest and the store, so a step never runs on what the previous
    one left in memory (Silver then Gold in one process went past the Airflow worker's RAM).
    """

    def __init__(
        self,
        python: str = sys.executable,
        run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
    ) -> None:
        """Set the interpreter and the process launcher (a fake one in the tests).

        Args:
            python: Interpreter of the child processes.
            run: Function with the signature of ``subprocess.run``.
        """
        self.python = python
        self.run = run

    def __call__(
        self, ctx: pipeline.Context | None, day: date, force: bool = False
    ) -> dict[str, str]:
        """Run each group of a day once, in order, in its own child process.

        Args:
            ctx: Context of the parent; unused, each child builds its own.
            day: Archive day.
            force: Redo the day; only the first child gets it, the later layers being then
                pending in the manifest.

        Returns:
            "ran" or "skipped" for each layer.

        Raises:
            subprocess.CalledProcessError: If a child fails or is killed (the later groups
                are then not run).
        """
        outcome: dict[str, str] = {}
        for group in range(len(pipeline.STEP_GROUPS)):
            outcome.update(self._run_group(day, group, force and group == 0))
        return outcome

    def _run_group(self, day: date, group: int, force: bool) -> dict[str, str]:
        """Run one group of layers of a day in a child process.

        Args:
            day: Archive day.
            group: Index of the group in ``pipeline.STEP_GROUPS``.
            force: Pass ``--force`` to the child.

        Returns:
            The child's outcome (its last line of output, in JSON).
        """
        command = [
            self.python, "-m", "services.dma_pipeline.src.ais_dma.cli", "process-day",
            "--group", str(group), *(["--force"] if force else []), "--day", day.isoformat(),
        ]  # fmt: skip
        completed = self.run(command, check=True, stdout=subprocess.PIPE, text=True)
        return json.loads(completed.stdout.strip().splitlines()[-1])


def build_context(settings: DmaSettings) -> pipeline.Context:
    """Open the store, the database and the manifest from the settings."""
    filesystem, root = open_store(settings.backend, settings.storage_uri)
    if not settings.database_url:
        raise SystemExit("DATABASE_URL is not set")
    engine = sa.create_engine(to_sync_url(settings.database_url), pool_pre_ping=True)
    manifest = Manifest(engine)
    manifest.ensure()
    return pipeline.Context(settings, filesystem, root, manifest, engine)


def _models_command(ctx: pipeline.Context, args: argparse.Namespace) -> int:
    """Train a model or list the versions (the ML extra is only imported here)."""
    from services.dma_pipeline.src.ais_dma.ml import registry, training
    from services.dma_pipeline.src.ais_dma.ml.zones import load_zone

    zone_id = args.zone or ctx.settings.model_zone
    if args.command == "models":
        for model in ("iforest", "sequence"):
            for version in registry.list_versions(ctx.filesystem, ctx.root, zone_id, model):
                metadata, content = registry.load(ctx.filesystem, ctx.root, zone_id, model, version)
                sha = metadata.model_sha256 or registry.digest(content)
                print(model, version, metadata.created_at, f"threshold={metadata.threshold:.4g}",
                      f"sha256={sha}")  # fmt: skip
        return 0
    zone = load_zone(zone_id)
    if args.command == "explore":
        from services.dma_pipeline.src.ais_dma.ml import exploration

        split = getattr(zone, args.period)
        report = exploration.explore(ctx, zone, split, args.day_step, args.sample_per_day)
        path = registry.save_report(ctx.filesystem, ctx.root, zone.zone_id, "eda", report)
        print(json.dumps(report, indent=2, default=str))
        print(f"report: {path}")
        return 0
    if args.command == "evaluate-models":
        report = training.evaluate_models(
            ctx, zone, args.folds, args.window, args.windows_per_day, clean=not args.raw
        )
        best = {f: report["candidates"][n]["summary"] for f, n in report["best_per_family"].items()}
        print(json.dumps({"best_per_family": best, "choice": report["choice"]}, indent=2))
        return 0
    if args.command == "train-iforest":
        grid = [args.params] if args.params else None
        metadata = training.train_iforest(ctx, zone, args.version, args.weather_input, grid=grid)
    else:
        metadata = training.train_sequence(
            ctx,
            zone,
            args.version,
            args.arch,
            args.window,
            args.epochs,
            with_weather=args.weather_input,
            hidden=args.hidden,
            lr=args.lr,
            noise=args.noise,
        )
    print(json.dumps(metadata.metrics, indent=2, default=str))
    return 0


def main(argv: list[str] | None = None) -> int:
    """Entry point; returns the process exit code."""
    parser = argparse.ArgumentParser(description="DMA Gold ML pipeline")
    sub = parser.add_subparsers(dest="command", required=True)
    verify = sub.add_parser("verify-source", help="HEAD one archive (no download)")
    verify.add_argument("--day", type=_day, required=True)
    one = sub.add_parser("process-day", help="run the missing layers of one day")
    one.add_argument("--day", type=_day, required=True)
    one.add_argument("--force", action="store_true")
    one.add_argument("--group", type=int, default=None, help="run only this step group")
    back = sub.add_parser("backfill", help="process the whole history, resuming")
    back.add_argument("--start", type=_day, default=None)
    back.add_argument("--end", type=_day, default=None, help="default: yesterday")
    back.add_argument("--force", action="store_true")
    back.add_argument("--continue-on-error", action="store_true")
    day_cmd = sub.add_parser("daily", help="process yesterday if the history is contiguous")
    day_cmd.add_argument("--date", type=_day, default=None, help="default: yesterday")
    refresh = sub.add_parser("refresh-weather", help="redo the days whose weather is partial")
    refresh.add_argument("--start", type=_day, default=None)
    refresh.add_argument("--end", type=_day, default=None, help="default: yesterday")
    sub.add_parser("refresh-referentials", help="snapshot the sanctions / vessel lists")
    sub.add_parser("match-sanctions", help="match the fleet against the latest snapshot")
    review = sub.add_parser("review", help="record a human decision on a match")
    review.add_argument("--match-id", required=True)
    review.add_argument("--status", required=True, choices=serving.REVIEW_STATUSES)
    review.add_argument("--reviewer", required=True)
    review.add_argument("--comment", default=None)
    train_if = sub.add_parser("train-iforest", help="train a new Isolation Forest version")
    train_if.add_argument("--version", required=True)
    train_if.add_argument("--zone", default=None, help="default: DMA_MODEL_ZONE")
    train_if.add_argument(
        "--params",
        type=json.loads,
        default=None,
        help='one configuration, e.g. \'{"n_estimators": 300, "max_samples": 512, '
        '"max_features": 0.7}\' (default: the built-in grid)',
    )
    train_if.add_argument(
        "--weather-input",
        action="store_true",
        help="also give the weather as inputs (comparison only: it isolates storms)",
    )
    train_seq = sub.add_parser("train-sequence", help="train a new sequence-model version")
    train_seq.add_argument("--version", required=True)
    train_seq.add_argument("--zone", default=None, help="default: DMA_MODEL_ZONE")
    train_seq.add_argument("--arch", choices=("lstm", "attention"), default="lstm")
    train_seq.add_argument("--window", type=int, default=24)
    train_seq.add_argument("--epochs", type=int, default=30, help="maximum (early stopping)")
    train_seq.add_argument("--hidden", type=int, default=32)
    train_seq.add_argument("--lr", type=float, default=1e-3)
    train_seq.add_argument(
        "--noise", type=float, default=0.0, help="denoising: input noise std (scaled units)"
    )
    train_seq.add_argument(
        "--weather-input",
        action="store_true",
        help="also give the weather as input context (comparison only: higher error in v2)",
    )
    compare = sub.add_parser(
        "evaluate-models",
        help="tune and compare the models (temporal CV, injected anomalies, weather)",
    )
    compare.add_argument("--zone", default=None, help="default: DMA_MODEL_ZONE")
    compare.add_argument("--folds", type=int, default=4)
    compare.add_argument("--window", type=int, default=24)
    compare.add_argument("--windows-per-day", type=int, default=200)
    compare.add_argument("--raw", action="store_true", help="no cleaning (baseline comparison)")
    eda = sub.add_parser("explore", help="profile the model inputs before cleaning (EDA report)")
    eda.add_argument("--zone", default=None, help="default: DMA_MODEL_ZONE")
    eda.add_argument("--period", choices=["train", "validation", "test"], default="train")
    eda.add_argument("--day-step", type=int, default=1, help="read one day in N")
    eda.add_argument("--sample-per-day", type=int, default=2000)
    models = sub.add_parser("models", help="list the stored model versions of a zone")
    models.add_argument("--zone", default=None)
    rescore = sub.add_parser("rescore", help="score days again with the pinned versions")
    rescore.add_argument("--start", type=_day, required=True)
    rescore.add_argument("--end", type=_day, default=None, help="default: yesterday")
    profile = sub.add_parser("risk-profile", help="rebuild the per-vessel profile and the KPIs")
    profile.add_argument("--end", type=_day, default=None, help="default: last complete day")
    status = sub.add_parser("status", help="manifest summary")
    status.add_argument("--start", type=_day, default=None)
    status.add_argument("--end", type=_day, default=None)
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    settings = DmaSettings.from_env()

    if args.command == "verify-source":
        info = source.head(source.make_client(), source.archive_url(settings, args.day))
        print(json.dumps(info, indent=2))
        return 0 if info["status"] == 200 else 1

    ctx = build_context(settings)
    if args.command == "process-day":
        outcome = pipeline.process_day(ctx, args.day, force=args.force, group=args.group)
        print(json.dumps(outcome))
        return 0
    if args.command == "backfill":
        start = args.start or settings.start_date
        result = pipeline.backfill(
            ctx,
            start,
            args.end or _yesterday(),
            force=args.force,
            continue_on_error=args.continue_on_error,
            run_day=ChildProcessDayRunner(),
        )
        print({key: len(days) for key, days in result.items()})
        return 1 if result["failed"] else 0
    if args.command == "daily":
        print(pipeline.daily(ctx, args.date or _yesterday(), ChildProcessDayRunner()))
        return 0
    if args.command in {"train-iforest", "train-sequence", "models", "evaluate-models", "explore"}:
        return _models_command(ctx, args)
    if args.command == "rescore":
        result = pipeline.rescore(
            ctx, args.start, args.end or _yesterday(), ChildProcessDayRunner()
        )
        print({key: len(days) for key, days in result.items()})
        return 1 if result["failed"] else 0
    if args.command == "risk-profile":
        end = args.end or ctx.manifest.last_day_with("load", "ok")
        if end is None:
            print("no complete day yet")
            return 0
        print(risk.refresh(ctx.engine, end, settings.risk_window_days))
        return 0
    if args.command == "refresh-referentials":
        for snapshot in sanctions_job.refresh_referentials(ctx):
            print(snapshot.snapshot_id, snapshot.size_bytes, snapshot.sha256)
        return 0
    if args.command == "match-sanctions":
        print(f"matches: {sanctions_job.match_latest(ctx)}")
        return 0
    if args.command == "review":
        serving.record_review(ctx.engine, args.match_id, args.status, args.reviewer, args.comment)
        return 0
    if args.command == "refresh-weather":
        start = args.start or settings.start_date
        result = pipeline.refresh_weather(
            ctx, start, args.end or _yesterday(), ChildProcessDayRunner()
        )
        print({str(day): status for day, status in result.items()})
        return 0
    start, end = args.start or settings.start_date, args.end or _yesterday()
    for row in ctx.manifest.summary(start, end):
        print(
            row["day"], row["bronze_status"], row["silver_status"], row["gold_status"],
            row["events_status"], row["weather_status"], row["load_status"], row["rows_gold"],
            row["last_error"] or "",
        )  # fmt: skip
    gap = ctx.manifest.first_gap(start, end)
    print(f"first incomplete day: {gap}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
