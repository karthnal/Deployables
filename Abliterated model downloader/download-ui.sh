#!/usr/bin/env bash
# Opens the model downloader in your web browser. Needs only Python 3.9+ (no extra packages).
cd "$(dirname "$0")" || exit 1

if ! command -v python3 >/dev/null 2>&1; then
    echo "ERROR: python3 was not found. Install Python 3.9 or newer and try again." >&2
    exit 1
fi

exec python3 download_ui.py "$@"
