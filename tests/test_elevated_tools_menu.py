"""The menu toggle for allow_elevated_tools (#199): registered, off by default, asks for confirmation."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import elevated_tools as ET  # noqa: E402


def test_menu_item_is_registered_and_wired_to_the_setting():
    items = (ROOT / "scripts" / "menu-items.txt").read_text(encoding="utf-8").splitlines()
    row = [l for l in items if l.startswith("adv.router-elevated-tools|")]
    assert len(row) == 1
    key, group, label, cmd, *_ = row[0].split("|")
    assert cmd == "PY scripts/elevated_tools.py toggle" and label == ET.MENU_LABEL
    assert "off by default" in label and "confirmation" in label
    assert "adv.router-elevated-tools|models|" in (ROOT / "scripts" / "menu-categories.txt").read_text(encoding="utf-8")
