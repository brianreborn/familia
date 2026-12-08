#!/bin/sh
# install/lib/model-tier.sh — model catalog, memory budget, and on-demand swap picker.
# POSIX sh. Sourced by install/termux/worker and, later, by install/termux/install.sh
# and install/linux/install.sh (and install/unix/install.sh). Do not fork a second copy.
#
# Swap semantics reuse familia's existing design, not a new one:
#   - llama.cpp router --models-max LRU eviction + POST /models/load (scripts/proto_chat.sh,
#     DESIGN.md MODELS_MAX, docs/research/small-models-research.md). Issue backdrop: graph
#     residency was TBD in docs/configuration-graph.md; live load of an unloaded model is
#     proto_chat.sh. Escalation swap-in/swap-back is #39 (session stuck), a different path.
#   - graph selection: default|fallback (scripts/graph_types.py). MiniCPM5 is default text.
# Because VL/audio need their own --mmproj, the phone worker applies the same models-max
# / LRU rules across separate loopback llama-server processes (see ensure-role.sh).
#
# Classes (models.tsv class column):
#   primary — heavy work (MiniCPM5, LFM3 text, VL, audio). Share the swap pool and
#             count toward the resident limit.
#   sidecar — router, tuner, embedder, classifier. Always resident on a separate
#             small budget subtracted BEFORE the primary budget is computed. Never
#             counted as primaries. Never evicted by a primary swap.
# sidecar-router is reserved in the catalog even if no weights ship on the phones yet.
#
# Default text/coding model is MiniCPM5 (text_default=yes): LFM3 tends to loop, so
# bigger phones (Note9) also default to MiniCPM5. LFM3 text is swapped in only on
# an explicit ask. VL and audio are LFM3 companions loaded on demand. If
# MemAvailable allows several primaries, they stay resident side by side.
#
# Overrides: FW_MEM_AVAIL_MIB, FW_STACK_HEADROOM_MIB, FW_SIDECAR_BUDGET_MIB, FW_TIER (test).
#
# Public API (call after sourcing):
#   model_catalog / model_field KEY COL / model_disk_mib KEY / model_ram_est_mib KEY
#   model_class KEY / model_keys [class] / default_text_key
#   mem_avail_mib / stack_headroom_mib / sidecar_budget_mib / primary_budget_mib [AVAIL]
#   models_max [AVAIL]            # how many primaries can be co-resident (text+vl+audio)
#   preload_primaries [AVAIL]     # space-separated keys to start up front
#   swap_plan REQUEST LOADED AVAIL  # prints: load=KEY evict=K1,K2 reason=...
#   sampler_flags KEY             # --temp etc. from knobs; empty if unset
#   tools_flags KEY [BIND]        # read-only --tools for text/coding on loopback; else empty
#   launch_flags KEY              # sampler_flags plus tools_flags (loopback). Used by write_serve.
#   fw_text_port / fw_vision_port NAME / fw_audio_port NAME / fw_port_reserved PORT
#   mib_of BYTES / url_is_loopback URL / stack_install_order

_MT_HERE=$(CDPATH='' cd -- "$(dirname -- "${MODEL_TIER_SH:-$0}")" && pwd)
if [ ! -f "$_MT_HERE/models.tsv" ]; then
  for _mt_c in "${MODEL_TIER_DIR:-}" "${FW_TIER_DIR:-}" "$_MT_HERE"; do
    [ -n "$_mt_c" ] && [ -f "$_mt_c/models.tsv" ] && _MT_HERE=$_mt_c && break
  done
fi
MODEL_CATALOG=${MODEL_CATALOG:-$_MT_HERE/models.tsv}

model_catalog() { echo "$MODEL_CATALOG"; }

# 1 key 2 role 3 class 4 file 5 sha256 6 bytes 7 url 8 license 9 license_url
# 10 ram_est_mib 11 ctx 12 mmproj_file 13 mmproj_sha256 14 mmproj_bytes 15 mmproj_url
# 16 text_default 17 temperature 18 top_p 19 top_k 20 min_p 21 repeat_penalty 22 penalty_last_n
# 23 jinja 24 think 25 kv_type 26 reasoning_preserve 27 dry_multiplier 28 dry_allowed_length 29 dry_penalty_last_n
_model_col() {
  case "$1" in
    key) echo 1 ;; role) echo 2 ;; class) echo 3 ;; file) echo 4 ;; sha256) echo 5 ;;
    bytes) echo 6 ;; url) echo 7 ;; license) echo 8 ;; license_url) echo 9 ;;
    ram_est_mib) echo 10 ;; ctx) echo 11 ;; mmproj_file) echo 12 ;;
    mmproj_sha256) echo 13 ;; mmproj_bytes) echo 14 ;; mmproj_url) echo 15 ;;
    text_default) echo 16 ;; temperature) echo 17 ;; top_p) echo 18 ;;
    top_k) echo 19 ;; min_p) echo 20 ;; repeat_penalty) echo 21 ;;
    penalty_last_n) echo 22 ;; jinja) echo 23 ;; think) echo 24 ;;
    kv_type) echo 25 ;; reasoning_preserve) echo 26 ;; dry_multiplier) echo 27 ;;
    dry_allowed_length) echo 28 ;; dry_penalty_last_n) echo 29 ;; *) return 1 ;;
  esac
}

