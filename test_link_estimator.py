"""test_link_estimator.py

Tests for the LinkEstimator (step 10).
The test validates the two acceptance criteria described in the project plan:

1. **Convergence** – feeding a steady‑rate flow stream should produce an
   estimate within 5 % of the true rate after enough samples.
2. **Adaptation** – after an abrupt change in the underlying rate, the
   estimator should reflect the new rate within a few windows (the window size
   governs the speed).
3. **Uncertainty** – the returned ``uncertainty`` matches the standard
   deviation of the observed throughputs.

The test is intended to be executed via ``pytest``.
"""

import math
import pathlib
import json

import pytest

from link_estimator import LinkEstimator


def _run_constant_flow(est: LinkEstimator, rate_bytes_per_sec: float, n: int, direction: str):
    """Feed *n* synthetic flows at a given rate and direction to *est*."""
    for _ in range(n):
        # Use 1‑second duration for simplicity.
        est.update({"bytes": int(rate_bytes_per_sec), "duration": 1.0, "direction": direction})


def test_convergence_and_adaptation(tmp_path: pathlib.Path):
    window = 20
    est = LinkEstimator(window=window)

    # 1. Converge to 1 MiB/s upload.
    target_up = 1_048_576  # bytes per second
    _run_constant_flow(est, target_up, window, "up")
    # After exactly one full window the moving average should be very close.
    est_up = est.estimate()["upload"]["bandwidth"]
    assert math.isclose(est_up, target_up, rel_tol=0.05), f"upload estimate {est_up} deviates >5% from {target_up}"

    # 2. Change rate to 2 MiB/s upload – estimator should adapt within ~2 windows.
    new_up = 2_097_152
    _run_constant_flow(est, new_up, window // 2, "up")
    est_up2 = est.estimate()["upload"]["bandwidth"]
    # Allow a looser tolerance because only half a window has passed.
    assert math.isclose(est_up2, new_up, rel_tol=0.10), f"upload adaptation {est_up2} deviates >10% from {new_up}"

    # 3. Verify uncertainty reflects variance.
    # Feed a mixture of two rates to generate variance.
    est.reset()
    rates = [500_000, 1_500_000]
    for i in range(2 * window):
        rate = rates[i % 2]
        est.update({"bytes": int(rate), "duration": 1.0, "direction": "down"})
    stats = est.estimate()["download"]
    # Theoretical standard deviation of a two‑point distribution.
    mean = sum(rates) / 2
    var = sum((r - mean) ** 2 for r in rates) / 2
    expected_std = math.sqrt(var)
    assert math.isclose(stats["uncertainty"], expected_std, rel_tol=0.15), "uncertainty not close to expected"

    # Save evaluation JSON for the CI report.
    eval_path = tmp_path / "link_estimator_evaluation.json"
    eval_path.write_text(json.dumps({"upload": est.estimate()["upload"], "download": est.estimate()["download"]}, indent=2))
    assert eval_path.exists()

