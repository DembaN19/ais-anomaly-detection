import json
import subprocess
from datetime import date

import pytest

from services.dma_pipeline.src.ais_dma import cli, pipeline

DAY = date(2025, 1, 3)


class FakeRun:
    """Stands for subprocess.run: answers each child process with the next outcome."""

    def __init__(self, outcomes: list[dict[str, str]], fail_at: int | None = None) -> None:
        self.outcomes = outcomes
        self.fail_at = fail_at
        self.commands: list[list[str]] = []

    def __call__(self, command: list[str], **_kwargs: object) -> subprocess.CompletedProcess:
        self.commands.append(command)
        if self.fail_at == len(self.commands):
            raise subprocess.CalledProcessError(-9, command)
        outcome = self.outcomes[len(self.commands) - 1]
        return subprocess.CompletedProcess(command, 0, stdout=f"log line\n{json.dumps(outcome)}\n")


def _groups(state: str) -> list[dict[str, str]]:
    return [dict.fromkeys(group, state) for group in pipeline.STEP_GROUPS]


def test_each_group_runs_in_its_own_process_until_the_day_is_complete():
    # Given a child process per group of layers
    run = FakeRun(_groups("ran"))
    runner = cli.ChildProcessDayRunner(python="py", run=run)

    # When a day is processed
    outcome = runner(None, DAY)

    # Then there was one process per group, each asked for one group only
    assert len(run.commands) == len(pipeline.STEP_GROUPS)
    assert all(command[0] == "py" and "--one-group" in command for command in run.commands)
    assert all(command[-2:] == ["--day", "2025-01-03"] for command in run.commands)
    assert outcome == dict.fromkeys(pipeline.STEP_ORDER, "ran")


def test_force_is_only_given_to_the_first_process():
    run = FakeRun(_groups("ran"))
    cli.ChildProcessDayRunner(python="py", run=run)(None, DAY, True)
    assert ["--force" in command for command in run.commands] == [True] + [False] * (
        len(pipeline.STEP_GROUPS) - 1
    )


def test_a_killed_child_fails_the_day():
    run = FakeRun(_groups("ran"), fail_at=2)
    with pytest.raises(subprocess.CalledProcessError):
        cli.ChildProcessDayRunner(python="py", run=run)(None, DAY)
    assert len(run.commands) == 2


def test_a_child_that_makes_no_progress_stops_the_day():
    run = FakeRun([{"bronze": "skipped", "silver": "skipped"}] * 2)
    with pytest.raises(RuntimeError, match="no progress"):
        cli.ChildProcessDayRunner(python="py", run=run)(None, DAY)
