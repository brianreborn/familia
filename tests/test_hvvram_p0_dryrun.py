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
    "fstyp": ('if [ -f "$D/fstyp_mode" ]; then cat "$D/fstyp_out" 2>/dev/null; exit "$(cat "$D/fstyp_mode")"; fi\n'
              '[ -f "$D/fstyp_out" ] && cat "$D/fstyp_out" && exit 0\n'
              'echo "fstyp: /dev/x: filesystem type not recognized" >&2; exit 1\n'),
    "zdb": ('if [ -f "$D/zdb_mode" ]; then cat "$D/zdb_out" 2>/dev/null; exit "$(cat "$D/zdb_mode")"; fi\n'
            '[ -f "$D/zdb_label" ] && exit 0\n'
            'echo "failed to unpack label 0" >&2; exit 1\n'),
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
        (stubs / ".hvvram-p0-test-shims").write_text("")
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
            "swapinfo": "Device 1K-blocks Used Avail Capacity\n/dev/ada0s1b 100 1 99 1%\n/dev/ada1 100 1 99 1%\n",
        }
        for k, v in files.items():
            (data / k).write_text(v)
        fsdir = work / "fs"
        fsdir.mkdir(mode=0o700)
        (fsdir / "fstab").write_text("/dev/ada1 none swap sw 0 0\n")
        yield {"work": work, "stubs": stubs, "data": data, "out": out, "script": script, "fs": fsdir}
    finally:
        shutil.rmtree(work)


