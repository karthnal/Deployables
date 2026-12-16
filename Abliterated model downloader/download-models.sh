#!/usr/bin/env bash
# Linux launcher for the model downloader. Needs only Python 3.9+ (no extra packages).
# Any arguments are passed through, e.g.  ./download-models.sh --select 1,5-8
cd "$(dirname "$0")" || exit 1

if ! command -v python3 >/dev/null 2>&1; then
    echo "ERROR: python3 was not found. Install Python 3.9 or newer and try again." >&2
    exit 1
fi

exec python3 download_models.py "$@"
