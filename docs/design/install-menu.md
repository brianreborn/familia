# Install script and menu redesign

This is the plan for folding the sprint's side paths into the installers the
menu already calls. Issue #849 is the one-shot graph installer. Issue #847 is
the memory tier table. Issue #203 is the phone worker.

## The current mess

Several installers each do part of the job, and the menu adds another layer
that can stop halfway.

* `install.sh` clones a checkout, syncs pins, and starts. It does not pick a
  model, write launch parameters, or build a graph node.
* `install/linux/install.sh`, `install/termux/install.sh`,
  `install/windows/install.ps1`, and `install/freebsd/install-familia.sh` are
  older one-click installers. Each has its own prefix, its own launcher
  heredoc, and its own idea of when to stop.
* `install/unix/install.sh` is a second unified installer. Its dry-run returns
  before the work. Its prefix is not the same as the Linux one-click prefix.
* `scripts/setup_goals.sh` (menu key `setup.first-time`) is a third path. It
  asks whether to install and whether to put the command on `PATH`, and it
  is allowed to skip either one. That is the partial auto-configuration: the
  goal ends without a finished install.
* `scripts/configure.sh --interactive` and `scripts/model_pick.py menu` are
  the same kind of stop: they change a setting or preview a graph and do not
  download a model or write launch parameters.
* The Android cockpit stores a tier called `auto`. Empty means "guess a tiny
  context table from RAM" and does not write the graph or the server flags.
* `install/lib/host-name.sh` and `install/lib/model-tier.sh` already exist.
  The phone worker uses them. The desktop installers only use the host-name
  helper, and only as a label.
* `install/termux/bootstrap.sh` downloads the tree and execs
  `install/termux/worker/setup.sh`. The menu lists that worker as internal,
  so the phone path never shows up next to Install.
* Official families from #847 (small LFM, medium GPT, large Nemotron) are not
  what the installers write. The phone catalog is a separate swap pool
  (primary vs sidecar).
* MoE cache flags (`-cmoe`, `--moe-cache-mib`, `-lm`) are not written anywhere
  in the install path.
* `--tools` persistence lives inside each generated launcher. There is no
  single function for the Android tool-call fix to land in.
* `scripts/windows/start.bat` rejects every argument. Bind, listener, and key
  file can only be set with environment variables.

## New structure

One library does the graph step. Every installer calls it once. The menu
only starts those same scripts.

`install/lib/oneshot.py` is the step:

1. Read memory. `FAMILIA_RAM_MIB` wins when set (tests). Otherwise
   available memory, else total memory minus the existing reserve policy.
   If memory cannot be read, stop. An unmeasured machine gets no tier.
2. Read the backend. `FAMILIA_BACKEND` wins when set. Otherwise a CUDA
   probe, else Metal on macOS, else CPU. The legacy GPU class recorded as
   `cuda-sm11-ptx` stays on CPU parameters (no GGUF offload onto that class).
   The host name is not an input.
3. Propose the largest official tier that fits.
   * small: official LFM3 1.7B Q4 class, primary, context floor 65536.
     The local registry does not yet have the official file row, so the
     sha256 stays empty and nothing is downloaded for small.
   * medium: the GPT-oss 20B MXFP4 row already in the model registry,
     primary, context floor 65536. Bytes and sha256 are read from that row.
   * large: Nemotron 30B, or the 4B alternative when 30B does not fit.
     Neither row is in the local registry, so large is not proposed and a
     typed `large` is refused. No invented hashes.
4. Print the proposal. Ask once, on the terminal: `yes` accepts it, or the
   operator types `small`, `medium`, or `large` when that tier fits.
5. Write three files under the config directory (`tier.conf`, `llama.args`,
   `graph-node.yaml`). `llama.args` is one token per line. The main model is
   `class=primary`. A sidecar router keeps a separate reserved budget and is
   not part of the primary swap pool. GPU backends also get `-cmoe q8_0`,
   `--moe-cache-mib` (at least 256, at most 2048, otherwise one eighth of
   the memory reading), and `-lm none`.
6. When the chosen tier has an https URL and a sha256, download to a partial
   file, check the sha256, then rename. Nothing is piped into a shell.

`install/lib/oneshot.sh` is the POSIX entry. It exports
`HERMES_ACCEPT_LICENSES` defaulting to `1`, then execs the Python step.
It accepts `--dry-run`, `--out`, and `--help`. It does not accept a flag
that skips the confirm.

`install/lib/tools-hook.sh` is the function
`familia_android_tools_hook`. Generated launchers source it when the file
is present. The body returns without adding flags. The Android tool-call
fix belongs in that function. Existing `--tools` persistence in the
launchers stays as it is.

Generated launchers append `llama.args` after their default context flag so
the confirmed parameters override the old default.

Phone worker `setup.sh` calls the same one-shot script. The one-liner
`install/termux/bootstrap.sh` still downloads to a file and then execs
`setup.sh`, so the phone path and the menu path are the same script.

The cockpit tier row no longer offers `auto`. Choosing that row runs
`install/lib/oneshot.sh`. A saved `auto` value is read as unset. The
on-phone RAM gate still uses its existing floor so a phone is not greyed
out just because the cockpit tier field is empty. That floor is not the
model selector.

`scripts/setup_goals.sh first-time` no longer asks "install?" or "PATH?"
and no longer skips. It execs the platform installer (FreeBSD script on
FreeBSD, otherwise `install/unix/install.sh`, otherwise the Linux or
Termux script). `--dry-run` prints that one command and the phase list.
`--yes` is forwarded and still means license acknowledgement, not "skip
the tier confirm". The Windows goal script calls `install.ps1` the same way.

