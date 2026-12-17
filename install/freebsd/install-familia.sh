#!/bin/sh
# Legacy platform installer. Prefer install/unix/install.sh for new installs.
# familia installer: FreeBSD (user scope, POSIX sh, no bash, no GNU-only flags).
# This file is the single download. Verify it BEFORE running it:
#   fetch -o install-familia.sh URL      (or: curl -fsSLo install-familia.sh URL)
#   sha256 -q install-familia.sh         (compare with the published SHA256)
#   sh ./install-familia.sh [flags]
# Flags: --prefix DIR   install root (default ~/.local/share/familia)
#        --auto-deps    allow `pkg install` via sudo/doas for missing packages
#                       (asks first; never silent, never without this flag)
#        --yes          non-interactive: accept defaults (does NOT imply --auto-deps)
#        --dry-run      print every action, change nothing; exit 1 if the
#                       node could not start (missing deps)
#        --uninstall    remove repo + launcher (keeps models and api.key)
#        -h, --help     this text
# Env:   FAMILIA_REPO_URL  clone source (default github.com/brianreborn/familia)
#        The clone is checked out at the pinned FAMILIA_REF below and verified.
# Security: llama-server binds loopback only; an API key (0600,
# ~/.config/familia/api.key) is required on every bind, loopback included;
# FAMILIA_EXTRA / argv tokens that override host/port/key/TLS/path are refused.
set -eu

PREFIX=${FAMILIA_PREFIX:-$HOME/.local/share/familia}
BIN_DIR=${FAMILIA_BIN_DIR:-$HOME/.local/bin}
REPO_URL=${FAMILIA_REPO_URL:-https://github.com/brianreborn/familia.git}
# Pinned familia release commit; bump together with this file's published SHA256.
FAMILIA_REF=eb55043d7467bd549b628ef6a310f9ce40225d43
REF=$FAMILIA_REF
# Minimum llama.cpp source baseline from the brianreborn tracking fork.
# Newer builds are acceptable; this baseline is built only when no suitable runtime exists.
LLAMA_TAG=b12977
LLAMA_SHA=f1ede44c26dfe03518d9e5502d28daa03653bf61
LLAMA_MIN_BUILD=12977
LLAMA_URL=${FAMILIA_LLAMA_URL:-https://github.com/brianreborn/llama.cpp.git}
LLAMA_BUILD_NUMBER=12977
DRY=0; AUTO_DEPS=0; YES=0; UNINSTALL=0
KEY="$HOME/.config/familia/api.key"

say() { printf 'familia-install: %s\n' "$*" >&2; }
die() { say "error: $*"; exit 1; }
run() { if [ "$DRY" = 1 ]; then say "[dry-run] $*"; else "$@"; fi; }
have() { command -v "$1" >/dev/null 2>&1; }
# Resolve this machine to a graph host with the same code start_graph.py uses (OS hostname, local_names,
# stale-pin check). Prints the host name, or exits with the message that says how to fix it. Never guesses.
HOSTRES='import sys
r = sys.argv[1]
sys.path.insert(0, r + "/scripts")
try:
    import start_graph as s, validate_graph as v
    print(s.select_host(v.load(r + "/graph.yaml")))
except Exception as e:
    sys.exit("familia: cannot resolve this machine to a graph host: " + str(e))'

while [ $# -gt 0 ]; do
  case "$1" in
    --prefix) shift; [ -n "${1:-}" ] || die "--prefix needs a directory"; PREFIX=$1 ;;
    --auto-deps) AUTO_DEPS=1 ;;
    --yes|-y) YES=1 ;;
    --dry-run|-n) DRY=1 ;;
    --uninstall) UNINSTALL=1 ;;
    -h|--help) sed -n '2,20p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) die "unknown flag: $1 (see --help)" ;;
  esac
  shift
