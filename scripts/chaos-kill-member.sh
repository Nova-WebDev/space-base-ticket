#!/bin/sh
set -eu
usage() {
  echo "usage: $0 kill|start|status [member] (member: hz1, hz2 or hz3; default hz2)" >&2
  exit 2
}
[ $# -ge 1 ] || usage
action="$1"
member="${2:-hz2}"
project="${COMPOSE_PROJECT_NAME:-cinema}"
container="${project}-${member}-1"
socket="${DOCKER_SOCKET:-/var/run/docker.sock}"

api() {
  curl -sS --fail-with-body --unix-socket "$socket" -X "$1" "http://docker$2"
}

case "$action" in
  kill)
    if command -v docker >/dev/null 2>&1; then
      docker kill --signal KILL "$container" >/dev/null
    else
      api POST "/containers/$container/kill?signal=KILL" >/dev/null
    fi
    echo "killed $container"
    ;;
  start)
    if command -v docker >/dev/null 2>&1; then
      docker start "$container" >/dev/null
    else
      api POST "/containers/$container/start" >/dev/null
    fi
    echo "started $container"
    ;;
  status)
    if command -v docker >/dev/null 2>&1; then
      docker inspect --format '{{.State.Status}}' "$container"
    else
      api GET "/containers/$container/json" | sed -n 's/.*"Status":"\([a-z]*\)".*/\1/p' | head -1
    fi
    ;;
  *)
    usage
    ;;
esac
