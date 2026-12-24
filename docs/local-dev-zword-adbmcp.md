# Local dev: zword + adbmcp (IDE MCP, not Hermes)

Host-side workflow for **filesystem + binary** work (**zword**) and **Android device** access (**adbmcp**) at the same time. This is **IDE / Grok Build MCP config** only — it does **not** add MCP servers to `graph.yaml` or Hermes agents (#407 still owns inventory when we wire agents later).

Related fork work: `brianreborn/tensorfold-android` (`docs/local-dev-mcp.md` for APK/model loops).

## Stacks

| Tool | Pin | Transport | Role |
|------|-----|-----------|------|
| [adbmcp](https://github.com/yhuangsh/adbmcp) | `@yhuangsh/adbmcp@0.8.0` (MIT) | stdio via `npx` | `adb`: devices, install, push/pull, logcat, forward, Wi‑Fi pair/connect |
| [zword](https://github.com/brianreborn/zword) | fork `main` / local `cargo build --release` | HTTP `--listen` | Reverse binaries; MCP bearer token at startup |

No port conflict: adbmcp never listens; zword uses one HTTP port (default **8765**).

## Prerequisites

- **Node.js ≥ 20** (`npx`)
- **Android platform-tools** (`adb`); angel: `$HOME/Android/Sdk/platform-tools/adb` after tensorfold SDK install
- **zword** built: `cargo build --release` in your zword checkout → `target/release/zword-mcp`

## Environment

```sh
export ADB_PATH="${ADB_PATH:-$HOME/Android/Sdk/platform-tools/adb}"
export ADBMCP_ALLOWED_DEVICES="<serial>"    # from: adb devices -l
export ZWORD_MCP_PORT="${ZWORD_MCP_PORT:-8765}"
export ZWORD_STORE="${ZWORD_STORE:-$HOME/scratch/zword-store}"
export ZWORD_IMPORT_ROOT="${ZWORD_IMPORT_ROOT:-$HOME/scratch/samples}"
```

Optional: `ZWORD_MCP_HTTP_TOKEN` (otherwise the server prints a token at start). See `zword` `docs/cli-reference.md` (browser / `--cors-origin`).

## Start zword (HTTP)

```sh
cd ~/workspace/zword
./target/release/zword-mcp --listen "127.0.0.1:${ZWORD_MCP_PORT}" \
  --store "$ZWORD_STORE" --import-root "$ZWORD_IMPORT_ROOT" \
  --cors-origin "http://127.0.0.1:${ZWORD_MCP_PORT}"
```

Register the URL + bearer token in your MCP client (HTTP/SSE per client docs). **Do not** merge zword into the adb stdio server.

## adbmcp (stdio)

See `config/mcp-adb.example.json`. Copy keys into `.cursor/mcp.json` or Grok Build MCP settings.

## Installers (code-bootstraps)

From a **`brianreborn/code-bootstraps-llama.cpp`** checkout:

```sh
sh scripts/adbmcp-installer.sh --check && sh scripts/adbmcp-installer.sh
sh scripts/zword-installer.sh --check && sh scripts/zword-installer.sh
```

`adbmcp-installer.sh` writes `~/.local/share/code-bootstraps/mcp/adbmcp-mcp.json` and `~/.local/bin/adbmcp-mcp`.
`zword-installer.sh` builds `zword-mcp` and installs `zword-mcp-listen` (env: `ZWORD_REPO`, `ZWORD_STORE`, `ZWORD_IMPORT_ROOT`).

Starter pack entries: `config/mcp-servers.starter.json` → `addons.extra_mcps.adbmcp` / `zword-mcp`.

## Smoke

```sh
sh scripts/local_dev_smoke.sh
# or from code-bootstraps after install:
sh scripts/adbmcp-installer.sh --check && sh scripts/zword-installer.sh --check
```

Checks: zword binary optional, adb optional, npm pin for adbmcp, optional listener on `ZWORD_MCP_PORT`.

## Success criteria

- Edit checkouts on disk in the IDE (no familia agent required).
- **zword** answers on `127.0.0.1:8765` (or chosen port) while **adbmcp** runs as a stdio child.
- With USB/Wi‑Fi debugging authorized: `list_devices` and at least one device operation (install or push) via adbmcp.

## Pins and survey

- adbmcp: `mcp-servers/catalog.json` (`mcp-servers/README.md`)
- zword: `brianreborn/zword` (merge upstream `sai2fast/zword`); not vendored in familia
- UI automation skill (optional, no adb MCP): familia #67 `artemis-android-skill`