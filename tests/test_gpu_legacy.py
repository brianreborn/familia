import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from safe_temp import safe_temp_parent  # noqa: E402


ROOT = Path(__file__).resolve().parents[1]
GPU = ROOT / "gpu-legacy"


def test_async_init_requires_event_synchronize():
    source = (GPU / "sm11_shim.c").read_text()
    guard = "!p_cuEventSynchronize"
    assert guard in source
    async_line = next(line for line in source.splitlines() if "if (!p_cuMemHostAlloc" in line)
    assert guard in async_line


def test_async_fence_has_a_bounded_failure_path():
    source = (GPU / "sm11_shim.c").read_text()
    assert "#define SM11_FENCE_TIMEOUT_MS 5000.0" in source
    fence = source.split("static int sm11_fence(void) {", 1)[1].split(
        "static unsigned char* pin_take", 1
    )[0]
    timeout = fence.split("if (sm11_time_ms() >= deadline) {", 1)[1].split(
        "\n        }", 1
    )[0]
    assert "g_ready = 0;" in timeout
    assert "g_pinoff = 0;" not in timeout
    assert "disabling GPU path" in source
    # the unbounded cuEventSynchronize fallback is gone from the fence
    assert "p_cuEventSynchronize(g_fev)" not in fence
    # every fence failure clears g_ready before returning -1
    assert fence.count("g_ready = 0;") == 3


def test_matvec_keeps_double_precision_timer():
    source = (GPU / "bench_matvec.c").read_text()
    assert "#define time_in_ms() sm11_time_ms()" in source
    assert "(long)sm11_time_ms()" not in source
    assert "double t0=time_in_ms();" in source
    assert "double t1=time_in_ms();" in source
    assert "double t2=time_in_ms();" in source
    assert "double t3=time_in_ms();" in source


def test_mapped_probe_reports_incomplete_timeout_as_na():
    source = (GPU / "test_mapped.c").read_text()
    assert "mapped_completed" in source
    assert "event_completed" in source
    assert "n/a (%d/200 complete)" in source


def test_gpu_make_separates_flags_and_supports_openmp_opt_out():
    makefile = (GPU / "Makefile").read_text()
    assert "SM11_CPPFLAGS = -I." in makefile
    assert "OPENMP ?= -fopenmp" in makefile
    assert "$(SM11_CPPFLAGS)" in makefile
    assert "$(OPENMP)" in makefile


def test_nvso_make_preserves_include_with_command_line_cflags():
    makefile = (GPU / "nvso" / "Makefile").read_text()
    assert "NVSO_CPPFLAGS = -Iinclude" in makefile
    assert "$(NVSO_CPPFLAGS)" in makefile
    assert "CFLAGS += -Iinclude" not in makefile


def test_make_dry_runs_keep_include_paths():
    for make in ("make", "bmake"):
        if shutil.which(make) is None:
            continue
        nvso = subprocess.run(
            [make, "-C", str(GPU / "nvso"), "-n", "CFLAGS=-O0", "tools"],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=True,
        )
        assert "-Iinclude" in nvso.stdout

        legacy = subprocess.run(
            [make, "-C", str(GPU), "-n", "OPENMP=", "CFLAGS=-O0", "all"],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=True,
        )
        assert "-I." in legacy.stdout


CC = shutil.which("cc") or shutil.which("gcc")
NVSOCTL = GPU / "nvso" / "tools" / "nvsoctl.c"


def _build(work, src, out, *extra):
    subprocess.run(
        [CC, "-O0", "-Wall", "-Wextra", "-Werror", *extra,
         "-I", str(GPU / "nvso" / "include"), "-o", str(out), str(src)],
        check=True, capture_output=True, text=True, timeout=120,
    )


@pytest.fixture
def work():
    path = Path(tempfile.mkdtemp(prefix="gpu-legacy-", dir=safe_temp_parent()))
    try:
        yield path
    finally:
        shutil.rmtree(path)


@pytest.mark.skipif(CC is None or not sys.platform.startswith("linux"),
                    reason="needs a C compiler on Linux")
def test_nvsoctl_list_reads_fixture_ids_only(work):
    exe = work / "nvsoctl"
    _build(work, NVSOCTL, exe)
    sysfs = work / "pci"
    for bdf, vendor, device in (
        ("0000:01:00.0", "0x10de", "0x0402"),
        ("0000:01:00.1", "0x10de", "0x0bea"),
        ("0000:00:02.0", "0x8086", "0x0412"),
    ):
        d = sysfs / bdf
        d.mkdir(parents=True)
        (d / "vendor").write_text(vendor + "\n")
        (d / "device").write_text(device + "\n")
    env = {"PATH": "/usr/bin:/bin", "NVSO_PCI_SYSFS_ROOT": str(sysfs)}
    p = subprocess.run([str(exe), "-l"], env=env, capture_output=True, text=True, timeout=30)
    assert p.returncode == 0, p.stderr
    lines = sorted(line.strip() for line in p.stdout.splitlines()[1:])
    assert lines == [
        "2 NVIDIA PCI function(s)",
        "vendor=0x10de device=0x0402",
        "vendor=0x10de device=0x0bea",
    ]
    assert "0000:" not in p.stdout and str(work) not in p.stdout
    assert "not driver/CUDA availability" in p.stdout
    # -l never opens the control device and refuses to combine with -n
    p = subprocess.run([str(exe), "-l", "-n"], env=env, capture_output=True, text=True, timeout=30)
    assert p.returncode == 1
    empty = work / "empty"
    empty.mkdir()
    p = subprocess.run([str(exe), "-l"], env={**env, "NVSO_PCI_SYSFS_ROOT": str(empty)},
                       capture_output=True, text=True, timeout=30)
    assert p.returncode == 0 and "no NVIDIA PCI functions found" in p.stdout


@pytest.mark.skipif(CC is None, reason="needs a C compiler")
def test_nvsoctl_freebsd_pciconf_parser(work):
    source = NVSOCTL.read_text()
    start = source.index("static int\nparse_pci_field")
    end = source.index("#endif", start)
    harness = work / "parse.c"
    harness.write_text(
        "#include <errno.h>\n#include <stdio.h>\n#include <stdlib.h>\n#include <string.h>\n"
        + source[start:end]
        + "int main(int argc, char **argv) { unsigned long v, d;\n"
        "  (void)argc; if (!parse_pci_ids(argv[1], &v, &d)) { puts(\"none\"); return 0; }\n"
        "  printf(\"%04lx:%04lx\\n\", v, d); return 0; }\n"
    )
    exe = work / "parse"
    _build(work, harness, exe)
    cases = {
        "vgapci0@pci0:1:0:0: class=0x030000 rev=0xa1 hdr=0x00 vendor=0x10de device=0x0402"
        " subvendor=0x1043 subdevice=0x82c3": "10de:0402",
        "vgapci0@pci0:1:0:0: class=0x030000 card=0x82c31043 chip=0x040210de rev=0xa1": "10de:0402",
        "none0@pci0:0:31:3: class=0x0c0500 subvendor=0x10de subdevice=0x0001": "none",
    }
    for line, want in cases.items():
        p = subprocess.run([str(exe), line], capture_output=True, text=True, timeout=30)
        assert p.stdout.strip() == want, line
    assert "popen(NVSO_PCICONF_COMMAND" in source
    assert '"/sbin/pciconf -l"' in source
