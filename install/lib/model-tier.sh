#!/bin/sh
# install/lib/model-tier.sh — reusable model catalog + memory-tier picker.
# POSIX sh. Sourced by install/termux/worker and, later, by install/termux/install.sh
# and install/linux/install.sh (and install/unix/install.sh). Do not fork a second copy
# of this policy into those installers; source this file.
#
# Target stack when MemAvailable allows: LFM3-1.7B text + LFM3-VL vision + LFM3-Audio,
# each a separate llama-server on loopback. Degrade in steps: drop audio, then vision,
# then MiniCPM5-1B text alone. Override: FW_TIER=full|lfm3-vl|lfm3|minicpm5 or FW_MEM_AVAIL_MIB.
#
# RAM figures in models.tsv (ram_est_mib) are estimates, not phone measurements.
# Evidence and the threshold arithmetic: install/termux/worker/graph/NOTES.md.
#
# Public API (call after sourcing):
#   model_catalog          path to models.tsv
#   model_field KEY COL    column by name (role,file,sha256,bytes,url,license,license_url,
#                          ram_est_mib,ctx,mmproj_file,mmproj_sha256,mmproj_bytes,mmproj_url)
#   model_disk_mib KEY     GGUF (+ mmproj if any) disk MiB
#   model_ram_est_mib KEY  estimated runtime MiB
#   mem_avail_mib          MemAvailable, or FW_MEM_AVAIL_MIB
#   stack_headroom_mib     FW_STACK_HEADROOM_MIB (default 512)
#   stack_need_mib TIER    estimated RAM + headroom for that tier
#   stack_pick [AVAIL]     prints tier name
#   stack_pick_reason AVAIL TIER
#   stack_text_key TIER    text model key for the tier
#   stack_has_vision TIER  / stack_has_audio TIER  (return 0 if on)
#   stack_roles TIER       "text=KEY vision=KEY|off audio=KEY|off"
#   fw_text_port / fw_vision_port NAME / fw_audio_port NAME
#   mib_of BYTES
#   url_is_loopback URL

# Resolve this file's directory even when sourced.
_MT_HERE=$(CDPATH='' cd -- "$(dirname -- "${MODEL_TIER_SH:-$0}")" && pwd)
# When sourced, $0 is the caller; allow an explicit path or walk common layouts.
if [ ! -f "$_MT_HERE/models.tsv" ]; then
  for _mt_c in \
      "${MODEL_TIER_DIR:-}" \
      "${FW_TIER_DIR:-}" \
      "$_MT_HERE" \
      "$(CDPATH='' cd -- "$(dirname -- "${MODEL_TIER_SH:-}")" 2>/dev/null && pwd)"
  do
    [ -n "$_mt_c" ] && [ -f "$_mt_c/models.tsv" ] && _MT_HERE=$_mt_c && break
  done
fi
MODEL_CATALOG=${MODEL_CATALOG:-$_MT_HERE/models.tsv}

model_catalog() { echo "$MODEL_CATALOG"; }

# Columns (1-indexed, tab-separated, # comments skipped):
# 1 key 2 role 3 file 4 sha256 5 bytes 6 url 7 license 8 license_url
# 9 ram_est_mib 10 ctx 11 mmproj_file 12 mmproj_sha256 13 mmproj_bytes 14 mmproj_url
_model_col() {
  case "$1" in
    key) echo 1 ;; role) echo 2 ;; file) echo 3 ;; sha256) echo 4 ;; bytes) echo 5 ;;
    url) echo 6 ;; license) echo 7 ;; license_url) echo 8 ;; ram_est_mib) echo 9 ;;
    ctx) echo 10 ;; mmproj_file) echo 11 ;; mmproj_sha256) echo 12 ;;
    mmproj_bytes) echo 13 ;; mmproj_url) echo 14 ;; *) return 1 ;;
  esac
}

model_field() {
  # model_field KEY COLNAME
  _c=$(_model_col "$2") || return 1
  awk -F'\t' -v k="$1" -v c="$_c" '
    /^#/ || NF<5 {next}
    $1==k { v=$c; if (v=="-"||v=="") v=""; print v; found=1; exit }
    END { exit found?0:1 }
  ' "$MODEL_CATALOG"
}

mib_of() { awk -v b="${1:-0}" 'BEGIN{printf "%d", (b+0)/1048576}'; }

model_disk_mib() {
  _b=$(model_field "$1" bytes) || return 1
  _mb=$(model_field "$1" mmproj_bytes)
  awk -v b="${_b:-0}" -v m="${_mb:-0}" 'BEGIN{printf "%d", (b+(m+0))/1048576}'
}

