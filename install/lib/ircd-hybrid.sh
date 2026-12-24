#!/bin/sh
# install/lib/ircd-hybrid.sh: build and install ircd-hybrid for this user (issue #958).
# No sudo, no setuid, no system service: everything lands under your home.
# Usage:
#   sh install/lib/ircd-hybrid.sh                 install (asks to accept the GPL-2.0 license)
#   sh install/lib/ircd-hybrid.sh --prefix DIR    install somewhere other than the default
#   sh install/lib/ircd-hybrid.sh --dry-run       say what would happen; exit 1 if nothing would run
#   sh install/lib/ircd-hybrid.sh --uninstall     remove this version from the prefix
#   sh install/lib/ircd-hybrid.sh --where         print the ircd path it would use, exit 0/1
#   BUILD=1 sh install/lib/ircd-hybrid.sh         rebuild even when a usable ircd exists
#   INSTALL_ACK=yes                               accept the license unattended (or --yes)
# Default prefix: ~/.local/opt/ircd-hybrid/VERSION (Termux: the same, under its home).
# Order: reuse an existing local build, then a distro ircd-hybrid 8.2 already on PATH
# (the prebuilt), else download the pinned source, verify its sha256, and build it with
# any make (gmake if present). jansson is built into the same prefix when the system
# has no headers for it. A failed download or checksum stops; nothing falls back.
# Pins: install/lib/ircd-hybrid.pins (name version url sha256).
set -eu
ROOT=$(CDPATH='' cd -- "$(dirname -- "$0")/../.." && pwd)
MK_TAG=ircd-hybrid; . "$ROOT/lib/msg.mk"
. "$ROOT/lib/os.mk"
TERMUX_USR=
mk_is_termux && TERMUX_USR=$PREFIX  # Termux usr dir, read before DEST is set
PINS=$ROOT/install/lib/ircd-hybrid.pins

pin() {
  # POSIX field pick: angel's awk alternatives symlink does not execute.
  _pin_name=$1
  _pin_field=$2
  while IFS= read -r _pin_line || [ -n "$_pin_line" ]; do
    case "$_pin_line" in
      ''|\#*) continue ;;
    esac
    set -- $_pin_line
    if [ "$1" = "$_pin_name" ]; then
      eval "printf '%s\\n' \"\${$_pin_field}\""
      return 0
    fi
  done < "$PINS"
}
VER=$(pin ircd-hybrid 2); URL=$(pin ircd-hybrid 3); SUM=$(pin ircd-hybrid 4)
JVER=$(pin jansson 2); JURL=$(pin jansson 3); JSUM=$(pin jansson 4)
[ -n "$VER" ] && [ -n "$SUM" ] || die "no ircd-hybrid pin in $PINS"

DEST=; DRY=0; YES=0; UNINSTALL=0; WHERE=0
while [ $# -gt 0 ]; do
  case "$1" in
    --prefix) [ $# -ge 2 ] || die "--prefix needs a directory" 2; DEST=$2; shift ;;
    --prefix=*) DEST=${1#--prefix=} ;;
    --dry-run|-n) DRY=1 ;;
    --yes|-y) YES=1 ;;
    --uninstall) UNINSTALL=1 ;;
    --where) WHERE=1 ;;
    -h|--help) sed -n '2,19p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) die "unknown argument '$1' (see --help)" 2 ;;
  esac
  shift
done
[ "${INSTALL_ACK:-}" = yes ] && YES=1
[ "$(id -u 2>/dev/null || echo 1)" = 0 ] && warn "running as root; this installer is meant for a normal user"
DEST=${DEST:-${HOME:?}/.local/opt/ircd-hybrid/$VER}
IRCD=$DEST/bin/ircd

have_ver() { "$1" -v 2>/dev/null | grep -q "ircd-hybrid-$2"; }

