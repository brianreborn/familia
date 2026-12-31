#!/bin/sh
# FAMILIA: Top-level super-project installer.
# Pure POSIX /bin/sh.
# Two clicks:
#   p=familia                          && \
#   o=brianreborn                      && \
#   h=raw.githubusercontent.com        && \
#   u=https://$h/$o/$p/main/install.sh && \
#   curl -fsSLo install-$p.sh $u       && \
#   sh        ./install-$p.sh
#   one line:
#   p=familia && o=brianreborn && h=raw.githubusercontent.com && u=https://$h/$o/$p/main/install.sh && curl -fsSLo install-$p.sh $u && sh ./install-$p.sh
# Click 1 is running the command. Click 2 is the donation tap-through.
set -eu
case "${1:-}" in -h|--help) cat <<'USAGE'
install.sh: Install familia into ~/familia (or $INSTALL_PREFIX), sync the pinned parts, then start it.
Usage:
  sh install.sh [--dry-run] [--yes] [--no-start] [--no-path] [--branch BRANCH]
    --dry-run   say what would happen; change nothing
    --auto-deps install missing OS packages after one confirmation (AUTO_DEPS=1); without it the exact command is printed
    --yes       non-interactive: acknowledge the notice and accept licenses (the summary is still printed)
    --no-start  stop after setup (same as INSTALL_NO_START=1)
    --no-path   do not put `familia` on PATH (default: 2-line shim ~/.local/bin/familia; scripts/install-cli.sh)
    --branch    choose a branch for a new checkout or switch an existing checkout to track it
    --channel bleeding|stable   release channel (default bleeding = unchanged; FAMILIA_CHANNEL)
    --stable-days N             stable: most stable release of the last N days, 1..365 (default 30)
                                (docs/release-channels.md; resolver: scripts/channel.py)
Bare minimum before checkout: git on PATH (see install/bootstrap.sh). After clone,
preliminary stock is installed via install/deps.sh (AUTO_DEPS=1 on desktop; Termux
installs pkg packages automatically with --yes). Charm gum → ~/.local/bin (soft-fail).
llama.cpp is prebuilt-first: an existing build is reused, else the sha256-checked b12977 release
binary for this OS/arch; it builds from source only when none fits (FreeBSD, Termux) or BUILD=1.
Example:
  p=familia                          && \
  o=brianreborn                      && \
  h=raw.githubusercontent.com        && \
  u=https://$h/$o/$p/main/install.sh && \
  curl -fsSLo install-$p.sh $u       && \
  sh        ./install-$p.sh --yes --no-start
  one line:
  p=familia && o=brianreborn && h=raw.githubusercontent.com && u=https://$h/$o/$p/main/install.sh && curl -fsSLo install-$p.sh $u && sh ./install-$p.sh --yes --no-start
USAGE
  exit 0 ;; esac

PREFIX=${INSTALL_PREFIX:-$HOME/familia}
REPO_URL=${FAMILIA_REPO_URL:-${FEELD_REPO_URL:-https://github.com/brianreborn/familia.git}}  # FEELD_REPO_URL is a deprecated alias

die() { echo "install.sh: $*" >&2; exit 1; }

# Save the original arguments before parsing consumes them.
_fi_reexecuted=0
if [ "${FAMILIA_INSTALLER_REEXEC:-}" = 1 ]; then
  _fi_reexecuted=1
fi
unset FAMILIA_INSTALLER_REEXEC
# Saved installer arguments: begin
_fi_saved_args=
for _fi_arg do
  _fi_encoded=$(printf '%sX' "$_fi_arg" | od -An -v -t o1 | tr -d ' \n')
  _fi_saved_args="$_fi_saved_args$_fi_encoded:"
done

# Saved installer arguments: end

DRY=0
BRANCH=${FAMILIA_BRANCH:-}
while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run|-n) DRY=1 ;;
    --branch) [ $# -ge 2 ] || die "--branch needs a branch name"; shift; BRANCH=$1 ;;
    --yes|-y)
      INSTALL_ACK=yes
      FAMILIA_ACCEPT_LICENSES=yes
      FAMILIA_ONESHOT_YES=1
      export INSTALL_ACK FAMILIA_ACCEPT_LICENSES FAMILIA_ONESHOT_YES
      ;;
    --auto-deps) AUTO_DEPS=1; export AUTO_DEPS ;;
    --accept-unknown) FAMILIA_ACCEPT_UNKNOWN_LICENSES=yes; export FAMILIA_ACCEPT_UNKNOWN_LICENSES ;;
    --no-start) INSTALL_NO_START=1 ;;
    --no-path) INSTALL_NO_PATH=1 ;;
    --channel) [ $# -ge 2 ] || die "--channel needs bleeding or stable"; shift; FAMILIA_CHANNEL=$1 ;;
    --stable-days) [ $# -ge 2 ] || die "--stable-days needs a number"; shift; FAMILIA_STABLE_DAYS=$1 ;;
    *) die "unknown option '$1'. Try: sh install.sh --help" ;;
  esac
  shift
