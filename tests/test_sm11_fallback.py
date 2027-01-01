"""Behavior of the SM11 GPU fallback in gpu-legacy/run.c, with no GPU.

run.c is built against a fake sm11 shim whose sm11_forward fails at a chosen position
(env FAKE_SM11_FAIL_POS) and otherwise "succeeds" with zero logits, like a GPU whose
KV cache lives only on the device. A tiny random llama2.c model drives the real CPU
path. After the failure the CPU must continue with a correct KV cache (the output
equals a pure CPU run), or stop with an explicit error. It must never keep going with
an empty cache and print wrong text.
"""
from __future__ import annotations

import random
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from safe_temp import safe_temp_parent  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
GPU = ROOT / "gpu-legacy"
CC = shutil.which("cc") or shutil.which("gcc")

pytestmark = pytest.mark.skipif(
    CC is None or not sys.platform.startswith("linux"), reason="needs a C compiler on Linux"
)

FAKE_SHIM = r"""
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "sm11_shim.h"
static int g_vocab;
int sm11_register(const void* base, size_t nbytes) { (void)base; (void)nbytes; return 0; }
int sm11_init(const Sm11Config* cfg, float* a, float* b, float* c, float* d, float* e, float* f,
              float* g, float* h, float* i, float* j, float* k, float* l)
{ (void)a; (void)b; (void)c; (void)d; (void)e; (void)f; (void)g; (void)h; (void)i; (void)j;
  (void)k; (void)l; g_vocab = cfg->vocab_size; return 0; }
int sm11_forward(int token, int pos, float* logits_out)
{
    const char* f = getenv("FAKE_SM11_FAIL_POS");
    (void)token;
    if (f && pos >= atoi(f)) return -1;   /* fence timeout: the GPU is gone from here on */
    memset(logits_out, 0, (size_t)g_vocab * sizeof(float));
    return 0;
}
int sm11_matmul(float* xout, const float* x, const float* w, int n, int d)
{ (void)xout; (void)x; (void)w; (void)n; (void)d; return -1; }
"""

VOCAB = 260  # 0 unk, 1 bos, 2 eos, 3..258 byte tokens, 259 the dummy-prefix space


def write_model(path: Path) -> None:
    dim, hidden, layers, heads, kv_heads, seq_len = 16, 32, 2, 4, 2, 48
    head_size = dim // heads
    kv_dim = dim * kv_heads // heads
    rng = random.Random(1234)

    def mat(n: int) -> list[float]:
        return [rng.gauss(0.0, 0.5) for _ in range(n)]

    parts = [
        mat(VOCAB * dim),
        [1.0] * (layers * dim),
        mat(layers * dim * dim),
        mat(layers * dim * kv_dim),
        mat(layers * dim * kv_dim),
        mat(layers * dim * dim),
        [1.0] * (layers * dim),
        mat(layers * dim * hidden),
        mat(layers * hidden * dim),
        mat(layers * dim * hidden),
        [1.0] * dim,
        [0.0] * (seq_len * head_size),  # old RoPE tables, skipped by the loader
    ]
    blob = struct.pack("7i", dim, hidden, layers, heads, kv_heads, VOCAB, seq_len)
    for part in parts:
        blob += struct.pack("%df" % len(part), *part)
    path.write_bytes(blob)


def write_tokenizer(path: Path) -> None:
    pieces = [b"<unk>", b"<s>", b"</s>"] + [b"<0x%02X>" % i for i in range(256)] + [b" "]
    assert len(pieces) == VOCAB
    blob = struct.pack("i", 8)
    for piece in pieces:
        blob += struct.pack("fi", 0.0, len(piece)) + piece
    path.write_bytes(blob)


@pytest.fixture(scope="module")
def built():
    work = Path(tempfile.mkdtemp(prefix="sm11-fallback-", dir=safe_temp_parent()))
    try:
        (work / "fake_shim.c").write_text(FAKE_SHIM)
        exe = work / "run_fake"
        subprocess.run(
            [CC, "-O1", "-I", str(GPU), "-o", str(exe), str(GPU / "run.c"),
             str(work / "fake_shim.c"), "-lm"],
            check=True, capture_output=True, text=True, timeout=180,
        )
        write_model(work / "model.bin")
        write_tokenizer(work / "tok.bin")
        yield work
    finally:
        shutil.rmtree(work)


def generate(work: Path, gpu: bool, fail_pos: int | None):
    env = {"PATH": "/usr/bin:/bin", "LC_ALL": "C"}
    if gpu:
        env["FAMILIA_GPU"] = "1"
    if fail_pos is not None:
        env["FAKE_SM11_FAIL_POS"] = str(fail_pos)
    return subprocess.run(
        [str(work / "run_fake"), str(work / "model.bin"), "-z", str(work / "tok.bin"),
         "-t", "0", "-s", "1", "-n", "40", "-i", "abcdefghij"],
        env=env, capture_output=True, text=True, timeout=60,
    )


def test_cpu_reference_runs(built):
    p = generate(built, gpu=False, fail_pos=None)
    assert p.returncode == 0, p.stderr
    assert "backend: cpu" in p.stderr
    assert len(p.stdout.strip()) > 0


def test_mid_sequence_fence_failure_rebuilds_cpu_kv_cache(built):
    ref = generate(built, gpu=False, fail_pos=None)
    # the prompt is 12 tokens, so positions 0..10 are forced prompt tokens and the GPU
    # logits are ignored there; the failure at position 7 hits the middle of the prompt
    for fail_pos in (7, 11):
        p = generate(built, gpu=True, fail_pos=fail_pos)
        assert "backend: cuda-sm11" in p.stderr
        assert "sm11_forward failed at position %d" % fail_pos in p.stderr
        assert "rebuilding the CPU KV cache" in p.stderr
        assert p.returncode == 0, p.stderr
        assert p.stdout == ref.stdout, (fail_pos, p.stdout, ref.stdout)


def test_failure_at_first_position_continues_on_cpu(built):
    ref = generate(built, gpu=False, fail_pos=None)
    p = generate(built, gpu=True, fail_pos=0)
    assert p.returncode == 0, p.stderr
    assert "failed at position 0" in p.stderr
    assert p.stdout == ref.stdout


def test_unrecoverable_fallback_is_an_explicit_error():
    src = (GPU / "run.c").read_text()
    assert "cannot be rebuilt; aborting" in src
    assert "exit(EXIT_FAILURE)" in src.split("cannot be rebuilt; aborting", 1)[1].split("}", 1)[0]
    # the old silent path is gone
    assert 'falling back\\n"); g_use_gpu = 0;' not in src
