import csv
import json
import statistics
import sys
from pathlib import Path

SCENARIOS = {
    "seatmap": ("http_req_duration{phase:measure}", "http_reqs{phase:measure}", "http_req_failed{phase:measure}", []),
    "reserve_hot": ("http_req_duration{name:reserve}", "http_reqs{name:reserve}", "http_req_failed{name:reserve}", ["reserve_202", "reserve_409", "reserve_other"]),
    "reserve_spread": ("http_req_duration{name:reserve}", "http_reqs{name:reserve}", "http_req_failed{name:reserve}", ["reserve_202", "reserve_not_202"]),
    "ttl": ("http_req_duration{name:seatmap}", None, "http_req_failed{name:seatmap}", []),
}
STAT_KEYS = ("hits", "misses", "expirations", "invalidations")


def near_cache_delta(results: Path, scenario: str, label: str) -> dict:
    def load(suffix):
        path = results / f"{scenario}-{label}.stats-{suffix}.jsonl"
        return {entry["instance"]: entry["maps"].get("seats", {}) for entry in (json.loads(line) for line in path.read_text().splitlines() if line.strip())} if path.exists() else {}

    before, after = load("before"), load("after")
    return {key: sum(after[i].get(key, 0) - before.get(i, {}).get(key, 0) for i in after) for key in STAT_KEYS}


def row(results: Path, scenario: str, label: str) -> str | None:
    path = results / f"{scenario}-{label}.json"
    if not path.exists():
        return None
    summary = json.loads(path.read_text())
    metrics = summary["metrics"]
    duration_key, count_key, failed_key, counters = SCENARIOS[scenario]
    duration = metrics[duration_key]["values"]
    count = metrics[count_key]["values"]["count"] if count_key else duration["count"]
    window = summary["window_seconds"]
    failed = metrics.get(failed_key, {}).get("values", {}).get("rate", 0.0)
    extra = ", ".join(f"{name}={int(metrics[name]['values']['count'])}" for name in counters if name in metrics)
    nc = near_cache_delta(results, scenario, label)
    nc_text = " ".join(f"{key}={value}" for key, value in nc.items())
    return (
        f"| {scenario} | {label} | {int(count)} | {window:.1f} | {count / window:.1f} | {duration['med']:.2f} | {duration['p(95)']:.2f} | {duration['p(99)']:.2f} | "
        f"{duration['max']:.2f} | {failed * 100:.2f}% | {extra} | {nc_text} |"
    )


def ttl_timeline(results: Path, label: str) -> list[str]:
    path = results / f"ttl-{label}.csv"
    if not path.exists():
        return []
    samples = []
    with path.open() as handle:
        for record in csv.DictReader(handle):
            if record["metric_name"] == "http_req_duration" and "phase=setup" not in record.get("extra_tags", "") and record.get("name") == "seatmap":
                samples.append((float(record["timestamp"]) / 1000, float(record["metric_value"])))
    if not samples:
        return [f"ttl {label}: no samples"]
    samples.sort()
    start = samples[0][0]
    durations = [value for _, value in samples]
    median = statistics.median(durations)
    spikes = [(t - start, value) for t, value in samples if value > 3 * median]
    buckets: dict[int, list[float]] = {}
    for t, value in samples:
        buckets.setdefault(int(t - start), []).append(value)
    lines = [
        f"**ttl {label}:** {len(samples)} requests, median {median:.2f} ms",
        f"- first 6 requests (cold for each replica), ms: {', '.join(f'{v:.1f}' for _, v in samples[:6])}",
        f"- requests slower than 3 × median: {len(spikes)}; at offset s → ms: {', '.join(f'{t:.1f}→{v:.0f}' for t, v in spikes[:40])}",
        f"- per-second max, ms: {', '.join(f'{second}:{max(values):.0f}' for second, values in sorted(buckets.items()))}",
    ]
    return lines


def main() -> None:
    results = Path(sys.argv[1])
    labels = ["nc-true", "nc-false"]
    print(f"# Benchmark run {results.name}\n")
    print("| scenario | near cache | requests | window s | req/s | p50 ms | p95 ms | p99 ms | max ms | http errors | status counts | seats near-cache delta (sum of 3 replicas) |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|")
    for scenario in SCENARIOS:
        for label in labels:
            line = row(results, scenario, label)
            if line:
                print(line)
    print()
    for label in labels:
        for line in ttl_timeline(results, label):
            print(line)
        print()


main()
