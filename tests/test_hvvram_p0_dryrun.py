"""Dry-run checks for docs/vvram-ssd/p0/hvvram-p0-zfs-baseline.sh on Linux.

The script targets FreeBSD and wipes a disk when run with --apply as root. These
tests never do that: every FreeBSD tool it calls (zpool, zfs, geom, gpart, glabel,
mount, sysctl, swapinfo, swapon, swapoff, geli, kldload, dd, cp, ...) is a stub on
PATH that prints canned output and logs any call that would change state. Each
test asserts that no state-changing call ran, and checks the refusals.
"""
from __future__ import annotations

import os
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path

import pytest

from safe_temp import safe_temp_parent

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "docs" / "vvram-ssd" / "p0" / "hvvram-p0-zfs-baseline.sh"
SERIAL = "TESTSERIAL1"
HDD_SERIAL = "HDDSERIAL0"

pytestmark = pytest.mark.skipif(shutil.which("sh") is None, reason="needs /bin/sh")

# Stubs read canned output from $STUB_DATA and log every call to $STUB_DATA/calls.log.
# A call that would change state is logged with a DESTRUCTIVE prefix.
STUB_HEAD = '#!/bin/sh\nD="$STUB_DATA"; echo "$(basename "$0") $*" >> "$D/calls.log"\n'
BAD = 'echo "DESTRUCTIVE $(basename "$0") $*" >> "$D/calls.log"; exit 0\n'
STUBS = {
    "sysctl": (
        'for a in "$@"; do case $a in *=*) ' + BAD.strip() + ';; esac; done\n'
        'case "$1 ${2:-}" in "-n kern.disks") cat "$D/kern_disks";; "-a ") echo kern.ostype: stub;; esac\n'
        "exit 0\n"
    ),
    "geom": '[ "$1 $2" = "disk list" ] && [ -f "$D/geom_$3" ] && cat "$D/geom_$3" && exit 0\nexit 1\n',
    "gpart": (
        'case $1 in show) ;; *) ' + BAD.strip() + ';; esac\n'
        'for dev; do :; done\n[ -f "$D/gpart_$dev" ] && cat "$D/gpart_$dev" && exit 0\nexit 1\n'
    ),
    "glabel": '[ -f "$D/glabel" ] && cat "$D/glabel"\nexit 0\n',
    "mount": '[ "$1" = -p ] && cat "$D/mount_p"\nexit 0\n',
    "zpool": (
        'case "$1" in\n'
        '  list) if [ "$2" = -H ]; then cat "$D/zpools" 2>/dev/null; exit 0; fi\n'
        '        grep -qx "$2" "$D/zpools" 2>/dev/null; exit $?;;\n'
        '  status) for p; do :; done; [ -f "$D/zstatus_$p" ] && cat "$D/zstatus_$p" && exit 0; exit 1;;\n'
        "esac\n" + BAD
    ),
    "zfs": '[ "$1" = get ] && exit 0\n' + BAD,
    "kldstat": '[ -f "$D/zfs_loaded" ]\n',
    "swapinfo": 'cat "$D/swapinfo" 2>/dev/null\nexit 0\n',
    "id": "echo 1000\n",
    "uname": "echo Linux\n",
    "freebsd-version": "echo 15.1-RELEASE\n",
    "camcontrol": "exit 0\n",
    "smartctl": "exit 0\n",
}
for _name in ("swapon", "swapoff", "geli", "kldload", "dd", "cp", "fio", "sudo"):
    STUBS[_name] = BAD


def geom(serial: str, descr: str) -> str:
    return "Geom name: x\nProviders:\n1. Name: x\n   descr: %s\n   ident: %s\n" % (descr, serial)