done
# Preflight after checkout: full tool list, locale, disk, memory (install/lib/preflight.sh).
run_preflight() {
  # shellcheck disable=SC1091
  . "$1/preflight.sh"
  if ! preflight "$PREFIX"; then
    die "preflight failed (see above); stopped before starting anything"
  fi
  if [ -f "$1/llama-runtime.sh" ]; then
    # shellcheck disable=SC1091
    . "$1/llama-runtime.sh"
    llama_runtime_check || die "the llama-server on PATH is refused (see above); stopped before starting anything"
  fi
}

# Release channel: strict allowlist and a plain 1..365 integer (scripts/channel.py re-validates).
case "${FAMILIA_CHANNEL:-bleeding}" in bleeding|stable) ;; *) die "invalid --channel (use bleeding or stable)" ;; esac
case "${FAMILIA_STABLE_DAYS:-30}" in ''|*[!0-9]*|0*|????*) die "invalid --stable-days (an integer 1..365)" ;; esac
[ "${FAMILIA_STABLE_DAYS:-30}" -le 365 ] || die "invalid --stable-days (an integer 1..365)"
FAMILIA_CHANNEL=${FAMILIA_CHANNEL:-bleeding}; FAMILIA_STABLE_DAYS=${FAMILIA_STABLE_DAYS:-30}
export FAMILIA_CHANNEL FAMILIA_STABLE_DAYS
if [ "$DRY" = 1 ]; then
  echo "install.sh: [dry-run] release channel $FAMILIA_CHANNEL (stable window $FAMILIA_STABLE_DAYS days; used only by stable)" >&2
  echo "install.sh: [dry-run] would clone or update $REPO_URL in $PREFIX${BRANCH:+ on branch $BRANCH}" >&2
  echo "install.sh: [dry-run] would install preliminary stock if missing: sh $PREFIX/install/deps.sh --install (git/curl/python3/…)" >&2
  echo "install.sh: [dry-run] would ensure Charm gum in ~/.local/bin: sh $PREFIX/scripts/install-gum.sh --dry-run" >&2
  echo "install.sh: [dry-run] would show the license review (scripts/licenses.py gate)" >&2
  echo "install.sh: [dry-run] would run sh $PREFIX/scripts/configure.sh (syncs every pin in pins.txt together; scripts/sync_pins.py)" >&2
  [ "${INSTALL_NO_PATH:-0}" = 1 ] || echo "install.sh: [dry-run] would put familia on PATH: sh $PREFIX/scripts/install-cli.sh" >&2
  [ "${INSTALL_NO_START:-0}" = 1 ] || echo "install.sh: [dry-run] would start: sh $PREFIX/start.sh" >&2
  _boot_lib=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)/install/lib
  if [ -f "$_boot_lib/call-oneshot.sh" ]; then
    # shellcheck disable=SC1091
    . "$_boot_lib/call-oneshot.sh"
    call_oneshot 1 "$_boot_lib/oneshot.sh" || die "one-shot graph step failed"
  else
    echo "install.sh: [dry-run] one-shot graph: sh install/lib/oneshot.sh --dry-run" >&2
  fi
  exit 0
