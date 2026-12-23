"""One-shot tier: memory and backend, one terminal confirm, written parameters."""
import hashlib
import json
import os
import select
import subprocess
import sys
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "install", "lib"))
import oneshot  # noqa: E402

SH = os.path.join(ROOT, "install", "lib", "oneshot.sh")
MEDIUM = json.load(open(oneshot.MEDIUM_REGISTRY, encoding="utf-8"))


def _prop(ram, backend, **extra):
    env = {"FAMILIA_RAM_MIB": str(ram), "FAMILIA_BACKEND": backend}
    env.update(extra)
    return oneshot.propose(env)


def test_tier_follows_memory_not_a_host_name():
    low = _prop(8192, "cpu", FAMILIA_HOST="galaxy9", HOSTNAME="box")
    high = _prop(20000, "cpu", FAMILIA_HOST="galaxy9", HOSTNAME="box")
    assert low["tier"] == "small" and low["family"] == "lfm"
    # Every device gets the small LFM3 install when that tier fits.
    assert high["tier"] == "small" and high["family"] == "lfm"
    assert "medium" in high["fits"]
    assert "galaxy9" not in oneshot.format_proposal(low)
    assert "box" not in oneshot.format_proposal(high)


def test_medium_bytes_come_from_the_registry_row():
    prop = _prop(20000, "cpu")
    row = prop["rows"]["medium"]
    assert row["sha256"] == MEDIUM["sha256"]
    assert row["bytes"] == MEDIUM["bytes"]
    assert row["repo"] == MEDIUM["repo"]
    assert row["url"].startswith("https://")
    assert prop["budget_mib"] >= oneshot.need_mib("medium", row)


def test_small_has_no_invented_sha256():
    prop = _prop(8192, "cpu")
    row = prop["rows"]["small"]
    assert row["sha256"] == "b22df65673b54ed326f18f74826d76f3b65dadc237ffd6306cd52be04544827d"
    assert row["url"].startswith("https://huggingface.co/AtomicChat/LFM3-1.7B-Uncensored-GGUF/")
    assert row["repo"] == "AtomicChat/LFM3-1.7B-Uncensored-GGUF"
    assert row["stack"] == "LFM3-coder,LFM3-chat,LFM3-DFlash2,LFM3-VL,LFM3-Omni"


def test_unreadable_memory_refuses():
    with pytest.raises(oneshot.TierError, match="unreadable"):
        oneshot.propose({}, meminfo_text="not a meminfo file\n")


def test_total_memory_subtracts_the_reserve():
    reading = oneshot.memory_reading({}, meminfo_text="MemTotal: %s kB\n" % (8192 * 1024))
    assert reading == (8192, "total")
    assert oneshot.budget_mib(8192, "total") == 8192 - 3072
    prop = oneshot.propose({}, meminfo_text="MemTotal: %s kB\n" % (8192 * 1024), backend_raw="cpu")
    assert prop["tier"] == "small"
    assert prop["budget_mib"] == 5120


def test_nothing_that_fits_is_refused():
    with pytest.raises(oneshot.TierError, match="no official tier"):
        _prop(512, "cpu")


def test_phone_tier_is_offered_below_the_official_floor():
    low = _prop(2081, "cpu")
    assert low["tier"] == "phone"
    row = low["rows"]["phone"]
    assert row["stack"] == "LFM3-coder,LFM3-chat,LFM3-DFlash2,LFM3-VL,LFM3-Omni"
    assert row["file"] == "LFM3-1.7B-Uncensored-AD-Q4_K_M.gguf"
    assert row["sha256"] == "b22df65673b54ed326f18f74826d76f3b65dadc237ffd6306cd52be04544827d"
    phone_need = oneshot.need_mib("phone", row)
    small_need = oneshot.need_mib("small", low["rows"]["small"])
    assert small_need == 2992
    assert phone_need <= 2081
    assert phone_need > 512
    text = oneshot.format_proposal(low)
    assert "tier=phone" in text
    assert "stack=LFM3-coder,LFM3-chat,LFM3-DFlash2,LFM3-VL,LFM3-Omni" in text
    assert _prop(small_need, "cpu")["tier"] == "small"
    with pytest.raises(oneshot.TierError, match="no official tier"):
        _prop(phone_need - 1, "cpu")