model_field() {
  _c=$(_model_col "$2") || return 1
  awk -F'\t' -v k="$1" -v c="$_c" '
    /^#/ || NF<4 {next}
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
model_class() { model_field "$1" class; }

model_keys() {
  # model_keys [primary|sidecar] — all keys, or one class
  awk -F'\t' -v c="${1:-}" '
    /^#/ || NF<4 {next}
    c=="" || $3==c { print $1 }
  ' "$MODEL_CATALOG"
}

model_has_file() {
  _f=$(model_field "$1" file) || return 1
  [ -n "$_f" ]
}

default_text_key() {
  [ -n "${FW_TEXT_KEY:-}" ] && { echo "$FW_TEXT_KEY"; return; }
  awk -F'\t' '
    /^#/ || NF<16 {next}
    $16=="yes" && $2=="text" { print $1; found=1; exit }
    END { if (!found) print "minicpm5" }
  ' "$MODEL_CATALOG"
}

mem_avail_mib() {
  if [ -n "${FW_MEM_AVAIL_MIB:-}" ]; then echo "$FW_MEM_AVAIL_MIB"; return; fi
  awk '/^MemAvailable:/{printf "%d", $2/1024; f=1} END{if(!f) print ""}' /proc/meminfo 2>/dev/null
}

stack_headroom_mib() { echo "${FW_STACK_HEADROOM_MIB:-512}"; }

# Sidecar budget: the reserved floor (default 256, the sidecar-router slot) or the
# sum of configured sidecar ram_est, whichever is larger. Subtracted first.
sidecar_budget_mib() {
  if [ -n "${FW_SIDECAR_BUDGET_MIB:-}" ]; then echo "$FW_SIDECAR_BUDGET_MIB"; return; fi
  awk -F'\t' '
    /^#/ || NF<10 {next}
    $3=="sidecar" { s+=($10+0); n++ }
    END {
      floor=256
      if (s<floor) s=floor
      printf "%d", s
    }
  ' "$MODEL_CATALOG"
}

primary_budget_mib() {
  _av=${1:-$(mem_avail_mib)}
  _h=$(stack_headroom_mib)
  _s=$(sidecar_budget_mib)
  if [ -z "$_av" ]; then echo 0; return; fi
  awk -v a="$_av" -v h="$_h" -v s="$_s" 'BEGIN{ v=a-h-s; if (v<0) v=0; printf "%d", v }'
}

# How many of (default text, vl, audio) fit in the primary budget, in that order.
# LFM3 text is not preloaded (explicit ask only).
_primary_order() {
  echo "$(default_text_key) lfm3vl lfm3audio"
}

models_max() {
  # Default text always counts as 1 (it is started even if slightly over the
  # comfortable primary budget). Companions only if they fully fit after it.
  _bud=$(primary_budget_mib "${1:-}")
  _n=1
  _t=$(default_text_key)
  _tr=$(model_ram_est_mib "$_t")
  _left=$((_bud-_tr))
  [ "$_left" -lt 0 ] && _left=0
  for _k in $(_primary_order); do
    [ "$_k" = "$_t" ] && continue
    _r=$(model_ram_est_mib "$_k") || continue
    [ "$_left" -ge "$_r" ] || break
    _left=$((_left-_r))
    _n=$((_n+1))
  done
  echo "$_n"
}

preload_primaries() {
  if [ -n "${FW_PRELOAD:-}" ]; then echo "$FW_PRELOAD"; return; fi
  case "${FW_TIER:-}" in
    minicpm5|lfm3) echo "$(default_text_key)"; return ;;
    lfm3-vl|minicpm5+vl)
      echo "$(default_text_key) lfm3vl"; return ;;
    full|minicpm5+vl+audio) ;; # fall through to budget
  esac
  _t=$(default_text_key)
  _bud=$(primary_budget_mib "${1:-}")
  _tr=$(model_ram_est_mib "$_t")
  _left=$((_bud-_tr))
  [ "$_left" -lt 0 ] && _left=0
  _out=$_t
  for _k in $(_primary_order); do
    [ "$_k" = "$_t" ] && continue
    _r=$(model_ram_est_mib "$_k") || continue
    [ "$_left" -ge "$_r" ] || break
    _left=$((_left-_r))
    _out="$_out $_k"
  done
  echo "$_out"
}

