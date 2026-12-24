# Android local dev: adbmcp + familia + zword

**Goal:** Edit the tree on disk (Hermes **file** / **terminal** toolsets), reverse binaries with **zword** MCP, and drive a USB/Wi‑Fi device with **adbmcp** — all at once. No network listener for adb MCP (stdio child only).

Pins: `mcp-servers/catalog.json` (`@yhuangsh/adbmcp@0.8.0`, MIT). Security inventory: familia #407.

## Graph (hermes-lab only)

Stock `graph.yaml` declares adb MCP on **`hermes-lab`** (experiments), not production `hermes`:

```yaml
agents:
  hermes-lab:
    mcp:
      adb:
        command: scripts/adbmcp-mcp.sh
        args: []
        env_from: [ADB_PATH, ADBMCP_ALLOWED_DEVICES]
        notes: Local Android device/emulator via official adb; serial allowlist recommended.
```

After editing the graph:

```sh
python3 scripts/validate_graph.py
scripts/hermes.sh --agent hermes-lab --render-only
python3 scripts/home_catalog.py mcp list
```

Lean / auto prompt profiles keep **`mcp-adb`** in the tool surface when declared (`docs/hermes-mcp.md`).

## Environment

| Variable | Purpose |
|----------|---------|
| `ADB_PATH` | Absolute path to `adb` if not on `PATH` (e.g. `$HOME/Android/Sdk/platform-tools/adb`). |
| `ADBMCP_ALLOWED_DEVICES` | Comma-separated serials; **recommended** on shared hosts (adbmcp enforces when set). |
| `FAMILIA_ADBMCP_VERSION` | Override npm pin (default from catalog). |

Secrets never go in `graph.yaml`. USB debugging / pairing stay on the device; familia does not store them.

## Concurrent zword

These stacks do not fight for a port:

| Service | Transport | Typical bind |
|---------|-----------|--------------|
| **zword-mcp** | HTTP MCP (`--listen`) | `127.0.0.1:8765` (your `zword-start.sh`) |
| **adbmcp** | stdio (Hermes subprocess) | no port |
| **Hermes file/terminal** | local FS / shell | no extra port |

Point a second MCP client (Cursor, llama-ui, OpenAI-compat) at zword’s HTTP URL with its bearer token. Run Hermes with `hermes-lab` for adb tools on the same machine.

**zword:** upstream 0.2.4 uses `--cors-origin` (not `--cors auto:*`). Example:

```sh
cd ~/workspace/zword
./target/release/zword-mcp --listen 127.0.0.1:8765 \
  --store /path/to/store --import-root /path/to/samples \
  --cors-origin http://127.0.0.1:8765
```

## TensorFold-android dev loop (example)

Build host (angel): `~/workspace/tensorfold-android`, `scripts/gradlew-linux.sh assembleGithubDebug`.

On device (via adbmcp tools or plain `adb`):

1. `list_devices` — confirm serial; set `ADBMCP_ALLOWED_DEVICES` to that serial.
2. `install_apk` — github debug APK from `app/build/outputs/apk/github/debug/`.
3. `push_file` / `shell` — model dir + `chmod` per upstream README (`Android/data/.../files/model`).
4. `logcat_snapshot` or logcat stream — crashes while exercising voice / phone control (0.7.3+).
5. `forward_port` — optional: reach `ConnectServer` / on-device HTTP during debug.

Filesystem work (engine overlay, `engine-pin.json`, familia scripts) uses Hermes **file** + **terminal** on the checkout; zword for native/binary inspection.

## Smoke check

```sh
export ADB_PATH="${ADB_PATH:-$HOME/Android/Sdk/platform-tools/adb}"
sh scripts/android_dev_smoke.sh
```

With a device: also runs `adb devices` and a dry `adbmcp` tool list via npm.

## Success criteria

- Graph validates; `hermes-lab` render shows `mcp_servers.adb`.
- `android_dev_smoke.sh` passes (host toolchain).
- With device authorized: `list_devices` + one mutating path (`install_apk` or `push_file`) works.
- **zword** HTTP MCP answers on its listen port while Hermes holds an **adbmcp** stdio session (no port collision).