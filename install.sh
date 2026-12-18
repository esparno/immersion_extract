#!/usr/bin/env bash
# Make Immersion Extract available as a command in your terminal.
#
#   bash install.sh                 install the command `immersion-extract`
#   bash install.sh --dir DIR       put the command in DIR instead of ~/.local/bin
#   bash install.sh --zsh-completions-dir DIR    put the zsh tab completion in DIR
#   bash install.sh --bash-completions-dir DIR   put the bash tab completion in DIR
#   bash install.sh --uninstall     remove the command (and its tab completion)
#
# The command is a link to run_immersion_extract.sh in this folder, so any change to the code
# applies the next time you run it. If you move or delete this folder, run this again.
# It also links the tab completion file for your shell (zsh or bash) from completions/.
set -e

NAME="immersion-extract"
BIN_DIR="$HOME/.local/bin"
ZSH_COMPLETIONS_DIR=""
BASH_COMPLETIONS_DIR=""
UNINSTALL=""

usage() {
  echo "Usage: bash install.sh [--dir DIR] [--zsh-completions-dir DIR] [--bash-completions-dir DIR] [--uninstall]"
}

while [ $# -gt 0 ]; do
  case "$1" in
    --dir)
      if [ $# -lt 2 ]; then echo "--dir needs a folder" >&2; exit 2; fi
      BIN_DIR="$2"
      shift 2
      ;;
    --zsh-completions-dir)
      if [ $# -lt 2 ]; then echo "--zsh-completions-dir needs a folder" >&2; exit 2; fi
      ZSH_COMPLETIONS_DIR="$2"
      shift 2
      ;;
    --bash-completions-dir)
      if [ $# -lt 2 ]; then echo "--bash-completions-dir needs a folder" >&2; exit 2; fi
      BASH_COMPLETIONS_DIR="$2"
      shift 2
      ;;
    --uninstall) UNINSTALL=1; shift ;;
    -h | --help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
done

PROJECT_DIR="$(cd -P -- "$(dirname -- "$0")" && pwd)"
TARGET="$PROJECT_DIR/run_immersion_extract.sh"
LINK="$BIN_DIR/$NAME"
ZSH_COMPLETION_FILE="$PROJECT_DIR/completions/_$NAME"
BASH_COMPLETION_FILE="$PROJECT_DIR/completions/$NAME.bash"

# Where each shell's tab completion goes: the folder given, else the usual place for the shell
# you use (zsh: oh-my-zsh's custom folder if it is installed, else ~/.zsh/completions; bash:
# the folder the bash-completion package reads). Other shells get none unless asked.
OH_MY_ZSH_DIR="$HOME/.oh-my-zsh"
case "$(basename -- "${SHELL:-}")" in
  zsh)
    if [ -z "$ZSH_COMPLETIONS_DIR" ]; then
      if [ -d "$OH_MY_ZSH_DIR" ]; then
        ZSH_COMPLETIONS_DIR="$OH_MY_ZSH_DIR/custom/completions"
      else
        ZSH_COMPLETIONS_DIR="$HOME/.zsh/completions"
      fi
    fi
    ;;
  bash)
    if [ -z "$BASH_COMPLETIONS_DIR" ]; then
      BASH_COMPLETIONS_DIR="${BASH_COMPLETION_USER_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/bash-completion}/completions"
    fi
    ;;
esac

if [ ! -f "$TARGET" ]; then
  echo "Can't find run_immersion_extract.sh next to install.sh ($PROJECT_DIR)" >&2
  exit 1
fi

# True if the path is a link made by this script: it points at run_immersion_extract.sh, or at
# run_lingq_videos.sh, which is what the launcher was called before it was renamed.
is_ours() {
  [ -h "$1" ] && case "$(basename -- "$(readlink "$1")")" in
    run_immersion_extract.sh | run_lingq_videos.sh) true ;;
    *) false ;;
  esac
}

# True if the path is a link to a file with this name (a link this script made).
links_to() {
  [ -h "$1" ] && [ "$(basename -- "$(readlink "$1")")" = "$2" ]
}

# Link a tab completion file into a folder, unless something else is already there.
# Succeeds only if the link was made.
install_completion() { # SHELL-NAME FILE FOLDER LINK-NAME
  local shell_name="$1" file="$2" folder="$3" link="$3/$4"
  [ -f "$file" ] || return 1
  if { [ -e "$link" ] || [ -h "$link" ]; } && ! links_to "$link" "$(basename -- "$file")"; then
    echo "$link already exists and wasn't made by this script, so $shell_name tab completion was not installed." >&2
    return 1
  fi
  mkdir -p "$folder"
  ln -sfn "$file" "$link"
  echo "Installed $shell_name tab completion $link -> $file"
}

# Remove a tab completion link, if this script made it.
remove_completion() { # FILE LINK
  if links_to "$2" "$(basename -- "$1")"; then
    rm "$2"
    echo "Removed $2"
  fi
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
  [ -z "$ZSH_COMPLETIONS_DIR" ] || remove_completion "$ZSH_COMPLETION_FILE" "$ZSH_COMPLETIONS_DIR/_$NAME"
  [ -z "$BASH_COMPLETIONS_DIR" ] || remove_completion "$BASH_COMPLETION_FILE" "$BASH_COMPLETIONS_DIR/$NAME"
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

# Tab completion: a link to the completion file, so it also follows changes to the code.
if [ -n "$ZSH_COMPLETIONS_DIR" ]; then
  if install_completion zsh "$ZSH_COMPLETION_FILE" "$ZSH_COMPLETIONS_DIR" "_$NAME"; then
    if [ "$ZSH_COMPLETIONS_DIR" != "$OH_MY_ZSH_DIR/custom/completions" ]; then
      echo "For it to work, $ZSH_COMPLETIONS_DIR must be in your fpath before compinit runs, e.g. add"
      echo "  fpath=($ZSH_COMPLETIONS_DIR \$fpath)"
      echo "to ~/.zshrc above the line that runs compinit (or oh-my-zsh)."
    fi
    echo "Open a new terminal window to use it."
  fi
fi
if [ -n "$BASH_COMPLETIONS_DIR" ]; then
  if install_completion bash "$BASH_COMPLETION_FILE" "$BASH_COMPLETIONS_DIR" "$NAME"; then
    echo "Bash loads it by itself if the bash-completion package is installed (on a Mac:"
    echo "brew install bash-completion@2). Otherwise add this line to ~/.bash_profile:"
    echo "  source \"$BASH_COMPLETIONS_DIR/$NAME\""
    echo "Open a new terminal window to use it."
  fi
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
