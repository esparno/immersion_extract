#!/usr/bin/env bash
# Make Immersion Extract available as a command in your terminal.
#
#   bash install.sh                 install the command `immersion-extract`
#   bash install.sh --dir DIR       put the command in DIR instead of ~/.local/bin
#   bash install.sh --uninstall     remove the command
#
# The command is a link to run_lingq_videos.sh in this folder, so any change to the code
# applies the next time you run it. If you move or delete this folder, run this again.
set -e

NAME="immersion-extract"
BIN_DIR="$HOME/.local/bin"
UNINSTALL=""

usage() {
  echo "Usage: bash install.sh [--dir DIR] [--uninstall]"
}

while [ $# -gt 0 ]; do
  case "$1" in
    --dir)
      if [ $# -lt 2 ]; then echo "--dir needs a folder" >&2; exit 2; fi
      BIN_DIR="$2"
      shift 2
      ;;
    --uninstall) UNINSTALL=1; shift ;;
    -h | --help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
done

PROJECT_DIR="$(cd -P -- "$(dirname -- "$0")" && pwd)"
TARGET="$PROJECT_DIR/run_lingq_videos.sh"
LINK="$BIN_DIR/$NAME"

if [ ! -f "$TARGET" ]; then
  echo "Can't find run_lingq_videos.sh next to install.sh ($PROJECT_DIR)" >&2
  exit 1
fi

# True if the path is a link made by this script (it points at a run_lingq_videos.sh).
is_ours() {
  [ -h "$1" ] && [ "$(basename -- "$(readlink "$1")")" = "run_lingq_videos.sh" ]
}

if [ -n "$UNINSTALL" ]; then
  if is_ours "$LINK"; then
    rm "$LINK"
    echo "Removed $LINK"
  elif [ -e "$LINK" ] || [ -h "$LINK" ]; then
    echo "$LINK wasn't made by this script, so it was left alone." >&2
    exit 1
  else
    echo "Nothing to remove: $LINK doesn't exist."
  fi
  exit 0
fi

if ! command -v python3 >/dev/null 2>&1 || ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))'; then
  echo "Python 3.10 or newer is needed. On a Mac with Homebrew: brew install python" >&2
  exit 1
fi

chmod +x "$TARGET"
mkdir -p "$BIN_DIR"
if is_ours "$LINK"; then
  ln -sfn "$TARGET" "$LINK"
  echo "Updated $LINK -> $TARGET"
elif [ -e "$LINK" ] || [ -h "$LINK" ]; then
  echo "$LINK already exists and wasn't made by this script, so it was left alone." >&2
  exit 1
else
  ln -s "$TARGET" "$LINK"
  echo "Installed $LINK -> $TARGET"
fi

case ":$PATH:" in
  *":$BIN_DIR:"*) echo "Try it: $NAME --help" ;;
  *)
    case "$(basename -- "${SHELL:-}")" in
      zsh) RC="$HOME/.zshrc" ;;
      bash) RC="$HOME/.bash_profile" ;;
      *) RC="your shell's startup file" ;;
    esac
    echo
    echo "$BIN_DIR isn't on your PATH yet, so the command won't be found. Add it with:"
    echo "  echo 'export PATH=\"$BIN_DIR:\$PATH\"' >> \"$RC\""
    echo "Then open a new terminal window and try: $NAME --help"
    ;;
esac
