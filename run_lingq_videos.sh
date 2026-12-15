#!/bin/zsh
# Run: ./run_lingq_videos.sh [--language es] [other options]
# Playlist: ./run_lingq_videos.sh --playlist "https://www.youtube.com/playlist?list=..."
# Defaults to youtube_urls.txt in this folder; an optional file path overrides it.
set -e
SCRIPT_DIR="${0:A:h}"
export PYTHONPATH="$SCRIPT_DIR${PYTHONPATH:+:$PYTHONPATH}"
exec /usr/bin/env python3 -m lingq_videos "$@"
