#!/bin/sh
set -eu
cd "$(dirname "$0")"
if [ -x .venv/bin/python ]; then
  exec .venv/bin/python -m uvicorn backend.app:app --host 127.0.0.1 --port 8000 --workers 1 --no-access-log
fi
exec python3 -m uvicorn backend.app:app --host 127.0.0.1 --port 8000 --workers 1 --no-access-log
