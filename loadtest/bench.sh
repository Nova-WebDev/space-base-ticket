#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
stamp="${STAMP:-$(date -u +%Y%m%dT%H%M%SZ)}"
results="loadtest/results/$stamp"
scenarios="${SCENARIOS:-seatmap reserve_hot reserve_spread ttl}"
modes="${MODES:-true false}"
network="${NETWORK:-cinema_default}"
k6_image="${K6_IMAGE:-grafana/k6:latest}"
mkdir -p "$results"

stats() {
  for replica in 1 2 3; do
    docker exec "cinema-ticket-service-$replica" python -c "import urllib.request; print(urllib.request.urlopen('http://localhost:8000/stats/near-cache', timeout=5).read().decode())"
  done
}

for near_cache in $modes; do
  label="nc-$near_cache"
  NEAR_CACHE_ENABLED="$near_cache" docker compose up -d --build --wait --force-recreate ticket-service >/dev/null 2>&1
  NEAR_CACHE_ENABLED="$near_cache" docker compose up -d --wait >/dev/null 2>&1
  for replica in 1 2 3; do
    actual=$(docker exec "cinema-ticket-service-$replica" printenv NEAR_CACHE_ENABLED)
    if [ "$actual" != "$near_cache" ]; then
      echo "replica $replica runs NEAR_CACHE_ENABLED=$actual, expected $near_cache" >&2
      exit 1
    fi
  done
  for scenario in $scenarios; do
    stats > "$results/$scenario-$label.stats-before.jsonl"
    extra=""
    if [ "$scenario" = "ttl" ]; then
      extra="--out csv=/results/$scenario-$label.csv"
    fi
    docker run --rm --user "$(id -u):$(id -g)" --network "$network" -e LABEL="$label" -e RESULTS_DIR=/results -e K6_CSV_TIME_FORMAT=unix_milli -e DURATION -e WARMUP -e VUS -e RATE -e ITERATIONS \
      -v "$PWD/loadtest/scripts:/scripts:ro" -v "$PWD/$results:/results" \
      "$k6_image" run --quiet $extra "/scripts/$scenario.js" > "$results/$scenario-$label.log" 2>&1
    stats > "$results/$scenario-$label.stats-after.jsonl"
    echo "$label $scenario done"
  done
done
python3 loadtest/summarize.py "$results" > "$results/summary.md"
echo "$results/summary.md"
