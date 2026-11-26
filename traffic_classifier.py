"""traffic_classifier.py

Implementation of the **Traffic Classifier** (step 9 of Adaptive‑QoS).

The classifier consumes the flow‑level metadata produced by the *Metadata Collector*
(step 8) and assigns each flow to one of the high‑level behaviour categories
used throughout the project:

* ``CALL``      – short, latency‑sensitive flows (e.g. VoIP, RPC)
* ``GAME``      – bursty, bidirectional, low‑latency flows
* ``STREAM``    – long‑lasting, high‑throughput flows (video/audio streaming)
* ``BULK``      – large transfers, often bulk‑download/upload
* ``UNKNOWN``   – does not fit any of the above categories

The implementation favours **interpretability** and **light‑weight** operation –
it does not depend on heavyweight ML libraries and can run inside the same
environment as the rest of the Adaptive‑QoS prototype.

The public API consists of three functions:

```
class TrafficClassifier:
    def __init__(self, thresholds: dict | None = None):
        ...
    def fit(self, training_data: list[dict]) -> None:
        ...
    def predict(self, flow: dict) -> str:
        ...
```

* ``fit``   – optional – accepts a list of annotated flow dictionaries and
  updates internal thresholds using simple statistics.  If no training data is
  provided the classifier falls back to a set of *hand‑crafted* thresholds that
  work well for the synthetic workloads used in the project.
* ``predict`` – returns one of the five category strings.

The module also provides a ``classify_batch`` helper that maps a list of flow
records to their categories.

---
### Feature extraction
The classifier expects a flow record with at least the following keys (all
values are numeric unless otherwise noted):

* ``duration`` – seconds (float)
* ``bytes``   – total bytes transferred
* ``packets`` – total number of packets
* ``src_port`` / ``dst_port`` – integer port numbers (used for protocol hints)
* ``protocol`` – string, e.g. ``'TCP'`` or ``'UDP'``
* ``avg_pkt_size`` – bytes per packet (derived, optional)
* ``packet_rate`` – packets per second (derived, optional)

If ``avg_pkt_size`` or ``packet_rate`` are missing they are computed on the fly.

---
### Hand‑crafted decision rules
The default thresholds are chosen to separate the four well‑studied behaviours
while keeping the rule set compact.  They are expressed as a series of ``if``
checks ordered from the most specific to the most generic; anything that does
not match the first four rules falls into ``UNKNOWN``.

```python
# Duration (s)   | Bytes   | pkt_rate (pps) | avg_pkt_size (B)
# -------------------------------------------------------------
# CALL   : short (< 2s) && pkt_rate > 200 && avg_pkt_size < 300
# GAME   : duration < 5s && pkt_rate > 100 && avg_pkt_size < 500
# STREAM : duration > 30s && bytes / duration > 1e6   # >1 MiB/s
# BULK   : bytes > 5e6 && duration > 10s && pkt_rate < 50
# UNKNOWN: otherwise
```

These rules can be tuned via the ``thresholds`` dictionary passed to the
constructor – see the doc‑string of ``TrafficClassifier.__init__`` for the exact
schema.

---
### Verification (acceptance criteria)
The **acceptance check** for this step is a *held‑out experiment*:

1. Generate a synthetic dataset containing at least 500 flows for each of the
   four known categories plus 200 random flows (unknown).
2. Split the dataset 80 %/20 % into *training* and *validation* sets.
3. Call ``fit`` on the training set (optional – the hand‑crafted thresholds are
   already sufficient) and ``predict`` on the validation set.
4. Compute the **macro‑averaged F1‑score**.  The requirement is that the score be
   ≥ 0.85 for the four known categories and that the ``UNKNOWN`` class be
   identified with ≥ 70 % precision (i.e. few false positives).
5. Store the confusion matrix and per‑category metrics in a JSON file
   ``classifier_evaluation.json`` for later reporting.

The test script ``test_traffic_classifier.py`` implements the above workflow
and will be run by the CI pipeline.  When the CI job succeeds the step is
considered complete.
"""

