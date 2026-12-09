#!/bin/sh
# Read-only state report for a familia swarm worker. Changes nothing (no fetch, no hashing unless --verify).
# usage: sh doctor.sh [--verify] [--fetch-check]   exit 1 if any FAIL
HERE=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
. "$HERE/lib.sh"
source_libs
VERIFY=0; FETCH=0
for a in "$@"; do case "$a" in --verify) VERIFY=1 ;; --fetch-check) FETCH=1 ;; esac; done
FAILS=0
ok()   { printf 'OK    %s\n' "$*"; }
wn()   { printf 'WARN  %s\n' "$*"; }
fl()   { printf 'FAIL  %s\n' "$*"; FAILS=$((FAILS+1)); }
hd()   { printf '\n== %s\n' "$*"; }
ver()  { have "$1" || { fl "$1 missing"; return; }; ok "$1: $("$@" 2>&1 | head -n1)"; }

NAME=$(host_name_resolve 2>/dev/null || cfg_get name UNSET)
TEXT_PORT=$(fw_text_port)
VIS_PORT=$(fw_vision_port "$NAME")
AUD_PORT=$(fw_audio_port "$NAME")
[ -s "$FW_STATE/text-port" ] && TEXT_PORT=$(cat "$FW_STATE/text-port")
[ -s "$FW_STATE/vision-port" ] && VIS_PORT=$(cat "$FW_STATE/vision-port")
[ -s "$FW_STATE/audio-port" ] && AUD_PORT=$(cat "$FW_STATE/audio-port")
TIER=$(cfg_get tier "")
TEXT_KEY=$(cfg_get text-model "")
VISION=$(cfg_get vision off)
AUDIO=$(cfg_get audio off)
REASON=$(cfg_get reason "")
MEM=$(cfg_get mem-mib "")
AVAIL=$(mem_avail_mib)

hd "host"
printf 'time %s | name %s | arch %s | android %s | kernel %s\n' "$(date '+%F %T %Z')" "$NAME" "$(uname -m)" "$(getprop ro.build.version.release 2>/dev/null || echo ?)" "$(uname -r)"
[ -n "${TERMUX_VERSION:-}" ] && ok "Termux $TERMUX_VERSION" || wn "TERMUX_VERSION unset"

hd "tools"
ver git --version; ver python3 --version; ver curl --version; have tmux && ok "tmux $(tmux -V)" || wn "tmux missing (nohup fallback)"
have gh && ok "gh $(gh --version | head -n1)" || fl "gh missing"
if have llama-server; then ok "llama-server: $(llama-server --version 2>&1 | grep -i -m1 version || echo present)"; else fl "llama-server missing"; fi
# Text and vision scripts name --jinja. Audio names --no-jinja. All four carry the
# read-only grant and the Enable MCP config file. Missing scripts are a warning.
_ro='--tools read_file,file_glob_search,grep_search,exec_shell_command,write_file,edit_file,get_info'
_extra_of() { sed -n 's/^EXTRA="\(.*\)"$/\1/p' "$1" | head -n 1; }
_grant_ok() {
  _ex=$(_extra_of "$1")
  case " $_ex " in
    *" $_ro "*) return 0 ;;
  esac
  return 1
}
for _s in serve-text-minicpm5.sh serve-text-lfm3.sh serve-vision.sh; do
  if [ -f "$SWARM_DIR/$_s" ]; then
    _ex=$(_extra_of "$SWARM_DIR/$_s")
    case " $_ex " in
      *" --jinja "*) ;;
      *) fl "$_s EXTRA is missing --jinja (re-run setup.sh)"; continue ;;
    esac
    if _grant_ok "$SWARM_DIR/$_s" && grep -q -- '--ui-config-file' "$SWARM_DIR/$_s"; then
      ok "$_s has --jinja, the full server-tools grant, and Enable MCP"
    else
      fl "$_s is missing the full server-tools grant or Enable MCP (re-run setup.sh)"
    fi
  else
    wn "$_s not written yet (run setup.sh)"
  fi
