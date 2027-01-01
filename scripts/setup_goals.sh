#!/bin/sh
# setup_goals.sh: goal-oriented Set up flows for the familia menu.
# Usage: sh scripts/setup_goals.sh <goal> [--dry-run] [--yes]
# Goals: first-time | sync-pins | remove-path
# Each goal leads to a real next action (preview then confirm where destructive).
# Called from the gum home (Install / first-time setup) and legacy menu.
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$ROOT"
PY=${PYTHON:-python3}
GOAL=""
DRY=0
YES=0

MK_TAG=familia-setup; MK_SAY_FD=1; . "$ROOT/lib/msg.mk"   # say (stdout), die

usage() {
  cat <<'USAGE'
Usage: sh scripts/setup_goals.sh <goal> [--dry-run] [--yes]

Goals (each ends with a real next action):
  first-time   exec the platform installer (one pass; the tier confirm is inside it)
  sync-pins    ask preview vs apply → sync_pins --dry-run or sync_pins
  remove-path  danger: uninstall-cli preview, then confirm remove from PATH

Options:
  --dry-run, -n   print the steps without running them
  --yes, -y       answer yes to confirm prompts (non-interactive apply)

Examples:
  sh scripts/setup_goals.sh first-time --dry-run
  sh scripts/setup_goals.sh sync-pins
  familia-menu.sh --run setup.first-time --dry-run
USAGE
}

while [ $# -gt 0 ]; do
  case "$1" in
    first-time|sync-pins|remove-path) GOAL=$1 ;;
    --dry-run|-n) DRY=1 ;;
    --yes|-y) YES=1 ;;
    -h|--help) usage; exit 0 ;;
    *) die "unknown argument '$1' (see --help)" 2 ;;
  esac
  shift
done
[ -n "$GOAL" ] || { usage >&2; exit 2; }

can_prompt() { [ -t 0 ] && [ "${FAMILIA_NO_TTY:-}" != 1 ]; }

_setup_osc() {
  if [ -f "$ROOT/scripts/osc7501.sh" ]; then
    # shellcheck disable=SC1091
    . "$ROOT/scripts/osc7501.sh" 2>/dev/null || return 0
    osc7501_emit "$@" --app familia 2>/dev/null || true
  fi
}

confirm() {
  # confirm QUESTION — --yes, or y on a terminal
  [ "$YES" = 1 ] && return 0
  can_prompt || return 1
  _setup_osc blocked --id home/setup --kind permission --msg "$1" --title "confirm"
  printf '%s [y/N] ' "$1" >&2
  read -r a || return 1
  case "$a" in y|Y|yes|YES)
    _setup_osc working --id home/setup --msg "confirmed"
    return 0 ;;
  esac
  return 1
}

ask_choice() {
  # ask_choice PROMPT — prints choice on stdout; empty on cancel/EOF
  can_prompt || { printf '%s\n' ""; return 1; }
  printf '%s' "$1" >&2
  read -r a || { printf '%s\n' ""; return 1; }
  printf '%s\n' "$a"
}

run_step() {
  # run_step LABEL CMD...
  label=$1; shift
  say "==> $label"
  if [ "$DRY" = 1 ]; then
    say "[dry-run] $*"
    return 0
  fi
  "$@"
}

installer() {
  if [ "$(uname -s 2>/dev/null || echo unknown)" = FreeBSD ] &&
     [ -f "$ROOT/install/freebsd/install-familia.sh" ]; then
    printf '%s\n' "$ROOT/install/freebsd/install-familia.sh"
    return
  fi
  if [ -f "$ROOT/install/unix/install.sh" ]; then
    printf '%s\n' "$ROOT/install/unix/install.sh"
    return
  fi
  if [ -f "$ROOT/install/linux/install.sh" ]; then
    printf '%s\n' "$ROOT/install/linux/install.sh"
  elif [ -f "$ROOT/install/termux/install.sh" ]; then
    printf '%s\n' "$ROOT/install/termux/install.sh"
  else
    die "no installer found under install/linux or install/termux"
  fi
}

goal_first_time() {
  # One pass: this goal execs the platform installer. It does not ask whether
  # to skip the install or PATH. The installer asks the tier confirm itself.
  inst=$(installer)
  say "Goal: one-pass install"
  if [ "$DRY" = 1 ]; then
    say "[dry-run] one-pass: sh $inst --dry-run"
    say "[dry-run] phases: deps licenses hostname tier runtime graph path start"
    say "[dry-run] tier confirm is the one prompt inside the installer"
    return 0
  fi
  HERMES_ACCEPT_LICENSES=${HERMES_ACCEPT_LICENSES:-1}
  export HERMES_ACCEPT_LICENSES
  if [ "$YES" = 1 ]; then
    exec sh "$inst" --yes
  fi
  exec sh "$inst"
}

goal_sync_pins() {
  say "Goal: sync pinned parts only"
  if [ "$DRY" = 1 ]; then
    say "[dry-run] would ask: preview or apply?"
    say "[dry-run] preview: $PY scripts/sync_pins.py --dry-run"
    say "[dry-run] apply:   $PY scripts/sync_pins.py  (license gate first when run from menu)"
    return 0
  fi
  choice=$(ask_choice "Sync pins: [p]review (no changes), [a]pply, or [q]uit? " || true)
  case "$choice" in
    p|P|preview)
      run_step "Preview pin sync" "$PY" "$ROOT/scripts/sync_pins.py" --dry-run
      ;;
    a|A|apply)
      run_step "Apply pin sync" "$PY" "$ROOT/scripts/sync_pins.py"
      ;;
    q|Q|""|quit)
      say "Cancelled."
      return 0
      ;;
    *)
      die "expected p, a, or q (got '$choice')" 2
      ;;
  esac
}

goal_remove_path() {
  say "Goal: remove familia from PATH (danger)"
  say "This removes the recorded CLI shim / PATH entries — not your checkout or models."
  if [ "$DRY" = 1 ]; then
    say "[dry-run] would run: sh scripts/install-cli.sh uninstall --dry-run"
    say "[dry-run] would ask confirm, then: sh scripts/install-cli.sh uninstall --yes"
    return 0
  fi
  run_step "Uninstall preview" sh "$ROOT/scripts/install-cli.sh" uninstall --dry-run || true
  if confirm "Remove familia from PATH for real?"; then
    run_step "Uninstall CLI from PATH" sh "$ROOT/scripts/install-cli.sh" uninstall --yes
  else
    say "Cancelled — PATH unchanged."
  fi
}

case "$GOAL" in
  first-time) goal_first_time ;;
  sync-pins) goal_sync_pins ;;
  remove-path) goal_remove_path ;;
esac
