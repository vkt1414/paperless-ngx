#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
if [ ! -f .env ]; then
  echo "PAPERLESS_SECRET_KEY=$(head -c 32 /dev/urandom | base64 | tr -d '=+/')" > .env
  echo "PAPERLESS_ADMIN_PASSWORD=$(head -c 18 /dev/urandom | base64 | tr -d '=+/')" >> .env
  chmod 600 .env
  echo "generated .env"
fi
set -a; source .env; set +a
docker compose up -d
echo "containers starting; waiting for llama model download + paperless boot"
python3 run_test.py
