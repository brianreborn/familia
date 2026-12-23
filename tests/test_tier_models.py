"""Promoted models and per-tier phone settings, exercised through the real entry points.

Runs scripts/promoted_models.py, install/lib/model-tier.sh and the phone worker setup.sh as
the installer and the worker run them (no mocks of the code under test). Evidence for the
picks: registry/promoted-models.yaml (Steward qualification, 2026-12-08)."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "scripts"))
import protograph  # noqa: E402
from test_phone_worker_tools import _answer_tier, extra_line  # noqa: E402

PM = [sys.executable, str(ROOT / "scripts" / "promoted_models.py")]
TIER = ROOT / "install/lib/model-tier.sh"


def _picks(kind, total, budget):
    r = subprocess.run(PM + ["picks", "--json", "--kind", kind, "--total-mib", str(total),
                             "--budget-mib", str(budget), "--models-dir", "/nonexistent"],
                       capture_output=True, text=True, check=True)
    return {p: (v or {}).get("key") for p, v in json.loads(r.stdout).items()}


def _tier(script, **env):
    e = os.environ.copy()
    for k in ("FW_DEVICE_TIER", "FW_TEXT_KEY", "FW_MEM_TOTAL_MIB"):
        e.pop(k, None)
    e.update({"MODEL_TIER_SH": str(TIER)}, **env)
    return subprocess.run(["sh", "-c", '. "$MODEL_TIER_SH"; ' + script], cwd=ROOT, env=e,
                          capture_output=True, text=True)


def test_registry_is_consistent_and_picks_follow_the_evidence():
    assert subprocess.run(PM + ["check"], capture_output=True).returncode == 0
    # A57-class phone, Note9-class phone, 7 GiB laptop, 16 GiB box, 24 GiB desktop.
    assert _picks("phone", 7431, 2055) == {"review": "lfm3-17b-q4km", "triage": "minicpm5-1b-q4km", "chat": "lfm3-17b-q4km"}
    assert _picks("phone", 5577, 2249)["review"] == "lfm3-17b-q4km"
    assert _picks("laptop", 7270, 3000) == {"review": "qwen35-2b-q4km", "triage": "qwen25-coder-05b-q8", "chat": "qwen35-2b-q4km"}
    assert _picks("desktop", 24000, 18000)["review"] == "mimo-9b-q4km"
    # Too little RAM: no pick rather than a model that is never for review.
    assert _picks("phone", 3800, 900) == {"review": None, "triage": None, "chat": None}
    assert _picks("laptop", 7270, 1200)["review"] is None
    assert _picks("laptop", 7270, 1200)["triage"] == "qwen25-coder-05b-q8"


def test_phone_tier_text_key_is_the_promoted_review_model():
    import promoted_models as pm
    for tier, total in (("small", 3800), ("medium", 5577), ("large", 7431)):
        key = _tier("default_text_key", FW_DEVICE_TIER=tier).stdout.strip()
        assert key == "lfm3"  # LFM3 on every tier, small included (Brian 2026-12-09)
        if tier != "small":
            pick = pm.select("review", 2000, total, "phone", ["/nonexistent"])
            assert pick["catalog_key"] == "lfm3"
    # MiniCPM5 stays selectable as an explicit override.
    assert _tier("default_text_key", FW_DEVICE_TIER="small", FW_TEXT_KEY="minicpm5").stdout.strip() == "minicpm5"
    assert _tier("device_tier", FW_MEM_TOTAL_MIB="7431").stdout.strip() == "large"
    assert _tier("device_tier", FW_MEM_TOTAL_MIB="5577").stdout.strip() == "medium"
    assert _tier("device_tier", FW_MEM_TOTAL_MIB="3800").stdout.strip() == "small"


def test_vision_switch_budget_check():
    big = dict(FW_DEVICE_TIER="large", FW_MEM_TOTAL_MIB="7431")
    ok = _tier('vision_switch_check 2000 lfm3', **big)
    assert ok.returncode == 0 and "stop=lfm3" in ok.stdout and "need=1947" in ok.stdout, ok.stdout
    # Text plus vision plus audio does not fit the A57 budget: refused, nothing stopped.
    assert _tier('vision_switch_check 2000 "lfm3 lfm3audio"', **big).returncode == 1
    assert "live-memory-under-floor" in _tier('vision_switch_check 200 ""', **big).stdout
    small = _tier('vision_switch_check 3000 lfm3', FW_DEVICE_TIER="small", FW_MEM_TOTAL_MIB="3800")
    assert "no-vision-profile" not in small.stdout


@pytest.mark.skipif(not shutil.which("git") or not shutil.which("sh"), reason="needs git and sh")
def test_large_tier_setup_writes_tier_serve_scripts(tmp_path):
    home, repo, bindir = tmp_path / "home", tmp_path / "familia" / "repo", tmp_path / "bin"
    home.mkdir(); bindir.mkdir(); (repo / "scripts" / "swarm").mkdir(parents=True)
    (repo / "scripts" / "swarm" / "swarm-pull").write_text("VERSION = 'test'\n", encoding="utf-8")
    shutil.copytree(ROOT / "install" / "lib", repo / "install" / "lib")
    for name, body in (("gh", "exit 1"), ("llama-server", "echo 'version: test'")):
        (bindir / name).write_text("#!/bin/sh\n%s\n" % body, encoding="utf-8")
        os.chmod(bindir / name, 0o755)
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "-c", "user.email=dev@example.com", "-c", "user.name=t",
                    "commit", "-q", "-m", "stub"], check=True)
    env = {k: v for k, v in os.environ.items() if k not in ("FAMILIA_NODE_TYPE", "FW_NAME", "FAMILIA_HOST",
                                                             "XDG_CONFIG_HOME", "FAMILIA_ONESHOT_OUT", "FW_TEXT_KEY")}
    env.update({"HOME": str(home), "FW_HOME": str(home), "XDG_STATE_HOME": str(tmp_path / "state"),
                "FAMILIA_ROOT": str(tmp_path / "familia"), "FW_ALLOW_NON_TERMUX": "1",
                "FW_SKIP_REMOTE_NAMES": "1", "PATH": str(bindir) + os.pathsep + env.get("PATH", ""),
                "GIT_TERMINAL_PROMPT": "0", "FAMILIA_RAM_MIB": "8192", "FAMILIA_BACKEND": "cpu",
                "FW_DEVICE_TIER": "large"})
    r = _answer_tier(["sh", str(ROOT / "install/termux/worker/setup.sh"), "--no-pkg", "--no-model",
                      "--no-start", "--cpu"], env)
    assert r.returncode == 0, r.stderr
    swarm = home / "swarm"
    assert (swarm / "serve-text.sh").resolve() == (swarm / "serve-text-lfm3.sh").resolve()
    lfm = (swarm / "serve-text-lfm3.sh").read_text(encoding="utf-8")
    assert "-c ${FW_CTX:-128000} -np 1 -b 512 -ub 256 -t 3" in lfm
    assert "--spec-type draft-dflash2" in lfm
    assert (swarm / "serve-coder.sh").is_file() and (swarm / "serve-chat.sh").is_file()
    assert (swarm / "serve-omni.sh").is_file()
    flags = extra_line(swarm / "serve-text-lfm3.sh").split()
    assert flags[flags.index("--reasoning") + 1] == "on" and flags.count("--reasoning") == 1
    assert "--reasoning-budget" not in flags and "--temp" in flags and "--jinja" in flags
    vis = (swarm / "serve-vision.sh").read_text(encoding="utf-8")
    assert "-c ${FW_CTX:-128000} -np 1 -b 512 -ub 512 -t 3" in vis and "--mmproj" in vis
    conf = (swarm / "swarm-pull.conf").read_text(encoding="utf-8")
    assert "SWARM_MODEL_THREADS=3" in conf and "SWARM_MODEL_THINK=0" in conf
    assert (home / ".config" / "familia-worker" / "device-tier").read_text().strip() == "large"


def test_proto_runs_lfm3_tool_call_shapes():
    # Both shapes are verbatim LFM3-1.7B replies to "Give me the benchmark summary." (2026-12-08).
    a = "<tool_call>\n<function=RUN>\n<parameter=subcommand>\nbench\n</parameter>\n<parameter=args>\nsummary\n</parameter>\n</function>\n</tool_call>"
    b = "<tool_call>\n<function=RUN: ./familia bench summary>\n</parameter>\n</function>\n</tool_call>"
    for reply in (a, b):
        (line,) = protograph.parse_run_directives(reply)
        argv, why, info = protograph.vet_familia_command(line)
        assert argv == ["./familia", "bench", "summary"] and info["readonly"], why
    assert protograph.parse_run_directives("<tool_call>\n<function=scripts/menu-items.txt>\n</function>") == []
    argv, why, _ = protograph.vet_familia_command(
        protograph.parse_run_directives("<function=RUN><parameter=c>rm -rf x; y</parameter></function>")[0])
    assert argv is None and why