done
if [ -f "$SWARM_DIR/serve-audio.sh" ]; then
  _ex=$(_extra_of "$SWARM_DIR/serve-audio.sh")
  case " $_ex " in
    *" --no-jinja "*) ;;
    *) fl "serve-audio.sh EXTRA is missing --no-jinja (re-run setup.sh)" ;;
  esac
  if _grant_ok "$SWARM_DIR/serve-audio.sh" && grep -q -- '--ui-config-file' "$SWARM_DIR/serve-audio.sh"; then
    ok "serve-audio.sh has --no-jinja, the full server-tools grant, and Enable MCP"
  else
    fl "serve-audio.sh is missing the full server-tools grant or Enable MCP (re-run setup.sh)"
  fi
else
  wn "serve-audio.sh not written yet (run setup.sh)"
fi
have pkg && pkg list-installed 2>/dev/null | grep -E '^(llama-cpp|llama-cpp-backend-vulkan|termux-api)/' | sed 's/^/      pkg /'
have termux-battery-status && ok "termux-api present" || wn "termux-battery-status missing (sysfs fallback)"

hd "github"
if have gh; then
  if gh auth status -h github.com >/dev/null 2>&1; then
    l=$(gh api user -q .login 2>/dev/null || cat "$FW_STATE/login" 2>/dev/null || echo ?)
    o=$(gh api repos/brianreborn/familia -q .owner.login 2>/dev/null || echo brianreborn)
    [ "$l" = "$o" ] && fl "gh login is the repo owner (swarm-pull refuses live for the owner)" || ok "gh logged in as non-owner runner login (GH_CONFIG_DIR=$GH_CONFIG_DIR)"
  else fl "gh not logged in (run setup.sh)"; fi
fi

hd "repo"
R=$(repo_dir)
if [ -d "$R/.git" ]; then
  ok "$R on $(git -C "$R" branch --show-current 2>/dev/null || echo detached) @ $(git -C "$R" rev-parse --short HEAD) ($(git -C "$R" log -1 --format=%cd --date=short))"
  [ "$FETCH" = 1 ] && git -C "$R" fetch -q origin 2>/dev/null
  if git -C "$R" rev-parse -q --verify origin/main >/dev/null; then
    ab=$(git -C "$R" rev-list --left-right --count HEAD...origin/main 2>/dev/null | tr '\t' ' ')
    printf '      ahead/behind origin/main (last fetch): %s\n' "$ab"
  fi
  d=$(git -C "$R" status --porcelain | wc -l | tr -d ' '); [ "$d" = 0 ] && ok "tree clean" || wn "$d local change(s)"
  s=$(git -C "$R" stash list | wc -l | tr -d ' '); [ "$s" = 0 ] || wn "$s stash entr(ies): setup stashed local work; git -C $R stash list"
  [ -f "$R/scripts/swarm/swarm-pull" ] && ok "swarm-pull in tree" || fl "scripts/swarm/swarm-pull missing"
else fl "no familia checkout at $R"; fi
if [ -f "$SWARM_DIR/swarm-pull" ]; then
  ok "installed swarm-pull $(grep -m1 '^VERSION' "$SWARM_DIR/swarm-pull")"
  [ -f "$R/scripts/swarm/swarm-pull" ] && { cmp -s "$R/scripts/swarm/swarm-pull" "$SWARM_DIR/swarm-pull" || wn "installed swarm-pull differs from the checkout (re-run setup.sh)"; }
else fl "no $SWARM_DIR/swarm-pull"; fi

hd "memory policy"
_side=$(cfg_get sidecar-budget "$(sidecar_budget_mib)")
_pbud=$(cfg_get primary-budget "$(primary_budget_mib)")
_mmax=$(cfg_get models-max "$(models_max)")
_preload=$(cfg_get preload "$(preload_primaries)")
_res=$(cfg_get resident "")
printf 'MemAvailable now: %s MiB (last pick: %s MiB)\n' "${AVAIL:--}" "${MEM:--}"
printf 'headroom: %s MiB | sidecar budget: %s MiB (reserved first, always resident, never evicted by a primary swap)\n'   "$(stack_headroom_mib)" "$_side"
printf 'primary budget: %s MiB | models-max: %s | preload: %s | resident: %s\n'   "$_pbud" "$_mmax" "${_preload:--}" "${_res:--}"
printf 'default text: %s (class primary). MiniCPM5 text is swapped in only on an explicit ask.\n' "$(default_text_key)"
[ -n "$TIER" ] && ok "active label: $TIER  text=$TEXT_KEY vision=$VISION audio=$AUDIO  models-max=$_mmax" || wn "no start label recorded (run start.sh)"
[ -n "$REASON" ] && printf '      why: %s\n' "$REASON"
# reserved sidecar slot
ok "sidecar-router: class=sidecar  reserved (~$(model_ram_est_mib sidecar-router) MiB budget, no weights on the phones yet)"