# swap_plan REQUEST LOADED AVAIL
# REQUEST is a model key (minicpm5, lfm3, lfm3vl, lfm3audio).
# LOADED is comma- or space-separated currently loaded PRIMARY keys (LRU: oldest first).
# Sidecars are not passed in and are never evicted here.
# Prints: load=KEY evict=A,B reason=...
swap_plan() {
  _req=$1
  _loaded=${2:-}
  _av=${3:-$(mem_avail_mib)}
  _cls=$(model_class "$_req") || { echo "load= evict= reason=unknown-key"; return 1; }
  if [ "$_cls" = sidecar ]; then
    printf 'load=%s evict= reason=sidecar-always-resident\n' "$_req"
    return 0
  fi
  # already loaded?
  case " $_loaded " in *" $_req "*|*"${_req},"*)
    printf 'load=%s evict= reason=already-resident\n' "$_req"
    return 0
    ;;
  esac
  _need=$(model_ram_est_mib "$_req")
  _bud=$(primary_budget_mib "$_av")
  _used=0
  _list=""
  if [ -z "$_loaded" ] && [ "$_req" = "$(default_text_key)" ]; then
    printf 'load=%s evict= reason=default-text (started even if tight; sidecar budget %s, headroom %s reserved first)\n'       "$_req" "$(sidecar_budget_mib)" "$(stack_headroom_mib)"
    return 0
  fi
  # normalize loaded to spaces, primaries only
  for _k in $(printf '%s' "$_loaded" | tr ',;' '  '); do
    [ -n "$_k" ] || continue
    [ "$(model_class "$_k")" = primary ] || continue
    _list="$_list $_k"
    _r=$(model_ram_est_mib "$_k")
    _used=$((_used+_r))
  done
  _free=$((_bud-_used))
  [ "$_free" -lt 0 ] && _free=0
  _evict=""
  if [ "$_free" -ge "$_need" ]; then
    printf 'load=%s evict= reason=fits-beside-residents (primary budget %s MiB, used %s, need %s)\n' \
      "$_req" "$_bud" "$_used" "$_need"
    return 0
  fi
  # Evict LRU primaries (oldest first) until the request fits. Never evict sidecars
  # (they are not in _list). Do not evict the request itself.
  _keep=$_list
  _used2=$_used
  for _k in $_list; do
    [ "$_used2" -le $((_bud-_need)) ] && break
    [ "$_k" = "$_req" ] && continue
    _r=$(model_ram_est_mib "$_k")
    _evict="$_evict $_k"
    _used2=$((_used2-_r))
  done
  _evict=$(echo "$_evict" | sed 's/^ *//;s/ /,/g')
  if [ "$_used2" -le $((_bud-_need)) ]; then
    printf 'load=%s evict=%s reason=lru-evict-to-fit (primary budget %s MiB, need %s; llama.cpp --models-max / LRU)\n' \
      "$_req" "$_evict" "$_bud" "$_need"
    return 0
  fi
  printf 'load= evict=%s reason=cannot-fit (primary budget %s MiB, need %s)\n' "$_evict" "$_bud" "$_need"
  return 1
}

sampler_flags() {
  # Emit llama-server flags from models.tsv. Never adds --reasoning-budget.
  # Server-side values must win. swarm-pull does not send a sampler override.
  _out=""
  _j=$(model_field "$1" jinja)
  case "$_j" in yes|on|true) _out="$_out --jinja" ;; esac
  _t=$(model_field "$1" temperature) && [ -n "$_t" ] && _out="$_out --temp $_t"
  _p=$(model_field "$1" top_p) && [ -n "$_p" ] && _out="$_out --top-p $_p"
  _k=$(model_field "$1" top_k) && [ -n "$_k" ] && _out="$_out --top-k $_k"
  _m=$(model_field "$1" min_p) && [ -n "$_m" ] && _out="$_out --min-p $_m"
  _r=$(model_field "$1" repeat_penalty) && [ -n "$_r" ] && _out="$_out --repeat-penalty $_r"
  _n=$(model_field "$1" penalty_last_n) && [ -n "$_n" ] && _out="$_out --repeat-last-n $_n"
  _d=$(model_field "$1" dry_multiplier)
  if [ -n "$_d" ] && [ "$_d" != 0 ] && [ "$_d" != 0.0 ]; then
    _out="$_out --dry-multiplier $_d"
    _da=$(model_field "$1" dry_allowed_length) && [ -n "$_da" ] && _out="$_out --dry-allowed-length $_da"
    _dn=$(model_field "$1" dry_penalty_last_n) && [ -n "$_dn" ] && _out="$_out --dry-penalty-last-n $_dn"
  fi
  _th=$(model_field "$1" think)
  case "$_th" in on|off) _out="$_out --reasoning $_th" ;; esac
  _rp=$(model_field "$1" reasoning_preserve)
  case "$_rp" in no|off|false) _out="$_out --no-reasoning-preserve" ;; esac
  _kv=$(model_field "$1" kv_type)
  [ -n "$_kv" ] && _out="$_out -ctk $_kv -ctv $_kv"
  echo "$_out" | sed 's/^ *//'
}

