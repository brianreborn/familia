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
#   - graph selection: default|fallback (scripts/graph_types.py). LFM3 is default text.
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
# Default text/coding model is LFM3 (text_default=yes) on every tier, small included
# (Brian 2026-12-09). MiniCPM5 is an option, swapped in on an explicit ask
# (FW_TEXT_KEY=minicpm5 or setup.sh --model minicpm5). VL and audio are LFM3 companions loaded on demand. If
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
  # An explicit device tier (setup.sh writes it) picks the tier's text key: LFM3 on every
  # tier (Brian 2026-12-09: LFM3 is the small-tier default too; note9 head-to-head showed
  # MiniCPM5 is not better than LFM3). MiniCPM5 stays selectable (FW_TEXT_KEY, --model minicpm5).
  case "${FW_DEVICE_TIER:-}" in small|medium|large) echo lfm3; return ;; esac
  awk -F'\t' '
    /^#/ || NF<16 {next}
    $16=="yes" && $2=="text" { print $1; found=1; exit }
    END { if (!found) print "lfm3" }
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
    # A draft sidecar is swapped with its text primary, so it is not an always-resident sidecar.
    $3=="sidecar" && $2!="draft" { s+=($10+0); n++ }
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
  echo "$(default_text_key) lfm3chat lfm3vl lfm3omni"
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
  case "$_j" in
    yes|on|true) _out="$_out --jinja" ;;
    no|off|false) _out="$_out --no-jinja" ;;
  esac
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

# Same names and order as validate_graph.DEFAULT_SERVER_TOOLS. One token, no spaces,
# so an unquoted EXTRA splits cleanly. decision/embed/guardian are not catalog roles here.
_FW_SERVER_TOOLS="read_file,file_glob_search,grep_search,exec_shell_command,write_file,edit_file,get_info"

tools_flags() {
  # tools_flags KEY [BIND]
  # Catalog roles text, coder, chat, vision, audio, and omni get the full server-tools grant on a
  # loopback bind. The catalog key is the role, so this does not read FAMILIA_NODE_TYPE.
  # Router and any other role get no grant. A non-loopback bind gets no grant.
  _bind=${2:-127.0.0.1}
  case "$_bind" in
    127.0.0.1|localhost|::1) ;;
    *) return 0 ;;
  esac
  _role=$(model_field "$1" role) || return 0
  case "$_role" in
    text|coder|chat|vision|audio|omni) printf '%s\n' "--tools $_FW_SERVER_TOOLS" ;;
  esac
}

launch_flags() {
  # Sampler/think/KV from the catalog, then the read-only tools grant when the role gets one.
  # Both text serve scripts (default LFM3 and the MiniCPM5 swap) call this, so a swap does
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
fw_chat_port() { echo "${FW_CHAT_PORT:-18115}"; }
fw_omni_port() { fw_audio_port "${1:-}"; }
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

# Install order: default text first, then LFM3 text, DFlash2 draft, VL, Omni.
stack_install_order() { echo "$(default_text_key) lfm3 lfm3coder lfm3chat lfm3dflash2 lfm3vl lfm3omni"; }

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

# ---- device tiers and per-tier profiles (install/lib/model-profiles.tsv) -----------------------
# Device tier: small|medium|large from MemTotal, thresholds shared with
# registry/promoted-models.yaml device_sizes.phone (4096 / 6656 MiB). FW_DEVICE_TIER overrides,
# FW_MEM_TOTAL_MIB overrides the reading (tests).
MODEL_PROFILES=${MODEL_PROFILES:-$(dirname -- "$MODEL_CATALOG")/model-profiles.tsv}

mem_total_mib() {
  if [ -n "${FW_MEM_TOTAL_MIB:-}" ]; then echo "$FW_MEM_TOTAL_MIB"; return; fi
  awk '/^MemTotal:/{printf "%d", $2/1024; f=1} END{if(!f) print ""}' /proc/meminfo 2>/dev/null
}

device_tier() {
  case "${FW_DEVICE_TIER:-}" in small|medium|large) echo "$FW_DEVICE_TIER"; return ;; esac
  _tot=${1:-$(mem_total_mib)}
  [ -n "$_tot" ] || { echo small; return; }
  if [ "$_tot" -lt 4096 ]; then echo small
  elif [ "$_tot" -lt 6656 ]; then echo medium
  else echo large; fi
}

# profile_field TIER KEY COL  (COL: ctx batch ubatch threads think kv_kib_per_token reserve_mib)
profile_field() {
  case "$3" in ctx) _pc=3 ;; batch) _pc=4 ;; ubatch) _pc=5 ;; threads) _pc=6 ;; think) _pc=7 ;;
    kv_kib_per_token) _pc=8 ;; reserve_mib) _pc=9 ;; *) return 1 ;; esac
  [ -f "$MODEL_PROFILES" ] || return 1
  awk -F'\t' -v t="$1" -v k="$2" -v c="$_pc" '
    /^#/ || NF<9 {next}
    $1==t && $2==k { print $c; found=1; exit }
    END { exit found?0:1 }' "$MODEL_PROFILES"
}

has_profile() { profile_field "$1" "$2" ctx >/dev/null 2>&1; }

# Text key the worker serves by default on this tier: LFM3 on small, medium and large
# (review+chat PASS on galaxy2, miryam, surface1; Brian 2026-12-09 for small).
# FW_TEXT_KEY still wins (default_text_key).
tier_text_key() {
  [ -n "${FW_TEXT_KEY:-}" ] && { echo "$FW_TEXT_KEY"; return; }
  echo lfm3
}

