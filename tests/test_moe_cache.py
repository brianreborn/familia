"""MoE cache defaults for llama-server when a GPU is in use.

The cache is off unless the model is MoE, the node offloads layers, and the
pinned build has the flag. The starting size is about 10% of the expert
weights (90% of the file when the record has no expert byte count), capped
by discrete VRAM or by host RAM on shared memory. Qwen 4 35B-A3B is not in
the catalog; the 33 GiB case is that shape, and the checked-in MoE is
qwen35moe.
"""
import copy
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import llama_flags  # noqa: E402
import validate_graph  # noqa: E402

FILE_33GIB = 33 * 1024 ** 3
QWEN36_BYTES = 17021759616  # catalog file size for the checked-in 35B-A3B MoE


def _graph(arch, ngl, vram, ram, reserve, bytes_=None, expert_mib=None, load_mode=None):
    model = {"arch": arch, "gguf": "model.gguf"}
    if bytes_ is not None:
        model["bytes"] = bytes_
    if expert_mib is not None:
        model["expert_mib"] = expert_mib
    node = {"model": "m", "host": "h", "offload": {"ngl": ngl, "split": "none", "main_gpu": 0}}
    if load_mode:
        node["load_mode"] = load_mode
    return {
        "models": {"m": model},
        "nodes": {"n": node},
        "hosts": {"h": {"ram_mib": ram, "reserve_ram_mib": reserve,
                        "gpus": [{"vram_mib": vram}]}},
    }


def _argv(arch, build, **kw):
    g = _graph(arch, kw.pop("ngl", 99), kw.pop("vram", 24576), kw.pop("ram", 65536),
               kw.pop("reserve", 4096), kw.pop("bytes_", None), kw.pop("expert_mib", None),
               kw.pop("load_mode", None))
    return validate_graph.moe_cache_argv(g, "n", build, kw.pop("entry", None))


def test_dense_and_cpu_nodes_stay_unchanged():
    b = llama_flags.load("b11539")
    assert _argv("qwen35", b, bytes_=FILE_33GIB) == []
    assert _argv("qwen35moe", b, ngl=0, bytes_=FILE_33GIB) == []


def test_33gib_a3b_starts_near_ten_percent_of_the_experts():
    """llama.app's Qwen 4 35B-A3B Q4 example starts the cache around 3000 MiB."""
    b = llama_flags.load("b11539")
    expert = (FILE_33GIB * 9 // 10) // (1024 * 1024)
    assert expert // 10 == 3041
    argv = _argv("qwen35moe", b, bytes_=FILE_33GIB, vram=24576, ram=65536, reserve=4096)
    assert argv[:4] == ["-cmoe", "--moe-cache-mib", "3041", "-lm"]
    assert argv[4] == "mlock"
    assert "--moe-cache-cpu-share" not in argv
    assert "dio" not in argv
    assert "-ncmoe" not in argv


def test_cache_is_capped_by_discrete_vram():
    b = llama_flags.load("b11539")
    argv = _argv("qwen35moe", b, bytes_=FILE_33GIB, vram=8192, ram=65536)
    assert argv[argv.index("--moe-cache-mib") + 1] == str(8192 * 25 // 100)


def test_experts_that_fit_on_the_gpu_are_not_pulled_off():
    b = llama_flags.load("b11539")
    assert _argv("qwen35moe", b, expert_mib=1000, bytes_=2 * 1024 ** 3, vram=8192) == []


def test_shared_memory_keeps_experts_on_the_host_and_skips_a_too_small_cache():
    b = llama_flags.load("b11944")
    argv = _argv("qwen35moe", b, bytes_=QWEN36_BYTES, vram=0, ram=7430, reserve=5120)
    assert "-cmoe" in argv
    assert "--moe-cache-mib" not in argv
    assert "-lm" not in argv


def test_build_without_the_cache_flag_still_keeps_experts_on_the_host():
    b = llama_flags.load("b11374")
    assert llama_flags.supports(b, "--moe-cache-mib") is False
    argv = _argv("qwen35moe", b, bytes_=FILE_33GIB, vram=24576, ram=65536)
    assert argv[0] == "-cmoe"
    assert "--moe-cache-mib" not in argv


def test_unknown_build_adds_nothing():
    assert _argv("qwen35moe", None, bytes_=FILE_33GIB) == []


def test_explicit_load_mode_is_not_replaced():
    b = llama_flags.load("b11539")
    argv = _argv("qwen35moe", b, bytes_=FILE_33GIB, load_mode="mmap")
    assert "-lm" not in argv
    assert "-cmoe" in argv


def test_gpt_oss_is_moe_even_though_the_arch_name_omits_it():
    b = llama_flags.load("b11539")
    assert validate_graph.is_moe_arch("gpt-oss")
    assert "-cmoe" in _argv("gpt-oss", b, bytes_=FILE_33GIB)


def test_checked_in_launches_do_not_gain_moe_flags():
    """No current node is a GPU MoE, so today's argv stays as it was."""
    graph = validate_graph.load(os.path.join(ROOT, "graph.yaml"))
    for name, node in graph["nodes"].items():
        if node.get("status") == "planned":
            continue
        if (graph["runtimes"].get(node["runtime"]) or {}).get("kind") != "llama-server":
            continue
        argv = validate_graph.server_args(graph, name)
        assert "-cmoe" not in argv and "--moe-cache-mib" not in argv, name


def test_server_args_appends_the_cache_for_a_gpu_moe_node():
    graph = validate_graph.load(os.path.join(ROOT, "graph.yaml"))
    name = "vulkan-igpu-decision"
    before = validate_graph.server_args(graph, name)
    changed = copy.deepcopy(graph)
    model = changed["nodes"][name]["model"]
    changed["models"][model]["arch"] = "qwen35moe"
    after = validate_graph.server_args(changed, name)
    assert "-cmoe" not in before
    assert after[:len(before)] == before
    extra = after[len(before):]
    assert extra[0] == "-cmoe"
    assert "--moe-cache-cpu-share" not in extra
