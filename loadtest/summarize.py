import csv
import json
import re
import statistics
import sys
from pathlib import Path

SCENARIOS = {
    "seatmap": ("http_req_duration{phase:measure}", "http_reqs{phase:measure}", "http_req_failed{phase:measure}", []),
    "reserve_hot": ("http_req_duration{name:reserve}", "http_reqs{name:reserve}", "http_req_failed{name:reserve}", ["reserve_202", "reserve_409", "reserve_other"]),
    "reserve_spread": ("http_req_duration{name:reserve}", "http_reqs{name:reserve}", "http_req_failed{name:reserve}", ["reserve_202", "reserve_not_202"]),
    "ttl": ("http_req_duration{name:seatmap}", None, "http_req_failed{name:seatmap}", []),
}
STAT_KEYS = ("hits", "misses")


def labels(results: Path) -> list[str]:
    found = {match.group(1) for path in results.glob("*.json") if (match := re.match(r"[a-z_]+-(nc-(?:true|false)-r\d+)\.json$", path.name))}
    return sorted(found, key=lambda label: (label.split("-")[1] != "true", int(label.rsplit("r", 1)[1])))


def load_stats(path: Path) -> dict:
    if not path.exists():
        return {}
    return {entry["instance"]: entry for entry in (json.loads(line) for line in path.read_text().splitlines() if line.strip())}


def deltas(results: Path, name: str) -> tuple[dict, dict]:
    before, after = load_stats(results / f"{name}.stats-before.jsonl"), load_stats(results / f"{name}.stats-after.jsonl")
    near = {key: sum(after[i]["maps"].get("seats", {}).get(key, 0) - before.get(i, {}).get("maps", {}).get("seats", {}).get(key, 0) for i in after) for key in STAT_KEYS}
    def dropped(entry: dict) -> int:
        tasks = entry.get("tasks", {})
        return tasks["dropped"] if "dropped" in tasks else sum(kind.get("dropped", 0) for kind in tasks.values())

    tasks = {"dropped": sum(dropped(after[i]) - dropped(before.get(i, {})) for i in after)}
    return near, tasks


def lag(results: Path, name: str) -> dict:
    path = results / f"{name}.lag.csv"
    if not path.exists():
        return {}
    rows = list(csv.DictReader(path.open()))
    if not rows:
        return {}
    load = [int(row["lag"]) for row in rows if row["phase"] == "load"]
    drain = [row for row in rows if row["phase"] == "drain"]
    drained_at = next((float(row["t_s"]) for row in drain if int(row["lag"]) <= 0), None)
    drain_start = float(drain[0]["t_s"]) if drain else None
    return {
        "max": max(int(row["lag"]) for row in rows),
        "mean_load": statistics.mean(load) if load else 0,
        "drain_s": None if drained_at is None or drain_start is None else drained_at - drain_start,
        "events": int(rows[-1]["tail"]) - int(rows[0]["tail"]),
    }


def row(results: Path, scenario: str, label: str) -> str | None:
    name = f"{scenario}-{label}"
    path = results / f"{name}.json"
    if not path.exists():
        return None
    summary = json.loads(path.read_text())
    metrics = summary["metrics"]
    duration_key, count_key, failed_key, counters = SCENARIOS[scenario]
    duration = metrics[duration_key]["values"]
    count = metrics[count_key]["values"]["count"] if count_key else duration["count"]
    window = summary["window_seconds"]
    failed = metrics.get(failed_key, {}).get("values", {}).get("rate", 0.0)
    extra = ", ".join(f"{counter.removeprefix('reserve_')}={int(metrics[counter]['values']['count'])}" for counter in counters if counter in metrics)
    near, tasks = deltas(results, name)
    lags = lag(results, name)
    drain = "n/a" if not lags or lags["drain_s"] is None else f"{lags['drain_s']:.1f}"
    lag_text = f"{lags['events']} / {lags['max']} / {lags['mean_load']:.0f} / {drain}" if lags else ""
    return (
        f"| {scenario} | {label} | {int(count)} | {window:.1f} | {count / window:.1f} | {duration['med']:.2f} | {duration['p(95)']:.2f} | {duration['p(99)']:.2f} | "
        f"{duration['max']:.2f} | {failed * 100:.2f}% | {extra} | {near['hits']} / {near['misses']} | {tasks['dropped']} | {lag_text} |"
    )


def ttl_timeline(results: Path, label: str) -> list[str]:
    path = results / f"ttl-{label}.csv"
    if not path.exists():
        return []
    samples = []
    with path.open() as handle:
        for record in csv.DictReader(handle):
            if record["metric_name"] == "http_req_duration" and record.get("name") == "seatmap":
                samples.append((float(record["timestamp"]) / 1000, float(record["metric_value"])))
    if not samples:
        return [f"ttl {label}: no samples"]
    samples.sort()
    start = samples[0][0]
    median = statistics.median(value for _, value in samples)
    spikes = [(t - start, value) for t, value in samples if value > 3 * median]
    return [
        f"**ttl {label}:** {len(samples)} requests, median {median:.2f} ms",
        f"- first 6 requests (cold for each replica), ms: {', '.join(f'{v:.1f}' for _, v in samples[:6])}",
        f"- requests slower than 3 × median: {len(spikes)}; at offset s → ms: {', '.join(f'{t:.1f}→{v:.0f}' for t, v in spikes[:40])}",
    ]


def main() -> None:
    results = Path(sys.argv[1])
    found = labels(results)
    print(f"# Benchmark run {results.name}\n")
    print("Lag columns: persistence events written during the scenario / max consumer lag (events) / mean lag while load ran / seconds to drain after k6 ended.\n")
    print("| scenario | run | requests | window s | req/s | p50 ms | p95 ms | p99 ms | max ms | http errors | status counts | seats near-cache hits / misses | tasks dropped | events / max lag / mean lag / drain s |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for scenario in SCENARIOS:
        for label in found:
            line = row(results, scenario, label)
            if line:
                print(line)
    print()
    for label in found:
        for line in ttl_timeline(results, label):
            print(line)
        print()


main()
