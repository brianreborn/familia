#!/bin/sh
# Pick a high-res framebuffer text mode on angel (G84 / legacy VGA or EFI GOP).
#
# vidcontrol only works on a real VTY or with -d /dev/ttyvN as root. The Grok/Cursor
# agent shell is not a TTY — run this on the machine console or: ssh -t angel 'doas ...'
#
# Usage (root or doas on angel):
#   sh gpu-legacy/scripts/angel-console-hires.sh           # auto-pick best mode
#   sh gpu-legacy/scripts/angel-console-hires.sh list      # show modes (geometry in 3rd column)
#   sh gpu-legacy/scripts/angel-console-hires.sh MODE_289  # explicit mode from list
#   VIDCONTROL_TTY=/dev/ttyv0 sh ...                       # when not on a tty but root
set -eu

VC=${VC:-/usr/sbin/vidcontrol}
TTY=${VIDCONTROL_TTY:-}

if [ -z "$TTY" ]; then
  case "$(tty 2>/dev/null)" in
    /dev/ttyv*|/dev/console|/dev/tty) TTY=$(tty 2>/dev/null) ;;
    *) TTY=/dev/ttyv0 ;;
  esac
fi

vc() {
  if [ -t 0 ] 2>/dev/null && [ "$(tty 2>/dev/null)" != "not a tty" ]; then
    "$VC" "$@"
  else
    "$VC" -d "$TTY" "$@"
  fi
}

list_modes() {
  vc -i mode 2>/dev/null | awk '
    /^MODE_/ {
      name=$1
      gsub(/:/, "", name)
      geo=""
      for (i=2; i<=NF; i++) if ($i ~ /^[0-9]+x[0-9]+/) { geo=$i; break }
      if (geo != "") print name, geo
    }'
}

pick_best() {
  list_modes | awk '
    function px(s,   a) { split(s, a, "x"); return a[1]+0 }
    function py(s,   a) { split(s, a, "x"); return a[2]+0 }
    {
      w=px($2); h=py($2)
      score=w*h
      if (w <= 1920 && h <= 1200 && score > best) { best=score; pick=$1" "$2 }
    }
    END { if (pick) print pick; else exit 1 }
  '
}

case "${1:-apply}" in
  list|-l|--list)
    echo "angel-console-hires: modes (name geometry) via $TTY"
    list_modes | sort -t x -k2 -nr | head -40
    exit 0
    ;;
  help|-h|--help)
    sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'
    exit 0
    ;;
esac

if [ "$1" != "apply" ]; then
  MODE=$1
else
  line=$(pick_best) || {
    echo "angel-console-hires: no parseable modes (run on angel as root: $0 list)" >&2
    exit 1
  }
  MODE=${line%% *}
  GEO=${line#* }
  echo "angel-console-hires: auto pick $MODE ($GEO) on $TTY"
fi

vc -g geometry 2>/dev/null && echo "angel-console-hires: before: $(vc -g geometry 2>/dev/null)" || true
vc "$MODE" || { echo "angel-console-hires: vidcontrol $MODE failed (wrong VTY? try VIDCONTROL_TTY=/dev/ttyv0)" >&2; exit 1; }
echo "angel-console-hires: after:  $(vc -g geometry 2>/dev/null || echo '?')"
vc -c green-on-black 2>/dev/null || true
vc -f 8x16 2>/dev/null || vc -f 8x14 2>/dev/null || true
echo "angel-console-hires: OK ($MODE)"