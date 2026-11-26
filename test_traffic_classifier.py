"""test_traffic_classifier.py

Unit and integration tests for the Traffic Classifier (step 9).
The tests follow the acceptance criteria described in the project plan:

1. Generate a synthetic dataset containing at least 500 flows for each known
   category (CALL, GAME, STREAM, BULK) plus 200 random "unknown" flows.
2. Split the dataset 80 %/20 % into training and validation sets.
3. Optionally call ``fit`` on the training set.
4. Predict on the validation set and compute macro‑averaged F1‑score.
5. Verify that the score for the four known categories is ≥ 0.85 and that the
   ``UNKNOWN`` class has ≥ 70 % precision.
6. Store the confusion matrix and per‑category metrics in
   ``classifier_evaluation.json``.

The test is intended to be executed by the CI pipeline (e.g. via ``pytest``).
"""

import json
import random
import pathlib
from collections import Counter
from typing import List, Dict

import pytest

from traffic_classifier import TrafficClassifier

# ---------------------------------------------------------------------------
# Helper to generate synthetic flows for each category.
# ---------------------------------------------------------------------------

def _gen_call() -> Dict:
    return {
        "duration": random.uniform(0.05, 1.8),
        "bytes": random.randint(5_000, 30_000),
        "packets": random.randint(100, 300),
        "src_port": random.randint(1024, 65535),
        "dst_port": random.choice([5060, 5061, 8000, 8080]),
        "protocol": "UDP",
        "label": "CALL",
    }


def _gen_game() -> Dict:
    return {
        "duration": random.uniform(0.5, 4.5),
        "bytes": random.randint(30_000, 120_000),
        "packets": random.randint(300, 800),
        "src_port": random.randint(1024, 65535),
        "dst_port": random.choice([27015, 27016, 3074]),
        "protocol": "UDP",
        "label": "GAME",
    }


def _gen_stream() -> Dict:
    return {
        "duration": random.uniform(35, 180),
        "bytes": random.randint(60_000_000, 300_000_000),
        "packets": random.randint(50_000, 250_000),
        "src_port": random.randint(1024, 65535),
        "dst_port": random.choice([1935, 554, 80, 443]),
        "protocol": "TCP",
        "label": "STREAM",
    }


def _gen_bulk() -> Dict:
    return {
        "duration": random.uniform(12, 90),
        "bytes": random.randint(6_000_000, 80_000_000),
        "packets": random.randint(1_000, 5_000),
        "src_port": random.randint(1024, 65535),
        "dst_port": random.choice([21, 22, 80, 443]),
        "protocol": "TCP",
        "label": "BULK",
    }


def _gen_unknown() -> Dict:
    # Randomly chosen parameters that are unlikely to satisfy any rule.
    return {
        "duration": random.uniform(5, 25),
        "bytes": random.randint(100_000, 4_000_000),
        "packets": random.randint(50, 200),
        "src_port": random.randint(1024, 65535),
        "dst_port": random.randint(1024, 65535),
        "protocol": random.choice(["TCP", "UDP"]),
        "label": "UNKNOWN",
    }


def generate_dataset() -> List[Dict]:
    random.seed(0)
    data: List[Dict] = []
    for _ in range(500):
        data.append(_gen_call())
        data.append(_gen_game())
        data.append(_gen_stream())
        data.append(_gen_bulk())
    for _ in range(200):
        data.append(_gen_unknown())
    random.shuffle(data)
    return data


def split_dataset(data: List[Dict], train_frac: float = 0.8):
    split = int(len(data) * train_frac)
    return data[:split], data[split:]


def compute_metrics(true: List[str], pred: List[str]):
    # Confusion matrix as dict of dicts.
    labels = ["CALL", "GAME", "STREAM", "BULK", "UNKNOWN"]
    matrix = {t: {p: 0 for p in labels} for t in labels}
    for t, p in zip(true, pred):
        matrix[t][p] += 1
    # per‑class precision, recall, f1
    metrics = {}
    for lbl in labels:
        tp = matrix[lbl][lbl]
        fp = sum(matrix[t][lbl] for t in labels if t != lbl)
        fn = sum(matrix[lbl][p] for p in labels if p != lbl)
        precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
        recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
        f1 = (2 * precision * recall) / (precision + recall) if (precision + recall) > 0 else 0.0
        metrics[lbl] = {"precision": precision, "recall": recall, "f1": f1}
    # macro‑averaged f1 over the four known categories
    macro_f1 = sum(metrics[l]["f1"] for l in ["CALL", "GAME", "STREAM", "BULK"]) / 4.0
    return matrix, metrics, macro_f1


@pytest.mark.timeout(120)
def test_traffic_classifier_accuracy(tmp_path: pathlib.Path):
    dataset = generate_dataset()
    train_set, val_set = split_dataset(dataset)
    # Keep only the fields needed by the classifier (drop the label for prediction).
    train_flows = [{k: v for k, v in f.items() if k != "label"} for f in train_set]
    val_flows = [{k: v for k, v in f.items() if k != "label"} for f in val_set]
    true_labels = [f["label"] for f in val_set]

    clf = TrafficClassifier()
    # Optional learning step – using the labelled training set.
    clf.fit(train_set)  # type: ignore[arg-type]

    pred_labels = clf.classify_batch(val_flows)
    matrix, metrics, macro_f1 = compute_metrics(true_labels, pred_labels)

    # Store evaluation JSON for later reporting.
    eval_path = tmp_path / "classifier_evaluation.json"
    eval_data = {"confusion_matrix": matrix, "metrics": metrics, "macro_f1": macro_f1}
    eval_path.write_text(json.dumps(eval_data, indent=2))

    # Assertions per acceptance criteria.
    assert macro_f1 >= 0.85, f"Macro‑averaged F1 {macro_f1:.3f} lower than required 0.85"
    unknown_prec = metrics["UNKNOWN"]["precision"]
    assert unknown_prec >= 0.70, f"UNKNOWN precision {unknown_prec:.3f} lower than required 0.70"

    # Also ensure the JSON file was written.
    assert eval_path.exists()

