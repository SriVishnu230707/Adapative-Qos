"""link_estimator.py

Simple per‑direction bandwidth estimator for Adaptive‑QoS (step 10).
The estimator consumes the same flow‑level records used by the
TrafficClassifier and produces two values for each direction:

* ``upload_est`` – estimated upload bandwidth (bytes/s)
* ``download_est`` – estimated download bandwidth (bytes/s)

In addition it returns a coarse ``uncertainty`` metric (standard deviation
of the observed throughputs) for each direction.
"""

from __future__ import annotations
import math
from collections import deque
from typing import Deque, Dict


class LinkEstimator:
    """Moving‑average bandwidth estimator with per‑direction tracking.

    The estimator keeps a bounded deque of recent flow throughputs for each
    direction.  Bandwidth is expressed in *bytes per second*.
    """

    def __init__(self, window: int = 100) -> None:
        self.window = max(1, window)
        self.upload_history: Deque[float] = deque(maxlen=self.window)
        self.download_history: Deque[float] = deque(maxlen=self.window)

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
            return
        throughput = bytes_ / duration  # B/s
        direction = flow.get("direction")
        if direction == "up":
            self.upload_history.append(throughput)
        elif direction == "down":
            self.download_history.append(throughput)
        else:
            self.upload_history.append(throughput)
            self.download_history.append(throughput)

    def _stats(self, history: Deque[float]) -> Dict[str, float]:
        if not history:
            return {"bandwidth": 0.0, "uncertainty": 0.0}
        vals = list(history)
        mean = sum(vals) / len(vals)
        var = sum((v - mean) ** 2 for v in vals) / len(vals)
        std = math.sqrt(var)
        return {"bandwidth": mean, "uncertainty": std}

    def estimate(self) -> dict:
        return {"upload": self._stats(self.upload_history), "download": self._stats(self.download_history)}

    def reset(self) -> None:
        """Clear the internal history – useful for unit tests."""
        self.upload_history.clear()
        self.download_history.clear()

if __name__ == "__main__":
    est = LinkEstimator(window=5)
    for _ in range(5):
        est.update({"bytes": 1_048_576, "duration": 1.0, "direction": "up"})
    print("Estimate after constant upload:", est.estimate())
    for _ in range(5):
        est.update({"bytes": 2_097_152, "duration": 1.0, "direction": "up"})
    print("Estimate after rate change:", est.estimate())
