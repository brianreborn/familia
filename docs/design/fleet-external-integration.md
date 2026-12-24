# External fleet mail and Grok Bot crew (loose coupling)

Familia is the **graph, inference, and nexus transport** tree. The **sendmail-based fleet project** (Grok Bot mail, crew routing, LDAP/AD directory integration) is a **separate, well-developed repository**. It is not vendored or reimplemented here.

This document is the **contract between repos**: shared names and reachability in familia; MTA, Maildir layout, waiters, and enterprise directory logic in the fleet repo.

## What lives where

| Concern | Owner | Familia touchpoints |
|--------|--------|---------------------|
| Host identity (`angel-5021f639`, graph keys) | `registry/fleet-hosts.yaml` + `scripts/fleet/hostid.py` | Tracked registry; overlay never commits raw addrs |
| LAN membership, multi-LAN, PKIX DN helpers | Fleet repo config + `hosts.local.yaml` | `scripts/hosts_overlay.py` (`networks`, `format_dn`, `reach_addr`, OUI hints) |
| SSH peer jobs | Familia `scripts/swarm_jobs.py` | Keys, `swarm_jobs` in overlay; optional future GSSAPI/LDAP via fleet-provided ssh snippets |
| IRC nexus | Familia `scripts/irc_nexus.py` | `~/.config/familia/irc.yaml`; hubs on LAN without SSH tunnels when networks overlap |
| Sendmail / MTA / crew Maildir / LDAP | **External fleet repo** | Overlay pointer only (`fleet_external`) |
| Grok Bot webhook wake (#888) | Thin adapter in familia | `scripts/mailwake/` (waiter semantics aligned with fleet repo; not the MTA) |

Related private tree: **`brianreborn/grok-bot-fleet-crew`** (crew/mail operations on Grok Bot). The sendmail fleet codebase Brian referred to stays authoritative in its own checkout; familia docs do not duplicate its README.

## Shared host names (the glue)

Every transport must resolve the **same graph host key** (`miryam`, `box`, `galaxy1`, …):

1. **Canonical ID** — `registry/fleet-hosts.yaml` `host_id` / `graph_host`.
2. **Connection** — `~/.config/familia/hosts.local.yaml` (`hosts.<name>.addr`, optional `addrs.<network>`, `macs` for OUI).
3. **Networks** — tracked `graph.yaml` `networks:` (DN, stability, members) plus overlay extensions; see overlay helpers in `hosts_overlay.py`.

The fleet repo should treat graph host names as the stable routing key for mail aliases (`box@…`), SSH targets, and IRC nicks—not hostnames that only exist on one side.

## Three communication channels (pick per message)

Nothing forces a single pipe. Agents and crew bots may use any channel the fleet repo and operator allow:

```text
  graph host "miryam"
        │
        ├─ SSH  → familia swarm_jobs / OpenSSH (overlay host_keys or fleet LDAP/GSSAPI)
        ├─ IRC  → familia ircd-hybrid hub (TLS; pair transcript on #pair)
        └─ Mail → fleet repo sendmail + Maildir (familia does not submit mail)
```

**SSH** — job spool, file copy, forced-command receivers (`docs/swarm-job-transport.md`).

**IRC** — human/bot chat, router pair hook (`docs/irc-nexus.md`, `chats.pair-transcript` in `graph.yaml`).

**Mail** — async crew workflows; fleet repo owns routing, aliases, and LMTP/Maildir layout. Familia’s `mailwake` scripts only implement **waiter → signed webhook** behaviour documented in issue #888 so box and repo stay aligned; point `CREW_MAIL_ROOT` / `CREW_HB_DIR` at paths the fleet stack defines.

## Overlay pointer (no secrets)

In `hosts.local.yaml` (gitignored), optionally declare where the fleet repo exposes mail and directory settings on this machine:

```yaml
# Example shape only — keys match what the fleet repo documents.
fleet_external:
  repo: brianreborn/<your-sendmail-fleet-repo>
  mail:
    domain: crew.example.internal
    myname: box
  ldap:
    uri: ldaps://dc.example.internal
    base_dn: DC=example,DC=internal
    # bind/search: fleet repo or sssd; never store passwords here
```

Familia tools may **read** this block to print endpoints; they must not start sendmail or rewrite fleet config.

## LDAP and Kerberos

Directory login (LDAP), realm auth (Kerberos / AD), and PKIX DNs for enterprise TLS belong in the **fleet repo** and OS integrators (sssd, Windows SSPI, OpenSSH GSSAPI).

Familia only supplies:

- LDAP-style **DN formatting** for network and host subjects (`hosts_overlay.format_dn`, `host_subject_dn`) so TLS certs and MeshForge-style labels align.
- **Multi-LAN** reachability so SSH and IRC use the right address when phones share an ephemeral Wi‑Fi Direct network without a hub on that LAN.

Wire LDAP binds, group ACLs, and `authorized_keys` from LDAP in the fleet repo; consume familia’s host keys and overlay addrs for transport.

## MeshForge note

MeshForge (`brianreborn/meshforge`) describes federation partitions and signed graphs. Familia’s overlay + `networks` + DN helpers are the familia-side adapter surface; the fleet sendmail repo remains the source of truth for mail-specific MeshForge `req.yaml` fragments when Brian approves implementation there.

## DNS (advisory)

Familia does not ship a DNS server. Hubs publish **static internal names** with **NSD**; **Unbound is optional on any host** and **strongly recommended** where the OS resolver cannot do split DNS (phones, DHCP-only, many apps needing fleet host names). Windows AD uses **AD DNS** for the realm. See [dns-fleet.md](./dns-fleet.md). Zone data follows the same graph host keys as mail and SSH.

## See also

- `docs/design/dns-fleet.md` — NSD authoritative; optional per-host Unbound; resolver registration
- `docs/hosts-overlay.md` — addrs and privacy (#104)
- `docs/swarm-job-transport.md` — SSH between peers
- `docs/irc-nexus.md` — IRC hubs and participants
- `scripts/mailwake/README.md` — central/per-bot waiter (#888), not MTA
- `DESIGN.md` — transports; user picks the edge