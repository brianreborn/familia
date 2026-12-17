# Storage roots: `~/.config/familia/storage.yaml`

One pinned file, ordered by priority, keyed by intent (not by disk type):

```yaml
version: 1
roots:            # first match per intent wins
  - path: /HVVRAM
    for: [models, slots, kv, spill, cache]
  - path: .local/share/familia   # default fallback, always last
    for: [all]
```

- **Paths.** Absolute paths are used as is. Relative paths are always rooted at the home
  directory. A path starting with `~` fails validation with a hint to drop it.
- **Intents.** Strict list: `models`, `slots`, `kv`, `spill`, `cache` (or `all`). Each intent is a
  fixed subdir `<root>/<intent>/`, created owner-only (0700).
- **Resolution.** Walk roots in order; take the first whose `for` covers the intent and whose
  path is on a mounted filesystem, is a directory (or can be created) and is writable. A listed
  root that is missing or unusable gets a clear warning and the next root is tried. A missing or
  empty file is valid: only the default fallback `.local/share/familia` is used.
- **Tags.** A graph model entry and a storage root may carry `tags: [..]` (lowercase
  `[a-z0-9-]`). For a model's files, the first usable root that covers the intent and shares at
  least one tag with the model wins; if none does, the normal untagged resolution is used, which
  skips roots that carry tags. So a tagged root serves only models that share one of its tags,
  and an untagged root serves every model for the intents it lists.
- **Downloads.** A new model download goes to the resolved `models/` root, with a symlink at the
  normal path. Hugging Face snapshots use the compact `<models>/hf-meta/<repo>/<revision>/`
  layout; ordinary model mirrors keep the path relative to the home directory. Existing models
  are never moved, copied or deleted. A model path that is a symlink
  to a missing target (for example an unmounted root) is a hard error with fix text.
- **llama-server.** Of the path flags in `llama-server --help` (b12977), only `--slot-save-path`
  is a runtime-data directory that familia sets. It uses the resolved `slots/<node>` when
  storage.yaml exists, unless the node sets `spill_path` (per-node override). `kv/`, `spill/`
  and `cache/` are resolved and shown for inspection; no b12977 flag takes them yet.
- **Installer.** `storage.py setup` detects non-rotational (SSD) candidates (an existing models
  dir on non-rotational storage ranks first), pre-fills the top one at the real terminal prompt,
  and writes the file once. With no terminal it writes the default and says why. An existing
  storage.yaml is never overwritten.
- **Inspect.** `python3 scripts/storage.py detect [PATH ...]` and `python3 scripts/storage.py
  resolve`; `python3 scripts/validate_graph.py` prints the resolved dirs per node.
