"""Read-only conntrack, interface, and qdisc observations for the owned lab."""

from collections import defaultdict
from datetime import datetime, timezone
import hashlib
from ipaddress import ip_address
import json
import os
import re
import time
import uuid
from pathlib import Path

from adaptive_qos.models import METRIC_UNITS, record_from_json

from adaptive_qos.lab import Lab, LabError


TOKEN = re.compile(r"(\S+)=([^\s]+)")
RTT = re.compile(r"time[=<]([0-9.]+)\s*ms")
LOSS = re.compile(r"([0-9.]+)% packet loss")


def parse_conntrack(text):
    """Parse conntrack-tools' extended text, retaining original and reply counters."""
    flows = {}
    for number, line in enumerate(text.splitlines()):
        header = line.split(maxsplit=3)
        if len(header) < 3:
            continue
        prefixed = header[0] in ("ipv4", "ipv6")
        proto = header[2] if prefixed else header[0]
        tokens = TOKEN.findall(line)
        if not tokens:
            continue
        if proto not in ("tcp", "udp"):
            continue
        families = defaultdict(list)
        for key, value in tokens:
            families[key].append(value)
        if not all(len(families[key]) >= 2 for key in ("src", "dst", "sport", "dport")):
            continue
        try:
            upload_bytes, upload_packets = map(int, (families.get("bytes", [""])[0], families.get("packets", [""])[0]))
            download_bytes, download_packets = map(int, (families.get("bytes", ["", ""])[1], families.get("packets", ["", ""])[1]))
        except (ValueError, IndexError):
            continue
        try:
            family = 6 if ip_address(families["src"][0]).version == 6 else 4
        except ValueError:
            continue
        kernel_id = families.get("id", [""])[0]
        tuple_id = "|".join((str(family), proto, kernel_id, *(value for index in range(2) for value in
                                      (families["src"][index], families["dst"][index],
                                       families["sport"][index], families["dport"][index]))))
        flow_id = hashlib.sha256(tuple_id.encode()).hexdigest()[:32]
        flows[flow_id] = {
            "flow_id": flow_id, "protocol": proto,
            "kernel_id": kernel_id or None,
            "original_src": families["src"][0], "original_dst": families["dst"][0],
            "original_sport": int(families["sport"][0]), "original_dport": int(families["dport"][0]),
            "reply_src": families["src"][1], "reply_dst": families["dst"][1],
            "reply_sport": int(families["sport"][1]), "reply_dport": int(families["dport"][1]),
            "upload_bytes_total": upload_bytes, "upload_packets_total": upload_packets,
            "download_bytes_total": download_bytes, "download_packets_total": download_packets,
            "state": (header[3].split()[2] if prefixed and len(header) > 3 and len(header[3].split()) > 2
                      else header[3].split()[0] if not prefixed and proto == "tcp" and len(header) > 3
                      else "unknown"),
            "address_family": family,
            "entry_index": number,
        }
    return flows


def counter_delta(previous, current):
    """Return a delta, marking counter reset or disappearance as unavailable."""
    if current is None:
        return None, "flow_expired"
    if previous is None:
        return None, "first_observation"
    if current < previous:
        return None, "counter_reset"
    return current - previous, None


def delta_pair(previous, current, prefix):
    byte_delta, byte_reason = counter_delta(
        previous.get(f"{prefix}_bytes_total") if previous else None,
        current.get(f"{prefix}_bytes_total") if current else None)
    packet_delta, packet_reason = counter_delta(
        previous.get(f"{prefix}_packets_total") if previous else None,
        current.get(f"{prefix}_packets_total") if current else None)
    reason = byte_reason or packet_reason
    if reason:
        return {"bytes_delta": None, "packets_delta": None, "unavailable_reason": reason}
    return {"bytes_delta": byte_delta, "packets_delta": packet_delta, "unavailable_reason": None}


def orient_flow(row, before, after, client_ip):
    """Normalize either conntrack tuple orientation to household upload/download."""
    if row["original_src"] == client_ip:
        local_ip, local_port = row["original_src"], row["original_sport"]
        remote_ip, remote_port = row["original_dst"], row["original_dport"]
        upload_prefix, download_prefix = "upload", "download"
    elif row["original_dst"] == client_ip:
        local_ip, local_port = row["original_dst"], row["original_dport"]
        remote_ip, remote_port = row["original_src"], row["original_sport"]
        upload_prefix, download_prefix = "download", "upload"
    else:
        return None
    return {"local_ip": local_ip, "local_port": local_port,
            "remote_ip": remote_ip, "remote_port": remote_port,
            "upload": delta_pair(before, after, upload_prefix),
            "download": delta_pair(before, after, download_prefix)}


def parse_qdisc_backlog(qdiscs):
    """Return qdisc backlog in bytes and queued packets when tc reports them."""
    root = next((item for item in qdiscs if item.get("root")), qdiscs[0] if qdiscs else {})
    stats = root.get("stats", {})
    backlog = stats.get("backlog", root.get("backlog"))
    packets = stats.get("backlog_packets", root.get("qlen"))
    return (backlog if type(backlog) is int and backlog >= 0 else None,
            packets if type(packets) is int and packets >= 0 else None)


