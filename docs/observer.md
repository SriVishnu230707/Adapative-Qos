# Step 8 traffic observation

The lab loads the standard `nf_conntrack` kernel module when needed, enables accounting in the owned gateway namespace before test flows start, and installs a forwarding hook that only matches conntrack state and increments a kernel rule counter. The hook has an accept policy and does not change forwarding decisions. The gateway's previous accounting setting is restored during cleanup; deleting the owned namespace removes the hook. The observer samples the gateway's IPv4 and IPv6 conntrack tables, gateway interface counters, qdisc statistics, and client-to-server ICMP RTT/loss. It does not capture packet payloads.

```bash
sudo bash lab/up.sh --config configs/lab-multi.yaml
sudo .venv/bin/python -m adaptive_qos.observer --interval-seconds 1 --count 60 --output work/step08/run-01
sudo bash lab/down.sh
```

The observer must run as root inside the dedicated VM while the recorded lab is ready. Each snapshot includes the lab and boot IDs and monotonic collection time. Flow records appear after the second sample, when a counter delta can be measured. The first interface-rate sample, expired flows, resets, and long sampling gaps carry explicit unavailable reasons; the first conntrack snapshot seeds totals and does not emit flow records. A zero delta means a counter was available and unchanged.

The collector identifies a household device from either endpoint in the original tuple, then maps original/reply counters into LAN upload/download. This also handles a flow whose original tuple points toward the client. A stable hash of address family, protocol, both tuples, and a kernel connection ID when exposed gives the flow ID without retaining application contents. The VM's TCP output does not expose that ID, so very short flows between samples can be missed and immediate reuse of the same five-tuple cannot be distinguished on that kernel. Counter resets, expired entries, first observations, and long sampling gaps are explicit unavailable states. TCP and UDP are recorded; other protocols and entries without byte and packet accounting are skipped.

Each JSONL row preserves raw conntrack text and interface/qdisc read-back alongside schema-validated flow-window and metric records. The output directory is created privately and snapshots are flushed to disk after each sample for replay. Flow-window data uses the shared versioned contract. Samples are local to one boot and one lab run, so consumers must reject records with a different boot ID or run ID. Interface rates and flow windows are coarse observations, not packet inter-arrival measurements. RTT/loss probes add one ICMP probe per client and address family per sample; they are basic health signals, not application-quality measurements.

This step adds observation and persistence only. Classification, capacity inference, service assignment, and adaptive policy decisions follow in later steps.
