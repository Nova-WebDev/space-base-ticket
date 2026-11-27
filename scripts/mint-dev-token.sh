#!/bin/sh
set -eu
if [ $# -lt 1 ]; then
  echo "usage: $0 <user_id> [ttl_seconds]" >&2
  exit 2
fi
root="$(cd "$(dirname "$0")/.." && pwd)"
key="${DEV_PRIVATE_KEY:-$root/.dev-keys/private_key.pem}"
sub="$1"
ttl="${2:-3600}"
now=$(date +%s)
b64url() {
  openssl base64 -A | tr '+/' '-_' | tr -d '='
}
header=$(printf '%s' '{"alg":"EdDSA","typ":"JWT"}' | b64url)
payload=$(printf '{"sub":"%s","aud":"%s","iat":%s,"exp":%s}' "$sub" "${JWT_AUDIENCE:-cinema}" "$now" "$((now + ttl))" | b64url)
tmp=$(mktemp)
trap 'rm -f "$tmp"' EXIT
printf '%s.%s' "$header" "$payload" > "$tmp"
signature=$(openssl pkeyutl -sign -inkey "$key" -rawin -in "$tmp" | b64url)
printf '%s.%s.%s\n' "$header" "$payload" "$signature"
