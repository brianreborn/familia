"""scripts/engine-llama.sh: the one narrow interface to the pinned engine's llama-server."""
import os
import subprocess

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SH = os.path.join(ROOT, "scripts", "engine-llama.sh")


def fake_engine(tmp, rel="b11669", src="b11944", fetch_rc=0):
    e = tmp / "cbl"
    (e / "scripts").mkdir(parents=True)
    (e / "config").mkdir()
    (e / "config" / "llama-release.json").write_text('{\n  "tag": "%s",\n}\n' % rel)
    (e / "config" / "llama-pin.env").write_text("LLAMA_TAG=%s\n" % src)
    b = e / "bin" / ("llama-%s" % rel)
    b.mkdir(parents=True)
    (b / "llama-server").write_text("#!/bin/sh\n")
    (e / "scripts" / "fetch-llama.sh").write_text(
        '#!/bin/sh\necho "$@" > "%s/fetch.args"\n[ %d = 0 ] || exit %d\necho %s/llama-server\n' % (e, fetch_rc, fetch_rc, b))
    (e / "scripts" / "build-linux.sh").write_text(
        '#!/bin/sh\nmkdir -p build-familia/bin && printf "#!/bin/sh\\n" > build-familia/bin/llama-server '
        '&& chmod +x build-familia/bin/llama-server && echo "$FAMILIA_BACKEND" > built\n')
    return e


def run(e, *args):
    env = dict(os.environ, FAMILIA_ENGINE_DIR=str(e))
    return subprocess.run(["sh", SH, *args], capture_output=True, text=True, env=env)


def test_fetch_links_dest_and_prints_tag(tmp_path):
    e = fake_engine(tmp_path)
    d = tmp_path / "rt" / "b11669"
    r = run(e, "--dest", str(d), "--backend", "cpu", "--expect", "b11669")
    assert r.returncode == 0, r.stderr
    assert r.stdout.split()[0] == "b11669"
    assert os.path.realpath(d) == os.path.realpath(e / "bin" / "llama-b11669")
    assert (e / "fetch.args").read_text().split() == ["--variant", "cpu"]


def test_mismatch_stops_without_fetching(tmp_path):
    e = fake_engine(tmp_path)
    r = run(e, "--dest", str(tmp_path / "d"), "--expect", "b11539")
    assert r.returncode == 4
    assert "b11669" in r.stderr and "b11539" in r.stderr and "--build b11669" in r.stderr
    assert not (e / "fetch.args").exists() and not (tmp_path / "d").exists()


def test_no_asset_falls_back_to_source_build(tmp_path):
    e = fake_engine(tmp_path, fetch_rc=3)
    d = tmp_path / "d"
    r = run(e, "--dest", str(d), "--backend", "vulkan")
    assert r.returncode == 0, r.stderr
    assert r.stdout.split()[0] == "b11944" and (e / "built").read_text().strip() == "vulkan"
    assert os.path.realpath(d) == os.path.realpath(e / "build-familia" / "bin")


def test_fallback_build_must_match_expect(tmp_path):
    e = fake_engine(tmp_path, fetch_rc=3)
    r = run(e, "--dest", str(tmp_path / "d"), "--expect", "b11669")
    assert r.returncode == 4 and "b11944" in r.stderr and not (e / "built").exists()


def test_fetch_failure_is_not_a_fallback(tmp_path):
    e = fake_engine(tmp_path, fetch_rc=1)
    r = run(e, "--dest", str(tmp_path / "d"))
    assert r.returncode == 3 and not (e / "built").exists()


def test_dry_run_and_missing_engine(tmp_path):
    e = fake_engine(tmp_path)
    r = run(e, "--dest", str(tmp_path / "d"), "--dry-run")
    assert r.returncode == 0 and "[dry-run]" in r.stderr and not (tmp_path / "d").exists()
    assert not (e / "fetch.args").exists()
    assert run(tmp_path / "none", "--dest", "x").returncode == 3
    assert run(e, "--print-tags").stdout.strip() == "release b11669 source b11944"