done
# L1: FAMILIA_REF_OVERRIDE (40-hex sha) only with --dry-run or FAMILIA_TEST_MODE=1.
if [ -n "${FAMILIA_REF_OVERRIDE:-}" ]; then
  [ "$DRY" = 1 ] || [ "${FAMILIA_TEST_MODE:-}" = 1 ] ||
    die "FAMILIA_REF_OVERRIDE is test-only (needs --dry-run or FAMILIA_TEST_MODE=1); refusing"
  REF=$FAMILIA_REF_OVERRIDE; say "warning: using FAMILIA_REF_OVERRIDE $REF (not the pinned release)"
fi
case "$REF" in *[!0-9a-f]*) die "FAMILIA_REF must be a 40-hex sha" ;; esac
[ ${#REF} -eq 40 ] || die "FAMILIA_REF must be a 40-hex sha"
# B1: paths are baked into the generated launcher; allow only a safe charset.
check_path() {
  case "$2" in /*) ;; *) die "$1 must be absolute: $2" ;; esac
  case "$2" in *[!A-Za-z0-9._/-]*) die "$1 has characters outside [A-Za-z0-9._/-]: $2" ;; esac
  case "/$2/" in */../*) die "$1 must not contain ..: $2" ;; esac
}
check_path --prefix "$PREFIX"; check_path FAMILIA_BIN_DIR "$BIN_DIR"

OS=$(uname -s)
if [ "$OS" != FreeBSD ]; then
  [ "${FAMILIA_ALLOW_NON_FREEBSD:-}" = yes ] || [ "$DRY" = 1 ] ||
    die "this installer is for FreeBSD (got $OS); use install/linux/install.sh"
  say "note: $OS is not FreeBSD; continuing (dry-run/test mode)"
fi
[ "$(id -u)" != 0 ] || die "do not run as root; this is a user-scope installer (use --auto-deps for pkg)"
_flib=$(CDPATH='' cd -- "$(dirname -- "$0")/../lib" 2>/dev/null && pwd || true)  # absent when downloaded standalone
# Standalone download (fetch/curl of this file): no install/lib beside it; use an existing checkout.
[ -f "$_flib/call-oneshot.sh" ] || _flib="$PREFIX/repo/install/lib"
# shellcheck disable=SC1091
. "$_flib/call-oneshot.sh"
call_oneshot "$DRY" "$_flib/oneshot.sh" || die "one-shot graph step failed"

LAUNCH="$BIN_DIR/familia-start"
if [ "$UNINSTALL" = 1 ]; then
  run rm -f "$LAUNCH"
  run rm -rf "$PREFIX/repo"
  say "uninstalled; kept $PREFIX/models and $KEY"; exit 0
fi

# 1. prerequisites (pkg). Map: command -> package.
missing=""
PY=""; for c in python3 python3.11; do have "$c" && { PY=$c; break; }; done
have git || missing="$missing git"
[ -n "$PY" ] || missing="$missing python3"
RT="$PREFIX/runtime/$LLAMA_TAG"; LS="$RT/llama-server"
# L2: reuse any runtime at or above the minimum build with required Familia API support.
llama_ok() {
  [ -x "$LS" ] || return 1
  _llama_version=$("$LS" --version 2>&1) || return 1
  _llama_build=$(printf '%s\n' "$_llama_version" |
    sed -n 's/.*build \([0-9][0-9]*\).*/\1/p' | head -n 1)
  [ -n "$_llama_build" ] && [ "$_llama_build" -ge "$LLAMA_MIN_BUILD" ] || return 1
  return 0
}
if ! llama_ok; then have cmake || missing="$missing cmake"; have c++ || missing="$missing llvm"; fi
PYV=311; [ -n "$PY" ] && PYV=$("$PY" -c 'import sys; print("%d%d" % sys.version_info[:2])')
{ [ -n "$PY" ] && "$PY" -c 'import yaml' >/dev/null 2>&1; } || missing="$missing py$PYV-pyyaml"
missing=${missing# }
if [ -n "$missing" ]; then
  say "missing dependencies: $missing"
  say "install them with: pkg install -y $missing   (as root)"
  if [ "$AUTO_DEPS" != 1 ]; then
    [ "$DRY" = 1 ] && { say "[dry-run] would halt here: missing dependencies"; exit 1; }
    die "missing dependencies; install them, or re-run with --auto-deps"
  fi
  ESC=""
  if have doas; then ESC=doas; elif have sudo; then ESC=sudo; fi
  [ -n "$ESC" ] || die "--auto-deps needs sudo or doas; install packages as root yourself"
  say "WARNING: about to run as root: $ESC pkg install -y $missing"
  [ "$DRY" = 1 ] && { say "[dry-run] would ask, then run: $ESC pkg install -y $missing"; exit 1; }
  [ -t 0 ] || die "--auto-deps needs a terminal to confirm the root step"
  printf 'Type yes to run "%s pkg install -y %s": ' "$ESC" "$missing" >&2
  ans=""; read -r ans || ans=""
  [ "$ans" = yes ] || die "not confirmed; nothing was changed"
  # shellcheck disable=SC2086
  "$ESC" pkg install -y $missing || die "pkg install failed"
fi

# 2. install root and repo
if [ "$YES" != 1 ] && [ "$DRY" != 1 ] && [ -t 0 ]; then
  printf 'Install directory [%s]: ' "$PREFIX" >&2
  ans=""; read -r ans || ans=""
  [ -z "$ans" ] || PREFIX=$ans
  check_path "install directory" "$PREFIX"
fi
run mkdir -p "$PREFIX/models" "$BIN_DIR"
[ -d "$PREFIX/repo/.git" ] || run git clone -q --no-checkout "$REPO_URL" "$PREFIX/repo"
run git -C "$PREFIX/repo" fetch -q origin "$REF" 2>/dev/null || run git -C "$PREFIX/repo" fetch -q origin
run git -C "$PREFIX/repo" -c advice.detachedHead=false checkout -q --detach "$REF" || die "could not check out pinned $REF"
if [ "$DRY" != 1 ]; then
  GOT=$(git -C "$PREFIX/repo" rev-parse HEAD)
  [ "$GOT" = "$REF" ] || die "repo HEAD $GOT is not the pinned $REF"
  say "familia pinned at $REF"
fi

# 2b. llama.cpp source: reuse >= minimum, otherwise build the minimum baseline.
if llama_ok; then say "llama-server meets minimum build b$LLAMA_MIN_BUILD and required API support: $LS"
elif [ "$DRY" = 1 ]; then say "[dry-run] build minimum llama.cpp $LLAMA_TAG ($LLAMA_SHA) into $RT"
else
  SRC="$RT/src"; mkdir -p "$RT"
  [ -d "$SRC/.git" ] || git clone -q --no-checkout "$LLAMA_URL" "$SRC" || die "llama.cpp clone failed"
  git -C "$SRC" fetch -q --depth 1 origin "$LLAMA_SHA" 2>/dev/null || git -C "$SRC" fetch -q origin
  git -C "$SRC" -c advice.detachedHead=false checkout -q --detach "$LLAMA_SHA" || die "could not check out llama.cpp $LLAMA_SHA"
  [ "$(git -C "$SRC" rev-parse HEAD)" = "$LLAMA_SHA" ] || die "llama.cpp HEAD is not pinned $LLAMA_SHA"
  J=$(getconf NPROCESSORS_ONLN 2>/dev/null || sysctl -n hw.ncpu 2>/dev/null || echo 2)
  cmake -S "$SRC" -B "$SRC/build" -DCMAKE_BUILD_TYPE=Release -DLLAMA_BUILD_NUMBER="$LLAMA_BUILD_NUMBER" -DLLAMA_BUILD_IS_DEV=OFF -DLLAMA_CURL=OFF -DGGML_NATIVE=OFF >&2 || die "cmake configure failed"
  cmake --build "$SRC/build" --target llama-server -j "$J" >&2 || die "llama.cpp build failed"
  { cp "$SRC/build/bin/llama-server" "$LS.tmp.$$" && mv "$LS.tmp.$$" "$LS"; } || die "could not install $LS"
  printf '%s\n' "$LLAMA_SHA" > "$RT/.built-sha"
  llama_ok || die "built llama-server does not report $LLAMA_TAG"
fi
if [ "$DRY" != 1 ]; then
  "$LS" --help 2>&1 | grep -q -- '--api-key-file' || die "$LS lacks --api-key-file; refusing"
fi

# 2c. the graph path checks that the llama libraries sit next to the binary; link them there.
link_llama_libs() {
  [ -d "$RT/src/build/bin" ] || return 0
  for _l in "$RT/src/build/bin"/lib*.so*; do
    [ -e "$_l" ] || continue
    _b=${_l##*/}
    [ -e "$RT/$_b" ] || [ -L "$RT/$_b" ] || ln -s "src/build/bin/$_b" "$RT/$_b" || die "could not link $RT/$_b"
  done
}
[ "$DRY" = 1 ] || link_llama_libs

# 2d. license review at the installer's real prompt (same gate, sync, gate that start_graph.py runs).
# Never auto-accepted: with no terminal it is skipped and familia-start asks again.
if [ "$DRY" = 1 ]; then say "[dry-run] license review: scripts/licenses.py gate on the host graph (asks on the terminal)"
elif _h=$("$PY" -c "$HOSTRES" "$PREFIX/repo"); then
  _g="$PREFIX/repo/graph.yaml"
  for _f in "$PREFIX/repo/generated/graph-$_h.local.yaml" "$PREFIX/repo/generated/graph-$_h.yaml"; do
    [ -f "$_f" ] && { _g=$_f; break; }
  done
  say "license review for host $_h"
  ( cd "$PREFIX/repo" && FAMILIA_GRAPH="$_g" "$PY" scripts/licenses.py gate --graph "$_g" &&
    FAMILIA_GRAPH="$_g" "$PY" scripts/sync_pins.py --auto &&
    FAMILIA_GRAPH="$_g" "$PY" scripts/licenses.py gate --graph "$_g" ) ||
    say "warning: license review not completed; familia-start will not start until it is accepted (run: $PY $PREFIX/repo/scripts/licenses.py review)"
else
  say "warning: license review skipped: host not resolved (see above); fix that, then re-run this installer"
fi

# 3. API key: required on every bind (Brian 2026-11-02). 0600, never overwritten.
if [ -e "$KEY" ] || [ -L "$KEY" ]; then say "API key exists: $KEY"
elif [ "$DRY" = 1 ]; then say "[dry-run] generate $KEY (0600)"
else
  ( umask 077; mkdir -p "${KEY%/*}" &&
    od -An -N32 -tx1 /dev/urandom | tr -d ' \n' > "$KEY.tmp.$$" &&
    mv "$KEY.tmp.$$" "$KEY" ) || { rm -f "$KEY.tmp.$$"; die "could not write $KEY"; }
  say "generated API key $KEY (0600); clients send Authorization: Bearer <key>"
fi

# 4. launcher (loopback bind, key required, F-6 override refusal)
if [ "$DRY" = 1 ]; then say "[dry-run] write $LAUNCH"
else
  cat > "$LAUNCH.tmp.$$" <<EOS
#!/bin/sh
# generated by familia install/freebsd/install-familia.sh
set -eu
# N-a: UTF-8 ctype when the locale is unset or C/POSIX.
case "\${LC_ALL:-\${LC_CTYPE:-\${LANG:-}}}" in ""|C|POSIX) LC_CTYPE=C.UTF-8; export LC_CTYPE ;; esac
case "\${LANG:-}" in ""|C|POSIX) LANG=C.UTF-8; export LANG ;; esac
case "\${LC_ALL:-}" in C|POSIX) unset LC_ALL ;; esac
# B3 (mandatory): llama-server reads LLAMA_ARG_* (e.g. SSL, STATIC_PATH, HOST) from the
# environment, which would bypass the F-6 argv check; scrub them all.
unset LLAMA_API_KEY
for _v in \$(env | sed -n 's/^\\(LLAMA_ARG_[A-Za-z0-9_]*\\)=.*/\\1/p'); do unset "\$_v"; done
# Default: the host graph is the input. Model, port, tools grant, UI config and API key come from
# generated/graph-HOST.yaml in the pinned repo via scripts/start_graph.py. Fail-closed roles, graph
# opt-outs, loopback-only tools and the key requirement are enforced there. FAMILIA_MODEL is an
# optional one-off override (a bare llama-server on that model), never required.
if [ -z "\${FAMILIA_MODEL:-}" ]; then
  [ "\$#" -eq 0 ] && [ -z "\${FAMILIA_EXTRA:-}" ] || { echo "familia-start: graph mode takes no extra arguments; set them on the graph node (or set FAMILIA_MODEL for a one-off server)" >&2; exit 2; }
  _R="$PREFIX/repo"
  [ -f "\$_R/scripts/start_graph.py" ] || { echo "familia-start: \$_R/scripts/start_graph.py missing; re-run install-familia.sh" >&2; exit 2; }
  _h="\${FAMILIA_HOST:-}"
  [ -n "\$_h" ] || _h=\$($PY -c '$HOSTRES' "\$_R") || exit 2
  exec $PY "\$_R/scripts/start_graph.py" --host "\$_h"
fi
echo "familia-start: deprecated: FAMILIA_MODEL builds a llama-server command line outside scripts/start_graph.py; removed in 0.7.0. Unset FAMILIA_MODEL to start from the host graph." >&2
M="\$FAMILIA_MODEL"
# B4: a bare name under models/, or an absolute existing file; never "..".
case "/\$M/" in */../*) echo "familia-start: FAMILIA_MODEL must not contain .." >&2; exit 2 ;; esac
case "\$M" in
  /*) [ -f "\$M" ] || { echo "familia-start: model \$M not found" >&2; exit 2; } ;;
  */*) echo "familia-start: FAMILIA_MODEL must be a bare name or an absolute path" >&2; exit 2 ;;
  *) M="$PREFIX/models/\$M" ;;
