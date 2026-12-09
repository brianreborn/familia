"""storage.yaml: pinned roots by intent, default fallback, tags, no tilde."""
import os, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import storage  # noqa: E402


def _cfg(tmp_path, monkeypatch, text=None):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / ".config"))
    p = tmp_path / ".config" / "familia" / "storage.yaml"
    if text is not None:
        p.parent.mkdir(parents=True)
        p.write_text(text)
    return p


def test_missing_or_empty_file_is_default_fallback(tmp_path, monkeypatch):
    p = _cfg(tmp_path, monkeypatch)
    assert not storage.has_config()
    d, _ = storage.resolve("models")
    assert d == str(tmp_path / ".local/share/familia/models")
    p.parent.mkdir(parents=True)
    p.write_text("")
    assert not storage.has_config()
    d, _ = storage.resolve("slots")
    assert d == str(tmp_path / ".local/share/familia/slots")
    assert oct(os.stat(d).st_mode & 0o777) == "0o700"


def test_first_usable_root_per_intent_and_missing_root_warns(tmp_path, monkeypatch):
    fast = tmp_path / "fast"
    fast.mkdir()
    _cfg(tmp_path, monkeypatch, "version: 1\nroots:\n  - path: %s/gone/deeper\n    for: [models]\n"
         "  - path: %s\n    for: [models, slots]\n  - path: .local/share/familia\n    for: [all]\n"
         % (tmp_path / "no-such-parent-file", fast))
    (tmp_path / "no-such-parent-file").write_text("x")  # parent is a file: root cannot be created
    d, notes = storage.resolve("models")
    assert d == str(fast / "models")
    assert any("trying the next root" in n for n in notes)
    d, _ = storage.resolve("kv")
    assert d == str(tmp_path / ".local/share/familia/kv")


def test_tilde_and_unknown_intent_rejected():
    _, errs = storage.parse({"version": 1, "roots": [{"path": "~/.local/share/familia", "for": ["all"]}]})
    assert any("drop the '~'" in e for e in errs)
    _, errs = storage.parse({"version": 1, "roots": [{"path": "/x", "for": ["weights"]}]})
    assert any("unknown intent" in e for e in errs)


def test_tag_matching_fixture(tmp_path, monkeypatch):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir(); b.mkdir()
    _cfg(tmp_path, monkeypatch, "version: 1\nroots:\n  - path: %s\n    for: [models]\n    tags: [qwen4]\n"
         "  - path: %s\n    for: [all]\n" % (a, b))
    assert storage.resolve("models", ["qwen4"])[0] == str(a / "models")
    assert storage.resolve("models", ["other"])[0] == str(b / "models")
    assert storage.resolve("models", [])[0] == str(b / "models")  # tagged root does not serve untagged models
    _, errs = storage.parse({"version": 1, "roots": [{"path": "/x", "for": ["all"], "tags": ["Bad_Tag"]}]})
    assert any("invalid tag" in e for e in errs)


def test_new_download_goes_to_models_root_with_symlink(tmp_path, monkeypatch):
    fast = tmp_path / "fast"
    fast.mkdir()
    normal = tmp_path / ".local/share/gguf/hf-meta/ORG--N/abc/m.gguf"
    _cfg(tmp_path, monkeypatch, "version: 1\nroots:\n  - path: %s\n    for: [models]\n  - path: .local/share/familia\n    for: [all]\n" % fast)
    w, link = storage.place_new_download(str(normal))
    assert w == str(fast / "models/.local/share/gguf/hf-meta/ORG--N/abc/m.gguf") and link == str(normal)
    Path(w).write_bytes(b"gguf")
    storage.link_normal(w, link)
    assert normal.is_symlink() and normal.read_bytes() == b"gguf"
    assert storage.place_new_download(str(normal)) == (str(normal), None)  # existing: untouched


def test_setup_no_tty_writes_default_and_never_overwrites(tmp_path, monkeypatch):
    p = _cfg(tmp_path, monkeypatch)
    storage.setup(ask=lambda prompt: None)
    text = p.read_text()
    assert "path: \".local/share/familia\"" in text and "path: ~" not in text and "path: \"~" not in text
    storage.setup(ask=lambda prompt: "/somewhere")
    assert p.read_text() == text
