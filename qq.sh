#!/bin/sh
# Run a command in the QuickQuotation tools container, e.g.  ./qq.sh pytest -q
cd "$(dirname "$0")"
MSYS_NO_PATHCONV=1 exec docker compose -p qq -f docker-compose.dev.yml --env-file backend/.env run --rm -T tools "$@"
