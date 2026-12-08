"""Smoke test for the HVVRAM Stage 2/3 userspace simulator (no nvso.ko, no device)."""
from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from safe_temp import safe_temp_parent

ROOT = Path(__file__).resolve().parents[1]
NVSO = ROOT / "gpu-legacy" / "nvso"
SIM = NVSO / "tools" / "nvso_stage2_sim.c"
CC = shutil.which("cc") or shutil.which("gcc")


def test_makefile_builds_and_cleans_sim():
    makefile = (NVSO / "Makefile").read_text()
    assert "tools: tools/nvsoctl tools/nvso_stage2_sim" in makefile
    assert "tools/nvso_stage2_sim: tools/nvso_stage2_sim.c include/nvso.h" in makefile
    assert "rm -f tools/nvsoctl tools/nvso_stage2_sim" in makefile
    assert "tools/nvso_stage2_sim" in (NVSO / ".gitignore").read_text().splitlines()


@pytest.mark.skipif(CC is None, reason="needs a C compiler")
def test_sim_builds_strict_and_round_trips():
    work = Path(tempfile.mkdtemp(prefix="nvso-sim-", dir=safe_temp_parent()))
    try:
        exe = work / "nvso_stage2_sim"
        subprocess.run(
            [CC, "-O2", "-Wall", "-Wextra", "-Werror", "-Wmissing-prototypes",
             "-I", str(NVSO / "include"), "-o", str(exe), str(SIM)],
            check=True, capture_output=True, text=True, timeout=120,
        )
        p = subprocess.run([str(exe)], capture_output=True, text=True, timeout=30)
        assert p.returncode == 0, p.stderr
        assert p.stdout.strip() == "nvso-stage2-sim: ok (lba_window=64*512B posted=2 bytes=8192)"
    finally:
        shutil.rmtree(work)