report_model() {
  # report_model KEY LABEL
  _k=$1; _lab=$2
  _f=$(model_path "$_k")
  if [ -f "$_f" ]; then
    ok "$_lab $_k class=$(model_class "$_k") on disk: $_f ($(model_disk_mib "$_k") MiB disk, ~$(model_ram_est_mib "$_k") MiB RAM est)"
    if [ "$VERIFY" = 1 ]; then
      _sha=$(model_field "$_k" sha256); _b=$(model_field "$_k" bytes)
      [ "$(wc -c < "$_f" | tr -d ' ')" = "$_b" ] && [ "$(sha256sum "$_f" | cut -d' ' -f1)" = "$_sha" ] && ok "$_lab sha256 verified" || fl "$_lab sha256/size MISMATCH"
      _mp=$(mmproj_path "$_k" || true)
      if [ -n "$_mp" ]; then
        if [ -f "$_mp" ]; then
          _ms=$(model_field "$_k" mmproj_sha256); _mb=$(model_field "$_k" mmproj_bytes)
          [ "$(wc -c < "$_mp" | tr -d ' ')" = "$_mb" ] && [ "$(sha256sum "$_mp" | cut -d' ' -f1)" = "$_ms" ] && ok "$_lab mmproj sha256 verified" || fl "$_lab mmproj sha256/size MISMATCH"
        else fl "$_lab mmproj missing: $_mp"; fi
      fi
    fi
  else wn "$_lab $_k not on disk: $_f"; fi
}

hd "models on disk"
report_model lfm3 "default-text"
report_model minicpm5 "optional-text"
report_model lfm3vl vision
report_model lfm3audio audio

report_server() {
  # report_server LABEL PORT PIDFILE WANT_ON KEY
  _lab=$1; _port=$2; _pf=$3; _want=$4; _key=$5
  _pid=""; pid_alive "$_pf" && _pid=$(cat "$_pf")
  _rss=""; [ -n "$_pid" ] && _rss=$(pid_rss_mib "$_pid")
  _health=down
  llama_healthy "$_port" && _health=up
  _ram="~$(model_ram_est_mib "$_key") MiB est"
  [ -n "$_rss" ] && _ram="$_ram, rss ${_rss} MiB"
  if [ "$_want" = on ] || [ "$_want" = 1 ]; then
    if [ "$_health" = up ]; then
      ok "$_lab ON  127.0.0.1:$_port  model=$_key  class=$(model_class "$_key")  $_ram"
    else
      fl "$_lab wanted ON but not healthy on 127.0.0.1:$_port  model=$_key  class=$(model_class "$_key")  $_ram"
    fi
    [ -n "$_pid" ] && ok "$_lab pid $_pid" || wn "$_lab pidfile not alive"
  else
    if [ "$_health" = up ]; then
      wn "$_lab is up on 127.0.0.1:$_port but it is not in the current resident set"
    else
      ok "$_lab OFF  (would use 127.0.0.1:$_port, model=$_key class=$(model_class "$_key"), $_ram)  reason: $REASON"
    fi
  fi
}

hd "servers (loopback)"
report_server text "$TEXT_PORT" "$FW_STATE/llama.pid" on "${TEXT_KEY:-$(default_text_key)}"
report_server vision "$VIS_PORT" "$FW_STATE/vision.pid" "$VISION" lfm3vl
report_server audio "$AUD_PORT" "$FW_STATE/audio.pid" "$AUDIO" lfm3audio
_kf=$(key_file_for "$TEXT_PORT")
[ -f "$_kf" ] && { [ "$(stat -c %a "$_kf" 2>/dev/null)" = 600 ] && ok "text api key file 0600" || fl "text api key file mode is not 0600"; } || fl "no text api key file"
printf '      backend pref: %s | vulkan lib: %s\n' "$(cfg_get backend auto)" "$([ -e /system/lib64/libvulkan.so ] && echo present || echo absent)"

