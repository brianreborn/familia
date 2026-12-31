"""Explicit vl/vision/omni routes must resolve to the swap-group member."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import graph_router as gr


def _router():
    cfg = {
        "routes": {},
        "nodes": {
            "vl--node": {"url": "http://127.0.0.1:18110"},
            "vision--node": {"url": "http://127.0.0.1:18110"},
            "general--node": {"url": "http://127.0.0.1:18115"},
            "omni--node": {"url": "http://127.0.0.1:18116"},
        },
        "residency": {
            "members": {
                "coder": {"port": 18114, "role": "coder"},
                "chat": {"port": 18115, "role": "chat"},
                "vision": {"port": 18110, "role": "vision"},
                "omni": {"port": 18116, "role": "omni"},
            }
        },
    }
    return gr.Router(cfg)


def test_vl_and_general_aliases_map_to_swap_members():
    router = _router()
    assert router._graph_node("vision--node", router.node("vision--node")) == "vision"
    assert router._graph_node("vl--node", router.node("vl--node")) == "vision"
    assert router._graph_node("vl", router.node("vl--node")) == "vision"
    assert router._graph_node("general--node", router.node("general--node")) == "chat"
    assert router._graph_node("omni--node", router.node("omni--node")) == "omni"


def test_explicit_vl_route_is_kept_for_text():
    cfg = {
        "auto_route": True,
        "routes": {"coder": "coder", "chat": "chat", "vision": "vision", "vl": "vl", "omni": "omni"},
        "nodes": {},
        "residency": {
            "members": {
                "coder": {"port": 18114, "role": "coder"},
                "chat": {"port": 18115, "role": "chat"},
                "vision": {"port": 18110, "role": "vision"},
                "omni": {"port": 18116, "role": "omni"},
            }
        },
    }
    body = {"model": "vl", "messages": [{"role": "user", "content": "describe this"}]}
    assert gr.auto_route_name(cfg, "vl", body) == "vl"
    assert gr.auto_route_name(cfg, "vision", body) == "vision"
    assert gr.auto_route_name(cfg, "omni", body) == "omni"