fi

command -v git >/dev/null 2>&1 || die "git is required. Install git, then re-run, or use: sh install/bootstrap.sh (git-only). See docs/safe-mode-bootstrap.md."
if [ -n "$BRANCH" ]; then
  git check-ref-format --branch "$BRANCH" >/dev/null 2>&1 || die "invalid branch name: $BRANCH"
fi

# The second click. Paying is not required. The notice is not optional.
# INSTALL_ACK=yes is the non-interactive answer.
ack_notice() {
  # Preserve the acknowledgement from the first invocation without changing its environment.
  [ "$_fi_reexecuted" = 1 ] && return 0
  case "${INSTALL_ACK:-}" in
    yes) return 0 ;;
    no) die "not acknowledged" ;;
  esac
  echo "install.sh: This product includes software developed by Brian Fundakowski Feldman." >&2
  echo "install.sh: If this is useful, a contribution toward rent, groceries, or keeping the lights on is welcome. It is an invitation, not a requirement." >&2
  if [ ! -r /dev/tty ]; then
    die "type yes on a terminal, or set INSTALL_ACK=yes"
  fi
  printf 'install.sh: type yes to continue: ' >&2
  read -r ans < /dev/tty || die "no acknowledgement"
  case "$ans" in
    yes|y) ;;
    *) die "not acknowledged" ;;
  esac
}
ack_notice

