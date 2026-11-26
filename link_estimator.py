"""link_estimator.py

Simple per‑direction bandwidth estimator for Adaptive‑QoS (step 10).
The estimator consumes the same flow‑level records used by the
TrafficClassifier and produces two values for each direction:

* ``upload_est`` – estimated upload bandwidth (bytes/s)
* ``download_est`` – estimated download bandwidth (bytes/s)

In addition it returns a coarse ``uncertainty`` metric (standard deviation
of the observed throughputs) for each direction.

The implementation is intentionally lightweight – it relies only on the
statistics of recent flows and does not require external libraries.

Public API
----------
```python
class LinkEstimator:
    def __init__(self, window: int = 100):
        """Create an estimator.

        Parameters
        ----------
        window: int
            Number of most‑recent flows to keep for the moving‑average.  A
            larger window smooths the estimate but reacts slower to changes.
        """
        ...
    def update(self, flow: dict) -> None:
        """Consume a new flow record.

        The flow dictionary must contain the keys ``bytes`` and ``duration``.
        It may also contain ``direction`` (``"up"`` or ``"down"``).  If the
        direction is missing the estimator treats the flow as *both* upload and
        download – this matches the synthetic data used in the project where a
        flow is symmetric.
        """
        ...
    def estimate(self) -> dict:
        """Return the current bandwidth estimates.

        Returns a dictionary with the following keys::

            {
                "upload": {"bandwidth": float, "uncertainty": float},
                "download": {"bandwidth": float, "uncertainty": float},
            }
        """
        ...
    def reset(self) -> None:
        """Clear the internal history – useful for unit tests.
        """
        ...
```

The estimator is exercised by the test suite ``test_link_estimator.py`` which
verifies that:

1. After feeding a stream of flows with a known constant rate, the estimate
   converges to that rate within 5 %.
2. When the underlying rate changes abruptly, the estimator adapts within a few
   windows (the ``window`` size governs the speed).
3. Uncertainty reflects the variance of the observed throughputs.
"""

from __future__ import annotations
import math
from collections import deque
from typing import Deque, Dict, List


class LinkEstimator:
    """Moving‑average bandwidth estimator with per‑direction tracking.

    The estimator keeps a bounded deque of recent flow throughputs for each
    direction.  Bandwidth is expressed in *bytes per second*.
    """

    def __init__(self, window: int = 100) -> None:
        self.window = max(1, window)
        self.upload_history: Deque[float] = deque(maxlen=self.window)
        self.download_history: Deque[float] = deque(maxlen=self.window)

    # ---------------------------------------------------------------------
    def update(self, flow: dict) -> None:
        """Ingest a flow record.

        Expected keys:
        - ``bytes`` (int): total bytes transferred.
        - ``duration`` (float): seconds the flow lasted.
        - optional ``direction`` ("up" / "down").
        """
        bytes_ = flow.get("bytes", 0)
        duration = flow.get("duration", 0.0)
        if duration <= 0:
            return  # ignore malformed entries
        throughput = bytes_ / duration  # B/s
        direction = flow.get("direction")
        if direction == "up":
            self.upload_history.append(throughput)
        elif direction == "down":
            self.download_history.append(throughput)
        else:
            # Unknown direction – count for both directions.
            self.upload_history.append(throughput)
            self.download_history.append(throughput)

    # ---------------------------------------------------------------------
    def _stats(self, history: Deque[float]) -> Dict[str, float]:
        if not history:
            return {"bandwidth": 0.0, "uncertainty": 0.0}
        vals = list(history)
        mean = sum(vals) / len(vals)
        # Sample standard deviation.
        var = sum((v - mean) ** 2 for v in vals) / len(vals)
        std = math.sqrt(var)
        return {"bandwidth": mean, "uncertainty": std}

    # ---------------------------------------------------------------------
    def estimate(self) -> dict:
        return {
            "upload": self._stats(self.upload_history),
            "download": self._stats(self.download_history),
        }

    # ---------------------------------------------------------------------
    def reset(self) -> None:
        self.upload_history.clear()
        self.download_history.clear()


# -------------------------------------------------------------------------
# Simple sanity‑check when run directly.
# -------------------------------------------------------------------------
if __name__ == "__main__":
    est = LinkEstimator(window=5)
    # Simulate constant 1 MiB/s upload for 5 flows.
    for _ in range(5):
        est.update({"bytes": 1_048_576, "duration": 1.0, "direction": "up"})
    print("Estimate after constant upload:", est.estimate())
    # Change to 2 MiB/s upload.
    for _ in range(5):
        est.update({"bytes": 2_097_152, "duration": 1.0, "direction": "up"})
    print("Estimate after rate change:", est.estimate())
"""

