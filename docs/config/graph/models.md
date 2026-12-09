# graph.yaml `models:`

Purpose: one weights file plus identity. Labels use name + version, never a bare hash.

## Semantics and invariants
| ID | Requirement | Status | Pointer |
|---|---|---|---|
| CFG-GRAPH-MODELS-101 | `db` names registry/models/<db>.json. A placed model without a DB entry fails `--args` | IMPLEMENTED | validate_graph.py:427-430 |
| CFG-GRAPH-MODELS-102 | `sha256` is a sha or `unmeasured`. Planned nodes may reference unmeasured weights | IMPLEMENTED | graph_types.py check_field sha; guardian_ready.check_weight |
| CFG-GRAPH-MODELS-103 | `role` is the catalog TYPE. Node `role` may present a compatible view (CFG-GRAPH-NODES-104) | IMPLEMENTED | graph_types.py:179-193 |
| CFG-GRAPH-MODELS-104 | Never skip a model for license reasons; licenses are gated by consent records | IMPLEMENTED | scripts/licenses.py, license_acceptance.py |
| CFG-GRAPH-MODELS-105 | `text_roles` explicitly declares additional text-serving views; it does not imply audio or vision capability | IMPLEMENTED | graph_types.py:184-218; tests/test_graph_types.py |

## Field reference

<!-- BEGIN GENERATED: fields (scripts/config_docs.py --write) -->

Schema: `scripts/graph_types.py:815` (stable; weights file).
Required fields have no defaults (validator: missing required → error). Consumers = static scan of scripts/ and top-level *.sh.

| ID | Field | Req | Type | Allowed / ref | Status | Consumers (static scan) |
|---|---|---|---|---|---|---|
| CFG-GRAPH-MODELS-001 | `gguf` | **req** | str | — | IMPLEMENTED | `scripts/activate_guardian_weights.py`, `scripts/add-model.sh`, `scripts/add_model.py`, `scripts/android-model-trials.py`, `scripts/bench_guard.py`, `scripts/ctx_vvram.py` +20 |
| CFG-GRAPH-MODELS-002 | `sha256` | **req** | sha | — | IMPLEMENTED | `scripts/activate_guardian_weights.py`, `scripts/add_model.py`, `scripts/android-model-trials.py`, `scripts/familia_auth.py`, `scripts/graph_router.py`, `scripts/graph_types.py` +12 |
| CFG-GRAPH-MODELS-003 | `arch` | **req** | str | — | IMPLEMENTED | `scripts/add_model.py`, `scripts/catalog.py`, `scripts/ctx_vvram.py`, `scripts/graph_types.py`, `scripts/model_db.py`, `scripts/model_pick.py` +3 |
| CFG-GRAPH-MODELS-004 | `trained_ctx` | **req** | int | min 1 | IMPLEMENTED | `scripts/graph_types.py`, `scripts/model_db.py`, `scripts/protograph.py`, `scripts/validate_graph.py` |
| CFG-GRAPH-MODELS-005 | `role` | **req** | enum | one of `chat`, `coder`, `decision`, `diffusion`, `embed`, `guardian`, `pentest`, `reasoning`, `vision` | IMPLEMENTED | `scripts/add_model.py`, `scripts/catalog.py`, `scripts/graph_router.py`, `scripts/graph_types.py`, `scripts/guardian_ready.py`, `scripts/hermes_harness.py` +17 |
| CFG-GRAPH-MODELS-006 | `derived_from` | opt | any | — | IMPLEMENTED | `scripts/graph_types.py`, `scripts/scale_down.py`, `scripts/validate_graph.py` |
| CFG-GRAPH-MODELS-012 | `mmproj` | opt | str | — | IMPLEMENTED | `scripts/add_model.py`, `scripts/graph_types.py`, `scripts/model_db.py`, `scripts/model_pick.py`, `scripts/monitor/probe.py`, `scripts/perf/centos_sweep_driver.sh` +2 |
| CFG-GRAPH-MODELS-013 | `mmproj_sha256` | opt | sha | — | IMPLEMENTED | `scripts/graph_types.py`, `scripts/validate_graph.py` |
| CFG-GRAPH-MODELS-014 | `fetch_pick` | opt | str | — | IMPLEMENTED | `scripts/graph_types.py`, `scripts/start_graph.py` |
| CFG-GRAPH-MODELS-016 | `ple` | opt | str | — | IMPLEMENTED | `scripts/add_model.py`, `scripts/graph_types.py`, `scripts/start_graph.py`, `scripts/validate_graph.py` |
| CFG-GRAPH-MODELS-017 | `ple_sha256` | opt | sha | — | IMPLEMENTED | `scripts/graph_types.py`, `scripts/validate_graph.py` |
| CFG-GRAPH-MODELS-018 | `loras` | opt | any | — | IMPLEMENTED | `scripts/graph_types.py`, `scripts/start_graph.py`, `scripts/validate_graph.py` |
| CFG-GRAPH-MODELS-020 | `extra_args` | opt | strlist | — | IMPLEMENTED | `scripts/add_model.py`, `scripts/graph_types.py`, `scripts/scale_down.py`, `scripts/validate_graph.py` |
| CFG-GRAPH-MODELS-007 | `db` | opt | str | — | IMPLEMENTED | `scripts/graph_types.py`, `scripts/hermes_harness.py`, `scripts/licenses.py`, `scripts/model_db.py`, `scripts/model_pick.py`, `scripts/protograph.py` +1 |
| CFG-GRAPH-MODELS-008 | `notes` | opt | str | — | IMPLEMENTED | `scripts/add_model.py`, `scripts/bench_guard.py`, `scripts/box_archetypes.py`, `scripts/graph_samples.py`, `scripts/graph_types.py`, `scripts/licenses.py` +5 |
| CFG-GRAPH-MODELS-010 | `tool_calls` | opt | bool | — | IMPLEMENTED | `scripts/graph_router.py`, `scripts/graph_types.py`, `scripts/hermes_harness.py`, `scripts/loop_guard.py`, `scripts/probe_tool_roundtrip.py`, `scripts/validate_graph.py` |
| CFG-GRAPH-MODELS-009 | `quant` | opt | enum | one of `littlebit` | IMPLEMENTED | `scripts/add_model.py`, `scripts/graph_router.py`, `scripts/graph_types.py`, `scripts/model_db.py`, `scripts/model_params.py`, `scripts/promoted_models.py` +4 |
| CFG-GRAPH-MODELS-015 | `class` | opt | enum | one of `primary`, `sidecar` | IMPLEMENTED | `scripts/graph_types.py`, `scripts/launch_status.py`, `scripts/model_db.py`, `scripts/model_params.py`, `scripts/validate_graph.py` |
| CFG-GRAPH-MODELS-011 | `text_roles` | opt | strlist | — | IMPLEMENTED | `scripts/graph_types.py` |
| CFG-GRAPH-MODELS-019 | `tags` | opt | strlist | — | IMPLEMENTED | `scripts/add_model.py`, `scripts/graph_types.py`, `scripts/hf_fetch.py`, `scripts/model_db.py`, `scripts/storage.py`, `scripts/task_suite_runner.py` +1 |

<!-- END GENERATED: fields -->
