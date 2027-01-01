"""repo_dir must skip a stale checkout (no device_tier/launch_flags) for the refreshed overlay.

On a phone whose checkout predates the tools grant, preferring that checkout made
setup.sh die on device_tier, or bake serve scripts with no --jinja and no --tools, so
LFM3 had no tools. The refreshed overlay carries the current model-tier.sh.
"""
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / "install/termux/worker/lib.sh"
TIER = ROOT / "install/lib/model-tier.sh"


def _repo(base, name, text):
    d = base / name / "install/lib"
    d.mkdir(parents=True)
    (d / "model-tier.sh").write_text(text)
    return base / name


def _pick(root, cache, tmp_path):
    env = {"PATH": "/usr/bin:/bin", "FAMILIA_ROOT": str(root), "FW_OVERLAY_CACHE": str(cache),
           "HOME": str(tmp_path), "FW_HOME": str(tmp_path), "FW_ALLOW_NON_TERMUX": "1"}
    r = subprocess.run(["sh", "-c", f'. "{LIB}"; repo_dir'], env=env,
                       capture_output=True, text=True)
    return r.stdout.strip()


def test_stale_checkout_loses_to_overlay(tmp_path):
    stale = _repo(tmp_path, "stale", "profile_field() { :; }\n")
    fresh = _repo(tmp_path, "fresh", TIER.read_text())
    assert _pick(stale, fresh, tmp_path) == str(fresh)


def test_current_checkout_still_preferred(tmp_path):
    cur = _repo(tmp_path, "cur", TIER.read_text())
    other = _repo(tmp_path, "other", TIER.read_text())
    assert _pick(cur, other, tmp_path) == str(cur)


def test_stale_only_is_still_returned(tmp_path):
    stale = _repo(tmp_path, "stale", "profile_field() { :; }\n")
    assert _pick(stale, tmp_path / "none", tmp_path) == str(stale)
