<#
.SYNOPSIS
  Goal-oriented Set up flows for the familia Windows menu (mirrors scripts/setup_goals.sh).
.DESCRIPTION
  Goals: first-time | sync-pins | remove-path.
  Charm/gum presentation is a later pass — this script is content/structure only.
.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts\windows\setup-goals.ps1 -Goal first-time -WhatIf
.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts\windows\setup-goals.ps1 -Goal sync-pins
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param(
  [Parameter(Mandatory = $true)]
  [ValidateSet('first-time', 'sync-pins', 'remove-path')]
  [string]$Goal,
  [switch]$Yes,
  [switch]$DryRun
)
$ErrorActionPreference = 'Stop'
if ($DryRun) { $WhatIfPreference = $true }
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
Set-Location $root
function Say([string]$m) { Write-Host "familia-setup: $m" }
function ConfirmAsk([string]$q) {
  if ($Yes) { return $true }
  if (-not [Environment]::UserInteractive) { return $false }
  $a = Read-Host "$q [y/N]"
  return ($a -eq 'y' -or $a -eq 'Y' -or $a -eq 'yes' -or $a -eq 'YES')
}
function RunStep([string]$label, [scriptblock]$block) {
  Say "==> $label"
  if ($WhatIfPreference) { Say "[dry-run] $label"; return }
  & $block
}

switch ($Goal) {
  'first-time' {
    # One pass: this goal runs the Windows installer. It does not ask whether
    # to skip the install. The installer asks the tier confirm itself.
    $install = Join-Path $root 'install\windows\install.ps1'
    Say 'Goal: one-pass install'
    if (-not $env:HERMES_ACCEPT_LICENSES) { $env:HERMES_ACCEPT_LICENSES = '1' }
    if ($WhatIfPreference) {
      Say '[dry-run] one-pass: powershell -File install\windows\install.ps1 -DryRun'
      Say '[dry-run] phases: deps licenses hostname tier runtime graph path'
      Say '[dry-run] tier confirm is the one prompt inside the installer'
      break
    }
    if ($Yes) {
      & powershell -NoProfile -ExecutionPolicy Bypass -File $install -Yes
    } else {
      & powershell -NoProfile -ExecutionPolicy Bypass -File $install
    }
    if ($LASTEXITCODE) { throw 'one-pass install failed' }
  }
  'sync-pins' {
    Say 'Goal: sync pinned parts only'
    if ($WhatIfPreference) {
      Say '[dry-run] would ask: preview or apply?'
      Say '[dry-run] preview: python scripts\sync_pins.py --dry-run'
      Say '[dry-run] apply:   python scripts\sync_pins.py'
      break
    }
    $c = Read-Host 'Sync pins: [p]review (no changes), [a]pply, or [q]uit?'
    switch -Regex ($c) {
      '^[pP]' { RunStep 'Preview pin sync' { & python (Join-Path $root 'scripts\sync_pins.py') --dry-run } }
      '^[aA]' { RunStep 'Apply pin sync' { & python (Join-Path $root 'scripts\sync_pins.py') } }
      default { Say 'Cancelled.' }
    }
  }
  'remove-path' {
    Say 'Goal: remove familia from PATH (danger)'
    $cli = Join-Path $root 'scripts\windows\install-cli.ps1'
    if ($WhatIfPreference) {
      Say '[dry-run] would preview uninstall-cli, then confirm remove'
      break
    }
    RunStep 'Uninstall preview' { & powershell -NoProfile -ExecutionPolicy Bypass -File $cli -Uninstall -WhatIf }
    if (ConfirmAsk 'Remove familia from PATH for real?') {
      RunStep 'Uninstall CLI from PATH' { & powershell -NoProfile -ExecutionPolicy Bypass -File $cli -Uninstall }
    } else { Say 'Cancelled — PATH unchanged.' }
  }
}
