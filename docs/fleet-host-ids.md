# Fleet host IDs

Every fleet machine has one canonical **host ID**. Host lists, the registry,
deploy tooling and the fleet dashboard key on it; a hostname, ssh alias or graph
key is only a display label or lookup name.

## Format

    host ID:    <label-slug>-<fp8>                       e.g. note9-7140b66c
    host UUID:  128-bit RFC 4122 UUID (version-4 layout) e.g. 7140b66c-1c5a-4802-9105-604ae9117889

* `d = sha256("familia-hostid-v1|<anchor_type>|<anchor>")`; `host_uuid` is the first
  32 hex of `d` with the version nibble set to 4 and the variant to `10xx`, the same
  shape as systemd's `/etc/machine-id` but printed in RFC 4122 form.
* `fp8` = the first 8 hex of `host_uuid` (= first 8 hex of `d`), so the ID suffix is
  always the UUID prefix.
* `state-uuid` hosts (no readable hardware serial) use a random version-4 UUID as the
  host UUID directly; `fp8` is its first 8 hex.
* `registry/fleet-hosts.yaml` pins one `host_uuid:` line per host. `hostid.py check`
  requires a valid, unique v4 UUID per host whose prefix equals the ID suffix; all
  aliases of a host (ssh aliases, legacy graph keys) resolve to that one entry and UUID.
* The **fingerprint** (`fp8`) is the dedupe key. The label prefix is cosmetic, so
  a rename (phone7 -> galaxy1) still matches the same device.
* The raw anchor never leaves the machine and is never committed; only the
  8-hex hash is printed or stored.

## Anchors

The anchor is read on the device itself, so every transport (USB adb forward,
Wi-Fi, ethernet) reports the same value. IP addresses are never anchors, and MACs
are a last resort only (phones randomize them and USB tethering adds new ones).

| order | anchor_type    | source |
|-------|----------------|--------|
| 1 | android-serial | `getprop ro.serialno` / `ro.boot.serialno` (== adb serial) |
| 2 | soc-serial     | `/sys/devices/soc0/serial_number` (Termux-readable on Snapdragon) |
| 3 | android-id     | `settings get secure android_id` |
| 4 | machine-id     | `/etc/machine-id`, `/var/lib/dbus/machine-id` (Linux; FreeBSD 13+ also writes it) |
| 5 | hostuuid       | FreeBSD `kern.hostuuid`, `/etc/hostid` |
| 6 | platform-uuid  | macOS `IOPlatformUUID` |
| 7 | machine-guid   | Windows `HKLM\SOFTWARE\Microsoft\Cryptography\MachineGuid` |
| 8 | state-uuid     | `$XDG_STATE_HOME/familia/host-uuid`, created only by `hostid.py --init` |
| 9 | mac            | first physical NIC (weak) |
| 10 | hostname      | nothing readable: weak ID from the label (weak) |

Android 16 Termux (the A57s) exposes none of 1-3, so galaxy1 and galaxy2 use a
random v4 UUID stored on the phone (anchor_type `state-uuid`) and pinned in the
registry. Their old weak hostname IDs are kept under `previous_ids` as history only:
`resolve()` ignores them unless asked with `historical=True`.

`hostid.py --init` generates a fresh random UUID on the device itself; it never takes
a value from the (public) registry. It creates the state dir at 0700 (refusing a
symlinked, foreign-owned or group/world-writable one) and the file atomically with
`O_CREAT|O_EXCL|O_NOFOLLOW` at 0600, then fsyncs; any failure is an error, not a
warning. Readers (`hostid.py`, `hostid.sh`, `hostid.ps1`) ignore a `host-uuid` that is
a symlink, not owned by the user, or group/world-writable.

Standard path of the device ID file (one line, the v4 UUID, mode 600):

| platform | path |
|---|---|
| Linux, FreeBSD, macOS | `${XDG_STATE_HOME:-~/.local/state}/familia/host-uuid` |
| Termux (Android) | `/data/data/com.termux/files/home/.local/state/familia/host-uuid` |
| Windows | `%LOCALAPPDATA%\familia\host-uuid` |