esac
B="$LS"; [ -x "\$B" ] || { echo "familia-start: \$B missing; re-run install-familia.sh" >&2; exit 2; }
"\$B" --help 2>&1 | grep -q -- '--api-key-file' || { echo "familia-start: \$B lacks --api-key-file; refusing" >&2; exit 2; }
# F-6: refuse (never strip) any FAMILIA_EXTRA or argv token overriding bind/port/auth/TLS/path.
# set -f stays on: FAMILIA_EXTRA is expanded unquoted below and must not glob.
set -f
for _t in \${FAMILIA_EXTRA:-} "\$@"; do
  case "\$_t" in
    --host*|--port*|--api-key*|--ssl*|--path*) echo "familia-start: token \$_t would override bind/port/auth/TLS/path; refusing" >&2; exit 2 ;;
  esac
done
H="\${FAMILIA_BIND:-127.0.0.1}"; [ "\$H" = '[::1]' ] && H=::1; [ "\$H" = localhost ] && H=127.0.0.1
case "\$H" in 127.0.0.1|::1) ;; *) echo "familia-start: non-loopback bind \$H refused by this installer" >&2; exit 2 ;; esac
# Canonical store is instances/<port>/api-keys (#419). api.key is copied in on first start.
_port="\${FAMILIA_PORT:-9941}"
case "\$_port" in *[!0-9]*) echo "familia-start: FAMILIA_PORT must be a number; refusing" >&2; exit 2 ;; esac
if [ "\$_port" -lt 1 ] || [ "\$_port" -gt 65535 ]; then echo "familia-start: FAMILIA_PORT must be 1-65535; refusing" >&2; exit 2; fi
_base="\${XDG_CONFIG_HOME:-\$HOME/.config}"
_inst="\$_base/familia/instances/\$_port/api-keys"
_familia_mode_owner() { # path; refuses symlink, bad mode, wrong owner
  KF=\$1
  [ -f "\$KF" ] && [ ! -L "\$KF" ] || { echo "familia-start: key file \$KF missing or a symlink; a key is required on every bind" >&2; exit 2; }
  if [ "\$(uname -s)" = FreeBSD ]; then KM=\$(stat -f %Lp "\$KF"); else KM=\$(stat -c %a "\$KF"); fi
  if [ "\$(uname -s)" = FreeBSD ]; then KU=\$(stat -f %u "\$KF"); else KU=\$(stat -c %u "\$KF"); fi
  [ "\$KU" = "\$(id -u)" ] || { echo "familia-start: \$KF is not owned by you" >&2; exit 2; }
  case "\$KM" in 600|400) ;; *) echo "familia-start: \$KF must be mode 0600" >&2; exit 2 ;; esac
}
_familia_publish_instance() { # token dest source
  _tok=\$1; _dest=\$2; _src=\$3
  [ -L "\$_dest" ] && { echo "familia-start: \$_dest is a symlink; refusing" >&2; exit 2; }
  _dir=\$(dirname "\$_dest")
  ( umask 077; mkdir -p "\$_dir" ) || { echo "familia-start: cannot create \$_dir; refusing" >&2; exit 2; }
  _tmp="\$_dir/.api-keys.\$\$"
  rm -f "\$_tmp"
  ( umask 077; set -C; printf '%s\n' "# llama-server API key(s), one per line" "\$_tok" > "\$_tmp" ) || {
    echo "familia-start: cannot write \$_tmp; refusing" >&2; exit 2; }
  chmod 600 "\$_tmp" || { rm -f "\$_tmp"; echo "familia-start: cannot chmod \$_tmp; refusing" >&2; exit 2; }
  if [ -e "\$_dest" ] || [ -L "\$_dest" ]; then rm -f "\$_tmp"
  elif ln "\$_tmp" "\$_dest" 2>/dev/null; then rm -f "\$_tmp"
  elif [ -e "\$_dest" ] || [ -L "\$_dest" ]; then rm -f "\$_tmp"
  elif mv "\$_tmp" "\$_dest" 2>/dev/null; then chmod 600 "\$_dest" || { echo "familia-start: cannot chmod \$_dest; refusing" >&2; exit 2; }
  else rm -f "\$_tmp"; echo "familia-start: cannot publish \$_dest; refusing" >&2; exit 2
  fi
  [ -L "\$_dest" ] && { echo "familia-start: \$_dest is a symlink; refusing" >&2; exit 2; }
  echo "familia-start: migrated API key from \$_src into \$_dest (#419). \$_src is a migration source only and is not used for lookup." >&2
}
if [ -n "\${FAMILIA_API_KEY_FILE:-}" ]; then
  _familia_mode_owner "\$FAMILIA_API_KEY_FILE"
  KF=\$FAMILIA_API_KEY_FILE
  if [ ! -e "\$_inst" ] && [ ! -L "\$_inst" ]; then
    _tok=\$(tr -d '[:space:]' < "\$KF")
    _familia_publish_instance "\$_tok" "\$_inst" "\$KF"
  fi