hd "swarm loop"
lp=$(pgrep -f "$SWARM_DIR/swarm-pull loop" 2>/dev/null | head -n1)
[ -n "$lp" ] && ok "swarm-pull loop pid $lp" || wn "swarm-pull loop not running"
[ -f "$FW_STATE/paused" ] && wn "loop PAUSED by guard (hot/low battery)"
pid_alive "$FW_STATE/guard.pid" && ok "guard running" || wn "guard not running"
pid_alive "$FW_STATE/update.pid" && ok "updater running (every ${FW_UPDATE_SEC:-1800}s)" || wn "updater not running"
if [ -f "$FW_STATE/last-update" ]; then ok "last update: $(tr '\n' ' ' < "$FW_STATE/last-update")"; else printf '      no self-update stamp yet\n'; fi
[ -f "$SWARM_DIR/logs/loop.log" ] && { printf '      last loop log lines:\n'; tail -n 3 "$SWARM_DIR/logs/loop.log" | cut -c1-160 | sed 's/^/        /'; }

hd "conf (secrets not printed)"
C="$SWARM_DIR/swarm-pull.conf"
if [ -f "$C" ]; then
  [ "$(stat -c %a "$C" 2>/dev/null)" = 600 ] && ok "conf 0600" || wn "conf mode is not 0600"
  grep -E '^export (SWARM_(RUNNER|HOST|MODE|REPOS|MODEL_URL|MODEL_THREADS|MODEL_MAX_TOKENS|TRIAGE_MAX_TOKENS|REVIEW_MAX_TOKENS|MIN_MEM_GIB|MAX_LOAD1|MAX_API_CALLS|POLL_SEC|MODEL_KEY_FILE|FORGE_VIA))=' "$C" | sed 's/^export /      /'
  for k in MODEL_MAX_TOKENS TRIAGE_MAX_TOKENS REVIEW_MAX_TOKENS; do grep -q "^export SWARM_$k=8192" "$C" || wn "SWARM_$k is not 8192"; done
  mu=$(sed -n 's/^export SWARM_MODEL_URL=//p' "$C" | head -n1)
  if [ -n "$mu" ]; then url_is_loopback "$mu" && ok "SWARM_MODEL_URL is loopback" || fl "SWARM_MODEL_URL is not loopback: $mu"; fi
  grep -q '^export SWARM_FORGE_VIA=direct' "$C" && ok "forge via direct (GitHub)" || wn "SWARM_FORGE_VIA is not direct"
else fl "no conf at $C"; fi

hd "load, memory, thermal, battery"
printf 'loadavg: %s | nproc: %s\n' "$(cut -d' ' -f1-3 /proc/loadavg 2>/dev/null)" "$(nproc 2>/dev/null)"
printf 'mem: %s\n' "$(grep -E '^(MemTotal|MemAvailable|SwapTotal|SwapFree):' /proc/meminfo 2>/dev/null | awk '{printf "%s %d MiB; ", $1, $2/1024}')"
l1=$(cut -d' ' -f1 /proc/loadavg 2>/dev/null); [ -n "$l1" ] && awk -v l="$l1" 'BEGIN{exit !(l>8)}' && wn "load1 $l1 > 8: Android baseline on these phones is 13-17 with no Termux jobs; not caused by this worker"
# shellcheck disable=SC2046
set -- $(battery_read); printf 'battery: temp %s C | %s%% | %s\n' "$1" "$2" "$3"
[ "$1" = - ] && wn "no battery temperature (install Termux:API app + pkg termux-api, or sysfs unreadable)"
tz=0; for z in /sys/class/thermal/thermal_zone*/temp; do [ -r "$z" ] && { tz=$((tz+1)); [ "$tz" -le 6 ] && printf '      %s %s\n' "$(cat "$(dirname "$z")/type" 2>/dev/null)" "$(cat "$z" 2>/dev/null)"; }; done
[ "$tz" = 0 ] && printf '      thermal zones unreadable from Termux (expected on unrooted Android)\n'
printf 'wakelock: %s\n' "$( [ -r /sys/power/wake_lock ] && grep -ci termux /sys/power/wake_lock || echo 'not readable (normal on unrooted Android; termux notification shows it)')"
printf 'disk free HOME: %s MiB\n' "$(df -Pk "$FW_HOME" | awk 'NR==2{print int($4/1024)}')"
[ -f "$FW_STATE/boot-enabled" ] && ok "boot starter ENABLED" || printf 'boot starter: disabled (default)\n'

hd "result"
[ "$FAILS" = 0 ] && echo "PASS (no FAIL lines)" || echo "FAILS: $FAILS"
[ "$FAILS" = 0 ]; exit $?
