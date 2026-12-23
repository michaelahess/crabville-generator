#!/bin/sh
# Create a virtual environment on first run, then start Crabville Generator on http://127.0.0.1:8096
cd "$(dirname "$0")"
[ -d .venv ] || { python3 -m venv .venv && .venv/bin/pip install -r requirements.txt; }
exec .venv/bin/python -m crabville