elif [ -e "\$_inst" ] || [ -L "\$_inst" ]; then
  _familia_mode_owner "\$_inst"
  KF=\$_inst
else
  _legacy="\$HOME/.config/familia/api.key"
  _sec="\$HOME/code-bootstraps-llama.cpp/.secrets/api-keys"
  if [ ! -e "\$_legacy" ] && [ ! -L "\$_legacy" ] && { [ -e "\$_sec" ] || [ -L "\$_sec" ]; }; then
    _legacy=\$_sec
  fi
  _familia_mode_owner "\$_legacy"
  _tok=""
  while IFS= read -r _line || [ -n "\$_line" ]; do
    case "\$_line" in ''|'#'*) continue ;; esac
    _tok=\$_line
    break
  done < "\$_legacy"
  case "\$_tok" in ''|*[[:space:]]*|*,*) echo "familia-start: \$_legacy has no usable key; refusing" >&2; exit 2 ;; esac
  _familia_publish_instance "\$_tok" "\$_inst" "\$_legacy"
  _familia_mode_owner "\$_inst"
  KF=\$_inst
fi
# #630: reapply a saved --tools value after a crash or a hand-start that omits
# the flag. --tools none clears the save. A missing script keeps one-shot behavior.
# decide uses the same bind allowlist as the check above (127.0.0.1, ::1, localhost).
# Windows start.bat skips this hook.
_tp="$PREFIX/repo/scripts/tools_persist.py"
if [ -f "\$_tp" ]; then
  _act=\$(python3 "\$_tp" decide --bind "\$H" --port "\${FAMILIA_PORT:-9941}" -- "\$@" \${FAMILIA_EXTRA:-}) || exit \$?
  case "\$_act" in
    keep) ;;
    append\ *)
      set -- "\$@" --tools "\${_act#append }"
      ;;
    clear)
      set -- "\$@" \${FAMILIA_EXTRA:-}
      _n=\$#
      _skip=0
      for _t do
        set -- "\$@" "\$_t"
      done
      shift \$_n
      for _t do
        if [ "\$_skip" = 1 ]; then _skip=0; shift; continue; fi
        case \$_t in
          --tools) _skip=1; shift; continue ;;
          --tools=*) shift; continue ;;
        esac
        set -- "\$@" "\$_t"
        shift
      done
      FAMILIA_EXTRA=
      ;;
    *)
      echo "familia-start: tools persistence returned \${_act:-nothing}; refusing" >&2
      exit 2
      ;;
  esac