@pytest.fixture
def env():
    work = Path(tempfile.mkdtemp(prefix="hvvram-p0-", dir=safe_temp_parent()))
    try:
        stubs, data, out = work / "bin", work / "data", work / "out"
        for d in (stubs, data, out):
            d.mkdir(mode=0o700)
        for name, body in STUBS.items():
            p = stubs / name
            p.write_text(STUB_HEAD + body)
            p.chmod(stat.S_IRWXU)
        text = SCRIPT.read_text()
        text = text.replace("__VERTEX2_SERIAL__", SERIAL).replace("__HDD_SERIAL__", HDD_SERIAL)
        script = work / "p0.sh"
        script.write_text(text)
        # default scene: UFS root on ada0, target ada1 is raw active swap, zfs not loaded
        files = {
            "kern_disks": "ada1 ada0\n",
            "geom_ada1": geom(SERIAL, "OCZ-VERTEX2"),
            "geom_ada0": geom(HDD_SERIAL, "WDC-HDD"),
            "gpart_ada0": "=> 63 100 ada0 MBR (1T)\n 63 50 1 freebsd [active]\n 63 10 2 freebsd-swap (8G)\n",
            "mount_p": "/dev/ada0s1a / ufs rw 1 1\ndevfs /dev devfs rw 0 0\n",
            "swapinfo": "Device 1K-blocks Used Avail Capacity\n/dev/ada1 100 1 99 1%\n",
        }
        for k, v in files.items():
            (data / k).write_text(v)
        yield {"work": work, "stubs": stubs, "data": data, "out": out, "script": script}
    finally:
        shutil.rmtree(work)


def run(env, *args, script=None):
    e = {
        "PATH": "%s:/usr/bin:/bin" % env["stubs"],
        "STUB_DATA": str(env["data"]),
        "HVVRAM_P0_OUTBASE": str(env["out"]),
        "LC_ALL": "C",
    }
    p = subprocess.run(
        ["sh", str(script or env["script"]), *args],
        env=e, text=True, capture_output=True, timeout=60,
    )
    log = env["data"] / "calls.log"
    calls = log.read_text() if log.exists() else ""
    assert "DESTRUCTIVE" not in calls, calls
    assert list(env["out"].iterdir()) == [], "dry run left output behind"
    return p, calls


def write(env, name, text):
    (env["data"] / name).write_text(text)


def test_dry_run_plans_without_changing_anything(env):
    p, calls = run(env)
    out = p.stdout
    # only blocker on Linux: the HDD swap device node does not exist here
    assert p.returncode == 3, p.stdout + p.stderr
    assert "DRY RUN blocker: /dev/ada0s1b missing" in out
    assert "target: /dev/ada1 (OCZ-VERTEX2 %s)" % SERIAL in out
    for planned in (
        "+ swapoff /dev/ada1",
        "+ cp -p /etc/fstab /etc/fstab.hvvram-p0.orig",
        "+ gpart create -s gpt ada1",
        "+ zpool create -o ashift=12",
        "zvol swap skipped (default)",
        "+ zfs create -o sync=disabled -o recordsize=1M -o primarycache=metadata",
        "DRY RUN done with 1 blocker(s); nothing changed.",
    ):
        assert planned in out, planned
    assert "zpool export" not in out and "zpool import" not in out
    assert "kldload" not in calls  # a dry run does not even load the zfs module


def test_zvol_swap_is_opt_in(env):
    p, _ = run(env, "--zvol-swap")
    assert "zfs create -V 16G hvv/swap" in p.stdout
    assert "+ swapon /dev/zvol/hvv/swap" in p.stdout


def test_placeholder_serial_refused(env):
    p, _ = run(env, script=SCRIPT)
    assert p.returncode == 1 and "serial placeholder present" in p.stderr


def test_apply_refused_when_not_root(env):
    p, calls = run(env, "--apply")
    assert p.returncode == 1 and "must be root" in p.stderr
    assert "geom" not in calls


def test_zfs_root_pool_member_refused(env):
    # blocker 1a: "/" is a dataset, so mount -p never shows /dev/ada1
    write(env, "zfs_loaded", "")
    write(env, "mount_p", "zroot/ROOT/default / zfs rw 0 0\n")
    write(env, "zpools", "zroot\n")
    write(env, "zstatus_zroot", "  pool: zroot\nconfig:\n\tzroot\tONLINE\n\t  /dev/ada1p3\tONLINE\n")
    p, _ = run(env)
    assert p.returncode == 1 and "ada1 is in root pool zroot" in p.stderr