if [ "$UNINSTALL" = 1 ]; then
  [ -d "$DEST" ] || { say "nothing installed at $DEST"; exit 0; }
  [ -x "$IRCD" ] || die "$DEST does not look like an ircd-hybrid install; not removing it"
  if [ "$DRY" = 1 ]; then say "[dry-run] would remove $DEST"; exit 0; fi
  rm -rf "$DEST"; say "removed $DEST"; exit 0
fi

# 1. existing local build  2. distro ircd-hybrid 8.2 (prebuilt)
if [ "${BUILD:-0}" != 1 ]; then
  if [ -x "$IRCD" ] && have_ver "$IRCD" "$VER"; then
    [ "$WHERE" = 1 ] && { echo "$IRCD"; exit 0; }
    say "already installed: $IRCD ($VER)"; exit 0
  fi
  for c in "$(command -v ircd-hybrid 2>/dev/null || true)" "$(command -v ircd 2>/dev/null || true)"; do
    [ -n "$c" ] && have_ver "$c" 8.2 || continue
    [ "$WHERE" = 1 ] && { echo "$c"; exit 0; }
    say "using the packaged ircd-hybrid on PATH: $c (note: prebuilt, not the pinned $VER)"
    exit 0
  done
fi
[ "$WHERE" = 1 ] && exit 1

# Missing dependencies: halt with a list (never sudo).
missing=
for t in cc tar; do command -v "$t" >/dev/null 2>&1 || missing="$missing $t"; done
command -v curl >/dev/null 2>&1 || command -v fetch >/dev/null 2>&1 || missing="$missing curl"
MAKE=$(command -v gmake 2>/dev/null || command -v make 2>/dev/null || true)
[ -n "$MAKE" ] || missing="$missing make"
command -v sha256sum >/dev/null 2>&1 || command -v sha256 >/dev/null 2>&1 \
  || command -v shasum >/dev/null 2>&1 || missing="$missing sha256sum"
inc_ok() { for d in ${DEST:+"$DEST/include"} /usr/include /usr/local/include ${TERMUX_USR:+"$TERMUX_USR/include"}; do [ -f "$d/$1" ] && return 0; done; return 1; }
inc_ok openssl/ssl.h || missing="$missing openssl-headers"
if [ -n "$missing" ]; then
  say "missing dependencies:$missing"
  if mk_is_termux; then say "  install: pkg install clang make openssl curl tar"
  else case $(uname -s) in
    FreeBSD) say "  install (as root, yourself): pkg install curl gmake  (openssl is in base)" ;;
    *) say "  Debian/Ubuntu (as root, yourself): apt install build-essential libssl-dev curl"
       say "  Fedora: dnf install gcc make openssl-devel curl" ;;
  esac; fi
  exit 1
fi

if [ "$DRY" = 1 ]; then
  say "[dry-run] would download $URL"
  say "[dry-run] verify sha256 $SUM, build with $MAKE, install to $DEST"
  inc_ok jansson.h || say "[dry-run] would also build jansson $JVER into $DEST"
  exit 0
fi

# License: shown in a pager and accepted at the real prompt (or INSTALL_ACK=yes / --yes).
ACKDIR=${XDG_CONFIG_HOME:-$HOME/.config}/familia/licenses-accepted
ACK=$ACKDIR/ircd-hybrid-$VER
show_license() {
  cat <<LIC
ircd-hybrid $VER is free software under the GNU General Public License, version 2
(GPL-2.0-or-later). You may run, study and change it; if you redistribute it you must
also offer its source under the same license. The full text is COPYING.md in the
source tree: $URL
jansson $JVER (built only if the system lacks it) is under the MIT license.
LIC
}
if [ ! -f "$ACK" ]; then
  if [ "$YES" = 1 ]; then show_license
  elif [ -r /dev/tty ] && [ -t 1 ]; then
    show_license | ${PAGER:-$(command -v less || echo more)}
    printf 'ircd-hybrid: accept the GPL-2.0 license for ircd-hybrid %s? [y/N] ' "$VER" >&2
    read -r ans </dev/tty || ans=n
    case "$ans" in y|Y|yes|YES) ;; *) say "not accepted; nothing installed"; exit 1 ;; esac
  else
    show_license; die "no terminal to accept the license on (INSTALL_ACK=yes accepts it unattended)"
  fi
  (umask 077; mkdir -p "$ACKDIR"; date -u +%Y-%m-%dT%H:%M:%SZ > "$ACK")