def test_forbidden_gpu_stays_on_cpu_parameters():
    prop = _prop(8192, "cuda-sm11-ptx")
    assert prop["backend"] == "cpu" and prop["backend_note"] == "forbidden-gpu"
    args = oneshot.llama_args(prop, "small")
    assert args[:4] == ["-c", "128000", "--jinja"]
    assert "-cmoe" not in args and "--moe-cache-mib" not in args and "-lm" not in args


def test_gpu_backend_does_not_repeat_moe_cache_flags(tmp_path):
    prop = _prop(8192, "cuda")
    assert prop["backend"] == "cuda"
    oneshot.write_tier(prop, "small", str(tmp_path))
    tokens = (tmp_path / "llama.args").read_text(encoding="ascii").split()
    assert tokens == ["-c", "128000", "--jinja"]
    for flag in ("-cmoe", "--cpu-moe", "--moe-cache-mib", "-lm", "--load-mode"):
        assert flag not in tokens
    assert oneshot.MOE_CACHE_ARGV == "validate_graph.moe_cache_argv"
    conf = (tmp_path / "tier.conf").read_text(encoding="ascii")
    assert "class=primary" in conf
    assert "sidecar_class=sidecar" in conf
    assert "sidecar_budget_mib=256" in conf
    assert "tools_hook=install/lib/tools-hook.sh" in conf
    graph = (tmp_path / "graph-node.yaml").read_text(encoding="ascii")
    assert "class: primary" in graph and "class: sidecar" in graph
    assert "hosts:" not in graph


def test_oversized_tier_is_refused(tmp_path):
    prop = _prop(8192, "cpu")
    with pytest.raises(oneshot.TierError, match="does not fit"):
        oneshot.write_tier(prop, "medium", str(tmp_path))
    assert not (tmp_path / "tier.conf").exists()


def test_bad_sha_deletes_the_partial(tmp_path):
    payload = tmp_path / "blob"
    payload.write_bytes(b"abc")
    dest = tmp_path / "out" / "model.gguf"
    with pytest.raises(oneshot.TierError, match="mismatch"):
        oneshot.fetch_verified(payload.as_uri(), str(dest), "0" * 64)
    assert not dest.exists()
    assert not os.path.exists(str(dest) + ".partial")


def test_matching_sha_renames_into_place(tmp_path):
    payload = tmp_path / "blob"
    payload.write_bytes(b"abc")
    digest = hashlib.sha256(b"abc").hexdigest()
    dest = tmp_path / "out" / "model.gguf"
    oneshot.fetch_verified(payload.as_uri(), str(dest), digest)
    assert dest.read_bytes() == b"abc"


def test_shell_help_and_unknown_flag():
    ok = subprocess.run(["sh", SH, "--help"], capture_output=True, text=True)
    assert ok.returncode == 0
    assert "--dry-run" in ok.stdout and "--out" in ok.stdout
    bad = subprocess.run(["sh", SH, "--yes"], capture_output=True, text=True)
    assert bad.returncode != 0
    assert "unknown" in bad.stderr
    text = open(SH, encoding="utf-8").read()
    assert "HERMES_ACCEPT_LICENSES:-1" in text
    assert "FAMILIA_SKIP" not in text


def _pty(argv, env, answer, timeout=8):
    import pty
    pid, fd = pty.fork()
    if pid == 0:
        os.execvpe(argv[0], argv, env)
    buf = b""
    sent = False
    deadline = time.time() + timeout
    try:
        while time.time() < deadline:
            ready, _, _ = select.select([fd], [], [], 0.2)
            if fd not in ready:
                continue
            try:
                chunk = os.read(fd, 4096)
            except OSError:
                break
            if not chunk:
                break
            buf += chunk
            if not sent and b"type yes" in buf:
                os.write(fd, answer.encode("ascii"))
                sent = True
        else:
            os.kill(pid, 15)
    finally:
        try:
            _, status = os.waitpid(pid, 0)
        except ChildProcessError:
            status = 1
        try:
            os.close(fd)
        except OSError:
            pass
    code = os.waitstatus_to_exitcode(status)
    return code, buf.decode("utf-8", errors="replace"), sent


def _child_env(tmp_path, **extra):
    env = os.environ.copy()
    env["HOME"] = str(tmp_path)
    env["TMPDIR"] = str(tmp_path)
    env.pop("XDG_CONFIG_HOME", None)
    env.pop("FAMILIA_ONESHOT_OUT", None)
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHON"] = sys.executable
    env["FAMILIA_ONESHOT_DOWNLOAD"] = "0"
    env.update(extra)
    return env


