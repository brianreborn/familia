# HVVRAM P0 ZFS baseline script

`hvvram-p0-zfs-baseline.sh` is dry run by default. `--apply` (root, FreeBSD, typed
confirmation) does the real run. `--rollback` undoes it. `--zvol-swap` is opt-in.
See the header of the script.

## Test-only shim hook

`HVVRAM_P0_TEST_SHIM_DIR` exists only for the Linux test suite
(`tests/test_hvvram_p0_dryrun.py`). It is not a bypass flag for real use.

- The script pins `PATH` to `/sbin:/bin:/usr/sbin:/usr/bin` and never trusts the
  inherited `PATH`.
- The hook is honored only if the named directory contains the marker file
  `.hvvram-p0-test-shims`, is owned by the invoking user, and is not group- or
  world-writable. Otherwise the script exits 1.
- When honored it prints a `TEST-MODE` banner to stderr and prepends only that
  directory to the pinned `PATH`.
- It is refused (exit 1, clear message) when the script runs as root (uid 0) or
  on FreeBSD, so it can never be part of a real run. The refusal is decided with
  the pinned `PATH`, before any shim directory is prepended. Under the same gate, `HVVRAM_P0_FSTAB` and
  `HVVRAM_P0_OUTBASE` may point at a temp tree in an `--apply` test.
