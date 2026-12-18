#!/usr/bin/env bash
# Run: ./run_immersion_extract.sh [--language es] [other options]
# Playlist: ./run_immersion_extract.sh --playlist "https://www.youtube.com/playlist?list=..."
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

export IMMERSION_EXTRACT_COMMAND="$(basename "$0")"  # shown in --help
export PYTHONPATH="$SCRIPT_DIR${PYTHONPATH:+:$PYTHONPATH}"
/usr/bin/env python3 -m immersion_extract "$@"
