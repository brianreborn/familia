<#
.SYNOPSIS
  Background free-download of first-try CPU models (protomodel / safe-build).
.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts\windows\prefetch-first-models.ps1 -Background
#>
[CmdletBinding()]
param(
  [switch]$Background,
  [switch]$DryRun,
  [switch]$Status
)
$ErrorActionPreference = 'Continue'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$cache = Join-Path $root '.cache'
$log = Join-Path $cache 'prefetch-first-models.log'
$pidf = Join-Path $cache 'prefetch-first-models.pid'
function Say([string]$m) { Write-Host "prefetch: $m" }
if (-not (Test-Path $cache)) { New-Item -ItemType Directory -Force $cache | Out-Null }

if ($Status) {
  if ((Test-Path $pidf)) {
    $p = Get-Content $pidf -ErrorAction SilentlyContinue
    Say "last-pid=$p log=$log"
  } else { Say "IDLE log=$log" }
  if (Test-Path $log) { Get-Content $log -Tail 3 | ForEach-Object { Write-Host "  $_" } }
  exit 0
}

$sh = Join-Path $root 'scripts\prefetch-first-models.sh'
# Prefer bash when present (Git Bash / WSL); else call python add_model directly via the sh logic with bash -lc
$bash = Get-Command bash -ErrorAction SilentlyContinue
if ($Background) {
  if ($DryRun) { Say "[dry-run] would Start-Job → $log"; exit 0 }
  Say "background → $log"
  $job = Start-Job -ScriptBlock {
    param($root, $log, $pidf, $bashPath, $sh)
    Set-Content -Path $pidf -Value $PID
    try {
      if ($bashPath) {
        & $bashPath $sh *>> $log
      } else {
        # Inline fallback without bash: small LFM3 install fetches
        $py = Get-Command python -ErrorAction SilentlyContinue
        if (-not $py) { $py = Get-Command python3 -ErrorAction SilentlyContinue }
        if (-not $py) { Add-Content $log 'prefetch: no python; skip'; return }
        $env:FAMILIA_ACCEPT_LICENSES = 'yes'
        $models = @(
          @{ Spec = 'AtomicChat/LFM3-1.7B-Uncensored-GGUF@8851ef23eecf16f8d1bae46408cccd4249284bad'; File = 'LFM3-1.7B-Uncensored-AD-Q4_K_M.gguf'; Role = 'coder' },
          @{ Spec = 'LiquidAI/LFM3-1.7B-DFlash2-GGUF@d061c25fbbc1c516a1e0ff077e0195bf860d2277'; File = 'LFM3-1.7B-DFlash2-Q4_K_M.gguf'; Role = 'draft' },
          @{ Spec = 'LiquidAI/LFM3-VL-2B-GGUF@017b19da2dcffadb41d67745941f3d785f0d162f'; File = 'LFM3-VL-2B-Q4_K_M.gguf'; Role = 'vision' },
          @{ Spec = 'LiquidAI/LFM3-Omni-2B-GGUF@5e850dad8e109c728e99d24660fed65bb3c2c362'; File = 'LFM3-Omni-2B-Q4_K_M.gguf'; Role = 'omni' }
        )
        foreach ($m in $models) {
          Add-Content $log "prefetch: ORDNANCE $($m.Spec)"
          & $py.Source (Join-Path $root 'scripts\add_model.py') --fetch $m.Spec --file $m.File --role $m.Role --yes *>> $log
        }
        Add-Content $log "prefetch: done"
      }
    } finally {
      Remove-Item $pidf -ErrorAction SilentlyContinue
    }
  } -ArgumentList $root, $log, $pidf, $(if ($bash) { $bash.Source } else { $null }), $sh
  Say "Start-Job id=$($job.Id) log=$log"
  exit 0
}

if ($DryRun) {
  if ($bash) { & $bash.Source $sh --dry-run } else { Say '[dry-run] would fetch LFM3-1.7B, LFM3 DFlash2, LFM3-VL and LFM3-Omni via add_model.py' }
  exit 0
}
if ($bash) { & $bash.Source $sh } else {
  Say 'no bash; use -Background (python fallback) or install Git Bash'
  exit 1
}
