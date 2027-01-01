"""install/lib/cpu-accel.sh detection and the host-graph CPU thread default."""
import os
import pathlib
import subprocess
import sys

import pytest
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
ACCEL = ROOT / "install" / "lib" / "cpu-accel.sh"
HOST_GRAPH = ROOT / "install" / "lib" / "host-graph.py"

AMX = "flags\t\t: fpu sse avx avx2 fma avx512f avx512_vnni avx512_bf16 avx512vbmi avx_vnni amx_tile amx_int8 amx_bf16\n"
AVX512 = "flags\t\t: fpu sse avx avx2 fma avx512f avx512_vnni\n"
AVX2 = "flags\t\t: fpu sse avx avx2 fma\n"


def run(cpuinfo, *args, **env):
    e = dict(os.environ, FAMILIA_CPUINFO=str(cpuinfo))
    e.update(env)
    return subprocess.run(["sh", str(ACCEL), *args], capture_output=True, text=True, env=e)


def cpuinfo(tmp_path, text):
    p = tmp_path / "cpuinfo"
    p.write_text("processor\t: 0\n" + text)
    return p


x86 = pytest.mark.skipif(os.uname().machine not in ("x86_64", "amd64"), reason="x86 only")


@x86
def test_detect_amx(tmp_path):
    r = run(cpuinfo(tmp_path, AMX), "detect")
    assert r.returncode == 0
    assert "amx" in r.stdout.split() and "avx512" in r.stdout.split()
    f = run(cpuinfo(tmp_path, AMX), "flags").stdout
    for flag in ("-DGGML_NATIVE=ON", "-DGGML_AMX_TILE=ON", "-DGGML_AMX_INT8=ON", "-DGGML_AVX512=ON", "-DGGML_AVX512_VNNI=ON"):
        assert flag in f


@x86
def test_detect_avx512_without_amx(tmp_path):
    f = run(cpuinfo(tmp_path, AVX512), "flags").stdout
    assert "-DGGML_AVX512=ON" in f and "AMX" not in f
    assert run(cpuinfo(tmp_path, AVX512), "wanted").returncode == 0


@x86
def test_avx2_only_keeps_prebuilt(tmp_path):
    assert run(cpuinfo(tmp_path, AVX2), "wanted").returncode != 0


@x86
def test_disabled_by_env(tmp_path):
    assert run(cpuinfo(tmp_path, AMX), "wanted", FAMILIA_CPU_ACCEL="0").returncode != 0


def test_threads_is_cpu_count():
    out = subprocess.run(["sh", str(ACCEL), "threads"], capture_output=True, text=True).stdout.strip()
    assert int(out) == (os.cpu_count() or 1)


def host_graph(tmp_path, cpuinfo_text, **env):
    out = tmp_path / "out"
    e = dict(os.environ, FAMILIA_CPUINFO=str(cpuinfo(tmp_path, cpuinfo_text)))
    e.update(env)
    r = subprocess.run([sys.executable, str(HOST_GRAPH), "--repo", str(ROOT), "--out", str(out)],
                       capture_output=True, text=True, env=e)
    assert r.returncode == 0, r.stderr
    g = yaml.safe_load((out / ("graph-%s.yaml" % r.stdout.strip())).read_text())
    return r.stdout.strip(), g


@x86
def test_local_sample_cpu_nodes_get_all_threads(tmp_path):
    stem, g = host_graph(tmp_path, AMX)
    if stem != "local":
        pytest.skip("this checkout resolves to a named host graph")
    ncpu = os.cpu_count() or 1
    for name, node in g["nodes"].items():
        if (node.get("offload") or {}).get("backend") == "cpu" and "threads" in node:
            assert node["threads"] == max(ncpu, 2), name


@x86
def test_thread_default_can_be_kept(tmp_path):
    stem, g = host_graph(tmp_path, AMX, FAMILIA_CPU_THREADS="graph")
    if stem != "local":
        pytest.skip("named host graph")
    assert g["nodes"]["coder"]["threads"] == 2
