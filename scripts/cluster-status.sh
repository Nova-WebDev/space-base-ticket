#!/bin/sh
set -eu
project="${COMPOSE_PROJECT:-cinema}"
file="${COMPOSE_FILE_PATH:-docker-compose.yml}"
cd "$(dirname "$0")/.."
for member in hz1 hz2 hz3; do
  state=$(docker compose -p "$project" -f "$file" exec -T "$member" curl -sf http://localhost:5701/hazelcast/health || echo '{"error":"unreachable"}')
  echo "$member $state"
done
docker compose -p "$project" -f "$file" logs hz1 2>/dev/null | grep -A4 "Members {size" | tail -5
