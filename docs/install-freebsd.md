# Installing familia on FreeBSD

One file, verified before it runs. Never pipe it into a shell.

```
p=familia                          && \
o=brianreborn                      && \
r=v0.2                             && \
h=raw.githubusercontent.com        && \
u=https://$h/$o/$p/$r/install/freebsd/install-$p.sh && \
e=PASTE_SHA256_FROM_SHA256SUMS     && \
fetch -o install-$p.sh $u          && \
[ "$(sha256 -q install-$p.sh)" = "$e" ] && \
sh        ./install-$p.sh
```

`r` is the v0.2 release tag (or the pinned `FAMILIA_REF` commit sha baked
into the script), never `main`. `e` is the `install-familia.sh` line of
that release's `SHA256SUMS` (published per familia#293). If the
hash differs, the `[ ... ]` test fails and the installer never runs. Off
FreeBSD, use `curl -fsSLo install-$p.sh $u` and
`[ "$(sha256sum install-$p.sh | cut -d' ' -f1)" = "$e" ]`.

```
p=familia && o=brianreborn && r=v0.2 && h=raw.githubusercontent.com && u=https://$h/$o/$p/$r/install/freebsd/install-$p.sh && e=PASTE_SHA256_FROM_SHA256SUMS && fetch -o install-$p.sh $u && [ "$(sha256 -q install-$p.sh)" = "$e" ] && sh ./install-$p.sh
```

Usage (from `--help`):

```
usage: sh ./install-familia.sh [flags]
  --prefix DIR  install root
                (default ~/.local/share/familia)
  --auto-deps   allow pkg install via
                sudo/doas (asks first)
  --yes         accept defaults (not root)
  --dry-run     print actions, change nothing
  --uninstall   remove repo + launcher
```

Prerequisites (pkg): git python3 (or python3.11) py3XX-pyyaml (XX from
the installed Python), and to build llama.cpp: cmake, c++ (base clang or
llvm). Without `--auto-deps` the installer halts and lists them.

Pins: familia is checked out at the `FAMILIA_REF` sha baked into the
script and `git rev-parse HEAD` is verified. The llama.cpp source commit
`f1ede44c26dfe03518d9e5502d28daa03653bf61` (the brianreborn/llama.cpp
merge of upstream commit `1579b02545274244eb159d204218d8dfab37baf0`)
is the **minimum source baseline**, build b12977. The runtime directory is
`~/.local/share/familia/runtime/b12977/`; an existing build at or above
b12977 is reused regardless of commit SHA, provided `--version` reports
its build number and `--help` includes `--api-key-file`. If none is
available, the installer builds the minimum baseline. The FreeBSD
`llama-cpp` pkg is not used.

Launcher (`~/.local/bin/familia-start`): loopback only (`localhost` maps
to 127.0.0.1), API key `~/.config/familia/instances/<port>/api-keys` required (0600,
owned by you, not a symlink; a legacy `~/.config/familia/api.key` is copied in
on first start), `LLAMA_API_KEY` and every `LLAMA_ARG_*` scrubbed,
FAMILIA_EXTRA/argv `--host* --port* --api-key* --ssl* --path*` refused,
FAMILIA_MODEL a bare name in models/ or an absolute existing file (no `..`),
an unset or C/POSIX locale gets LC_CTYPE=C.UTF-8 (and LANG=C.UTF-8;
LC_ALL=C/POSIX is dropped so it cannot mask LC_CTYPE).

The optional `runtime/b12977/.built-sha` records source provenance for a
locally built binary; it is not an exact-match reuse gate. Older or
unidentifiable builds, or builds without the required API-key flag, are
rebuilt. `FAMILIA_REF_OVERRIDE` is test-only: honored with
`--dry-run` or `FAMILIA_TEST_MODE=1`, refused otherwise.

Tested: the pinned source builds for FreeBSD 15.2 x86_64 with the
cross-toolchain; sh -n, dash -n, shellcheck -s sh, and fake-shim installer
runs are covered on Linux (tests/test_freebsd_installer.py). The resulting
FreeBSD binary has not yet been executed on a native FreeBSD host.

Screenshots: to be captured from a real FreeBSD run (docs/screenshots/).
