#!/usr/bin/env bash
# One command to run everything locally: ./run.sh
set -e
[ -d venv ] || python3 -m venv venv
. venv/bin/activate
pip install -q -r requirements.txt
[ -f data/restaurants.json ] || python data/generate_dataset.py
echo "Twiggy Genie: http://localhost:8000   MCP: http://localhost:8000/mcp"
exec uvicorn app.main:app --port "${PORT:-8000}"
