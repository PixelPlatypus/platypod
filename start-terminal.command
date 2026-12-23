#!/bin/bash
# macOS / Linux terminal version: double-click (macOS) or run ./start-terminal.command
cd "$(dirname "$0")"
[ -d .venv ] || python3 -m venv .venv
.venv/bin/pip install -q -U -r requirements.txt
.venv/bin/python -m platypod "$@"