fi
# One-shot tier args (context and sampler). MoE flags are not stored here.
_oa="\$HOME/.config/familia/llama.args"
if [ -f "\$_oa" ]; then
  while IFS= read -r _line || [ -n "\$_line" ]; do
    case "\$_line" in '') continue ;; esac
    set -- "\$@" "\$_line"
  done < "\$_oa"
fi
# Llama Chat Enable MCP defaults on when this loopback launch carries a tools grant.
case "\$H" in
  127.0.0.1|::1)
    _mcp=0
    _skip=0
    for _t in "\$@" \${FAMILIA_EXTRA:-}; do
      if [ "\$_skip" = 1 ]; then _skip=0; continue; fi
      case "\$_t" in
        --tools) _skip=1; _mcp=1 ;;
        --tools=none|--tools=) ;;
        --tools=*) _mcp=1 ;;
      esac
    done
    if [ "\$_mcp" = 1 ]; then
      set -- "\$@" --ui-agent
      _uk=\$(grep -v '^#' "\${KF:-/nonexistent}" 2>/dev/null | tail -n 1)
      if [ -n "\$_uk" ]; then
        _uc="\$(dirname "\$KF")/llama-chat.json"
        ( umask 077; printf '{"enableMcp":true,"apiKey":"%s"}\n' "\$_uk" > "\$_uc" ) && chmod 600 "\$_uc"
        set -- "\$@" --ui-config-file "\$_uc"
      else
        set -- "\$@" --ui-config '{"enableMcp":true}'
      fi
    fi
    ;;