# Installer reexecution: begin
# Parse the whole update block before Git can replace this file.
_fi_update_familia() {
  _fi_self=
  _fi_before=
  if [ -d "$PREFIX/.git" ] && [ -f "$0" ]; then
    _fi_self_dir=$(CDPATH='' cd -- "$(dirname -- "$0")" 2>/dev/null && pwd -P || true)
    _fi_target_dir=$(CDPATH='' cd -- "$PREFIX" 2>/dev/null && pwd -P || true)
    if [ -n "$_fi_self_dir" ] && [ -n "$_fi_target_dir" ] &&
       [ "$_fi_self_dir" = "$_fi_target_dir" ] && [ "${0##*/}" = install.sh ]; then
      case "$0" in
        /*) _fi_self=$0 ;;
        *) _fi_self="$(pwd)/$0" ;;
      esac
      _fi_before=$(git -C "$PREFIX" rev-parse -q --verify HEAD 2>/dev/null || true)
    fi
  fi

  if [ "$_fi_reexecuted" = 1 ]; then
    : # The first invocation already updated the checkout.
  else
    # Interrupted-run recovery: a clone killed half way leaves a .git with no commit.
    # Move it aside (never delete) and clone again. A non-empty folder that is not a
    # checkout is someone's data: stop and say so.
    if [ -d "$PREFIX/.git" ] && ! git -C "$PREFIX" rev-parse --verify -q HEAD >/dev/null 2>&1; then
      _aside="$PREFIX.partial-$(date +%Y%m%d%H%M%S)"
      echo "install.sh: $PREFIX holds an unfinished checkout (an earlier run was interrupted); moving it to $_aside and cloning again" >&2
      mv -- "$PREFIX" "$_aside" || die "could not move the unfinished checkout aside; remove $PREFIX and re-run"
    fi
    if [ ! -d "$PREFIX/.git" ] && [ -d "$PREFIX" ] && [ -n "$(ls -A -- "$PREFIX" 2>/dev/null)" ]; then
      die "$PREFIX exists, is not empty and is not a familia checkout. Move it away or pick another place: INSTALL_PREFIX=/other/path sh install.sh"
    fi
    if [ ! -d "$PREFIX/.git" ]; then
      echo "install.sh: checking out FAMILIA into $PREFIX..." >&2
      mkdir -p -- "$(dirname -- "$PREFIX")" || die "cannot create $(dirname -- "$PREFIX")"
      if [ -n "$BRANCH" ]; then git clone --branch "$BRANCH" "$REPO_URL" "$PREFIX" || die "git clone failed (network?). Re-run the same command; it resumes safely."
      else git clone "$REPO_URL" "$PREFIX" || die "git clone failed (network?). Re-run the same command; it resumes safely."; fi
    else
      echo "install.sh: updating FAMILIA at $PREFIX..." >&2
      if [ -n "$BRANCH" ]; then
        git -C "$PREFIX" fetch origin "+refs/heads/$BRANCH:refs/remotes/origin/$BRANCH" ||
          die "could not fetch origin/$BRANCH"
        if git -C "$PREFIX" show-ref --verify --quiet "refs/heads/$BRANCH"; then
          git -C "$PREFIX" switch "$BRANCH" || die "could not switch to $BRANCH; check for local changes"
        else
          git -C "$PREFIX" switch --track -c "$BRANCH" "origin/$BRANCH" ||
            die "could not switch to $BRANCH; check for local changes"
        fi
        git -C "$PREFIX" branch --set-upstream-to="origin/$BRANCH" "$BRANCH" ||
          die "could not set $BRANCH to track origin/$BRANCH"
        git -C "$PREFIX" merge --ff-only --autostash "origin/$BRANCH" ||
          die "could not fast-forward $BRANCH; local changes were preserved"
      else
        git -C "$PREFIX" pull --ff-only --autostash ||
          die "could not fast-forward the current branch from its configured upstream; local changes were preserved"
      fi
    fi
  fi
  # Git replaces the running script during an update. Start the new installer
  # from the beginning of its file so it uses the updated code and pins.
  if [ -n "$_fi_self" ] && [ "$_fi_reexecuted" != 1 ]; then
    _fi_after=$(git -C "$PREFIX" rev-parse -q --verify HEAD 2>/dev/null || true)
    if [ -n "$_fi_after" ] && [ "$_fi_before" != "$_fi_after" ] && [ -f "$_fi_self" ]; then
      echo "install.sh: FAMILIA checkout updated; restarting with the new installer" >&2
      set --
      _fi_remaining=$_fi_saved_args
      while [ -n "$_fi_remaining" ]; do
        _fi_encoded=${_fi_remaining%%:*}
        _fi_remaining=${_fi_remaining#*:}
        _fi_escapes=$(printf '%s\n' "$_fi_encoded" | sed 's/\(...\)/\\0\1/g')
        _fi_arg=$(printf "%b" "$_fi_escapes"; printf X)
        _fi_arg=${_fi_arg%XX}
        set -- "$@" "$_fi_arg"
      done
      FAMILIA_INSTALLER_REEXEC=1
      export FAMILIA_INSTALLER_REEXEC
      exec sh "$_fi_self" "$@"
      die "could not restart the updated installer"
    fi
  fi
}
_fi_update_familia
# Installer reexecution: end

if [ -f "$PREFIX/install/lib/preflight.sh" ]; then
  run_preflight "$PREFIX/install/lib"
fi

# Preliminary stock: install/deps.sh dispatches to the right OS package list.
_ps_lib=""
_ps_self=$(CDPATH='' cd -- "$(dirname -- "$0")" 2>/dev/null && pwd || true)
if [ -f "$PREFIX/install/lib/preliminary-stock.sh" ]; then
  _ps_lib="$PREFIX/install/lib/preliminary-stock.sh"
elif [ -n "$_ps_self" ] && [ -f "$_ps_self/install/lib/preliminary-stock.sh" ]; then
  _ps_lib="$_ps_self/install/lib/preliminary-stock.sh"
fi
if [ -n "$_ps_lib" ]; then
  # shellcheck disable=SC1090
  . "$_ps_lib"
  familia_preliminary_stock "$PREFIX" install.sh || die "preliminary stock install failed; see docs/safe-mode-bootstrap.md"
elif [ -f "$PREFIX/install/deps.sh" ]; then
  if ! sh "$PREFIX/install/deps.sh" >/dev/null 2>&1; then
    echo "install.sh: preliminary OS packages missing" >&2
    if [ "${AUTO_DEPS:-0}" != 1 ]; then
      sh "$PREFIX/install/deps.sh" || true
      if command -v python3 >/dev/null 2>&1 && ! python3 -c 'import yaml' >/dev/null 2>&1; then
        python3 -m pip install --user --quiet pyyaml >/dev/null 2>&1 \
          || python3 -m pip install --user --break-system-packages --quiet pyyaml >/dev/null 2>&1 || true
      fi
      if ! sh "$PREFIX/install/deps.sh" >/dev/null 2>&1; then
        die "install the packages with the command above, or re-run with --auto-deps (or AUTO_DEPS=1) to install them (needs root)"
      fi
    else
      echo "install.sh: WARNING: the next step installs OS packages AS ROOT (sudo / package manager)." >&2
      if [ "${INSTALL_ACK:-}" = yes ] || [ "${FAMILIA_ACCEPT_LICENSES:-}" = yes ]; then
        sh "$PREFIX/install/deps.sh" --install --yes || die "preliminary stock install failed; see docs/safe-mode-bootstrap.md"
      else
        sh "$PREFIX/install/deps.sh" --install || die "preliminary stock install failed; see docs/safe-mode-bootstrap.md"
      fi
    fi
  fi
fi
# Charm gum → ~/.local/bin (no sudo). Soft-fail: home falls back to ./familia --legacy-menu.
if [ -f "$PREFIX/scripts/install-gum.sh" ]; then
  echo "install.sh: ensuring Charm gum in ~/.local/bin…" >&2
  GUM_FLAGS=""
  if [ "${INSTALL_ACK:-}" = yes ] || [ "${FAMILIA_ACCEPT_LICENSES:-}" = yes ]; then
    GUM_FLAGS="--yes"
  fi
  # shellcheck disable=SC2086
  if ! sh "$PREFIX/scripts/install-gum.sh" $GUM_FLAGS; then
    echo "install.sh: warning: gum not installed; ./familia home needs it. Retry: sh $PREFIX/scripts/install-gum.sh" >&2
    echo "install.sh: legacy menu without gum: cd $PREFIX && ./familia --legacy-menu" >&2
  fi
fi

# Licenses before anything is fetched or run (docs/licenses.md).
command -v python3 >/dev/null 2>&1 || die "python3 is required (Debian/Ubuntu: sudo apt install python3; Termux: pkg install python; or: sh $PREFIX/install/deps.sh --install)."
[ "${INSTALL_ACK:-}" = yes ] && { FAMILIA_ACCEPT_LICENSES=yes; export FAMILIA_ACCEPT_LICENSES; }
python3 "$PREFIX/scripts/licenses.py" gate || die "licenses not accepted; stopped before fetching anything. Review: python3 $PREFIX/scripts/licenses.py review (or re-run with --yes, plus --accept-unknown for unknown licenses)"
# Accepted once for this run: start.sh and anything it runs reuse that answer (the summary
# is still printed if the selection grows after the pinned parts are fetched).
FAMILIA_ACCEPT_LICENSES=yes; FAMILIA_ACCEPT_UNKNOWN_LICENSES=yes; export FAMILIA_ACCEPT_LICENSES FAMILIA_ACCEPT_UNKNOWN_LICENSES

# Run configuration shell (syncs every pin in pins.txt together).
# A leftover empty gitlink dir for a pin (from an old .gitmodules) used to stop
# here with a refuse; sync_pins.py now replaces empty placeholders automatically.
echo "install.sh: running configuration shell..." >&2
if ! sh "$PREFIX/scripts/configure.sh"; then
  echo "install.sh: configuration failed (pinned parts could not be synced)." >&2
  echo "install.sh: common fix: if a pin directory exists but is empty / not a git checkout," >&2
  echo "install.sh:   mv $PREFIX/<name> $PREFIX/<name>.bak && sh $PREFIX/scripts/configure.sh" >&2
  echo "install.sh: or: cd $PREFIX && ./familia sync --dry-run   # see what is refused" >&2
  echo "install.sh: pins are NOT git submodules (see pins.txt). Do not run git submodule update." >&2
  die "configure.sh failed"
fi

# FreeBSD has no compatible prebuilt llama.cpp release asset. Reuse the unified
# Unix installer to build and validate the pinned native runtime even when the
# top-level caller requested --no-start; startup remains controlled below.
if [ "$(uname -s 2>/dev/null || echo unknown)" = FreeBSD ]; then
  echo "install.sh: preparing the FreeBSD runtime and host graph through install/unix/install.sh..." >&2
  INSTALL_PREFIX="$PREFIX" FAMILIA_BACKEND="${FAMILIA_BACKEND:-auto}" \
    sh "$PREFIX/install/unix/install.sh" --yes --no-start --no-path ||
    die "unified FreeBSD runtime/graph preparation failed"
fi
if [ "${INSTALL_NO_PATH:-0}" != 1 ] && [ -f "$PREFIX/scripts/install-cli.sh" ]; then
  sh "$PREFIX/scripts/install-cli.sh" >&2 || echo "install.sh: warning: could not put familia on PATH" >&2
fi

echo "install.sh: next steps: cd $PREFIX && ./familia   (everyday tasks first: Talk to the model, Start, Stop, Status; legacy: ./familia --legacy-menu)" >&2
_boot_lib=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)/install/lib
if [ -f "$_boot_lib/call-oneshot.sh" ]; then
  # shellcheck disable=SC1091
  . "$_boot_lib/call-oneshot.sh"
  call_oneshot 0 "$_boot_lib/oneshot.sh" || die "one-shot graph step failed"
elif [ -f "$PREFIX/install/lib/call-oneshot.sh" ]; then
  # shellcheck disable=SC1091
  . "$PREFIX/install/lib/call-oneshot.sh"
  call_oneshot 0 "$PREFIX/install/lib/oneshot.sh" || die "one-shot graph step failed"
else
  die "one-shot graph step missing (install/lib/oneshot.sh)"
fi
if [ "${INSTALL_NO_START:-0}" = "1" ]; then
  echo "install.sh: installation complete (not starting; you asked for --no-start)." >&2
  exit 0
fi
echo "install.sh: starting FAMILIA..." >&2
# The installer starts the server the same way the menu's "Start the model" does (in the
# background, pid recorded so Status and Stop find it), then proves it answers.
rm -f "$PREFIX/.cache/start-mode" 2>/dev/null || true
_start_rc=0
( cd "$PREFIX" && python3 "$PREFIX/scripts/home_catalog.py" models start --apply ) || _start_rc=$?
[ "$_start_rc" = 0 ] || die "start.sh failed (exit $_start_rc; see the message above). Fix it, then re-run: sh $PREFIX/start.sh"
if [ "${INSTALL_SELFTEST:-1}" = 0 ]; then
  echo "install.sh: self-test skipped (INSTALL_SELFTEST=0). Run it later: python3 $PREFIX/scripts/selftest.py" >&2
  exit 0
fi
_mode=$(cat "$PREFIX/.cache/start-mode" 2>/dev/null || true)
case "$_mode" in
  single*)
    _sport=${_mode#single }
    echo "install.sh: self-test: asking the model one question (first start can take minutes while the model downloads)..." >&2
    PORT=$_sport python3 "$PREFIX/scripts/selftest.py" >/dev/null ||
      die "self-test failed: the model did not give a real answer (see above). Log: $PREFIX/.cache/server.log"
    echo "install.sh: done. The model answers. Talk to it: cd $PREFIX && ./familia   (stop: ./familia then Stop the model)" >&2
    ;;
  graph*)
    echo "install.sh: done. This host started its graph nodes (log $PREFIX/.cache/graph.log). Check: cd $PREFIX && ./familia" >&2
    ;;
  *)
    echo "install.sh: done (start.sh ran; it did not record what it started). Check: cd $PREFIX && ./familia" >&2
    ;;
esac
