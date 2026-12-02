# SELinux policy bundle pins (public excerpt)

This directory records the pin files for two bundles used with the
per-bot isolation work:

- `0004-v5.2.1-SHA256SUMS` -- policy pin (permissive apply).
- `0003b-v7.1-SHA256SUMS` -- helper/guard pin. This pin was not applied:
  context helpers append an MLS range (`:s0`) on a non-MLS policy
  (three-field contexts). A later revision is expected to omit the range
  when the running context has none.

The `SHA256SUMS` files list a sha256 and a basename only. The raw CIL,
shell scripts, and bundle READMEs are withheld from this public tree:
they contain per-role account names, home `filecon` paths, loopback
addresses, port numbers, and internal tree paths. Hashes are of the
unredacted private copies, not of any scrubbed substitute.