# profile_apply TIER KEY FLAGS: rewrite catalog launch flags for the tier. The tier's think
# value replaces any --reasoning in FLAGS; nothing else in FLAGS changes. Never adds
# --reasoning-budget (llama-server 1.1.1 on the phones has no such flag).
profile_apply() {
  _pt=$(profile_field "$1" "$2" think 2>/dev/null || true)
  if [ -z "$_pt" ]; then printf '%s\n' "$3"; return; fi
  printf '%s\n' "$3" | awk -v th="$_pt" '{
    out=""; skip=0
    for (i=1;i<=NF;i++) { if (skip) {skip=0; continue}
      if ($i=="--reasoning") {skip=1; continue}
      out=out (out==""?"":" ") $i }
    if (th=="on"||th=="off") out=out " --reasoning " th
    print out }'
}

# profile_args TIER KEY: -c -b -ub -t for the generated serve script ("" when no profile).
profile_args() {
  has_profile "$1" "$2" || return 0
  printf -- '-c %s -b %s -ub %s -t %s\n' "$(profile_field "$1" "$2" ctx)" \
    "$(profile_field "$1" "$2" batch)" "$(profile_field "$1" "$2" ubatch)" "$(profile_field "$1" "$2" threads)"
}

# profile_need_mib TIER KEY: weights + mmproj + resident f16 KV window + 256 overhead
# (+256 image encode for a key with an mmproj). The server still serves the profile ctx;
# KV beyond the resident window is spilled rather than cutting context.
profile_need_mib() {
  has_profile "$1" "$2" || return 1
  _b=$(model_field "$2" bytes); _mb=$(model_field "$2" mmproj_bytes)
  _ctx=$(profile_field "$1" "$2" ctx); _kv=$(profile_field "$1" "$2" kv_kib_per_token)
  awk -v b="${_b:-0}" -v m="${_mb:-0}" -v c="$_ctx" -v k="$_kv" 'BEGIN{
    if (c > 16384) c = 16384
    n=int((b+m+1048575)/1048576) + int((c*k+1023)/1024) + 256; if (m+0>0) n+=256; printf "%d", n }'
}

# Phone budget for one tier: MemTotal minus the tier reserve (graph reserve_ram_mib) minus the
# sidecar budget. Android reclaims cached apps (lmkd), so MemAvailable alone under-reads it;
# the live floor below still refuses a start on a starved phone.
phone_budget_mib() {
  _tier=${1:-$(device_tier)}
  _tot=${2:-$(mem_total_mib)}
  _res=$(profile_field "$_tier" lfm3 reserve_mib 2>/dev/null || echo 5120)
  awk -v t="${_tot:-0}" -v r="$_res" -v s="$(sidecar_budget_mib)" 'BEGIN{v=t-r-s; if(v<0)v=0; printf "%d", v}'
}

# vision_switch_check [AVAIL_MIB] [RESIDENT_KEYS]
# Text and vision use separate ports (fw_text_port / fw_vision_port), so the switch is:
# stop the resident text primary, start lfm3vl on the vision port. Prints one line
#   vision-switch: ok|refuse tier=T need=N budget=B resident=R stop=K1,K2 live=L reason=...
# and returns 1 on refuse. Refuses when: the tier has no vision profile (small); the vision
# need does not fit the tier budget after stopping the text primaries; or MemAvailable plus
# what the stop frees is under FW_VISION_MIN_AVAIL_MIB (default 1024).
vision_switch_check() {
  _av=${1:-$(mem_avail_mib)}
  _res=$(printf '%s' "${2:-}" | tr ',;' '  ')
  _tier=$(device_tier)
  if ! has_profile "$_tier" lfm3vl; then
    printf 'vision-switch: refuse tier=%s need=- budget=- resident=%s stop= live=%s reason=no-vision-profile-on-%s\n' \
      "$_tier" "$(echo $_res | tr ' ' ',')" "${_av:--}" "$_tier"
    return 1
  fi
  _need=$(profile_need_mib "$_tier" lfm3vl)
  _bud=$(phone_budget_mib "$_tier")
  _stop=""; _freed=0; _kept=0
  for _k in $_res; do
    case "$_k" in lfm3vl) continue ;; esac
    [ "$(model_class "$_k" 2>/dev/null)" = primary ] || continue
    _r=$(profile_need_mib "$_tier" "$_k" 2>/dev/null || model_ram_est_mib "$_k")
    case "$(model_field "$_k" role)" in
      text) _stop="$_stop,$_k"; _freed=$((_freed+_r)) ;;
      *) _kept=$((_kept+_r)) ;;
    esac
  done
  _stop=${_stop#,}
  _live=$(( ${_av:-0} + _freed ))
  _floor=${FW_VISION_MIN_AVAIL_MIB:-1024}
  _why=fits-after-stopping-text
  _ok=1
  if [ $((_need + _kept)) -gt "$_bud" ]; then _ok=0; _why=over-tier-budget
  elif [ "$_live" -lt "$_floor" ]; then _ok=0; _why=live-memory-under-floor-$_floor
  fi
  [ -z "$_stop" ] && [ "$_ok" = 1 ] && _why=fits
  if [ "$_ok" = 1 ]; then _v=ok; else _v=refuse; fi
  printf 'vision-switch: %s tier=%s need=%s budget=%s resident=%s stop=%s live=%s reason=%s\n' \
    "$_v" "$_tier" "$_need" "$_bud" "$(echo $_res | tr ' ' ',')" "$_stop" "$_live" "$_why"
  [ "$_ok" = 1 ]
}
