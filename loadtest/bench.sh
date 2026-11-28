#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
stamp="${STAMP:-$(date -u +%Y%m%dT%H%M%SZ)}"
results="loadtest/results/$stamp"
scenarios="${SCENARIOS:-seatmap reserve_hot reserve_spread ttl}"
modes="${MODES:-true false}"
runs="${RUNS:-3}"
network="${NETWORK:-cinema_default}"
k6_image="${K6_IMAGE:-grafana/k6:latest}"
sampler_image="${SAMPLER_IMAGE:-cinema-worker}"
mkdir -p "$results"

stats() {
  for replica in 1 2 3; do
    docker exec "cinema-ticket-service-$replica" python -c "import json, urllib.request; get = lambda p: json.loads(urllib.request.urlopen('http://localhost:8000' + p, timeout=5).read()); print(json.dumps({**get('/stats/near-cache'), 'tasks': get('/stats/tasks')}))"
  done
}

for near_cache in $modes; do
  NEAR_CACHE_ENABLED="$near_cache" docker compose down -v >/dev/null 2>&1
  NEAR_CACHE_ENABLED="$near_cache" docker compose up -d --build --wait >/dev/null 2>&1
  for replica in 1 2 3; do
    actual=$(docker exec "cinema-ticket-service-$replica" printenv NEAR_CACHE_ENABLED)
    if [ "$actual" != "$near_cache" ]; then
      echo "replica $replica runs NEAR_CACHE_ENABLED=$actual, expected $near_cache" >&2
      exit 1
    fi
  done
  for run in $(seq 1 "$runs"); do
    label="nc-$near_cache-r$run"
    for scenario in $scenarios; do
      name="$scenario-$label"
      stats > "$results/$name.stats-before.jsonl"
      rm -f "$results/$name.done"
      docker run -d --rm --name "lag-$name" --user "$(id -u):$(id -g)" --network "$network" --entrypoint /app/.venv/bin/python \
        -v "$PWD/loadtest:/loadtest:ro" -v "$PWD/$results:/results" "$sampler_image" /loadtest/lag.py "/results/$name.lag.csv" "/results/$name.done" >/dev/null
      extra=""
      if [ "$scenario" = "ttl" ]; then
        extra="--out csv=/results/$name.csv"
      fi
      docker run --rm --user "$(id -u):$(id -g)" --network "$network" -e LABEL="$label" -e RESULTS_DIR=/results -e K6_CSV_TIME_FORMAT=unix_milli -e DURATION -e WARMUP -e VUS -e RATE -e ITERATIONS \
        -v "$PWD/loadtest/scripts:/scripts:ro" -v "$PWD/$results:/results" \
        "$k6_image" run --quiet $extra "/scripts/$scenario.js" > "$results/$name.log" 2>&1
      stats > "$results/$name.stats-after.jsonl"
      touch "$results/$name.done"
      docker wait "lag-$name" >/dev/null 2>&1 || true
      echo "$label $scenario done"
    done
  done
done
python3 loadtest/summarize.py "$results" > "$results/summary.md"
echo "$results/summary.md"