def run(env, *args, script=None):
    e = {
        "PATH": "%s:/usr/bin:/bin" % env["stubs"],
        "HVVRAM_P0_TEST_SHIM_DIR": str(env["stubs"]),
        "STUB_DATA": str(env["data"]),
        "HVVRAM_P0_OUTBASE": str(env["out"]),
        "HVVRAM_P0_FSTAB": str(env["fs"] / "fstab"),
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
        "+ save %s/fstab as %s/fstab.hvvram-p0.orig" % (env["fs"], env["fs"]),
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
    (env["fs"] / "fstab.hvvram-p0.orig").write_text("/dev/ada1 none swap sw 0 0\n")
    p, _ = run(env, "--rollback")
    assert p.returncode == 0, p.stderr
    assert "mv it over %s/fstab" % env["fs"] in p.stdout
    assert "+ save current %s/fstab as %s/fstab.hvvram-p0.pre-rollback." % (env["fs"], env["fs"]) in p.stdout
    assert "+ zpool destroy hvv" in p.stdout
    assert "+ gpart destroy -F ada1" in p.stdout
    assert "+ swapon /dev/ada1" in p.stdout


def _own_pool_scene(env):
    write(env, "zfs_loaded", "")
    write(env, "zpools", "hvv\n")
    write(env, "zstatus_hvv", "config:\n\thvv\tONLINE\n\t  /dev/ada1p1\tONLINE\n")
    write(env, "gpart_ada1", "=> 40 100 ada1 GPT (149G)\n 40 100 ada1p1 hvv0 (149G)\n")
    write(env, "glabel", "gpt/hvv0 N/A ada1p1\n")


def test_rollback_refuses_when_orig_backup_missing(env):
    # Proof R1: used to destroy the pool and the table, then exit 0 with fstab unrestored
    _own_pool_scene(env)
    assert not (env["fs"] / "fstab.hvvram-p0.orig").exists()
    p, calls = run(env, "--rollback")
    assert p.returncode == 1, p.stdout + p.stderr
    assert "needs the original backup" in p.stderr and "Nothing was changed" in p.stderr
    assert "zpool destroy" not in p.stdout and "gpart destroy" not in p.stdout
    assert "swapon" not in p.stdout and "swapoff" not in p.stdout
    assert "zpool destroy" not in calls and "gpart destroy" not in calls


def test_rollback_refuses_empty_orig_backup(env):
    _own_pool_scene(env)
    (env["fs"] / "fstab.hvvram-p0.orig").write_text("")
    p, _ = run(env, "--rollback")
    assert p.returncode == 1 and "needs the original backup" in p.stderr
    assert "zpool destroy" not in p.stdout


def test_rollback_refuses_symlinked_orig_backup(env):
    # Proof R2: a symlink would be copied over fstab
    _own_pool_scene(env)
    target = env["fs"] / "elsewhere"
    target.write_text("evil\n")
    os.symlink(target, env["fs"] / "fstab.hvvram-p0.orig")
    p, calls = run(env, "--rollback")
    assert p.returncode == 1, p.stdout + p.stderr
    assert "is a symlink" in p.stderr and "Nothing was changed" in p.stderr
    assert "zpool destroy" not in p.stdout and "gpart destroy" not in p.stdout
    assert "cp -p" not in p.stdout and "cp -p" not in calls


def test_build_refuses_symlinked_orig_backup(env):
    os.symlink(env["fs"] / "fstab", env["fs"] / "fstab.hvvram-p0.orig")
    p, _ = run(env)
    assert p.returncode == 1 and "is a symlink" in p.stderr


def test_rollback_apply_refuses_when_orig_missing_without_touching_anything(env):
    # the real --apply path (FreeBSD and root stubs): /etc is used, so the real backup must be absent
    if os.path.lexists("/etc/fstab.hvvram-p0.orig"):
        pytest.skip("host has a real /etc/fstab.hvvram-p0.orig")
    _own_pool_scene(env)
    for name, body in (("id", "echo 0\n"), ("uname", "echo FreeBSD\n")):
        (env["stubs"] / name).write_text(STUB_HEAD + body)
    e = {"PATH": "%s:/usr/bin:/bin" % env["stubs"], "HVVRAM_P0_TEST_SHIM_DIR": str(env["stubs"]), "STUB_DATA": str(env["data"]),
         "HVVRAM_P0_OUTBASE": str(env["out"]), "LC_ALL": "C"}
    p = subprocess.run(["sh", str(env["script"]), "--rollback", "--apply"], env=e, text=True,
                       capture_output=True, timeout=60, input="")
    calls = (env["data"] / "calls.log").read_text() if (env["data"] / "calls.log").exists() else ""
    assert p.returncode == 1, p.stdout + p.stderr
    assert "needs the original backup" in p.stderr
    assert "DESTRUCTIVE" not in calls
    assert "zpool destroy" not in calls and "gpart destroy" not in calls and "swapon" not in calls
    assert "swapoff" not in calls and "kldload" not in calls


def test_rollback_refuses_foreign_partition(env):
    write(env, "gpart_ada1", "=> 40 100 ada1 GPT (149G)\n 40 50 ada1p1 hvv0 (1G)\n 90 50 ada1p2 other (1G)\n")
    (env["fs"] / "fstab.hvvram-p0.orig").write_text("/dev/ada1 none swap sw 0 0\n")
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
    assert "left as is" not in src  # a rollback without the backup must refuse, not continue
    assert all(ord(c) < 128 for c in src)


# --- Sentinel S1: identity re-checks; S2: rollback pool ownership ---

def _fake_root_freebsd(env):
    for name, body in (("id", "echo 0\n"), ("uname", "echo FreeBSD\n")):
        (env["stubs"] / name).write_text(STUB_HEAD + body)


def _apply_env(env):
    return {"PATH": "%s:/usr/bin:/bin" % env["stubs"], "STUB_DATA": str(env["data"]),
            "HVVRAM_P0_OUTBASE": str(env["out"]), "LC_ALL": "C"}


def _calls(env):
    log = env["data"] / "calls.log"
    return log.read_text() if log.exists() else ""


def _change_identity_at_scan(env, scan, new_serial):
    """sysctl -n kern.disks is called once per identity scan (initial lookup, re-check 1,
    re-check 2, re-check 3). From scan number `scan` on, ada1 reports `new_serial` instead of SERIAL."""
    p = env["stubs"] / "sysctl"
    body = p.read_text()
    hook = 'if [ "$1 $2" = "-n kern.disks" ]; then n=$(cat "$D/scans" 2>/dev/null || echo 0); echo $((n + 1)) > "$D/scans"; fi\n'
    p.write_text(body.replace('D="$STUB_DATA"; echo "$(basename "$0") $*" >> "$D/calls.log"\n',
                              'D="$STUB_DATA"; echo "$(basename "$0") $*" >> "$D/calls.log"\n' + hook, 1))
    g = env["stubs"] / "geom"
    body = g.read_text()
    hook = ('if [ "$3" = ada1 ] && [ "$(cat "$D/scans" 2>/dev/null || echo 0)" -ge %d ]; then\n'
            '  sed "s/%s/%s/" "$D/geom_ada1"; exit 0\nfi\n') % (scan, SERIAL, new_serial)
    g.write_text(body.replace('D="$STUB_DATA"; echo "$(basename "$0") $*" >> "$D/calls.log"\n',
                              'D="$STUB_DATA"; echo "$(basename "$0") $*" >> "$D/calls.log"\n' + hook, 1))


def test_identity_recheck_runs_after_confirmation_and_before_gpart(env):
    p, calls = run(env)
    assert p.returncode == 3, p.stdout + p.stderr
    assert calls.count("geom disk list ada1") >= 3  # first lookup + two re-checks


def test_rollback_refuses_pool_on_another_disk(env):
    # Sentinel S2: pool named hvv whose vdev is ada2p1, target is ada1
    _own_pool_scene(env)
    (env["fs"] / "fstab.hvvram-p0.orig").write_text("/dev/ada1 none swap sw 0 0\n")
    write(env, "zstatus_hvv", "config:\n\thvv\tONLINE\n\t  /dev/ada2p1\tONLINE\n")
    p, calls = run(env, "--rollback")
    assert p.returncode == 1, p.stdout + p.stderr
    assert "not backed by the hvv0 partition of ada1" in p.stderr
    assert "zpool destroy" not in p.stdout and "gpart destroy" not in p.stdout
    assert "DESTRUCTIVE" not in calls


def test_rollback_refuses_mirrored_pool(env):
    _own_pool_scene(env)
    (env["fs"] / "fstab.hvvram-p0.orig").write_text("/dev/ada1 none swap sw 0 0\n")
    write(env, "zstatus_hvv",
          "config:\n\thvv\tONLINE\n\t  mirror-0\tONLINE\n\t    /dev/ada1p1\tONLINE\n\t    /dev/ada2p1\tONLINE\n")
    p, _ = run(env, "--rollback")
    assert p.returncode == 1 and "expected exactly one" in p.stderr
    assert "zpool destroy" not in p.stdout


def test_rollback_refuses_pool_by_label_pointing_elsewhere(env):
    _own_pool_scene(env)
    (env["fs"] / "fstab.hvvram-p0.orig").write_text("/dev/ada1 none swap sw 0 0\n")
    write(env, "zstatus_hvv", "config:\n\thvv\tONLINE\n\t  gpt/hvv0\tONLINE\n")
    write(env, "glabel", "gpt/hvv0 N/A ada2p1\n")
    p, _ = run(env, "--rollback")
    assert p.returncode == 1 and "not backed by the hvv0 partition of ada1" in p.stderr
    assert "zpool destroy" not in p.stdout


def test_rollback_accepts_pool_by_gpt_label_on_this_disk(env):
    _own_pool_scene(env)
    (env["fs"] / "fstab.hvvram-p0.orig").write_text("/dev/ada1 none swap sw 0 0\n")
    write(env, "zstatus_hvv", "config:\n\thvv\tONLINE\n\t  /dev/gpt/hvv0\tONLINE\n")
    p, _ = run(env, "--rollback")
    assert p.returncode == 0, p.stderr
    assert "+ zpool destroy hvv" in p.stdout


def test_identity_change_after_confirmation_aborts_and_changes_nothing(env):
    # Sentinel S1: the disk behind ada1 is swapped between the first lookup and the re-check
    # that follows the typed confirmation (scan 2)
    _change_identity_at_scan(env, 2, "OTHERSERIAL")
    p, calls = run(env)
    assert p.returncode == 1, p.stdout + p.stderr
    assert "identity re-check (after confirmation)" in p.stderr
    assert "DESTRUCTIVE" not in calls
    for planned in ("+ swapoff", "+ gpart create", "+ zpool create", "+ cp -p"):
        assert planned not in p.stdout


def test_identity_change_before_gpart_create_aborts_and_changes_nothing(env):
    # scan 3 is the re-check right before gpart create
    _change_identity_at_scan(env, 4, "OTHERSERIAL")
    p, calls = run(env)
    assert p.returncode == 1, p.stdout + p.stderr
    assert "identity re-check (before gpart create)" in p.stderr
    assert "DESTRUCTIVE" not in calls
    assert "+ gpart create" not in p.stdout and "+ zpool create" not in p.stdout
    # swapoff of the target and the fstab edit come before this re-check (see report)


# --- stubbed --apply tests (Sentinel/Proof/Keel follow-ups) -------------------------------------
# Every stub logs its calls to $STUB_DATA/calls.log. cp/mv/sed are pass-through to the real
# tools so the fstab file operations really happen inside the temp tree. No real disk is used.

PASSTHRU = {
    "cp": 'exec /bin/cp "$@"\n',
    "mv": 'exec /bin/mv "$@"\n',
    "sed": 'exec /bin/sed "$@"\n',
}


def _apply_fixture(env):
    for name, body in (("id", "echo 0\n"), ("uname", "echo FreeBSD\n")):
        p = env["stubs"] / name
        p.write_text(STUB_HEAD + body)
    for name, body in PASSTHRU.items():
        p = env["stubs"] / name
        p.write_text(STUB_HEAD + body)
        p.chmod(0o700)


def _apply_env(env):
    return {
        "PATH": "%s:/usr/bin:/bin" % env["stubs"],
        "HVVRAM_P0_TEST_SHIM_DIR": str(env["stubs"]),
        "STUB_DATA": str(env["data"]),
        "HVVRAM_P0_OUTBASE": str(env["out"]),
        "HVVRAM_P0_FSTAB": str(env["fs"] / "fstab"),
        "LC_ALL": "C",
    }


def _apply(env, *args, reply=""):
    p = subprocess.run(["sh", str(env["script"]), *args], env=_apply_env(env), text=True,
                       capture_output=True, timeout=60, input=reply)
    log = env["data"] / "calls.log"
    return p, (log.read_text() if log.exists() else "")


def _rollback_scene(env):
    _own_pool_scene(env)
    (env["fs"] / "fstab").write_text("/dev/ada1 none swap sw 0 0\n# edited by build\n")
    (env["fs"] / "fstab.hvvram-p0.orig").write_text("/dev/ada1 none swap sw 0 0\n")


def test_apply_rollback_call_order_identity_prompt_identity_destroys(env):
    # Proof (a): identity check, prompt, identity check again, zpool destroy, gpart destroy.
    # The prompt and the identity markers are on the script's output; the destroys are logged
    # by the stubs. Both streams are merged by ordering through one timeline: the script
    # prints the markers, and run() prints "+ zpool destroy" before the stub runs.
    _apply_fixture(env)
    _rollback_scene(env)
    p, calls = _apply(env, "--rollback", "--apply", reply="ROLLBACK %s\n" % SERIAL)
    assert p.returncode == 0, p.stdout + p.stderr
    out = p.stdout
    out = p.stdout + p.stderr
    i_first = out.index("target: /dev/ada1")  # the first serial lookup and identity check
    i_prompt = out.index("Type ROLLBACK")
    i_again = out.index("identity check (after rollback prompt)")
    i_zp = out.index("+ zpool destroy hvv")
    i_gp = out.index("+ gpart destroy -F ada1")
    assert i_first < i_prompt < i_again < i_zp < i_gp, out
    assert calls.index("zpool destroy hvv") < calls.index("gpart destroy -F ada1")


def test_apply_rollback_serial_mismatch_after_prompt_refuses_without_destroy(env):
    _apply_fixture(env)
    _rollback_scene(env)
    # scans: 1 initial lookup, 2 = re-check after the rollback prompt
    _change_identity_at_scan(env, 2, "OTHERSERIAL")
    p, calls = _apply(env, "--rollback", "--apply", reply="ROLLBACK %s\n" % SERIAL)
    assert p.returncode == 1, p.stdout + p.stderr
    assert "identity re-check (after rollback prompt)" in p.stderr
    assert "zpool destroy" not in calls and "gpart destroy" not in calls
    assert "swapoff" not in calls and "swapon" not in calls


def test_apply_rollback_pool_on_other_disk_refuses_without_destroy(env):
    _apply_fixture(env)
    _rollback_scene(env)
    write(env, "zstatus_hvv", "config:\n\thvv\tONLINE\n\t  /dev/ada2p1\tONLINE\n")
    p, calls = _apply(env, "--rollback", "--apply", reply="ROLLBACK %s\n" % SERIAL)
    assert p.returncode == 1, p.stdout + p.stderr
    assert "not backed by the hvv0 partition of ada1" in p.stderr
    assert "zpool destroy" not in calls and "gpart destroy" not in calls


def test_apply_rollback_fstab_replace_is_atomic_and_backed_up(env):
    _apply_fixture(env)
    _rollback_scene(env)
    fs = env["fs"]
    before = (fs / "fstab").read_text()
    orig = (fs / "fstab.hvvram-p0.orig").read_text()
    os.chmod(fs / "fstab", 0o640)
    # log mktemp and mv arguments through wrappers
    for name in ("mktemp",):
        (env["stubs"] / name).write_text(STUB_HEAD + 'exec /usr/bin/mktemp "$@"\n')
        (env["stubs"] / name).chmod(0o700)
    p, calls = _apply(env, "--rollback", "--apply", reply="ROLLBACK %s\n" % SERIAL)
    assert p.returncode == 0, p.stdout + p.stderr
    # target is byte-identical to .orig
    assert (fs / "fstab").read_text() == orig
    # timestamped backup of the current fstab exists and holds the pre-rollback content
    bks = list(fs.glob("fstab.hvvram-p0.pre-rollback.*"))
    assert len(bks) == 1 and bks[0].read_text() == before
    # .orig itself untouched
    assert (fs / "fstab.hvvram-p0.orig").read_text() == orig
    # temp file was created by mktemp in the same directory as fstab
    mk = [c for c in calls.splitlines() if c.startswith("mktemp ") and "fstab.XXXXXX" in c]
    assert len(mk) == 1 and mk[0].split()[1] == "%s/fstab.XXXXXX" % fs, calls
    # owner, group and mode copied from the fstab being replaced
    st = os.stat(fs / "fstab")
    assert stat.S_IMODE(st.st_mode) == 0o640
    assert st.st_uid == os.getuid()
    # no leftover temp file
    assert not list(fs.glob("fstab.??????")) or all(
        x.name.startswith("fstab.hvvram") for x in fs.glob("fstab.??????"))


def test_build_never_renames_or_touches_existing_orig(env):
    # Proof (b): a stale .orig from an earlier build stays byte-identical; the new backup goes
    # to a new timestamped name.
    fs = env["fs"]
    stale = fs / "fstab.hvvram-p0.orig"
    stale.write_text("STALE ORIGINAL\n")
    st0 = stale.stat()
    p, _ = run(env)
    assert p.returncode == 3, p.stdout + p.stderr
    assert stale.read_text() == "STALE ORIGINAL\n"
    assert stale.stat().st_mtime_ns == st0.st_mtime_ns
    assert "left untouched" in p.stdout


def test_zpool_create_uses_verified_partition_node_not_label(env):
    # Keel F2: the pool is created on the partition device of the identity-verified disk
    # dry run: the partition is only planned, so the label does not exist yet
    p, _ = run(env)
    assert p.returncode == 3, p.stdout + p.stderr
    line = [l for l in p.stdout.splitlines() if l.startswith("+ zpool create")][0]
    assert line.endswith(' hvv "/dev/ada1p1"') or line.endswith(" hvv /dev/ada1p1"), line
    assert "gpt/hvv0" not in line
    assert "DRY RUN: gpt/hvv0 does not exist yet" in p.stdout


def test_zpool_create_refused_when_label_maps_to_another_disk(env):
    write(env, "glabel", "gpt/hvv0 N/A ada2p1\n")
    p, calls = run(env)
    assert p.returncode == 1, p.stdout + p.stderr
    assert "gpt/hvv0 does not map to exactly /dev/ada1p1" in p.stderr
    assert "zpool create" not in calls


def test_plain_run_ignores_inherited_path_and_uses_pinned_path(env):
    # Sentinel (i): without the test hook, stubs earlier on PATH are not used
    e = {"PATH": "%s:/usr/bin:/bin" % env["stubs"], "STUB_DATA": str(env["data"]),
         "HVVRAM_P0_OUTBASE": str(env["out"]), "HVVRAM_P0_FSTAB": str(env["fs"] / "fstab"),
         "LC_ALL": "C"}
    p = subprocess.run(["sh", str(env["script"])], env=e, text=True, capture_output=True, timeout=60)
    log = env["data"] / "calls.log"
    assert not log.exists() or log.read_text() == ""
    assert "TEST-MODE" not in p.stderr


def test_shim_hook_requires_marker_owner_and_no_group_write(env):
    marker = env["stubs"] / ".hvvram-p0-test-shims"
    base = {"PATH": "%s:/usr/bin:/bin" % env["stubs"], "STUB_DATA": str(env["data"]),
            "HVVRAM_P0_OUTBASE": str(env["out"]), "HVVRAM_P0_FSTAB": str(env["fs"] / "fstab"),
            "HVVRAM_P0_TEST_SHIM_DIR": str(env["stubs"]), "LC_ALL": "C"}
    # honored: banner on stderr
    p = subprocess.run(["sh", str(env["script"])], env=base, text=True, capture_output=True, timeout=60)
    assert "TEST-MODE: using stub tools" in p.stderr
    # group-writable dir: refused
    os.chmod(env["stubs"], 0o770)
    p = subprocess.run(["sh", str(env["script"])], env=base, text=True, capture_output=True, timeout=60)
    assert p.returncode == 1 and "group- or world-writable" in p.stderr
    os.chmod(env["stubs"], 0o700)
    # marker missing: refused
    marker.unlink()
    p = subprocess.run(["sh", str(env["script"])], env=base, text=True, capture_output=True, timeout=60)
    assert p.returncode == 1 and "missing marker" in p.stderr


# --- Keel PASS-with-nits follow-ups: F5 bridge swap, N2 hook refused as root/FreeBSD, N3 table ---

def _swapinfo_loses_bridge_at_call(env, call):
    """swapinfo stub: from call number `call` on, the bridge partition is no longer listed."""
    p = env["stubs"] / "swapinfo"
    body = p.read_text()
    hook = ('n=$(cat "$D/swcalls" 2>/dev/null || echo 0); n=$((n + 1)); echo $n > "$D/swcalls"\n'
            'if [ "$n" -ge %d ]; then grep -v "/dev/ada0s1b" "$D/swapinfo"; exit 0; fi\n') % call
    p.write_text(body.replace('D="$STUB_DATA"; echo "$(basename "$0") $*" >> "$D/calls.log"\n',
                              'D="$STUB_DATA"; echo "$(basename "$0") $*" >> "$D/calls.log"\n' + hook, 1))


def test_f5_bridge_not_active_swap_refused(env):
    write(env, "swapinfo", "Device 1K-blocks Used Avail Capacity\n/dev/ada1 100 1 99 1%\n")
    p, calls = run(env)
    assert p.returncode == 1, p.stdout + p.stderr
    assert "bridge ada0s1b is not active swap" in p.stderr
    assert "DESTRUCTIVE" not in calls


def test_f5_bridge_swap_lost_after_prompt_refused(env):
    # swapinfo calls: 1 archive, 2 bridge check before the prompt, 3 bridge re-check after it
    _swapinfo_loses_bridge_at_call(env, 3)
    p, calls = run(env)
    assert p.returncode == 1, p.stdout + p.stderr
    assert "no longer active swap after the prompt" in p.stderr
    assert "DESTRUCTIVE" not in calls
    assert "+ swapoff" not in p.stdout and "+ gpart create" not in p.stdout


def _hook_env(env, **extra):
    e = {"PATH": "/usr/bin:/bin", "STUB_DATA": str(env["data"]),
         "HVVRAM_P0_OUTBASE": str(env["out"]), "HVVRAM_P0_FSTAB": str(env["fs"] / "fstab"),
         "HVVRAM_P0_TEST_SHIM_DIR": str(env["stubs"]), "LC_ALL": "C"}
    e.update(extra)
    return e


def test_n2_hook_refused_when_root(env):
    # a stub `id` earlier on PATH is NOT used: the check runs with the pinned PATH, so to
    # simulate root we run the script through a fake id placed by replacing PATH? The pinned
    # PATH cannot be changed, so this test checks the source and, where possible, behavior.
    src = SCRIPT.read_text()
    assert "refused when running as root" in src
    assert "refused on FreeBSD" in src
    i_pin = src.index("PATH=/sbin:/bin:/usr/sbin:/usr/bin")
    i_root = src.index("refused when running as root")
    i_prepend = src.index('PATH="$_sd:$PATH"')
    assert i_pin < i_root < i_prepend


def test_n3_rollback_table_changed_after_prompt_refused(env):
    # The target's table gains a foreign partition after the early checks: the 5th gpart show
    # of ada1 is the first one after the rollback prompt.
    _apply_fixture(env)
    _rollback_scene(env)
    g = env["stubs"] / "gpart"
    g.write_text(
        STUB_HEAD +
        'case $1 in show) ;; *) ' + BAD.strip() + ';; esac\n'
        'for dev; do :; done\n'
        'n=0\n'
        'if [ "$dev" = ada1 ]; then n=$(cat "$D/gpcalls" 2>/dev/null || echo 0); n=$((n + 1)); echo $n > "$D/gpcalls"; fi\n'
        'if [ -f "$D/gpart_$dev" ]; then cat "$D/gpart_$dev"; fi\n'
        'if [ "$dev" = ada1 ] && [ "$n" -ge 5 ]; then echo " 90 50 ada1p2 other (1G)"; fi\n'
        'exit 0\n')
    p, calls = _apply(env, "--rollback", "--apply", reply="ROLLBACK %s\n" % SERIAL)
    assert p.returncode == 1, p.stdout + p.stderr
    assert "partitions not made by this script" in p.stderr
    assert "gpart destroy" not in calls and "zpool destroy" not in calls


# --- Sentinel S3, S4, S5, S6 ---

def test_s3_whole_disk_eli_mount_refused(env):
    write(env, "mount_p", "/dev/ada0s1a / ufs rw 1 1\n/dev/ada1.eli /mnt ufs rw 2 2\n")
    p, _ = run(env)
    assert p.returncode == 1 and "has mounted filesystems" in p.stderr


def test_s3_whole_disk_eli_pool_member_refused(env):
    write(env, "zfs_loaded", "")
    write(env, "zpools", "tank\n")
    write(env, "zstatus_tank", "config:\n\ttank\tONLINE\n\t  /dev/ada1.eli\tONLINE\n")
    p, _ = run(env)
    assert p.returncode == 1 and "ada1 is a vdev of pool tank" in p.stderr


def test_s4_swap_on_eli_of_target_refused(env):
    write(env, "swapinfo",
          "Device 1K-blocks Used Avail Capacity\n/dev/ada0s1b 100 1 99 1%\n/dev/ada1.eli 100 1 99 1%\n")
    p, calls = run(env)
    assert p.returncode == 1, p.stdout + p.stderr
    assert "swap on ada1 other than the whole-disk entry" in p.stderr
    assert "DESTRUCTIVE" not in calls


def test_s4_swap_on_partition_of_target_refused(env):
    write(env, "swapinfo",
          "Device 1K-blocks Used Avail Capacity\n/dev/ada0s1b 100 1 99 1%\n/dev/ada1p2 100 1 99 1%\n")
    p, _ = run(env)
    assert p.returncode == 1 and "swap on ada1 other than the whole-disk entry" in p.stderr


def test_s4_exact_whole_disk_swap_is_allowed(env):
    p, _ = run(env)  # default scene: /dev/ada1 is the raw swap
    assert p.returncode == 3, p.stdout + p.stderr


def test_s5_filesystem_content_refused(env):
    write(env, "fstyp_out", "ufs\n")
    p, calls = run(env)
    assert p.returncode == 1, p.stdout + p.stderr
    assert "content found on ada1" in p.stderr
    assert "DESTRUCTIVE" not in calls


def test_s5_zfs_label_content_refused(env):
    write(env, "zdb_label", "")
    p, _ = run(env)
    assert p.returncode == 1 and ("zdb -l read a ZFS label" in p.stderr or "zdb-label=present" in p.stderr)


def test_s5_missing_tool_refused(env):
    (env["stubs"] / "zdb").unlink()
    p, _ = run(env)
    assert p.returncode == 1 and "zdb not found" in p.stderr


def _rollback_with_status(env, extra):
    _own_pool_scene(env)
    (env["fs"] / "fstab.hvvram-p0.orig").write_text("/dev/ada1 none swap sw 0 0\n")
    write(env, "zstatus_hvv", "config:\n\n\tNAME STATE\n\thvv ONLINE\n\t  /dev/ada1p1 ONLINE\n" + extra + "\nerrors: No known data errors\n")


def test_s6_special_vdev_refused(env):
    _rollback_with_status(env, "\tspecial\n\t  /dev/ada2p1 ONLINE")
    p, calls = run(env, "--rollback")
    assert p.returncode == 1, p.stdout + p.stderr
    assert "expected exactly one" in p.stderr
    assert "zpool destroy" not in p.stdout


def test_s6_cache_log_dedup_vdevs_refused(env):
    for extra in ("\tcache\n\t  /dev/ada2p1 ONLINE", "\tlogs\n\t  /dev/ada2p1 ONLINE", "\tdedup\n\t  /dev/ada2p1 ONLINE"):
        _rollback_with_status(env, extra)
        p, _ = run(env, "--rollback")
        assert p.returncode == 1, (extra, p.stdout + p.stderr)
        assert "expected exactly one" in p.stderr


# --- Proof S5b, Sentinel S7, Keel nits (commit after e5fd8f1) ----------------------------------

def _assert_refused_content(p, calls, msg):
    assert p.returncode == 1, p.stdout + p.stderr
    assert msg in p.stderr, p.stderr
    assert "no filesystem or ZFS label found" not in p.stdout
    assert "DESTRUCTIVE" not in calls


def test_s5b_fstyp_exit2_io_error_refused(env):
    write(env, "fstyp_mode", "2\n")
    write(env, "fstyp_out", "fstyp: /dev/ada1: Input/output error\n")
    p, calls = run(env)
    _assert_refused_content(p, calls, "fstyp failed on ada1 (exit 2)")


def test_s5b_zdb_exit2_permission_error_refused(env):
    write(env, "zdb_mode", "2\n")
    write(env, "zdb_out", "zdb: cannot open '/dev/ada1': Permission denied\n")
    p, calls = run(env)
    _assert_refused_content(p, calls, "zdb -l failed on ada1 (exit 2)")


def test_s5b_fstyp_missing_refused(env):
    # Proof asked for a missing-fstyp test. fstyp is removed from the shim dir, and the pinned
    # PATH (/sbin:/bin:/usr/sbin:/usr/bin) has no fstyp on this Linux box.
    (env["stubs"] / "fstyp").unlink()
    assert shutil.which("fstyp", path="/sbin:/bin:/usr/sbin:/usr/bin") is None
    p, calls = run(env)
    _assert_refused_content(p, calls, "fstyp not found")
    assert "+ gpart create" not in p.stdout


def test_s5b_fstyp_nonzero_silent_refused(env):
    write(env, "fstyp_mode", "1\n")
    p, calls = run(env)
    _assert_refused_content(p, calls, "fstyp failed on ada1 (exit 1)")


def test_s5b_clean_messages_accepted(env):
    p, _ = run(env)
    assert p.returncode == 3, p.stdout + p.stderr
    assert "content check (before prompt): no filesystem or ZFS label found on /dev/ada1" in p.stdout


def _fail_tool_at_call(env, tool, call, out):
    """Make `tool` fail (exit 2, with `out`) from call number `call` on."""
    p = env["stubs"] / tool
    p.write_text(STUB_HEAD + (
        'n=$(( $(cat "$D/%s_n" 2>/dev/null || echo 0) + 1 )); echo $n > "$D/%s_n"\n'
        'if [ "$n" -ge %d ]; then echo "%s" >&2; exit 2; fi\n'
        'echo "%s" >&2; exit 1\n') % (tool, tool, call, out,
                                       "fstyp: /dev/x: filesystem type not recognized" if tool == "fstyp"
                                       else "failed to unpack label 0"))
    p.chmod(0o700)


def test_keel_content_check_rerun_after_prompt(env):
    # dry run has no WIPE prompt; the re-run after the identity re-check must still happen
    _fail_tool_at_call(env, "fstyp", 2, "fstyp: /dev/ada1: Input/output error")
    p, calls = run(env)
    assert p.returncode == 1, p.stdout + p.stderr
    assert "content check (before prompt): no filesystem or ZFS label found" in p.stdout
    assert "fstyp failed on ada1 (exit 2)" in p.stderr


def _swapinfo_adds_target_partition_at_call(env, call):
    p = env["stubs"] / "swapinfo"
    p.write_text(STUB_HEAD + (
        'n=$(( $(cat "$D/si_n" 2>/dev/null || echo 0) + 1 )); echo $n > "$D/si_n"\n'
        'cat "$D/swapinfo"\n'
        'if [ "$n" -ge %d ]; then echo "/dev/ada1p2 100 1 99 1%%"; fi\n'
        'exit 0\n') % call)
    p.chmod(0o700)


def test_keel_other_swap_check_rerun_after_prompt(env):
    # S4 is re-run after the (dry-run: skipped) prompt. Dry-run swapinfo calls:
    # 1 archive, 2 bridge check, 3 S4 before the prompt, 4 bridge re-check after it,
    # 5 S4 after the prompt. Other swap on the target appears only from call 5 on.
    _swapinfo_adds_target_partition_at_call(env, 5)
    p, calls = run(env)
    assert p.returncode == 1, p.stdout + p.stderr
    assert "swap on ada1 other than the whole-disk entry: /dev/ada1p2" in p.stderr
    assert "+ swapoff /dev/ada0s1b" not in p.stdout
    assert "+ geli onetime" not in p.stdout


def test_s7_raw_bridge_swapoff_planned_before_geli(env):
    p, _ = run(env)
    assert p.returncode == 3, p.stdout + p.stderr
    out = p.stdout
    i_so = out.index("+ swapoff /dev/ada0s1b (raw bridge swap off before geli)")
    i_geli = out.index("+ geli onetime -e AES-XTS -l 256 -d ada0s1b")
    i_again = out.index("identity check (after confirmation)")
    assert i_again < i_so < i_geli, out


def test_s7_apply_swaps_off_raw_bridge_before_geli_onetime():
    # Sentinel S7: in the --apply build, the exact raw /dev/$BRIDGE is swapped off (only if
    # swapinfo lists it) before geli onetime. The build --apply path cannot run on this Linux
    # box (no /dev/ada0s1b node), so this checks the source order of that branch.
    src = SCRIPT.read_text()
    a = src.index('if [ ! -c "/dev/$BRIDGE.eli" ]; then')
    b = src.index('geli onetime -e AES-XTS -l 256 -d "$BRIDGE"', a)
    block = src[a:b]
    assert 'swapinfo | awk' in block and 'grep -qx "/dev/$BRIDGE"' in block, block
    assert 'swapoff "/dev/$BRIDGE"' in block, block


def test_keel_build_fstab_edit_is_staged_not_in_place():
    # Keel nit: the build fstab edit is staged like restore_fstab (mktemp in the same dir,
    # owner/group/mode copied, fsync, mv).
    src = SCRIPT.read_text()
    assert "sed -i" not in src
    a = src.index('echo "+ edit $FSTAB: comment out /dev/$DEV swap')
    b = src.index('verify_target "before gpart create"', a)
    block = src[a:b]
    for needle in ('_tmp=$(mktemp "$_dir/fstab.XXXXXX")', 'fstab_meta "$FSTAB"',
                   'chown "$_uid:$_gid" "$_tmp"', 'chmod "$_mode" "$_tmp"',
                   'sync_file "$_tmp"', 'mv -f "$_tmp" "$FSTAB"'):
        assert needle in block, needle
