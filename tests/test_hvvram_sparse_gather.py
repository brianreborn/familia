"""Checks for the reboot-comparable HVVRAM sparse-gather benchmark."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "perf" / "hvvram_sparse_gather.py"

pytestmark = pytest.mark.skipif(
    not hasattr(__import__("signal"), "SIGALRM"),
    reason="benchmark timeout uses SIGALRM",
)


def run_bench(tmp_path: Path, *extra: str) -> subprocess.CompletedProcess[str]:
    table = tmp_path / "table.bin"
    output = tmp_path / "report.json"
    cmd = [
        sys.executable, str(SCRIPT),
        "--file", str(table),
        "--rows", "32",
        "--row-bytes", "64",
        "--gathers", "16",
        "--timeout", "10",
        "--output", str(output),
        *extra,
    ]
    return subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, check=False)


def test_warm_run_records_schema_2_provenance_and_matching_digests(tmp_path: Path) -> None:
    result = run_bench(tmp_path)
    assert result.returncode == 0, result.stderr
    report = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))
    assert report["schema"] == 2
    assert report["experiment"] == "hvvram-sparse-gather"
    assert report["cache"] == "warm"
    provenance = report["provenance"]
    assert provenance["platform"]
    assert provenance["machine"]
    assert provenance["kernel"]
    assert "boot_id" in provenance
    assert provenance["file_device"] == os.stat(tmp_path / "table.bin").st_dev
    assert provenance["filesystem_block_bytes"] > 0
    assert provenance["filesystem_free_bytes"] >= 0
    modes = [row["mode"] for row in report["results"]]
    assert modes == ["mmap", "pread", "load"]
    digests = {row["sha256"] for row in report["results"]}
    assert len(digests) == 1
    assert all(row["status"] == "ok" for row in report["results"])


def test_cold_run_requires_explicit_drop_command(tmp_path: Path) -> None:
    result = run_bench(tmp_path, "--cache", "cold")
    assert result.returncode != 0
    assert "drop-cache-command" in (result.stderr + result.stdout)


def test_cold_run_creates_table_before_reset_and_resets_each_arm(tmp_path: Path) -> None:
    log = tmp_path / "drops.log"
    table = tmp_path / "table.bin"
    drop_script = tmp_path / "drop.py"
    drop_script.write_text(
        "from pathlib import Path\n"
        f"table = Path({str(table)!r})\n"
        f"log = Path({str(log)!r})\n"
        "state = 'present' if table.exists() and table.stat().st_size else 'missing'\n"
        "with log.open('a', encoding='utf-8') as stream:\n"
        "    stream.write(state + '\\n')\n",
        encoding="utf-8",
    )
    result = run_bench(
        tmp_path, "--cache", "cold",
        "--drop-cache-command", f"{sys.executable} {drop_script}",
    )
    assert result.returncode == 0, result.stderr + result.stdout
    drops = log.read_text(encoding="utf-8").splitlines()
    assert drops == ["present", "present", "present"]
    report = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))
    assert report["schema"] == 2
    assert report["cache"] == "cold"
    assert [row["mode"] for row in report["results"]] == ["mmap", "pread", "load"]
