#!/bin/sh
# call_oneshot DRY PATH [PATH...]
# Run the one-shot graph step. The first path that exists is used.
# Dry-run prints the proposal and does not prompt. A missing script is a
# hard error except during dry-run, which only reports it.
call_oneshot() {
  _dry=$1
  shift
  _os=""
  for _c in "$@"; do
    if [ -n "$_c" ] && [ -f "$_c" ]; then
      _os=$_c
      break
    fi
  done
  if [ -z "$_os" ]; then
    echo "familia-install: one-shot graph: install/lib/oneshot.sh missing" >&2
    [ "$_dry" = 1 ] && return 0
    return 1
  fi
  HERMES_ACCEPT_LICENSES=${HERMES_ACCEPT_LICENSES:-1}
  export HERMES_ACCEPT_LICENSES
  if [ "$_dry" = 1 ]; then
    echo "familia-install: [dry-run] one-shot graph: sh $_os --dry-run" >&2
    sh "$_os" --dry-run
  else
    echo "familia-install: one-shot graph" >&2
    sh "$_os"
  fi
}