# Same names as validate_graph.READ_ONLY_TOOLS. Shell and write tools stay off
# unless a graph node lists them. One token, no spaces, so an unquoted EXTRA splits cleanly.
_FW_READ_ONLY_TOOLS="read_file,file_glob_search,grep_search,get_info"

tools_flags() {
  # tools_flags KEY [BIND]
  # Text/coding catalog rows (role=text: MiniCPM5, LFM3 text, optional lfm25) get the
  # read-only server-tools grant on a loopback bind. The catalog key is the type, so
  # this does not read FAMILIA_NODE_TYPE (an unset type grants nothing on familia-start,
  # which cannot see which model it was given). Vision, audio, router, and any other
  # role get no grant. A non-loopback bind gets no grant.
  _bind=${2:-127.0.0.1}
  case "$_bind" in
    127.0.0.1|localhost|::1) ;;
    *) return 0 ;;
  esac
  _role=$(model_field "$1" role) || return 0
  case "$_role" in
    text) printf '%s\n' "--tools $_FW_READ_ONLY_TOOLS" ;;
  esac
}

launch_flags() {
  # Sampler/think/KV from the catalog, then the read-only tools grant when the role gets one.
  # Both text serve scripts (default MiniCPM5 and the LFM3 swap) call this, so a swap does
  # not drop the grant. Never adds --reasoning-budget.
  _s=$(sampler_flags "$1")
  _t=$(tools_flags "$1")
  printf '%s %s\n' "$_s" "$_t" | sed 's/^ *//;s/  */ /g;s/ *$//'
}

# Ports. Reserved list is familia graph + Termux sshd + green-roomz / bootstrap.
# Polyglos has no ports reserved in familia; still skip any port already bound
# and these well-known ones so a coworker app is not displaced.
fw_port_reserved() {
  case "$1" in
    22|8022|8080|9931|9941|9951|18100|18101|18111|18120|18121|18200|18201|18202|18203|6969) return 0 ;;
    *) return 1 ;;
  esac
}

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

# Install order: default text first, then LFM3 text, VL, audio. Sidecars are not downloaded.
stack_install_order() { echo "$(default_text_key) lfm3 lfm3vl lfm3audio"; }

# Compat wrappers (old drop-tier names). Prefer preload_primaries / swap_plan.
stack_need_mib() {
  # approximate: default text, plus optional companions, plus headroom+sidecar already in budget math
  case "$1" in
    minicpm5) echo $(( $(model_ram_est_mib minicpm5) + $(stack_headroom_mib) + $(sidecar_budget_mib) )) ;;
    lfm3) echo $(( $(model_ram_est_mib lfm3) + $(stack_headroom_mib) + $(sidecar_budget_mib) )) ;;
    *) echo $(( $(model_ram_est_mib minicpm5) + $(stack_headroom_mib) + $(sidecar_budget_mib) )) ;;
  esac
}

stack_label() {
  _p=$(preload_primaries "${1:-}")
  case "$_p" in
    *lfm3audio*) echo minicpm5+vl+audio ;;
    *lfm3vl*) echo minicpm5+vl ;;
    *) echo "$(default_text_key)" ;;
  esac
}
# Compat name used by older snippets/tests.
stack_pick() { stack_label "${1:-}"; }
stack_pick_reason() {
  _av=${1:-$(mem_avail_mib)}
  _lab=${2:-$(stack_label "$_av")}
  printf 'primary budget %s MiB (MemAvailable %s, sidecar reserve %s, headroom %s); models-max %s; preload: %s; default text %s (class primary). Sidecars stay resident and are never evicted by a primary swap.\n'     "$(primary_budget_mib "$_av")" "${_av:--}" "$(sidecar_budget_mib)" "$(stack_headroom_mib)" "$(models_max "$_av")" "$(preload_primaries "$_av")" "$(default_text_key)"
}
stack_roles() { preload_primaries; }
stack_text_key() { default_text_key; }
stack_has_vision() { case " $(preload_primaries) " in *" lfm3vl "*) return 0 ;; *) return 1 ;; esac; }
stack_has_audio() { case " $(preload_primaries) " in *" lfm3audio "*) return 0 ;; *) return 1 ;; esac; }
