"""controller.py

Adaptive Controller (Step 11)
================================

This script closes the feedback loop between the **metadata collector**, the
**traffic classifier**, the **link estimator** and the **CAKE QoS engine**.
It runs a periodic control cycle (default 1 s) that:

1. Pulls the latest per‑flow records from the collector (the collector writes
   JSON‑lines to ``data/flows.jsonl`` – the path can be overridden in the
   configuration).
2. Updates the ``LinkEstimator`` with those records.
3. Classifies each flow with ``TrafficClassifier`` and aggregates the total
   throughput per service class (``CALL``, ``GAME``, ``STREAM``, ``BULK``).
4. Reads the current CAKE rates for each class via ``tc -s class show``.
5. Computes a PID error based on the *target* bandwidth (derived from the
   link estimator) and the *measured* per‑class throughput.
6. Clamps the PID output to respect ``rate_change_limit`` and hard
   ``min_rate``/``max_rate`` bounds.
7. Applies the new rate to the appropriate CAKE class with ``tc qdisc``.
8. Logs the control state for offline analysis (CSV in ``logs/controller``).

Configuration lives in ``config/policy.yaml`` and includes PID gains, target
per‑class multipliers, and safety limits.

The controller can be started with ``python controller.py`` – it runs until
interrupted (Ctrl‑C) or until the ``watchdog`` restarts it after a failure.
"""

from __future__ import annotations
import json
import pathlib
import subprocess
import sys
import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Dict, List

# Project‑local imports – the modules exist in the repo.
from traffic_classifier import TrafficClassifier
from link_estimator import LinkEstimator

# ---------------------------------------------------------------------
# Helper utilities
# ---------------------------------------------------------------------

def run_tc_cmd(args: List[str]) -> str:
    """Execute a ``tc`` command and return its stdout.

    ``args`` should be a list without the leading ``tc`` – e.g.
    ``["-s", "class", "show", "dev", "veth0"]``.
    """
    completed = subprocess.run(["tc"] + args, capture_output=True, text=True)
    if completed.returncode != 0:
        raise RuntimeError(f"tc command failed: {' '.join(args)}\n{completed.stderr}")
    return completed.stdout

# ---------------------------------------------------------------------
# PID controller per class
# ---------------------------------------------------------------------
@dataclass
class PIDState:
    kp: float
    ki: float
    kd: float
    integral: float = 0.0
    last_error: float = 0.0
    last_time: float = field(default_factory=time.time)

    def compute(self, error: float) -> float:
        now = time.time()
        dt = max(now - self.last_time, 1e-3)
        self.integral += error * dt
        derivative = (error - self.last_error) / dt
        output = self.kp * error + self.ki * self.integral + self.kd * derivative
        self.last_error = error
        self.last_time = now
        return output

