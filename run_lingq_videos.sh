#!/usr/bin/env bash
# Run: ./run_lingq_videos.sh [--language es] [other options]
# Playlist: ./run_lingq_videos.sh --playlist "https://www.youtube.com/playlist?list=..."
# Defaults to episode_urls.txt in this folder; an optional file path overrides it.
set -e

# Find this folder even when the script is run through a symbolic link.
SOURCE="$0"
while [ -h "$SOURCE" ]; do
  DIR="$(cd -P -- "$(dirname -- "$SOURCE")" && pwd)"
  SOURCE="$(readlink "$SOURCE")"
  case "$SOURCE" in
    /*) ;;
    *) SOURCE="$DIR/$SOURCE" ;;
  esac
done
SCRIPT_DIR="$(cd -P -- "$(dirname -- "$SOURCE")" && pwd)"

export LINGQ_VIDEOS_COMMAND="$(basename "$0")"  # shown in --help
export PYTHONPATH="$SCRIPT_DIR${PYTHONPATH:+:$PYTHONPATH}"
/usr/bin/env python3 -m lingq_videos "$@"
