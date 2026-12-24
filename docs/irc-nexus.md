# Nexus chat: IRC (issue #958)

familia can run a small IRC network across your hosts with ircd-hybrid. This first
pass covers IRC; **sendmail crew mail** is owned by the external fleet repo (loose coupling: SSH, IRC, or mail — [fleet-external-integration.md](design/fleet-external-integration.md)). OpenSMTPD in familia itself is not planned; use the fleet MTA there.

Everything runs as your normal user: a per-user install, ports above 1024, no sudo,
no setuid, and no system service. Configuration lives in files, never in environment
variables.

## Who runs what

No fleet host **needs** a dedicated IRC userland client (WeeChat, Irssi, a GUI client,
and similar). Participation is optional everywhere: the graph, pair mode, and coding
loop do not require IRC.

Hosts that **run ircd-hybrid** are the nexus nodes you put in the topology (typically
one or two **hubs**). That is `./familia irc install` and `./familia irc start` on
those machines only, not on every graph host.

Any host that can open **TCP** (and TLS when required) may **use** the nexus when
something on that host speaks IRC to a hub's client port: a small bot, router hook,
agent, or a model with enough reliability for chat-style tool use. Phones and other
Termux nodes are in that bucket (no ircd there); capability is a model/runtime
question, not an extra package role in `graph.yaml`.

## Common path (menu: Tools > Nexus chat (IRC))

```
./familia irc setup      # 3 questions: which hosts, which hub, TLS mode
./familia irc install    # build ircd-hybrid for you (asks you to accept GPL-2.0)
./familia irc start      # run this host's server as you
./familia irc status     # topology and whether it is running
```

The legacy menu has the same rows under "Nexus chat (IRC)" (`./familia menu`).
Setup offers the host names from graph.yaml; a node's address comes from your hosts
overlay (hosts.local.yaml), or loopback when it has none. Nodes that share an
address get the next free ports automatically.

Defaults: network `familia`; self-signed certificates pinned by SHA-256 fingerprint
on every server link; TLS required on client and server ports; channels `#familia`
and `#pair`; operator `familia-op`; bots `writer` and `reviewer`. Hubs link to each
other; every leaf links to every hub (no single point of failure with two hubs).

## Advanced

`./familia irc advanced` is a menu for everything else: network name, install
prefix, TLS mode (`self-signed` or `local-ca`), client and link TLS (required or
optional), channels, operator name, bot nicks, the pair transcript channel, and per
node: role, client port, link port, address and uplinks. The same keys work from
the command line:

```
./familia irc set tls.mode local-ca
./familia irc set nodes.NODE.link_port 17000
./familia irc set nodes.NODE.uplinks HUB1,HUB2
./familia irc certs --renew
./familia irc conf --node NODE      # write ircd.conf (generated; do not edit)
./familia irc service               # systemd --user unit, no root
```

## Files

| File | What |
|---|---|
| `~/.config/familia/irc.yaml` | the topology (nodes, links, TLS, channels, identities) |
| `~/.config/familia/irc/tls/` | keys and certificates (dir 0700, keys 0600) |
| `~/.config/familia/irc/secrets.json` | link, operator and bot passwords (0600) |
| `~/.local/state/familia/irc/NODE/` | generated ircd.conf (0600), pid file, logs |
| `~/.local/opt/ircd-hybrid/VERSION/` | the ircd-hybrid install (or `prefix` in irc.yaml) |

Each host makes its own TLS key and certificate (when the host name is one of the
nodes; otherwise, for a single-host test, all of them are made locally). Only
certificates are ever sent to other hosts, never keys: `./familia irc certs --sync`
(also run by `setup` and `service`) pushes this node's `.crt` and fetches each peer's
over ssh, so run it on every host once. Passwords (`secrets.json`) and `irc.yaml` are
made on the host where you run setup; copy them to the other nodes over your SSH
nexus, never through chat or a shared temp directory.

## Links between hosts

Nodes that sit on loopback on different hosts are joined by a per-user ssh tunnel, so no
extra port is opened. `./familia irc service` writes it as
`familia-irc-link-PEER.service` next to the ircd unit: a reverse forward (`-R`) on the
side the peer dials into, a local forward (`-L`) on the side that dials. ssh uses the
node name as the host alias; set `./familia irc set nodes.NODE.ssh ALIAS` to change it.
Enable the units with `systemctl --user enable --now`. An existing identical unit is kept.

## Installing ircd-hybrid

`install/lib/ircd-hybrid.sh` follows the same rules as familia's other dependencies:

1. reuse an existing build in the prefix;
2. else use a distro ircd-hybrid 8.2 already on PATH (the prebuilt; it is not the
   pinned version);
3. else download the pinned source (`install/lib/ircd-hybrid.pins`), verify its
   sha256, and build with any make (gmake when present) at low priority. jansson is
   built into the same prefix when the system has no headers for it.

A failed download or checksum stops with an error. Missing build tools stop with a
list of what to install; the script never calls sudo.

```
usage: sh install/lib/ircd-hybrid.sh [--prefix DIR] [--dry-run] [--uninstall] [--where] [--yes]
  --prefix DIR   install somewhere other than ~/.local/opt/ircd-hybrid/VERSION
  --dry-run      say what would happen
  --uninstall    remove this version from the prefix
  --where        print the ircd it would use (exit 1 if none)
  --yes          accept the license non-interactively
  BUILD=1        force a source build
  INSTALL_ACK=yes  accept the license unattended
```

Platforms: Linux tested; FreeBSD and Termux partial tested (same script; Termux
needs `pkg install clang make openssl`). Windows does not run ircd in this pass;
Windows hosts may still connect as IRC participants over TCP/TLS like any other
machine.

## Pair programming hook

`scripts/irc_nexus.py` exposes `pair_transcript()` (CLI: `./familia irc pair-hook
--json`). It returns where the router's pair mode should post the writer/reviewer
transcript: the local node's client address and port, TLS, the server certificate
fingerprint, the channel (`#pair`), the two nicks, and the path of the file holding
the bot password (never the password). It returns nothing when IRC is not set up or
`pair.transcript` is false. `--write` stores the endpoint in irc.yaml as
`pair.endpoint`; graph.yaml names it under `chats: pair-transcript` (via irc, the
config path and the channel; host and port stay in the private file). The transcript is optional; the pair loop does not need
IRC to work.

## Not in this pass

Mail (OpenSMTPD), copying `irc.yaml` and `secrets.json` to the other hosts, local-ca
certificates across hosts, and SELinux confinement (#951).
