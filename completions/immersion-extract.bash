# Tab completion for immersion-extract in bash: its options, the split, upload and courses commands
# (each with its own options), and the fixed choices. install.sh links this file where bash
# can load it. It works in the bash 3.2 that macOS has, and needs no extra package.
# A test checks that every option the program has is listed here.

# The options of each command, and the ones that take a value (the next word).
_immersion_extract_main_options="-h --help --playlist --pl -l --language --output-dir --layout --batch-name -n --limit --reverse --no-reverse --retry --rebuild --episode-list --allow-short-audio --any-language --model --macwhisper --priority -b --browser --cookies-from-browser --no-browser-cookies --force --split --no-split --upload --no-upload --upload-all --course-name --course-id"
_immersion_extract_main_valued="--playlist --pl -l --language --output-dir --layout --batch-name -n --limit --episode-list --model --macwhisper --priority -b --browser --cookies-from-browser --course-name --course-id"
_immersion_extract_split_options="-h --help --max-mb --output-dir"
_immersion_extract_split_valued="--max-mb --output-dir"
_immersion_extract_upload_options="-h --help --course-name --course-id -l --language -n --limit --request-mb --output-dir --dry-run"
_immersion_extract_upload_valued="--course-name --course-id -l --language -n --limit --request-mb --output-dir"
_immersion_extract_courses_options="-h --help -l --language"
_immersion_extract_courses_valued="-l --language"

# Files or folders that start with what was typed, one per line (so names may have spaces).
_immersion_extract_paths() {
  local IFS=$'\n'
  COMPREPLY=("${COMPREPLY[@]}" $(compgen "$1" -- "$2"))
}

# What can follow an option that takes a value.
_immersion_extract_values() {
  case "$1" in
    -l | --language) COMPREPLY=($(compgen -W "ko es fr de it ja pt pt-BR zh" -- "$2")) ;;
    --layout) COMPREPLY=($(compgen -W "bulk episode" -- "$2")) ;;
    --episode-list) COMPREPLY=($(compgen -W "auto apple rss" -- "$2")) ;;
    --macwhisper) COMPREPLY=($(compgen -W "always no_manual missing_any never" -- "$2")) ;;
    -b | --browser | --cookies-from-browser) COMPREPLY=($(compgen -W "chrome firefox safari brave edge" -- "$2")) ;;
    --output-dir) _immersion_extract_paths -d "$2" ;;
    *) ;; # a URL, name or number: nothing to suggest
  esac
}

_immersion_extract() {
  local cur="${COMP_WORDS[COMP_CWORD]}" prev="${COMP_WORDS[COMP_CWORD - 1]}"
  COMPREPLY=()

  # split, upload and courses are commands of their own, but only as the first word.
  local mode=main
  if [ "$COMP_CWORD" -ge 2 ]; then
    case "${COMP_WORDS[1]}" in
      split) mode=split ;;
      upload) mode=upload ;;
      courses) mode=courses ;;
    esac
  fi
  local options valued
  case "$mode" in
    split) options=$_immersion_extract_split_options valued=$_immersion_extract_split_valued ;;
    upload) options=$_immersion_extract_upload_options valued=$_immersion_extract_upload_valued ;;
    courses) options=$_immersion_extract_courses_options valued=$_immersion_extract_courses_valued ;;
    *) options=$_immersion_extract_main_options valued=$_immersion_extract_main_valued ;;
  esac

  # "--layout=bu" is one word in older bash, but the three words "--layout", "=" and "bu" in
  # newer bash. Either way, work out the option (prev) and what is typed of its value (cur).
  if [[ $cur == --*=* ]]; then
    prev="${cur%%=*}"
    cur="${cur#*=}"
  elif [ "$cur" = "=" ]; then
    cur=""
  elif [ "$prev" = "=" ]; then
    prev="${COMP_WORDS[COMP_CWORD - 2]}"
  fi

  case " $valued " in
    *" $prev "*)
      _immersion_extract_values "$prev" "$cur"
      return
      ;;
  esac
  if [[ $cur == -* ]]; then
    COMPREPLY=($(compgen -W "$options" -- "$cur"))
  elif [ "$mode" = split ] || [ "$mode" = upload ]; then
    _immersion_extract_paths -d "$cur" # the folder of a playlist or batch run
  elif [ "$mode" = main ]; then
    if [ "$COMP_CWORD" -eq 1 ]; then
      COMPREPLY=($(compgen -W "split upload courses" -- "$cur"))
    fi
    _immersion_extract_paths -f "$cur" # the URL list file
  fi
}

complete -o filenames -F _immersion_extract immersion-extract
