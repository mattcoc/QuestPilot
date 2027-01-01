#!/usr/bin/env bash
set -e
cd "$(dirname "$(readlink -f "$0")")"
python=""
for candidate in python3.11 "$HOME/.local/bin/python3.11"; do
    if command -v "$candidate" >/dev/null; then python="$candidate"; break; fi
done
if [ -z "$python" ]; then
    uv="$(command -v uv || echo "$HOME/.local/bin/uv")"
    [ -x "$uv" ] && python="$("$uv" python find 3.11 2>/dev/null || true)"
fi
if [ -z "$python" ]; then
    echo "Python 3.11 was not found. README.md, \"Linux\", says how to install it."
    exit 1
fi
[ -x .venv/bin/python ] || "$python" -m venv .venv
.venv/bin/python setup.py install
echo "To start QuestPilot: bash start.sh"
