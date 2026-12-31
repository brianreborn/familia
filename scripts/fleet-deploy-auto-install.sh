#!/bin/sh
# Push merged auto-install to enrolled fleet hosts over SSH from this machine (usually angel).
# Phones: git fast-forward + install/unix/install.sh --yes --name HOST
# miryam:  git fast-forward + install/unix/install.sh --yes --name miryam
#
# Usage:
#   sh scripts/fleet-deploy-auto-install.sh [--dry-run] [--ref REF] [--start] HOST...
#   sh scripts/fleet-deploy-auto-install.sh --apply [--start] galaxy1 galaxy2 miryam
# On-device when SSH is down (Termux):
#   curl -fsSLo bootstrap.sh https://raw.githubusercontent.com/brianreborn/familia/main/install/termux/bootstrap.sh && sh bootstrap.sh
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
REF=${FAMILIA_DEPLOY_REF:-main}
DRY=0
APPLY=0
START=0
HOSTS=""

say() { printf 'fleet-deploy: %s\n' "$*" >&2; }
die() { say "error: $*"; exit 1; }

while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run|-n) DRY=1 ;;
    --apply) APPLY=1 ;;
    --ref) shift; [ -n "${1:-}" ] || die "--ref needs a branch or tag"; REF=$1 ;;
    --start) START=1 ;;
    -h|--help)
      sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    -*) die "unknown flag: $1" ;;
    *) HOSTS="$HOSTS $1" ;;
  esac
  shift
done
[ -n "$(echo "$HOSTS" | tr -d ' ')" ] || HOSTS="galaxy1 galaxy2 miryam"

_remote_repo_setup() {
  cat <<'EOS'
set -eu
REPO=""
for d in "$HOME/familia" "$HOME/familia/repo" "$HOME/brianreborn/familia/src/familia" "$HOME/brianreborn/familia"; do
  [ -d "$d/.git" ] && REPO=$d && break
done
[ -n "$REPO" ] || { echo "fleet-deploy-remote: no familia git checkout under ~/familia or ~/brianreborn/familia" >&2; exit 1; }
cd "$REPO"
EOS
}

deploy_termux() {
  _host=$1
  _body=$(_remote_repo_setup)
  _body=$_body"
git fetch -q origin $REF || exit 1
if git show-ref --verify --quiet refs/remotes/origin/$REF; then
  git checkout -q $REF 2>/dev/null || git checkout -q -B $REF
  git reset --hard origin/$REF
elif git show-ref --verify --quiet refs/heads/$REF; then
  git checkout -q $REF
else
  echo fleet-deploy-remote: missing origin/$REF >&2
  exit 1
fi
export FAMILIA_ONESHOT_YES=1 FAMILIA_ACCEPT_LICENSES=yes
export FAMILIA_ONESHOT_DOWNLOAD=\${FAMILIA_ONESHOT_DOWNLOAD:-0}
export FAMILIA_ONESHOT_TIER=\${FAMILIA_ONESHOT_TIER:-phone}
export FAMILIA_RESERVE_MIB=\${FAMILIA_RESERVE_MIB:-3072}
sh install/unix/install.sh --yes --no-start --name $_host --force-host"
  if [ "$START" = 1 ]; then
    _body=$_body"
export FAMILIA_SWAP_TIMEOUT=\${FAMILIA_SWAP_TIMEOUT:-600}
export FAMILIA_MEMORY_MARGINAL_OK=\${FAMILIA_MEMORY_MARGINAL_OK:-1}
python3 scripts/home_catalog.py models stop --apply 2>/dev/null || true
DETACH_MODE=nohup sh start.sh --host $_host --yes --memory-usage-safety off"
  fi
  if [ "$DRY" = 1 ]; then
    say "[dry-run] ssh $_host <<'REMOTE'"; say "$_body"; say "REMOTE"
    return 0
  fi
  [ "$APPLY" = 1 ] || die "pass --apply to change remote hosts (dry-run is default)"
  ssh -o BatchMode=yes -o ConnectTimeout=25 "$_host" "$_body"
}

deploy_linux_miryam() {
  _body=$(_remote_repo_setup)
  _body=$_body"
git fetch -q origin $REF || exit 1
if git show-ref --verify --quiet refs/remotes/origin/$REF; then
  git checkout -q $REF 2>/dev/null || git checkout -q -B $REF
  git reset --hard origin/$REF
elif git show-ref --verify --quiet refs/heads/$REF; then
  git checkout -q $REF
else
  echo fleet-deploy-remote: missing origin/$REF >&2
  exit 1
fi
export FAMILIA_ONESHOT_YES=1 FAMILIA_ACCEPT_LICENSES=yes INSTALL_ACK=yes
export FAMILIA_ONESHOT_DOWNLOAD=\${FAMILIA_ONESHOT_DOWNLOAD:-0}
sh install/unix/install.sh --yes --no-start --name miryam"
  if [ "$START" = 1 ]; then
    _body=$_body"
DETACH_MODE=\$(command -v screen >/dev/null 2>&1 && echo screen || echo nohup) sh start.sh --host miryam --yes"
  fi
  if [ "$DRY" = 1 ]; then
    say "[dry-run] ssh miryam <<'REMOTE'"; say "$_body"; say "REMOTE"
    return 0
  fi
  [ "$APPLY" = 1 ] || die "pass --apply to change remote hosts (dry-run is default)"
  ssh -o BatchMode=yes -o ConnectTimeout=25 miryam "$_body"
}

_ok=0
_fail=0
for h in $HOSTS; do
  say "host $h (ref $REF start=$START apply=$APPLY dry=$DRY)"
  case "$h" in
    galaxy1|galaxy2) _fn=deploy_termux ;;
    miryam) _fn=deploy_linux_miryam ;;
    *)
      say "skip $h (unknown; use galaxy1, galaxy2, or miryam)"
      _fail=$((_fail + 1))
      continue
      ;;
  esac
  if $_fn "$h"; then
    say "$h: OK"
    _ok=$((_ok + 1))
  else
    say "$h: FAILED (exit $?)"
    _fail=$((_fail + 1))
  fi
done
say "done: $_ok ok, $_fail failed"
[ "$_fail" = 0 ]