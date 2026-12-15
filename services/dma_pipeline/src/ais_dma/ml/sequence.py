"""Sequence autoencoders on vessel-hour windows (cahier §8.2-8.3): LSTM or attention encoder.

A window is the ``window`` hours of one vessel ending at the hour being scored, so the score
of hour h only uses hours <= h. Hours without messages are zero-filled and flagged by a mask
channel; the loss ignores them. The score of a window is the reconstruction error of its
last hour (the one being scored), on the target features only (the AIS behaviour). The
weather is never a target: by default the model reads the AIS features only, and its alerts
are crossed with the weather afterwards (``weather_context``): an alert led by a manoeuvre in
rough weather is marked as explicable. Each alert is explained by the features of its last hour
that the model reconstructs worst. Attention is the alternative encoder. Scaling statistics are
learnt on the training period only and stored with the model.
"""

from __future__ import annotations

import io
import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import numpy as np
import pyarrow as pa

MODEL_NAME = "sequence"
# Windows per forward pass when scoring (bounds the memory of the activations).
SCORING_CHUNK = 4096
ARCHITECTURES = ("lstm", "attention")


@dataclass
class Scaler:
    """Robust per-feature scaling learnt on training rows."""

    median: np.ndarray
    scale: np.ndarray

    @classmethod
    def fit(cls, rows: np.ndarray) -> Scaler:
        """Median and inter-quartile range of each column (1 where the range is 0 or NaN)."""
        median = np.nan_to_num(np.nanmedian(rows, axis=0))
        q75, q25 = np.nanpercentile(rows, [75, 25], axis=0)
        scale = np.nan_to_num(q75 - q25, nan=1.0)
        scale[scale == 0] = 1.0
        return cls(median, scale)

    def transform(self, rows: np.ndarray) -> np.ndarray:
        """Scaled values, clipped to +-10, NaN -> 0."""
        scaled = (rows - self.median) / self.scale
        return np.clip(np.nan_to_num(scaled, nan=0.0), -10.0, 10.0)


def build_windows(
    table: pa.Table,
    feature_names: list[str],
    window: int,
    hours: list[datetime] | None = None,
    ends: set[tuple[int, datetime]] | None = None,
) -> tuple[np.ndarray, np.ndarray, list[tuple[int, datetime]]]:
    """Windows of ``window`` hours ending at each observed hour of each vessel.

    Args:
        table: Vessel-hour rows (mmsi, hour_ts, features), possibly over several days.
        feature_names: Feature columns, in order.
        window: Window length in hours.
        hours: If given, only windows ending at these hours are built (the scored day).
        ends: If given, only windows ending at these (mmsi, hour) are built (training sample).

    Returns:
        Values (n, window, f) with NaN for absent hours, mask (n, window) of present hours,
        and the (mmsi, hour) of each window end.
    """
    rows = table.select(["mmsi", "hour_ts", *feature_names]).to_pylist()
    by_vessel: dict[int, dict[datetime, list]] = {}
    for row in rows:
        by_vessel.setdefault(row["mmsi"], {})[row["hour_ts"]] = [row[f] for f in feature_names]
    wanted = set(hours) if hours is not None else None
    values, masks, keys = [], [], []
    width = len(feature_names)
    for mmsi in sorted(by_vessel):
        series = by_vessel[mmsi]
        for end in sorted(series):
            if wanted is not None and end not in wanted:
                continue
            if ends is not None and (mmsi, end) not in ends:
                continue
            steps = [end - timedelta(hours=window - 1 - k) for k in range(window)]
            block = [series.get(step, [None] * width) for step in steps]
            values.append(np.array(block, dtype=np.float64))
            masks.append(np.array([step in series for step in steps], dtype=np.float32))
            keys.append((mmsi, end))
    if not values:
        empty = np.zeros((0, window, width))
        return empty, np.zeros((0, window), np.float32), []
    return np.stack(values), np.stack(masks), keys


