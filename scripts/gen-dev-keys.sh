#!/bin/sh
set -eu
root="$(cd "$(dirname "$0")/.." && pwd)"
dir="$root/.dev-keys"
mkdir -p "$dir"
if [ -f "$dir/private_key.pem" ] && [ -f "$dir/public_key.pem" ] && [ "${1:-}" != "--force" ]; then
  echo "dev keys already exist in $dir (use --force to regenerate)"
  exit 0
fi
openssl genpkey -algorithm ed25519 -out "$dir/private_key.pem"
openssl pkey -in "$dir/private_key.pem" -pubout -out "$dir/public_key.pem"
chmod 644 "$dir/private_key.pem" "$dir/public_key.pem"
echo "wrote $dir/private_key.pem and $dir/public_key.pem"
