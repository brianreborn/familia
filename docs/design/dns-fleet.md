# Fleet DNS (advisory)

Familia routing (graph, overlay, `graph_router`, `loopback.py`) uses **literal IPs**—not `getaddrinfo`. DNS is for **other apps** (curl, mail, krb5 SRV, LDAP URLs) and human convenience.

Default internal suffix: **`familia`** (`miryam.familia`, …). Override with overlay `dns.zone` in `hosts.local.yaml` (see `hosts.local.yaml.example`).

## Roles

| Role | Where | How |
|------|--------|-----|
| **Authoritative** | Hub(s), e.g. miryam | **NSD** on hub LAN IP `:53` only; zone from `emit_dns_zone.py` |
| **Linux clients** | desktops, miryam non-authoritative use | **systemd-resolved** `Domains=~familia` → hub NSD; `FallbackDNS` → router |
| **FreeBSD clients** | angel | **local-unbound** forward-zone in `/var/unbound/conf.d/familia.conf` → hub NSD; **`nameserver 127.0.0.1` first** in `/etc/resolv.conf` |
| **Hub firewall** | miryam | LAN clients need UDP/TCP **53** to hub IP (`install/lib/dns-hub-firewall-miryam.sh`) |
| **Phones / split-DNS-poor** | Termux, DHCP | optional full **Unbound** on 127.0.0.1 or static krb5 literals |

Never point the **only** system nameserver at NSD without a recursive/stub path—public DNS breaks.

## `familia dns` commands

| Command | What |
|---------|------|
| **`familia dns status`** | Zone suffix, hub IP, paths, example queries |
| **`familia dns apply`** | Write bundle under `~/.config/familia/dns/` |
| **`familia dns emit`** | Print zone file |
| **`familia dns nsd`** / **`familia dns hub-local`** | Hub: NSD (+ resolved on same host) |
| **`familia dns resolved`** | Linux: systemd-resolved drop-in only |

Lower level:

```sh
python3 scripts/emit_dns_zone.py --graph graph.yaml status
python3 scripts/emit_dns_zone.py --graph graph.yaml unbound-stub   # FreeBSD stub fragment
```

Global flags (`--graph`, …) may appear before or after the subcommand.

## Root install scripts (review, then `sudo sh …`)

| Host | Script |
|------|--------|
| **miryam hub** | `install/lib/miryam-root-dns-hub.sh` — NSD on `dns.authoritative_addr` + resolved |
| **angel client** | `install/lib/angel-root-dns-client.sh` — local-unbound stub → hub |

Templates: `config/dns/*.template`. Emitter: `scripts/emit_dns_zone.py`.

## Practical default

- **Automation (IRC, SSH, router):** keep **`hosts.local.yaml` `addr` / `addrs`** (#104).
- **Name resolution for apps:** register per host (this doc); hub NSD at **192.168.4.29** for `*.familia` once wired.

## Out of scope

Running open recursion on the hub, DNSSEC as a trust anchor for the graph, dynamic UPDATE / GSS-TSIG in-tree (use BIND on a DC path if required), or hostname routing inside `graph_router`.