fi

umask 077
WORK=$(mktemp -d "${TMPDIR:-/tmp}/ircd-hybrid.XXXXXX")
trap 'rm -rf "$WORK"' EXIT INT TERM
dl() { if command -v curl >/dev/null 2>&1; then curl -fsSL -o "$2" "$1"; else fetch -q -o "$2" "$1"; fi; }
sha() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$1" | { read -r _sha_hex _sha_rest; printf '%s\n' "$_sha_hex"; }
  elif command -v sha256 >/dev/null 2>&1; then
    sha256 -q "$1"
  else
    shasum -a 256 "$1" | { read -r _sha_hex _sha_rest; printf '%s\n' "$_sha_hex"; }
  fi
}
fetch_verify() { # url sum file
  say "downloading $1"
  dl "$1" "$3" || die "download failed: $1"
  got=$(sha "$3"); [ "$got" = "$2" ] || die "checksum mismatch for $1 (got $got, want $2)"
}
JOBS=$(mk_nproc 2)
NICE=; command -v nice >/dev/null 2>&1 && NICE="nice -n 10"
# Angel's agent shell can see Linux /bin tools that gmake children cannot exec.
# Hybrid hosts often report Linux in uname -s while still building on FreeBSD.
IRCD_ON_FREEBSD=0
case "$(uname -s 2>/dev/null)" in
  FreeBSD) IRCD_ON_FREEBSD=1 ;;
esac
case "$(uname -a 2>/dev/null || true)" in
  *FreeBSD*|*freebsd*) IRCD_ON_FREEBSD=1 ;;
esac
[ -d /compat/linux/usr/lib ] && IRCD_ON_FREEBSD=1
if [ "$IRCD_ON_FREEBSD" = 1 ]; then
  [ -z "${SED:-}" ] && [ -x /usr/bin/sed ] && SED=/usr/bin/sed && export SED
  [ -z "${GREP:-}" ] && [ -x /usr/bin/grep ] && GREP=/usr/bin/grep && export GREP
  [ -z "${EGREP:-}" ] && [ -x /usr/bin/grep ] && EGREP="/usr/bin/grep -E" && export EGREP
  [ -z "${FGREP:-}" ] && [ -x /usr/bin/grep ] && FGREP="/usr/bin/grep -F" && export FGREP
  [ -z "${AWK:-}" ] && [ -x /usr/bin/awk ] && AWK=/usr/bin/awk && export AWK
  # configure defaults to /bin/install, which does not exist on FreeBSD.
  [ -z "${INSTALL:-}" ] && [ -x /usr/bin/install ] && INSTALL=/usr/bin/install && export INSTALL
  if [ -z "${IRCD_TRIPLET:-}" ]; then
    IRCD_TRIPLET=$(/usr/bin/clang -dumpmachine 2>/dev/null || true)
    case "$IRCD_TRIPLET" in
      *freebsd*) ;;
      *) IRCD_TRIPLET=x86_64-unknown-freebsd ;;
    esac
  fi
fi
# The agent PATH cc/gcc on angel is a Linux compiler that cannot link here.
if [ -z "${CC:-}" ]; then
  if ! printf 'int main(void){return 0;}\n' | cc -x c - -o "$WORK/ccprobe" >/dev/null 2>&1; then
    if [ -x /usr/bin/clang ]; then
      CC=/usr/bin/clang
      CXX=/usr/bin/clang++
      export CC CXX
      say "using $CC because cc cannot create executables"
    fi
  fi
