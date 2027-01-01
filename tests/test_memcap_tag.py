"""serve.sh memory cap follows the protect-desktop tag, never a host name."""
import os
import subprocess

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERVE = os.path.join(ROOT, "scripts", "serve.sh")


def _decide(tmp_path, hostname="other", tags=None, tagfile=None, memcap=None):
    src = open(SERVE).read()
    a = src.index('if [ -z "${FAMILIA_MEMCAP:-}" ]; then')
    b = src.index("# The model file must exist")
    fake = tmp_path / "bin"; fake.mkdir(exist_ok=True)
    (fake / "hostname").write_text("#!/bin/sh\necho %s\n" % hostname); (fake / "hostname").chmod(0o755)
    env = {"PATH": "%s:%s" % (fake, os.environ["PATH"]), "here": str(tmp_path)}
    if tags is not None: env["FAMILIA_TAGS"] = tags
    if tagfile is not None:
        (tmp_path / "local.tags").write_text(tagfile)
    if memcap is not None: env["FAMILIA_MEMCAP"] = memcap
    p = subprocess.run(["sh", "-c", src[a:b] + '\necho "$FAMILIA_MEMCAP"'], capture_output=True, text=True, env=env, timeout=30)
    return p.stdout.strip()


def test_tag_enables_cap_on_any_hostname(tmp_path):
    assert _decide(tmp_path, hostname="somebox", tags="protect-desktop") == "1"


def test_tag_file_enables_cap(tmp_path):
    assert _decide(tmp_path, tagfile="gpu:x\nprotect-desktop\n") == "1"


def test_former_laptop_name_without_tag_gets_no_cap(tmp_path):
    assert _decide(tmp_path, hostname="miryam") == "0"


def test_explicit_override_wins(tmp_path):
    assert _decide(tmp_path, tags="protect-desktop", memcap="0") == "0"
