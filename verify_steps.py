"""verify_steps.py

Simple sanity‑check script that exercises the implementations of:
- ``traffic_classifier.TrafficClassifier`` (Step 9)
- ``link_estimator.LinkEstimator`` (Step 10)

The script prints the classification results for a few handcrafted flows and
shows the bandwidth estimates after feeding a constant‑rate upload and download
stream.  It is intended for quick manual verification – the CI tests are in the
separate ``test_*.py`` files.
"""

from traffic_classifier import TrafficClassifier
from link_estimator import LinkEstimator

def demo_classifier():
    clf = TrafficClassifier()
    samples = [
        {"duration": 0.5, "bytes": 20000, "packets": 150, "src_port": 1234, "dst_port": 5060, "protocol": "UDP"},  # CALL
        {"duration": 3.0, "bytes": 80000, "packets": 600, "src_port": 5678, "dst_port": 27015, "protocol": "UDP"},  # GAME
        {"duration": 60.0, "bytes": 120_000_000, "packets": 150_000, "src_port": 3456, "dst_port": 443, "protocol": "TCP"},  # STREAM
        {"duration": 30.0, "bytes": 10_000_000, "packets": 2000, "src_port": 7890, "dst_port": 80, "protocol": "TCP"},   # BULK
        {"duration": 10.0, "bytes": 500_000, "packets": 100, "src_port": 1111, "dst_port": 2222, "protocol": "TCP"},   # UNKNOWN
    ]
    for i, f in enumerate(samples, 1):
        cat = clf.predict(f)
        print(f"Sample {i}: predicted = {cat}")

def demo_estimator():
    est = LinkEstimator(window=5)
    # Simulate 5 seconds of 1 MiB/s upload.
    for _ in range(5):
        est.update({"bytes": 1_048_576, "duration": 1.0, "direction": "up"})
    print("Upload estimate after constant 1 MiB/s:", est.estimate()["upload"]["bandwidth"])
    # Simulate change to 2 MiB/s upload.
    for _ in range(5):
        est.update({"bytes": 2_097_152, "duration": 1.0, "direction": "up"})
    print("Upload estimate after rate change to 2 MiB/s:", est.estimate()["upload"]["bandwidth"])
    # Simulate download flows.
    for _ in range(5):
        est.update({"bytes": 500_000, "duration": 1.0, "direction": "down"})
    print("Download estimate:", est.estimate()["download"]["bandwidth"])

if __name__ == "__main__":
    print("--- Traffic Classifier demo ---")
    demo_classifier()
    print("\n--- Link Estimator demo ---")
    demo_estimator()