class Observer:
    def __init__(self, lab=None):
        self.lab = lab or Lab()
        self.sequence = 0
        self.previous = {}
        self.previous_ns = None
        self.producer_instance_id = f"observer-{uuid.uuid4().hex}"
        self.previous_interface_bytes = {}
        self.expected_interval_ns = None

    def _metric(self, state, metric, value, scope, target, source, direction, start_ns, end_ns,
                sample_count, unavailable_reason=None, address_family=None):
        self.sequence += 1
        payload = {"record_type": "metric_sample", "schema_version": 1,
                   "record_id": f"metric-{uuid.uuid4().hex}", "run_id": state.run_id,
                   "producer_instance_id": self.producer_instance_id, "sequence": self.sequence,
                   "boot_id": state.boot_id, "created_at_utc": datetime.now(timezone.utc),
                   "observed_mono_ns": end_ns, "source_kind": "runtime", "metric": metric,
                   "value": value, "unit": METRIC_UNITS[metric], "scope": scope,
                   "target_id": target, "measurement_source": source, "direction": direction,
                   "address_family": address_family,
                   "window": {"start_mono_ns": start_ns, "end_mono_ns": end_ns},
                   "sample_count": sample_count, "unavailable_reason": unavailable_reason}
        return record_from_json(json.dumps(payload, default=lambda item: item.isoformat())).model_dump(mode="json")

    def capture(self):
        state = self.lab.state()
        if state.phase != "ready":
            raise LabError("observations require a ready owned lab")
        gateway = state.config.gateway.namespace
        if not self.lab.owned_identity(next(item for item in state.owned if item.name == gateway)):
            raise LabError("gateway namespace ownership changed")
        started = time.monotonic_ns()
        accounting = self.lab.commands.inside(gateway, "sysctl", "-n", "net.netfilter.nf_conntrack_acct").strip()
        if accounting != "1":
            raise LabError("conntrack accounting is disabled in the owned gateway namespace")
        raw_ipv4 = self.lab.commands.inside(gateway, "conntrack", "-L", "-f", "ipv4", "-o", "extended")
        raw_ipv6 = self.lab.commands.inside(gateway, "conntrack", "-L", "-f", "ipv6", "-o", "extended")
        raw = raw_ipv4 + "\n" + raw_ipv6
        observed = time.monotonic_ns()
        current = parse_conntrack(raw)
        records = []
        if self.previous_ns is not None:
            end_ns = observed
            start_ns = self.previous_ns
            for flow_id in sorted(self.previous.keys() | current.keys()):
                before, after = self.previous.get(flow_id), current.get(flow_id)
                row = after or before
                family = row["address_family"]
                local_device = next((client for client in state.config.verification.clients
                                     if row["original_src"] == self.lab.endpoint_ip(state, client, family)
                                     or row["original_dst"] == self.lab.endpoint_ip(state, client, family)), None)
                if local_device is None:
                    continue
                oriented = orient_flow(row, before, after, self.lab.endpoint_ip(state, local_device, family))
                if oriented is None:
                    continue
                self.sequence += 1
                base = {"schema_version": 1, "record_id": f"obs-{uuid.uuid4().hex}",
                        "run_id": state.run_id, "producer_instance_id": self.producer_instance_id,
                        "sequence": self.sequence, "boot_id": state.boot_id,
                        "created_at_utc": datetime.now(timezone.utc), "observed_mono_ns": end_ns,
                        "source_kind": "runtime", "window_id": f"window-{start_ns}-{end_ns}",
                        "window": {"start_mono_ns": start_ns, "end_mono_ns": end_ns},
                        "flow": {"flow_id": flow_id, "device_id": local_device, "namespace": local_device,
                                 "address_family": family, "protocol": row["protocol"],
                                 "local_ip": oriented["local_ip"], "local_port": oriented["local_port"],
                                 "remote_ip": oriented["remote_ip"], "remote_port": oriented["remote_port"],
                                 "orientation": "household_lan_to_wan"},
                        "counter_source": "conntrack"}
                upload, download = oriented["upload"], oriented["download"]
                if self.expected_interval_ns and end_ns - start_ns > 3 * self.expected_interval_ns:
                    upload = {"bytes_delta": None, "packets_delta": None, "unavailable_reason": "stale_sample"}
                    download = {"bytes_delta": None, "packets_delta": None, "unavailable_reason": "stale_sample"}
                payload = {"record_type": "flow_window", **base, "upload": upload, "download": download}
                records.append(record_from_json(json.dumps(payload, default=lambda value: value.isoformat())).model_dump(mode="json"))
            self.previous_ns = end_ns
        else:
            self.previous_ns = observed
        self.previous = current
        interfaces, metrics = {}, []
        targets = state.config.gateway
        for direction, interface in (("upload", targets.upload_interface), ("download", targets.download_interface)):
            links = json.loads(self.lab.commands.ip(gateway, "-j", "-s", "link", "show", "dev", interface))
            qdiscs = json.loads(self.lab.commands.inside(gateway, "tc", "-j", "-s", "qdisc", "show", "dev", interface))
            interface_observed = time.monotonic_ns()
            interfaces[direction] = {"interface": interface, "links": links, "qdiscs": qdiscs}
            link = next((item for item in links if item.get("ifname") == interface), None)
            # Both interfaces are measured on gateway egress: wan0 for upload,
            # lan0 for download.
            stats = (link or {}).get("stats64", {}).get("tx", {})
            total = stats.get("bytes")
            key = (direction, interface)
            old = self.previous_interface_bytes.get(key)
            reason = ("interface_counter_unavailable" if total is None else
                      "first_observation" if old is None else "counter_reset" if total < old[1] else None)
            if old and self.expected_interval_ns and interface_observed - old[0] > 3 * self.expected_interval_ns:
                reason = "stale_sample"
            elapsed_ns = interface_observed - old[0] if old else 0
            rate = None if reason else 8 * (total - old[1]) / (elapsed_ns / 1e9)
            metrics.append(self._metric(state, "interface_rate_bps", rate, "interface", interface,
                                         "interface", direction, old[0] if old else started, interface_observed,
                                         0 if reason else 1, reason))
            if total is not None:
                self.previous_interface_bytes[key] = (interface_observed, total)
            backlog, q_packets = parse_qdisc_backlog(qdiscs)
            metrics.append(self._metric(state, "queue_backlog_bytes", backlog, "interface", interface,
                                         "tc", direction, started, interface_observed, 1 if backlog is not None else 0,
                                         None if backlog is not None else "qdisc_backlog_unavailable"))
            metrics.append(self._metric(state, "queue_backlog_packets", q_packets, "interface", interface,
                                         "tc", direction, started, interface_observed, 1 if q_packets is not None else 0,
                                         None if q_packets is not None else "qdisc_backlog_unavailable"))
        for client in state.config.verification.clients:
            for family in (4, 6):
                address = self.lab.endpoint_ip(state, state.config.verification.server, family)
                probe_started = time.monotonic_ns()
                try:
                    result = self.lab.commands.inside(client, "ping", f"-{family}", "-n", "-c", "1", "-W", "1", address)
                except LabError:
                    result = "1 packets transmitted, 0 received, 100% packet loss"
                probe_observed = time.monotonic_ns()
                rtt_match, loss_match = RTT.search(result), LOSS.search(result)
                metrics.append(self._metric(state, "rtt_ms", float(rtt_match.group(1)) if rtt_match else None,
                                             "device", client, "instrumented_endpoint", None, probe_started, probe_observed,
                                             1 if rtt_match else 0, None if rtt_match else "probe_unavailable", family))
                metrics.append(self._metric(state, "endpoint_loss_fraction",
                                             float(loss_match.group(1)) / 100 if loss_match else None,
                                             "device", client, "instrumented_endpoint", None, probe_started, probe_observed,
                                             1 if loss_match else 0, None if loss_match else "probe_unavailable", family))
        snapshot_observed = time.monotonic_ns()
        return {"schema_version": 1, "run_id": state.run_id, "boot_id": state.boot_id,
                "started_mono_ns": started, "observed_mono_ns": snapshot_observed,
                "flows": records, "metrics": metrics,
                "raw": {"conntrack_ipv4": raw_ipv4, "conntrack_ipv6": raw_ipv6,
                        "interfaces": interfaces}}

    def run(self, interval_seconds, count, output):
        self.expected_interval_ns = int(interval_seconds * 1_000_000_000)
        output = Path(output)
        output.mkdir(parents=True, exist_ok=False, mode=0o700)
        with (output / "observations.jsonl").open("x", encoding="utf-8", buffering=1) as stream:
            for index in range(count):
                snapshot = self.capture()
                stream.write(json.dumps(snapshot, allow_nan=False, default=lambda value: value.isoformat()) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
                if index + 1 < count:
                    time.sleep(max(0, interval_seconds - (time.monotonic_ns() - snapshot["started_mono_ns"]) / 1e9))
        return {"status": "pass", "snapshots": count, "output": str(output)}


def main(argv=None):
    import argparse
    import os
    import sys

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--interval-seconds", type=float, default=1.0)
    parser.add_argument("--count", type=int, default=10)
    parser.add_argument("--output", required=True)
    args = parser.parse_args(argv)
    if sys.platform != "linux" or os.geteuid() != 0:
        parser.error("run with sudo inside the dedicated Linux lab VM")
    if not 0.1 <= args.interval_seconds <= 60 or not 1 <= args.count <= 10000:
        parser.error("interval must be 0.1–60 seconds and count must be 1–10000")
    try:
        print(json.dumps(Observer().run(args.interval_seconds, args.count, __import__("pathlib").Path(args.output))))
        return 0
    except (LabError, OSError, ValueError) as exc:
        parser.exit(1, f"error: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
