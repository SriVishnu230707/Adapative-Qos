# Adaptive‑QoS

**Adaptive‑QoS** is a self‑contained Linux test‑bed that emulates an end‑to‑end network (client → gateway → ISP → server) and automatically adapts traffic‑shaping policies based on real‑time observations.  The project is built to be **reproducible**, **extensible**, and **easy to understand** for researchers or developers interested in adaptive quality‑of‑service mechanisms.

---

## Table of Contents
- [Overview](#overview)
- [Architecture](#architecture)
- [Features](#features)
- [Installation & Quick Start](#installation--quick-start)
- [Running Experiments](#running-experiments)
- [Modules Explained](#modules-explained)
- [Extending the Project](#extending-the-project)
- [Development Workflow](#development-workflow)
- [License](#license)

---

## Overview

The system builds an **Ubuntu virtual machine** (or Docker container) that creates four isolated network namespaces representing the client, gateway, ISP, and server.  Traffic generators inject realistic workloads (call‑like, game‑like, streaming, bulk).  A metadata collector gathers per‑flow counters, a lightweight rule‑based classifier tags each flow, and a sliding‑window estimator derives upload/download bandwidth with uncertainty.  An **adaptive controller** closes the loop by rewriting Linux CAKE queues to meet user intents while respecting measured link conditions.

---

## Architecture

```
User Intent / Dashboard
        │
        ▼
   API & Dashboard (FastAPI + React)
        │
        ▼
 Adaptive Controller (controller.py)
│      │      │
│      ▼      ▼
│   Traffic   Link
│ Generator  Estimator
│      │      │
│      ▼      ▼
│   Traffic   Metadata
│  Classifier   Collector
│      │      │
│      ▼      ▼
│    Static QoS (CAKE)
│      │
│      ▼
│   Watchdog / Rollback
└───────────────┘
```

*All components communicate via JSON lines or pydantic models – this keeps the system modular and testable.*

---

## Features

| Feature | Description |
|---|---|
| **Fully scripted network lab** | Four network namespaces with configurable routing, delay, loss, and bandwidth. |
| **Traffic generators** | Call‑like, game‑like, streaming, and bulk traffic implemented with `iperf3` and custom UDP/TCP bursts. |
| **Metadata collector** | Periodic `tc` and `iptables` polling produces per‑flow counters, queue backlog, timestamps, and direction. |
| **Traffic classifier** | Rule‑based (hand‑crafted thresholds) with optional data‑driven `fit()`; categorises flows into `CALL`, `GAME`, `STREAM`, `BULK`, `UNKNOWN`. |
| **Link estimator** | Moving‑average estimator delivering `upload_est`, `download_est` and uncertainty (standard deviation). |
| **Adaptive controller** | PID‑style algorithm that adjusts CAKE class rates in response to estimator output and classifier confidence. |
| **User intent handling** | Temporary priority injection with TTL; intents can be created, cancelled, or expire automatically. |
| **Watchdog & rollback** | Detects controller failure and restores the last known‑good CAKE configuration. |
| **Dashboard & API** | Real‑time visualisation of metrics, intents, policies, and health status. |
| **Automated experiments** | Scripted runs for uncontrolled, static, and adaptive modes; produces a comparative PDF/HTML report. |
| **CI / Tests** | `pytest` suite validates classifier, estimator, and end‑to‑end integration on every push. |

---

## Installation & Quick Start

### Prerequisites
- **Ubuntu 22.04** (VM or Docker) with `sudo` rights.
- `python >= 3.11`
- `git` (already installed in the VM image)

### One‑liner (Docker)
```bash
git clone https://github.com/SriVishnu230707/Adapative-Qos.git
cd Adaptive-QOS
./INSTALL.sh      # installs deps, builds the Docker image
docker-compose up -d   # starts the network lab and controller
open http://localhost:8000   # launch the dashboard
```

### Vagrant (VM) alternative
```bash
vagrant up                     # brings up an Ubuntu VM with all tools
ssh vagrant@127.0.0.1 -p 2222  # enter the VM
cd /vagrant
./INSTALL.sh
./lab/setup_namespaces.sh      # creates client↔gw↔isp↔server namespaces
python controller.py          # start the adaptive loop
```

---

## Running Experiments

```bash
python experiment_runner.py --mode uncontrolled   # baseline
python experiment_runner.py --mode static       # fixed CAKE rates
python experiment_runner.py --mode adaptive     # full adaptive controller
```

Each run creates a timestamped directory under `results/` containing:
- CSV logs of per‑flow metrics
- `classifier_evaluation.json`
- `link_estimator_evaluation.json`
- A rendered PDF report (`report_<timestamp>.pdf`)

---

## Modules Explained

| Module | File(s) | Core API |
|--------|---------|----------|
| **Network Lab** | `lab/setup_namespaces.sh`, `lab/isp.sh` | Creates `ns-client`, `ns-gw`, `ns-isp`, `ns-server` and attaches veth pairs. |
| **Traffic Generator** | `traffic_gen/*.py` | `generate_traffic(profile: str, duration: int)`. |
| **Metadata Collector** | `collector.py` | `collect_interval(seconds: float) -> Iterable[FlowRecord]`. |
| **Traffic Classifier** | `traffic_classifier.py` | `TrafficClassifier.predict(flow: dict) -> str`. |
| **Link Estimator** | `link_estimator.py` | `LinkEstimator.update(flow)`, `LinkEstimator.estimate()`. |
| **Static QoS (CAKE)** | `qos_manager.py` | `apply_policy(policy: dict)`. |
| **Adaptive Controller** | `controller.py` | Main loop that glues everything together. |
| **Watchdog / Rollback** | `watchdog.py` | Monitors controller PID, restores `rollback_state.json`. |
| **API & Dashboard** | `api_server.py`, `frontend/` | REST endpoints (`/metrics`, `/intents`) and WebSocket for live updates. |
| **Experiment Runner** | `experiment_runner.py` | Orchestrates multiple runs, aggregates results, and generates the report. |

---

## Extending the Project

The codebase follows a **plug‑and‑play** philosophy:
1. **Add a new traffic profile** – drop a script in `traffic_gen/` and reference it in `scenarios/*.json`.
2. **Swap the classifier** – implement a class with the same `predict` signature; update `controller.py` to import it.
3. **Introduce a new estimator** – subclass `LinkEstimator` or replace it; the controller only needs the `estimate()` dict.
4. **Custom policies** – edit `config/policy.yaml`; the CAKE manager reads the file and translates it to `tc` commands.
5. **Dashboard widgets** – add a React component under `frontend/src/components/` and expose the required metrics via `api_server.py`.

All new modules automatically get unit‑test scaffolding via `pytest` when you add a file `test_<module>.py`.

---

## Development Workflow

```bash
# Pull latest changes
git pull origin main

# Create a feature branch
git checkout -b feat/my‑new‑module

# Implement / test locally
pytest                # run the test suite

# Commit & push
git add .
git commit -m "feat: add my new module"
git push -u origin feat/my‑new‑module

# Open a PR on GitHub – CI will run automatically.
```

The repository uses **GitHub Actions** (`.github/workflows/ci.yml`) to enforce:
- Python linting (`ruff`)
- Full test coverage (`pytest --cov`)
- Build of the Docker image

---

## License

This project is released under the **MIT License**. See the `LICENSE` file for details.

---

*Happy experimenting!*