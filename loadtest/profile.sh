#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
stamp="${STAMP:-$(date -u +%Y%m%dT%H%M%SZ)}"
results="loadtest/results/$stamp"
replica="${REPLICA:-cinema-ticket-service-1}"
seconds="${PROFILE_SECONDS:-30}"
mkdir -p "$results"
docker run -d --name pyspy-profile --pid "container:$replica" --cap-add SYS_PTRACE --user 0 --entrypoint sh \
  -v "$PWD/$results:/results" python:3.14-slim \
  -c "pip install -q py-spy >/dev/null 2>&1 && sleep 6 && py-spy record --pid 1 --duration $seconds --rate 100 --idle --format raw --output /results/profile-seatmap.txt && chown $(id -u):$(id -g) /results/profile-seatmap.txt" >/dev/null
docker run --rm --user "$(id -u):$(id -g)" --network cinema_default -e LABEL=profile -e RESULTS_DIR=/results -e DURATION="$((seconds + 10))s" \
  -v "$PWD/loadtest/scripts:/scripts:ro" -v "$PWD/$results:/results" grafana/k6:latest run --quiet /scripts/seatmap.js > "$results/profile-seatmap.log" 2>&1
docker wait pyspy-profile >/dev/null 2>&1 || true
docker logs pyspy-profile > "$results/profile-pyspy.log" 2>&1 || true
docker rm pyspy-profile >/dev/null 2>&1 || true
python3 loadtest/profile_summary.py "$results/profile-seatmap.txt" > "$results/profile-seatmap.md"
echo "$results/profile-seatmap.md"