esac
_th="$PREFIX/repo/install/lib/tools-hook.sh"
if [ -f "\$_th" ]; then
  # shellcheck disable=SC1090
  . "\$_th"
  familia_android_tools_hook "\$H" || true
fi
exec "\$B" -m "\$M" --host "\$H" --port "\$_port" --api-key-file "\$KF" -c "\${FAMILIA_CTX:-4096}" \${FAMILIA_EXTRA:-} "\$@"
EOS
  chmod 0755 "$LAUNCH.tmp.$$" && mv "$LAUNCH.tmp.$$" "$LAUNCH"
fi
# Storage roots (~/.config/familia/storage.yaml, scripts/storage.py): written once, never overwritten.
_st_repo="$PREFIX/repo"
if [ -f "$_st_repo/scripts/storage.py" ]; then
  if [ "${DRY:-0}" = 1 ]; then
    python3 "$_st_repo/scripts/storage.py" setup --dry-run || true
  else
    python3 "$_st_repo/scripts/storage.py" setup || say "warning: storage setup did not finish; the default storage root is used"
  fi
fi

say "done. start: $LAUNCH (reads the host graph; FAMILIA_MODEL=x.gguf is an optional one-off override)"
say "autostart (optional, rootless): crontab -e, add: @reboot $LAUNCH"