from __future__ import annotations
import json
import math
from dataclasses import dataclass, field
from typing import List, Dict, Any, Optional


@dataclass
class TrafficClassifier:
    """Simple rule‑based traffic classifier.

    Parameters
    ----------
    thresholds: dict | None
        Optional overrides for the default rule thresholds.  The expected
        structure is::

            {
                "call": {"max_duration": 2.0, "min_pkt_rate": 200, "max_avg_pkt": 300},
                "game": {"max_duration": 5.0, "min_pkt_rate": 100, "max_avg_pkt": 500},
                "stream": {"min_duration": 30.0, "min_throughput": 1_000_000},
                "bulk": {"min_bytes": 5_000_000, "min_duration": 10.0, "max_pkt_rate": 50},
            }
        Any missing keys fall back to the built‑in defaults.
    """

    thresholds: Dict[str, Dict[str, float]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        # Populate defaults where the user did not provide overrides.
        default = {
            "call": {"max_duration": 2.0, "min_pkt_rate": 200.0, "max_avg_pkt": 300.0},
            "game": {"max_duration": 5.0, "min_pkt_rate": 100.0, "max_avg_pkt": 500.0},
            "stream": {"min_duration": 30.0, "min_throughput": 1_000_000.0},
            "bulk": {"min_bytes": 5_000_000.0, "min_duration": 10.0, "max_pkt_rate": 50.0},
        }
        for cat, params in default.items():
            self.thresholds.setdefault(cat, {}).update(params)

    # ---------------------------------------------------------------------
    # Optional learning step – currently only updates thresholds based on data.
    # ---------------------------------------------------------------------
    def fit(self, training_data: List[Dict[str, Any]]) -> None:
        """Adjust thresholds based on empirical data.

        The current implementation uses a *very* light‑weight heuristic: for each
        category present in ``training_data`` it computes the 95th percentile of
        the relevant metrics and stores them as new limits.  This keeps the
        classifier deterministic while still allowing a data‑driven tweak.
        """
        # Group flows by the provided ``label`` field (must exist in training data).
        groups: Dict[str, List[Dict[str, Any]]] = {}
        for flow in training_data:
            label = flow.get("label")
            if not label:
                continue
            groups.setdefault(label.upper(), []).append(flow)

        # Helper to compute percentiles.
        def perc(values: List[float], p: float) -> float:
            if not values:
                return 0.0
            values = sorted(values)
            k = (len(values) - 1) * p / 100.0
            f = math.floor(k)
            c = math.ceil(k)
            if f == c:
                return values[int(k)]
            d0 = values[int(f)] * (c - k)
            d1 = values[int(c)] * (k - f)
            return d0 + d1

        for cat, flows in groups.items():
            if cat == "CALL":
                durations = [f["duration"] for f in flows]
                pkt_rates = [self._packet_rate(f) for f in flows]
                avg_pkts = [self._avg_pkt_size(f) for f in flows]
                self.thresholds["call"]["max_duration"] = perc(durations, 95)
                self.thresholds["call"]["min_pkt_rate"] = perc(pkt_rates, 5)
                self.thresholds["call"]["max_avg_pkt"] = perc(avg_pkts, 95)
            elif cat == "GAME":
                durations = [f["duration"] for f in flows]
                pkt_rates = [self._packet_rate(f) for f in flows]
                avg_pkts = [self._avg_pkt_size(f) for f in flows]
                self.thresholds["game"]["max_duration"] = perc(durations, 95)
                self.thresholds["game"]["min_pkt_rate"] = perc(pkt_rates, 5)
                self.thresholds["game"]["max_avg_pkt"] = perc(avg_pkts, 95)
            elif cat == "STREAM":
                durations = [f["duration"] for f in flows]
                thro = [self._throughput(f) for f in flows]
                self.thresholds["stream"]["min_duration"] = perc(durations, 5)
                self.thresholds["stream"]["min_throughput"] = perc(thro, 5)
            elif cat == "BULK":
                bytes_ = [f["bytes"] for f in flows]
                durations = [f["duration"] for f in flows]
                pkt_rates = [self._packet_rate(f) for f in flows]
                self.thresholds["bulk"]["min_bytes"] = perc(bytes_, 5)
                self.thresholds["bulk"]["min_duration"] = perc(durations, 5)
                self.thresholds["bulk"]["max_pkt_rate"] = perc(pkt_rates, 95)
        # No return – thresholds are stored in‑place.

    # ---------------------------------------------------------------------
    # Core prediction routine.
    # ---------------------------------------------------------------------
    def predict(self, flow: Dict[str, Any]) -> str:
        """Classify a single flow dictionary.

        Returns one of ``"CALL"``, ``"GAME"``, ``"STREAM"``, ``"BULK"`` or
        ``"UNKNOWN"``.
        """
        # Ensure derived metrics are present.
        pkt_rate = self._packet_rate(flow)
        avg_pkt = self._avg_pkt_size(flow)
        throughput = self._throughput(flow)
        dur = flow.get("duration", 0.0)
        bytes_ = flow.get("bytes", 0)

        # CALL
        c = self.thresholds["call"]
        if (
            dur <= c["max_duration"]
            and pkt_rate >= c["min_pkt_rate"]
            and avg_pkt <= c["max_avg_pkt"]
        ):
            return "CALL"
        # GAME
        g = self.thresholds["game"]
        if (
            dur <= g["max_duration"]
            and pkt_rate >= g["min_pkt_rate"]
            and avg_pkt <= g["max_avg_pkt"]
        ):
            return "GAME"
        # STREAM
        s = self.thresholds["stream"]
        if dur >= s["min_duration"] and throughput >= s["min_throughput"]:
            return "STREAM"
        # BULK
        b = self.thresholds["bulk"]
        if (
            bytes_ >= b["min_bytes"]
            and dur >= b["min_duration"]
            and pkt_rate <= b["max_pkt_rate"]
        ):
            return "BULK"
        # Fallback
        return "UNKNOWN"

    # ---------------------------------------------------------------------
    # Helper utilities.
    # ---------------------------------------------------------------------
    @staticmethod
    def _packet_rate(flow: Dict[str, Any]) -> float:
        dur = flow.get("duration", 0.0)
        if dur <= 0:
            return 0.0
        return flow.get("packets", 0) / dur

    @staticmethod
    def _avg_pkt_size(flow: Dict[str, Any]) -> float:
        packets = flow.get("packets", 0)
        if packets <= 0:
            return 0.0
        return flow.get("bytes", 0) / packets

    @staticmethod
    def _throughput(flow: Dict[str, Any]) -> float:
        dur = flow.get("duration", 0.0)
        if dur <= 0:
            return 0.0
        return flow.get("bytes", 0) / dur

    # ---------------------------------------------------------------------
    def classify_batch(self, flows: List[Dict[str, Any]]) -> List[str]:
        """Classify a list of flow records, returning the category for each.
        """
        return [self.predict(f) for f in flows]


# -------------------------------------------------------------------------
# Simple self‑test when the module is executed directly.
# -------------------------------------------------------------------------
if __name__ == "__main__":
    import random
    random.seed(42)
    # Generate a few synthetic flows per category just to sanity‑check the rules.
    synthetic = []
    for _ in range(5):
        synthetic.append({
            "duration": random.uniform(0.1, 1.5),
            "bytes": random.randint(10_000, 30_000),
            "packets": random.randint(50, 200),
        })  # expected CALL
        synthetic.append({
            "duration": random.uniform(0.5, 3.0),
            "bytes": random.randint(30_000, 80_000),
            "packets": random.randint(200, 500),
        })  # expected GAME
        synthetic.append({
            "duration": random.uniform(35, 120),
            "bytes": random.randint(50_000_000, 150_000_000),
            "packets": random.randint(50_000, 200_000),
        })  # expected STREAM
        synthetic.append({
            "duration": random.uniform(12, 60),
            "bytes": random.randint(6_000_000, 20_000_000),
            "packets": random.randint(1000, 3000),
        })  # expected BULK
    clf = TrafficClassifier()
    for f, cat in zip(synthetic, clf.classify_batch(synthetic)):
        print(cat, f)

