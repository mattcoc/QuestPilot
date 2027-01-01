#!/usr/bin/env bash
cd "$(dirname "$(readlink -f "$0")")"
if [ ! -x .venv/bin/python ]; then
    echo "Run install.sh first."
    exit 1
fi
exec .venv/bin/python main.py --headless "$@"