def _torch_model(arch: str, n_inputs: int, n_outputs: int, hidden: int, window: int) -> Any:
    """Autoencoder: input (batch, window, n_inputs + 1 mask) -> (batch, window, n_outputs)."""
    import torch
    from torch import nn

    class LstmAutoencoder(nn.Module):
        def __init__(self) -> None:
            super().__init__()
            self.encoder = nn.LSTM(n_inputs + 1, hidden, batch_first=True)
            self.decoder = nn.LSTM(hidden, hidden, batch_first=True)
            self.head = nn.Linear(hidden, n_outputs)

        def forward(self, x: torch.Tensor) -> torch.Tensor:
            _, (state, _) = self.encoder(x)
            repeated = state[-1].unsqueeze(1).repeat(1, x.shape[1], 1)
            decoded, _ = self.decoder(repeated)
            return self.head(decoded)

    class AttentionAutoencoder(nn.Module):
        def __init__(self) -> None:
            super().__init__()
            self.embed = nn.Linear(n_inputs + 1, hidden)
            self.position = nn.Parameter(torch.zeros(1, window, hidden))
            layer = nn.TransformerEncoderLayer(
                hidden, nhead=4, dim_feedforward=2 * hidden, batch_first=True, dropout=0.1
            )
            self.encoder = nn.TransformerEncoder(layer, num_layers=2)
            self.bottleneck = nn.Linear(hidden, max(4, hidden // 4))
            self.head = nn.Sequential(nn.Linear(max(4, hidden // 4), hidden), nn.ReLU(),
                                      nn.Linear(hidden, n_outputs))  # fmt: skip

        def forward(self, x: torch.Tensor) -> torch.Tensor:
            encoded = self.encoder(self.embed(x) + self.position)
            return self.head(self.bottleneck(encoded))

    if arch not in ARCHITECTURES:
        raise ValueError(f"arch must be one of {ARCHITECTURES}")
    return LstmAutoencoder() if arch == "lstm" else AttentionAutoencoder()


def _inputs(
    values: np.ndarray, masks: np.ndarray, scaler: Scaler, target_index: list[int]
) -> tuple[Any, Any, Any]:
    """Model input (scaled values + mask channel), targets and their loss weights.

    Args:
        values: Windows (n, window, f), NaN where absent.
        masks: Present hours (n, window).
        scaler: Scaling of the f input features.
        target_index: Input columns reconstructed by the model.

    Returns:
        Input (n, window, f + 1), targets and weights (n, window, len(target_index)).
    """
    import torch

    n, window, width = values.shape
    scaled = scaler.transform(values.reshape(-1, width)).reshape(n, window, width)
    present = (~np.isnan(values[:, :, target_index])).astype(np.float32)
    weights = present * masks[:, :, None]
    x = np.concatenate([scaled, masks[:, :, None]], axis=2).astype(np.float32)
    return (
        torch.from_numpy(x),
        torch.from_numpy(scaled[:, :, target_index].astype(np.float32)),
        torch.from_numpy(weights),
    )


@dataclass
class SequenceModel:
    """A trained autoencoder with everything needed to score."""

    arch: str
    feature_names: list[str]
    window: int
    hidden: int
    scaler: Scaler
    module: Any
    targets: list[str]
    epochs_run: int = 0

    @property
    def target_index(self) -> list[int]:
        """Positions of the reconstructed features among the inputs."""
        return [self.feature_names.index(name) for name in self.targets]

    def errors(
        self, values: np.ndarray, masks: np.ndarray, chunk: int = SCORING_CHUNK
    ) -> tuple[np.ndarray, np.ndarray]:
        """Squared error of each target on the last hour of each window, and its weight.

        The windows go through the network ``chunk`` at a time: the activations of the
        attention encoder grow with the number of windows, and a day or a validation period
        holds tens of thousands of them.

        Args:
            values: Windows (n, window, f), NaN where absent.
            masks: Present hours (n, window).
            chunk: Windows per forward pass.

        Returns:
            Errors and weights (n, targets); a weight is 0 where the value is absent.
        """
        if len(values) == 0:
            empty = np.zeros((0, len(self.targets)))
            return empty, empty
        parts = [
            self._last_hour_errors(values[start : start + chunk], masks[start : start + chunk])
            for start in range(0, len(values), chunk)
        ]
        return (np.concatenate([e for e, _ in parts]), np.concatenate([w for _, w in parts]))

    def _last_hour_errors(
        self, values: np.ndarray, masks: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray]:
        """Errors and weights of the last hour of a chunk of windows (one forward pass)."""
        import torch

        x, target, weights = _inputs(values, masks, self.scaler, self.target_index)
        self.module.eval()
        with torch.no_grad():
            error = (self.module(x) - target) ** 2 * weights
        return error[:, -1, :].numpy(), weights[:, -1, :].numpy()

    def score(self, values: np.ndarray, masks: np.ndarray) -> np.ndarray:
        """Reconstruction error of the last hour of each window (mean over its targets)."""
        if len(values) == 0:
            return np.zeros(0)
        error, weights = self.errors(values, masks)
        total = error.astype(np.float32).sum(axis=1)
        return (total / np.maximum(weights.sum(axis=1), 1.0)).astype(np.float64)

    def explain(self, values: np.ndarray, masks: np.ndarray, top: int = 3) -> list[str]:
        """Features of the last hour the model reconstructs worst, for each window.

        Args:
            values: Windows (n, window, f), NaN where absent.
            masks: Present hours (n, window).
            top: Number of features kept per window.

        Returns:
            One JSON string per window: ``[{"feature", "value", "error"}, ...]``, worst first
            (same shape as the Isolation Forest explanation, ``weather_context`` reads both).
        """
        error, _ = self.errors(values, masks)
        result = []
        for k, row in enumerate(error):
            order = np.argsort(-row, kind="stable")[:top]
            items = []
            for i in order:
                raw = values[k, -1, self.target_index[i]]
                items.append({
                    "feature": self.targets[i],
                    "value": None if np.isnan(raw) else round(float(raw), 4),
                    "error": round(float(row[i]), 4),
                })  # fmt: skip
            result.append(json.dumps(items))
        return result


def fit(
    values: np.ndarray,
    masks: np.ndarray,
    feature_names: list[str],
    arch: str,
    hidden: int = 32,
    epochs: int = 5,
    batch_size: int = 512,
    seed: int = 0,
    targets: list[str] | None = None,
    lr: float = 1e-3,
    early_stopping: tuple[np.ndarray, np.ndarray] | None = None,
    patience: int = 3,
    noise: float = 0.0,
) -> SequenceModel:
    """Train an autoencoder on training windows (masked MSE over present target values).

    Adam with gradient clipping; with ``early_stopping``, training stops when the error on those
    windows has not improved for ``patience`` passes, and the best weights are kept.

    Args:
        values: Windows (n, window, f), NaN where absent.
        masks: Present hours (n, window).
        feature_names: Input feature order.
        arch: "lstm" or "attention".
        hidden: Hidden size.
        epochs: Maximum passes over the data.
        batch_size: Mini-batch size.
        seed: Random seed (weights and shuffling).
        targets: Features reconstructed (default: all the inputs); the others are context.
        lr: Adam learning rate.
        early_stopping: Held-out windows and masks (later days than the training ones).
        patience: Passes without improvement before stopping.
        noise: Standard deviation of the Gaussian noise added to the scaled inputs of each
            batch (denoising: the clean window stays the target). Real AIS hours are noisy;
            learning to rebuild them from a noisier copy keeps the model from fitting the noise.

    Returns:
        The trained model (``epochs_run``: passes done).
    """
    import torch

    torch.manual_seed(seed)
    targets = list(feature_names) if targets is None else list(targets)
    window, width = values.shape[1], values.shape[2]
    scaler = Scaler.fit(values[masks.astype(bool)].reshape(-1, width))
    module = _torch_model(arch, width, len(targets), hidden, window)
    model = SequenceModel(arch, feature_names, window, hidden, scaler, module, targets)
    x, target, weights = _inputs(values, masks, scaler, model.target_index)
    optimiser = torch.optim.Adam(module.parameters(), lr=lr)
    generator = torch.Generator().manual_seed(seed)
    best, best_state, stale = float("inf"), None, 0
    for _ in range(epochs):
        _one_pass(module, optimiser, x, target, weights, batch_size, generator, noise)
        model.epochs_run += 1
        if early_stopping is None:
            continue
        error = float(np.mean(model.score(*early_stopping)))
        if error < best - 1e-6:
            best, stale = error, 0
            best_state = {k: v.detach().clone() for k, v in module.state_dict().items()}
        else:
            stale += 1
            if stale >= patience:
                break
    if best_state is not None:
        module.load_state_dict(best_state)
    return model


def _one_pass(
    module: Any, optimiser: Any, x: Any, target: Any, weights: Any, batch_size: int,
    generator: Any, noise: float = 0.0,
) -> None:  # fmt: skip
    """One shuffled pass over the training windows (gradient norm clipped to 1)."""
    import torch

    module.train()
    order = torch.randperm(len(x), generator=generator)
    for start in range(0, len(x), batch_size):
        batch = order[start : start + batch_size]
        inputs = x[batch]
        if noise > 0:
            inputs = inputs + noise * torch.randn(inputs.shape, generator=generator)
        error = (module(inputs) - target[batch]) ** 2 * weights[batch]
        loss = error.sum() / weights[batch].sum().clamp(min=1.0)
        optimiser.zero_grad()
        loss.backward()
        torch.nn.utils.clip_grad_norm_(module.parameters(), 1.0)
        optimiser.step()


def dumps(model: SequenceModel) -> bytes:
    """Serialise the state dict and the scaler (no pickled code)."""
    import torch

    buffer = io.BytesIO()
    torch.save(
        {
            "state_dict": model.module.state_dict(),
            "median": torch.from_numpy(model.scaler.median),
            "scale": torch.from_numpy(model.scaler.scale),
        },
        buffer,
    )
    return buffer.getvalue()


def loads(
    content: bytes,
    arch: str,
    feature_names: list[str],
    window: int,
    hidden: int,
    targets: list[str] | None = None,
) -> Any:
    """Rebuild a model from ``dumps`` output and its metadata (weights only, safe load).

    Args:
        content: Output of ``dumps``.
        arch: "lstm" or "attention".
        feature_names: Input feature order.
        window: Window length in hours.
        hidden: Hidden size.
        targets: Reconstructed features (None: all the inputs, versions before the context).

    Returns:
        The model.
    """
    import torch

    targets = list(feature_names) if targets is None else list(targets)
    state = torch.load(io.BytesIO(content), weights_only=True)
    module = _torch_model(arch, len(feature_names), len(targets), hidden, window)
    module.load_state_dict(state["state_dict"])
    scaler = Scaler(state["median"].numpy(), state["scale"].numpy())
    return SequenceModel(arch, feature_names, window, hidden, scaler, module, targets)