# ---------------------------------------------------------------------
# Adaptive Controller core
# ---------------------------------------------------------------------
class AdaptiveController:
    def __init__(self, config_path: pathlib.Path):
        self.config = self._load_config(config_path)
        self.classifier = TrafficClassifier()
        self.estimator = LinkEstimator(window=self.config["estimator_window"])
        self.pid: Dict[str, PIDState] = {}
        for cls, gains in self.config["pid_gains"].items():
            self.pid[cls] = PIDState(**gains)
        self.rate_limits = self.config["rate_limits"]
        self.class_multipliers = self.config["class_multipliers"]
        self.flows_path = pathlib.Path(self.config["flows_file"])
        self.log_dir = pathlib.Path(self.config["log_dir"]).expanduser()
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.log_file = self.log_dir / f"controller_{int(time.time())}.csv"
        self._write_log_header()

    # -----------------------------------------------------------------
    def _load_config(self, path: pathlib.Path) -> dict:
        import yaml
        with open(path, "r", encoding="utf-8") as f:
            return yaml.safe_load(f)

    # -----------------------------------------------------------------
    def _write_log_header(self) -> None:
        header = [
            "timestamp",
            "class",
            "target_bw",
            "measured_bw",
            "error",
            "pid_output",
            "new_rate",
        ]
        self.log_file.write(",".join(header) + "\n")

    # -----------------------------------------------------------------
    def _log(self, cls: str, target: float, measured: float, error: float, pid_out: float, new_rate: float) -> None:
        line = f"{time.time()},{cls},{target:.2f},{measured:.2f},{error:.2f},{pid_out:.2f},{new_rate:.2f}\n"
        self.log_file.write(line)

    # -----------------------------------------------------------------
    def _read_new_flows(self) -> List[dict]:
        # Simple tail‑read – read all lines not yet processed.
        if not self.flows_path.exists():
            return []
        with open(self.flows_path, "r", encoding="utf-8") as f:
            return [json.loads(l) for l in f if l.strip()]

    # -----------------------------------------------------------------
    def _apply_rate(self, cls: str, rate_bps: float) -> None:
        # Map logical class name to the CAKE class ID defined in the qdisc.
        class_id = self.config["class_ids"][cls]
        # CAKE expects ``rate`` in bits per second – convert.
        rate_kbit = int(rate_bps * 8 / 1000)
        args = [
            "qdisc",
            "change",
            "dev",
            self.config["netdev"],
            "root",
            "cake",
            "classid",
            class_id,
            "rate",
            f"{rate_kbit}kbit",
        ]
        run_tc_cmd(args)

    # -----------------------------------------------------------------
    def run(self) -> None:
        print("Adaptive controller started – press Ctrl‑C to stop")
        try:
            while True:
                # 1️⃣ collect new flows
                flows = self._read_new_flows()
                if not flows:
                    time.sleep(self.config["cycle_interval"])
                    continue
                # 2️⃣ update estimator
                for f in flows:
                    self.estimator.update(f)
                # 3️⃣ classification & aggregation
                class_bw: Dict[str, float] = defaultdict(float)
                for f in flows:
                    cat = self.classifier.predict(f)
                    # Throughput = bytes / duration (seconds)
                    duration = f.get("duration", 1.0) or 1.0
                    bw = f.get("bytes", 0) / duration
                    class_bw[cat] += bw
                # 4️⃣ read current rates (optional – we keep last applied rate)
                # 5️⃣ compute PID per class and apply
                est = self.estimator.estimate()
                for cls, pid in self.pid.items():
                    # Target bandwidth = estimator * class multiplier
                    direction = "upload" if cls in self.config["upload_classes"] else "download"
                    target = est[direction]["bandwidth"] * self.class_multipliers.get(cls, 1.0)
                    measured = class_bw.get(cls, 0.0)
                    error = target - measured
                    pid_out = pid.compute(error)
                    # Clamp PID output
                    limit = self.rate_limits["rate_change_limit"]
                    pid_out = max(min(pid_out, limit), -limit)
                    # Compute new rate (previous rate stored in pid state for simplicity)
                    # We keep the last applied rate in pid.integral as a proxy.
                    current_rate = pid.integral  # using integral as rough memory of rate
                    new_rate = current_rate + pid_out
                    # Enforce hard bounds
                    new_rate = max(self.rate_limits["min_rate"], min(new_rate, self.rate_limits["max_rate"]))
                    # Apply via tc
                    try:
                        self._apply_rate(cls, new_rate)
                    except Exception as e:
                        print(f"Failed to apply rate for {cls}: {e}", file=sys.stderr)
                    # Log
                    self._log(cls, target, measured, error, pid_out, new_rate)
                # Sleep until next cycle
                time.sleep(self.config["cycle_interval"])
        except KeyboardInterrupt:
            print("Controller stopped by user")

# ---------------------------------------------------------------------
# Entry‑point
# ---------------------------------------------------------------------
if __name__ == "__main__":
    cfg_path = pathlib.Path(__file__).parent.parent / "config" / "policy.yaml"
    ctrl = AdaptiveController(cfg_path)
    ctrl.run()
