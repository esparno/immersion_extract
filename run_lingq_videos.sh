#!/bin/zsh
# Run: ./run_lingq_videos.sh [--language es] [other options]
# Playlist: ./run_lingq_videos.sh --playlist "https://www.youtube.com/playlist?list=..."
# Defaults to youtube_urls.txt beside lingq_videos.py; optional file path overrides it.
set -e
SCRIPT_DIR="${0:A:h}"
exec /usr/bin/env python3 "$SCRIPT_DIR/lingq_videos.py" "$@"