Menu keys:

* `setup.first-time` still runs `scripts/setup_goals.sh first-time`.
* `setup.settings` and `models.pick` run `install/lib/oneshot.sh`
  (Windows: `install/lib/oneshot.py run`). `model_pick.py` stays callable
  and is listed as internal.
* `setup.termux-worker` runs `install/termux/worker/setup.sh`.

## Entry-point compatibility

Old commands stay. Flags keep their meaning. Prefixes stay on the script
that already owned them. This table is the contract the tests check.

| Entry | Still invoked as | Prefix (unchanged) | What this change adds |
|---|---|---|---|
| `install.sh` | `sh install.sh [--dry-run] [--yes] [--no-start] [--no-path] [--branch] [--channel] [--stable-days] [--auto-deps] [--accept-unknown]` | checkout under the home directory | one-shot step before start |
| `install/unix/install.sh` | same flag set as its header, including `--prefix`, `--uninstall`, `--purge`, `--name`, `--build`, `--no-runtime`, `--no-pgo`, `--no-hermes`, `--systemd`, `--no-wakelock`, `--sshd`, `--force-host`, `--allow-root` | versioned directory named in that script | one-shot step after host measure |
| `install/linux/install.sh` | `--dry-run`, `--uninstall`, `--purge`, `--name`, `--build`, `--no-runtime`, `--systemd`, `--branch`, `--force-host`, `--yes`, `--accept-unknown`, `--allow-root`, `--no-path`, `--channel`, `--stable-days` | `~/.local/share/familia` | one-shot step; launcher reads `llama.args` |
| `install/termux/install.sh` | the flags in its header, including `--no-wakelock` and `--sshd` | `~/familia` | one-shot step; launcher reads `llama.args` |
| `install/termux/bootstrap.sh` | download to a file, then `sh ./bootstrap.sh` | worker directory under the home directory | unchanged wrapper; setup calls the one-shot |
| `install/freebsd/install-familia.sh` | `--prefix`, `--auto-deps`, `--yes`, `--dry-run`, `--uninstall` | `~/.local/share/familia` | one-shot step; launcher reads `llama.args` |
| `install/windows/install.ps1` | `-DryRun`, `-Uninstall`, `-Purge`, `-Prefix`, `-Name`, `-Build`, `-NoRuntime`, `-ForceHost`, `-LogonTask`, `-Yes`, `-AcceptUnknown`, `-NoPath` | per-user data directory | one-shot step |
| `install/windows/install.bat` | double-click wrapper | same as the PowerShell installer | unchanged |
| `scripts/windows/start.bat` | env vars as before, plus `--host`, `--port`, `--api-key-file`, `--api-key` | n/a | those four overrides; any other argument still exits 2 |
| `start.sh` | `sh start.sh` | n/a | unchanged |
| `familia-menu.sh` | `--list`, `--run KEY`, `--dry-run`, `--pipe` | n/a | keys above call the scripts, no extra logic |
| `scripts/setup_goals.sh` | `first-time`, `sync-pins`, `remove-path`, `--dry-run`, `--yes` | n/a | `first-time` execs the installer |
| `scripts/model_pick.py` | `list`, `pick`, `menu`, `export` | n/a | still callable; not a menu item |
| `scripts/configure.sh` | with or without `--interactive` | n/a | still callable; menu settings key runs the one-shot |

`--yes` / `-Yes` still acknowledges licenses and, where it already did, the
root attestation. It does not skip the tier prompt. There is no new
environment variable that skips that prompt. `HERMES_ACCEPT_LICENSES`
defaults to `1` when unset.

## Migration

1. Land the library and its tests with no installer call sites.
2. Point each installer, the phone worker, the cockpit tier row, and the
   menu keys at that library. Launchers gain the args-file append and the
   tools hook in the same change.
3. Accept `--host`, `--port`, `--api-key`, and `--api-key-file` on
   `start.bat`. Unknown arguments still fail.
4. Tests cover the compatibility table (help text, unknown flags, prefix
   lines, menu commands) and a one-pass run: a terminal answers `yes`, the
   three files appear, a GPU backend adds the MoE flags, and `no` writes
   nothing.

Re-running an installer is still safe. The one-shot overwrites its three
files and does not delete models. A download with a bad sha256 deletes the
partial file and leaves the tier files in place so the error is visible.

## Open questions

* Headless installs. #849 asked for `--yes` to skip every confirm. The
  binding decision is one real terminal prompt and no hidden bypass. Those
  disagree for a machine with no terminal.
* Official small-tier sha256. It is not in the registry (the catalog row is
  an unofficial fork). Small is selected and written, and not downloaded,
  until an official row exists.
* Large tier bytes are not in the registry, so large cannot be proposed
  without inventing a size.
* The cockpit RAM floor is still a separate formula from the one-shot tier.
  It only decides whether the on-phone row is greyed out.
* The phone worker still asks its own questions after the tier confirm
  (packages, model files). Whether those should collapse into the single
  confirm is open.
* MoE flag spelling (`-cmoe q8_0`, cache size, `-lm none`) needs a check
  against the pinned llama.cpp build before it is treated as measured.
* Menu install on desktop still goes through `setup.first-time` into
  `install/unix/install.sh` on non-FreeBSD. The Linux one-click script keeps
  its own prefix when invoked directly. Whether the menu should call the
  Linux script instead is open.