fi
mkdir -p "$DEST"
CPPFLAGS=${CPPFLAGS:-}; LDFLAGS=${LDFLAGS:-}
if ! inc_ok jansson.h; then
  fetch_verify "$JURL" "$JSUM" "$WORK/jansson.tar.gz"
  (cd "$WORK" && tar xzf jansson.tar.gz && cd "jansson-$JVER" \
    && $NICE ./configure --prefix="$DEST" --disable-shared --enable-static ${SED:+SED="$SED"} ${INSTALL:+INSTALL="$INSTALL"} ${IRCD_TRIPLET:+--build="$IRCD_TRIPLET" --host="$IRCD_TRIPLET"} >"$WORK/jansson.log" 2>&1 \
    && $NICE "$MAKE" -j"$JOBS" >>"$WORK/jansson.log" 2>&1 && "$MAKE" install >>"$WORK/jansson.log" 2>&1) \
    || { tail -n 20 "$WORK/jansson.log" >&2; die "jansson build failed"; }
fi
CPPFLAGS="$CPPFLAGS -I$DEST/include"; LDFLAGS="$LDFLAGS -L$DEST/lib"
mk_is_termux && { CPPFLAGS="$CPPFLAGS -I$TERMUX_USR/include"; LDFLAGS="$LDFLAGS -L$TERMUX_USR/lib"; }
# Angel's agent uname reports Linux, while jansson and other ports live under /usr/local.
if [ "$(uname -s)" = FreeBSD ] || [ -d /usr/local/include ]; then
  CPPFLAGS="$CPPFLAGS -I/usr/local/include"
  LDFLAGS="$LDFLAGS -L/usr/local/lib"
fi
export CPPFLAGS LDFLAGS
fetch_verify "$URL" "$SUM" "$WORK/ircd.tar.gz"
say "building ircd-hybrid $VER with $MAKE (low priority)"
(cd "$WORK" && tar xzf ircd.tar.gz && cd "ircd-hybrid-$VER" \
  && {
       # 8.2.47 names CLOCK_MONOTONIC_RAW in the error switch even when the clock is absent.
       if [ "$IRCD_ON_FREEBSD" = 1 ]; then
           _io=libio/src/io_time.c
           if [ -f "$_io" ] && grep -q 'case CLOCK_MONOTONIC_RAW:' "$_io"; then
             ${SED:-sed} -i.bak \
               -e '/case CLOCK_MONOTONIC_RAW:/i\
#ifdef CLOCK_MONOTONIC_RAW
' \
               -e '/return IO_TIME_ERR_GET_MONO_RAW;/a\
#endif
' "$_io"
             rm -f "$_io.bak"
           fi
       fi
     } \
  && $NICE ./configure --prefix="$DEST" --with-tls=openssl ${SED:+SED="$SED"} ${INSTALL:+INSTALL="$INSTALL"} ${IRCD_TRIPLET:+--build="$IRCD_TRIPLET" --host="$IRCD_TRIPLET"} >"$WORK/ircd.log" 2>&1 \
  && $NICE "$MAKE" -j"$JOBS" >>"$WORK/ircd.log" 2>&1 \
  && { INSTALL="${INSTALL:-install}" "$MAKE" install >>"$WORK/ircd.log" 2>&1 \
       || { if [ -x "src/ircd" ] && [ ! -x "$DEST/bin/ircd" ]; then \
              mkdir -p "$DEST/bin" && cp -f src/ircd "$DEST/bin/ircd" && chmod 755 "$DEST/bin/ircd"; fi; }; } \
  ) \
  || { tail -n 20 "$WORK/ircd.log" >&2; die "ircd-hybrid build failed"; }
have_ver "$IRCD" "$VER" || die "built, but $IRCD does not report $VER"
chmod -R go-w "$DEST"
say "installed $IRCD"
say "next: ./familia irc setup   (writes your IRC topology), then ./familia irc start"