model_ram_est_mib() { model_field "$1" ram_est_mib; }

mem_avail_mib() {
  if [ -n "${FW_MEM_AVAIL_MIB:-}" ]; then echo "$FW_MEM_AVAIL_MIB"; return; fi
  awk '/^MemAvailable:/{printf "%d", $2/1024; f=1} END{if(!f) print ""}' /proc/meminfo 2>/dev/null
}

stack_headroom_mib() { echo "${FW_STACK_HEADROOM_MIB:-512}"; }

# Tiers, highest first: full (text LFM3 + VL + audio), lfm3-vl, lfm3, minicpm5.
stack_need_mib() {
  _h=$(stack_headroom_mib)
  _t=$(model_ram_est_mib lfm3)
  _v=$(model_ram_est_mib lfm3vl)
  _a=$(model_ram_est_mib lfm3audio)
  _s=$(model_ram_est_mib minicpm5)
  case "$1" in
    full)    echo $((_t+_v+_a+_h)) ;;
    lfm3-vl) echo $((_t+_v+_h)) ;;
    lfm3)    echo $((_t+_h)) ;;
    minicpm5) echo $((_s+_h)) ;;
    *) return 1 ;;
  esac
}

stack_pick() {
  if [ -n "${FW_TIER:-}" ]; then echo "$FW_TIER"; return; fi
  _av=${1:-$(mem_avail_mib)}
  if [ -z "$_av" ]; then echo minicpm5; return; fi
  for _t in full lfm3-vl lfm3 minicpm5; do
    _n=$(stack_need_mib "$_t")
    [ "$_av" -ge "$_n" ] && { echo "$_t"; return; }
  done
  echo minicpm5
}

stack_pick_reason() {
  # args: AVAIL TIER
  _av=$1; _tier=$2; _n=$(stack_need_mib "$_tier"); _h=$(stack_headroom_mib)
  if [ -n "${FW_TIER:-}" ]; then
    printf 'FW_TIER=%s override (MemAvailable %s MiB, %s needs %s including %s MiB headroom)\n' \
      "$_tier" "${_av:--}" "$_tier" "$_n" "$_h"
    return
  fi
  if [ -z "$_av" ]; then
    printf 'MemAvailable unreadable; using minicpm5 (safer default). %s needs %s MiB including %s MiB headroom.\n' \
      "$_tier" "$_n" "$_h"
    return
  fi
  printf 'MemAvailable %s MiB; chose %s (needs %s MiB = estimated runtime + %s MiB headroom). Full stack needs %s, lfm3-vl %s, lfm3 %s, minicpm5 %s.\n' \
    "$_av" "$_tier" "$_n" "$_h" \
    "$(stack_need_mib full)" "$(stack_need_mib lfm3-vl)" "$(stack_need_mib lfm3)" "$(stack_need_mib minicpm5)"
}

stack_text_key() {
  case "$1" in minicpm5) echo minicpm5 ;; lfm3|lfm3-vl|full) echo lfm3 ;; *) echo minicpm5 ;; esac
}
stack_has_vision() { case "$1" in full|lfm3-vl) return 0 ;; *) return 1 ;; esac; }
stack_has_audio()  { case "$1" in full) return 0 ;; *) return 1 ;; esac; }

stack_roles() {
  _tk=$(stack_text_key "$1")
  _v=off; _a=off
  stack_has_vision "$1" && _v=lfm3vl
  stack_has_audio "$1" && _a=lfm3audio
  printf 'text=%s vision=%s audio=%s\n' "$_tk" "$_v" "$_a"
}

# Loopback ports used by the A57 worker stack. Vision ports match the #851 graph excerpt.
fw_text_port() { echo "${FW_PORT:-18114}"; }
fw_vision_port() {
  [ -n "${FW_VISION_PORT:-}" ] && { echo "$FW_VISION_PORT"; return; }
  case "${1:-}" in galaxy2) echo 18112 ;; *) echo 18110 ;; esac
}
fw_audio_port() {
  [ -n "${FW_AUDIO_PORT:-}" ] && { echo "$FW_AUDIO_PORT"; return; }
  case "${1:-}" in galaxy2) echo 18118 ;; *) echo 18116 ;; esac
}

url_is_loopback() {
  printf '%s' "$1" | grep -Eq '^https?://(127\.0\.0\.1|localhost|\[::1\])(:[0-9]+)?/?$'
}

# Install priority when storage is limited: fallback text, then LFM3 text, then vision, then audio.
stack_install_order() { echo minicpm5 lfm3 lfm3vl lfm3audio; }