galaxy1 and galaxy2 got this file on 2026-11-23 (owner approved; written with a
since-removed `--init-value` flag that copied the registry value), so they report
galaxy1-845f9d5a and galaxy2-bd0351ec themselves.
When an anchor changes, move the entry to the new ID and list the old one under
`previous_ids`. The Grok Bot box gets a new machine-id when it is replaced.

## Label

`--label`, then `$FAMILIA_HOST_LABEL`, then the hostname pin
(`$XDG_STATE_HOME/familia/hostname`, see `scripts/hostname_pin.py`), then
`uname -n`. `localhost` becomes `host`.

## Tools

    sh scripts/fleet/hostid.sh [--label NAME] [--json] [--uuid]   # POSIX: Linux, Termux, FreeBSD, macOS
    python3 scripts/fleet/hostid.py [--label NAME] [--json]
    scripts\fleet\hostid.cmd [-Label NAME] [-Json]          # Windows (hostid.ps1)
    python3 scripts/fleet/hostid.py resolve note9-usb       # -> note9-7140b66c
    python3 scripts/fleet/hostid.py check                   # registry + graph.yaml links

## Registry

`registry/fleet-hosts.yaml` is keyed by host ID. Each entry keeps its label,
anchor type, aliases (ssh aliases, legacy graph keys) and a list of transports,
so one device with a USB and a Wi-Fi login is one entry with two transports.
Addresses and Termux accounts stay in the untracked `hosts.local.yaml` overlay (#104).

`graph.yaml` hosts carry `host_id:`. Legacy keys for the same device (phone7,
phone8) carry `alias_of:` and the same `host_id`; `hostid.py check` fails if two
graph hosts share a host ID without `alias_of`. Renaming the graph keys
themselves is a separate step (pins, overlays and allowlists still use them).

`scripts/swarm/deploy_fleet.py` resolves `--hosts` through the registry and
drops later aliases of a device it already has (note9 + note9-usb deploys once).

## Hostname pin vs registry

The machine-local hostname pin (`$XDG_STATE_HOME/familia/hostname`, one line read by
`scripts/hostname_pin.py`) only says which graph host this machine is; it stays one
line. The per-host UUID lines live in the registry. `tests/test_installers.py` used to
run `host_measure.py --name shalom --force` against the real state dir, which is how
miryam, angel and the box ended up pinned to `shalom`; it now uses a throwaway dir.

## Trust model (identifier, not secret)

* The `familia-hostid-v1` tag is public domain separation, and the hash is plain
  SHA-256, not an HMAC. Host IDs and UUIDs are **identifiers**, not secrets or
  authenticators. Low-entropy anchors (hostname, MAC, 64-bit android-id) can be
  brute-forced from the public prefix, and a `state-uuid` is published verbatim.
* Any host can *claim* any ID. Claims are bound to the registry entry instead:
  `merge_observations()` accepts a claim on an entry anchored by `state-uuid`, `mac`
  or `hostname` only when it arrives over one of that entry's own names / ssh aliases
  (whose host keys are pinned). Otherwise the claim stays a separate entry marked
  `unverified`. Hardware-anchored entries may also be matched across a label change.
* Keying the hash with a local secret was not done: it would change every existing
  ID and needs a migration. If that is wanted later, add a `familia-hostid-v2` tag
  and move old IDs to `previous_ids`.

## Collisions (fp8 is 32 bits)

`fp8` is 32 bits. For n hosts the chance of any collision is about n^2 / 2^33:
about 5e-8 for 20 hosts and 1e-4 for 1000. To keep that from mattering,
`hostid.py check` fails on a duplicate fp8 or a duplicate full `host_uuid` in the
registry (including `previous_ids`), and `merge_observations()` keys on the full
128-bit `host_uuid` when the probe reports it, so a fp8 collision never merges two
devices. A colliding host is given a new anchor (`--init` on anchorless hosts) and
its old ID is recorded.
