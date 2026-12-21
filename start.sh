#!/bin/bash
# venv を有効にしてコマンドを実行する。例: ./start.sh ./scripts/run_system.py demo --open
cd "$(dirname "$0")" && source .venv/bin/activate && exec "$@"