def test_one_pass_confirm_writes_the_tier(tmp_path):
    env = _child_env(tmp_path, FAMILIA_RAM_MIB="8192", FAMILIA_BACKEND="cpu")
    code, out, sent = _pty(["sh", SH], env, "yes\n")
    assert sent and code == 0, out
    conf = tmp_path / ".config" / "familia" / "tier.conf"
    text = conf.read_text(encoding="ascii")
    assert "tier=small" in text
    assert "download=ready" in text
    args = (tmp_path / ".config" / "familia" / "llama.args").read_text(encoding="ascii")
    assert "-c\n128000\n" in args
    assert "-cmoe" not in args
    code2, out2, sent2 = _pty(["sh", SH], env, "yes\n")
    assert sent2 and code2 == 0, out2
    assert conf.read_text(encoding="ascii") == text


def test_one_pass_gpu_leaves_moe_flags_to_the_graph(tmp_path):
    env = _child_env(tmp_path, FAMILIA_RAM_MIB="8192", FAMILIA_BACKEND="vulkan")
    code, out, sent = _pty(["sh", SH], env, "yes\n")
    assert sent and code == 0, out
    args = (tmp_path / ".config" / "familia" / "llama.args").read_text(encoding="ascii")
    assert "-c\n128000\n" in args
    for flag in ("-cmoe", "--moe-cache-mib", "-lm"):
        assert flag not in args


def test_declined_confirm_writes_nothing(tmp_path):
    env = _child_env(tmp_path, FAMILIA_RAM_MIB="8192", FAMILIA_BACKEND="cpu")
    code, out, sent = _pty(["sh", SH], env, "no\n")
    assert sent and code != 0, out
    assert "not confirmed" in out
    assert not (tmp_path / ".config" / "familia" / "tier.conf").exists()


def test_low_memory_confirm_writes_the_phone_tier_without_a_download(tmp_path):
    env = _child_env(tmp_path, FAMILIA_RAM_MIB="2081", FAMILIA_BACKEND="cpu")
    code, out, sent = _pty(["sh", SH], env, "yes\n")
    assert sent and code == 0, out
    assert "LFM3-coder" in out and "LFM3-Omni" in out
    conf = (tmp_path / ".config" / "familia" / "tier.conf").read_text(encoding="ascii")
    assert "tier=phone" in conf
    assert "stack=LFM3-coder,LFM3-chat,LFM3-DFlash2,LFM3-VL,LFM3-Omni" in conf
    assert "download=ready" in conf
    args = (tmp_path / ".config" / "familia" / "llama.args").read_text(encoding="ascii")
    assert "--jinja" in args
    assert "-cmoe" not in args
    assert not (tmp_path / ".config" / "familia" / "models").exists()
    graph = (tmp_path / ".config" / "familia" / "graph-node.yaml").read_text(encoding="ascii")
    assert "LFM3-1.7B-Uncensored-AD-Q4_K_M.gguf" in graph
    assert "LFM3-1.7B" in graph
    assert "hosts:" not in graph
    script = open(SH, encoding="utf-8").read()
    assert "FAMILIA_SKIP" not in script
    assert "--yes" not in script


def test_dry_run_does_not_prompt_or_write(tmp_path):
    env = _child_env(tmp_path, FAMILIA_RAM_MIB="8192", FAMILIA_BACKEND="cpu")
    proc = subprocess.run(["sh", SH, "--dry-run"], capture_output=True, text=True, env=env, timeout=20)
    assert proc.returncode == 0, proc.stderr
    assert "tier=small" in proc.stdout
    assert "type yes" not in proc.stdout and "type yes" not in proc.stderr
    assert not (tmp_path / ".config" / "familia").exists()


def test_call_oneshot_without_a_terminal_skips_and_succeeds(tmp_path):
    """--yes / a pipe with no tty must not abort the install before start.sh."""
    import shutil as _sh
    if not _sh.which("setsid"):
        pytest.skip("setsid missing")
    lib = os.path.join(os.path.dirname(SH), "call-oneshot.sh")
    env = _child_env(tmp_path, FAMILIA_RAM_MIB="8192", FAMILIA_BACKEND="cpu")
    proc = subprocess.run(
        ["setsid", "-w", "sh", "-c", '. "$1"; call_oneshot 0 "$2"', "sh", lib, SH],
        env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    assert "skipped: no terminal" in proc.stderr
    assert not (tmp_path / ".config" / "familia" / "tier.conf").exists()