def test_partition_in_other_pool_refused(env):
    # blocker 1b: the old word match missed ada1p3
    write(env, "zfs_loaded", "")
    write(env, "zpools", "tank\n")
    write(env, "zstatus_tank", "config:\n\ttank\tONLINE\n\t  mirror-0\n\t    /dev/ada1p3\tONLINE\n")
    p, _ = run(env)
    assert p.returncode == 1 and "ada1 is a vdev of pool tank" in p.stderr


def test_similar_device_name_is_not_a_match(env):
    write(env, "zfs_loaded", "")
    write(env, "zpools", "tank\n")
    write(env, "zstatus_tank", "config:\n\ttank\tONLINE\n\t  /dev/ada10p1\tONLINE\n")
    p, _ = run(env)
    assert p.returncode == 3, p.stderr


def test_existing_pool_name_refused_on_build(env):
    write(env, "zfs_loaded", "")
    write(env, "zpools", "hvv\n")
    p, _ = run(env)
    assert p.returncode == 1 and "run --rollback first" in p.stderr


def test_label_on_disk_refused(env):
    write(env, "glabel", "gpt/data N/A ada1p1\ndiskid/DISK-X N/A ada1\n")
    p, _ = run(env)
    assert p.returncode == 1 and "unexpected labels on ada1: gpt/data" in p.stderr


def test_partition_table_refused_on_build(env):
    write(env, "gpart_ada1", "=> 40 100 ada1 GPT (149G)\n 40 60 ada1p1 data (30M)\n")
    p, _ = run(env)
    assert p.returncode == 1 and "has a partition table" in p.stderr
    assert "--rollback first" in p.stderr


def test_mounted_partition_refused(env):
    write(env, "mount_p", "/dev/ada0s1a / ufs rw 1 1\n/dev/ada1p1 /mnt ufs rw 2 2\n")
    p, _ = run(env)
    assert p.returncode == 1 and "has mounted filesystems" in p.stderr


def test_root_label_resolved(env):
    write(env, "mount_p", "/dev/gpt/rootfs / ufs rw 1 1\n")
    write(env, "glabel", "gpt/rootfs N/A ada1p2\n")
    p, _ = run(env)
    assert p.returncode == 1 and "root/boot disk" in p.stderr


def test_duplicate_serial_refused(env):
    write(env, "kern_disks", "ada1 ada2 ada0\n")
    write(env, "geom_ada2", geom(SERIAL, "OCZ-VERTEX2"))
    p, _ = run(env)
    assert p.returncode == 1 and "need exactly one disk" in p.stderr


def test_rollback_dry_run_own_pool_only(env):
    write(env, "zfs_loaded", "")
    write(env, "zpools", "hvv\n")
    write(env, "zstatus_hvv", "config:\n\thvv\tONLINE\n\t  /dev/ada1p1\tONLINE\n")
    write(env, "gpart_ada1", "=> 40 100 ada1 GPT (149G)\n 40 100 ada1p1 hvv0 (149G)\n")
    write(env, "glabel", "gpt/hvv0 N/A ada1p1\n")
    p, _ = run(env, "--rollback")
    assert p.returncode == 0, p.stderr
    assert "+ zpool destroy hvv" in p.stdout
    assert "+ gpart destroy -F ada1" in p.stdout
    assert "+ swapon /dev/ada1" in p.stdout


def test_rollback_refuses_foreign_partition(env):
    write(env, "gpart_ada1", "=> 40 100 ada1 GPT (149G)\n 40 50 ada1p1 hvv0 (1G)\n 90 50 ada1p2 other (1G)\n")
    p, _ = run(env, "--rollback")
    assert p.returncode == 1 and "ada1p2(other)" in p.stderr


def test_script_source_fixes():
    src = SCRIPT.read_text()
    assert 'mktemp -d "$OUTBASE/hvvram-p0.XXXXXX"' in src
    assert "umask 077" in src and "trap cleanup EXIT" in src
    assert "zpool export" not in src and "zpool import" not in src
    assert "ls -t" not in src  # rollback restores the one original backup
    assert 'FSTAB_ORIG=/etc/fstab.hvvram-p0.orig' in src
    assert "grep -qw" not in src
    assert all(ord(c) < 128 for c in src)
