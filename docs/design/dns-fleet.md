# Fleet DNS (advisory)

Familia routing (graph, overlay, `graph_router`, `loopback.py`) uses **literal IPs**—not `getaddrinfo`. DNS is for **other apps** (curl, mail, krb5 SRV, LDAP URLs) and human convenience.

Default internal suffix: **`familia`** (`host.familia`, …). Override with overlay `dns.zone` in `hosts.local.yaml` (see `hosts.local.yaml.example`).

## Roles

| Role | Where | How |
|------|--------|-----|
| **Authoritative** | Hub host(s) | **NSD** on hub LAN IP `:53`; zone from `emit_dns_zone.py` |
| **Linux clients** | systemd-resolved hosts | `Domains=~familia` → hub NSD; `FallbackDNS` → router |
| **FreeBSD clients** | local-unbound hosts | **forward-zone** in `/var/unbound/conf.d/familia.conf` → hub; `nameserver 127.0.0.1` **first** |
| **Hub firewall** | hub | LAN → hub `:53` if host firewall blocks it (`dns-hub-firewall.sh`) |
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
python3 scripts/emit_dns_zone.py --graph graph.yaml unbound-stub
```

Global flags (`--graph`, …) may appear before or after the subcommand.

## Root install scripts (review, then `sudo sh …`)

| Script | Purpose |
|--------|---------|
| **`install/lib/dns-hub-root.sh`** | Hub: NSD on `dns.authoritative_addr` + **systemd-resolved** |
| **`install/lib/dns-client-unbound.sh`** | Client: **FreeBSD local-unbound** forward-zone → hub |
| **`install/lib/dns-hub-firewall.sh`** | Hub: open LAN → hub `:53` (UFW/iptables) |
| **`install/lib/dns-hub-local.sh`** | Hub: `nsd-familia.sh` + `resolved-familia.sh` (incremental) |
| **`install/lib/dns-hub-local-apply-generated.sh`** | Apply pre-generated `generated/dns-install/*` |
| **`install/lib/dns-client-firewall-check.sh`** | Client: PF/sysctl + drill checks to hub |

Templates: `config/dns/*.template`. Emitter: `scripts/emit_dns_zone.py`.

## Practical default

- **Automation (IRC, SSH, router):** keep **`hosts.local.yaml` `addr` / `addrs`** (#104).
- **Name resolution for apps:** register per host (this doc); hub NSD from overlay `dns.authoritative_addr`.

## Out of scope

Open recursion on the hub, DNSSEC as a trust anchor for the graph, dynamic UPDATE / GSS-TSIG in-tree (use BIND on a DC path if required), or hostname routing inside `graph_router`.