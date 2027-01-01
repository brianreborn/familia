| `scripts/twitter_intake.sh` | read-only Galaxy1 X/Twitter intake; validates the ideas-from-x skill and stops before issue review | `bash scripts/twitter_intake.sh` | — |
| `scripts/progress_report.py` | hourly GitHub issue/PR progress-report generator for release review; writes artifact files only under reports/progress when run locally, no git mutation | `python3 scripts/progress_report.py` | — |
# Every familia command

This page mirrors `scripts/menu-items.txt` (legacy catalog). Default `./familia` opens the home menu (`scripts/familia_home.sh`): Talk to the protomodel is item 1, then Find more models and Search my X / Twitter posts, then six equal items (Models, Harnesses, Agents, MCP servers, Tool sets, App store), each with install, list, start, stop and status. Legacy menu is last. Arrows and digits both select. If gum is missing and cannot be installed, it falls back to this catalog. With no terminal (or `FAMILIA_NO_TTY=1`) the same catalog reads stdin; `./familia --list-goals` is the only print-and-exit. Use `./familia menu` / `--legacy-menu` for the catalog directly. `tests/test_menu.py` checks this page lists every item.
Run any row from the legacy menu, as a command (`./familia COMMAND`, below), or with `./familia run KEY [ARG...]` (Windows: `familia.cmd run KEY`). Add `--dry-run` before a command to print it without running (CLI mode only — items themselves are real runs).
`<NAME>` is asked for when you pick the item. "licenses first" means `scripts/licenses.py gate` runs before it ([licenses.md](licenses.md)).

## Command line

Every row is also a command: `./familia COMMAND [VALUE...] [ARG...]` (Windows: `familia.cmd COMMAND ...`). It runs the identical command, with the same license review, as picking it in the menu. `./familia help` lists every command by group; `./familia help COMMAND` or `./familia COMMAND --help` shows what one runs and then the script's own `--help`. The full manual is `man ./man/familia.1` (or `./familia help --man`).

```
./familia skills list                  # = Skills > List every skill
./familia model params coder           # <NODE> = coder
./familia harness2 set --agent hermes --mode propose   # values by the flag they follow, or in order
./familia --dry-run serve coder        # print the command (and the license step), run nothing
./familia monitor --once HOST          # anything after the values goes to the script
./familia skills enable green-probe    # pass-through: any skills.py / licenses.py / harness2.py / registry.py command
./familia FOO=bar BAR=x model fetch org/name --quant Q4_K_M
eval "$(./familia completion bash)"    # tab completion in bash
```

Names come from `scripts/cli-commands.txt` (natural names such as `model add`, `host measure`). Every row also gets automatic ones: its key (`models.explain`), `GROUP NAME` (`models explain`), and the short name when it is unique (`explain`), so a new row in `scripts/menu-items.txt` is a command and is in `familia help` and the man page at once. After adding a row, regenerate the man page: `python3 scripts/familia_cli.py man --write` (`tests/test_cli.py` checks it is current). Leading `NAME=value` assignments are exported for the selected command. Options for familia itself go before the command (`--dry-run`, `--yes`, `--pipe`); after the command everything goes to the script, so `./familia install --dry-run` is the installer's own preview and `./familia install --branch BRANCH` selects its familia checkout branch. On FreeBSD, the runtime installer is intentionally unsupported; use `./familia sync --branch BRANCH` and the source-build instructions below. At a numbered menu item prompt, enter `NAME=value 6 --baz` to set an environment variable and pass remaining arguments to that item. A value that has no default and is not given is asked for on a terminal; without one the command stops with exit status 2 and says which value it needs.


## Search

At any menu prompt, type `/` and a word to search every group: item keys, labels, commands and group names, ignoring case. `?word` searches backward (the last match is marked first). `n` goes to the next match and `N` to the previous one, wrapping around, and `/` alone repeats the last search. Pick a result by its number: it runs exactly like picking it from its group, with the same license review, dry-run and prompts for values. Matches are highlighted when the terminal supports it (`NO_COLOR=1` or `FAMILIA_COLOR=never` turns that off).

Without the interactive menu, for scripts or when typing is hard:

```
./familia search WORD                      # or: ./familia-menu.sh --search WORD
./familia search WORD --run N [VALUE...]   # run match N (add --dry-run to only print it)
familia.cmd -Search WORD [-Run N] [-DryRun]
```

`--search` exits 0 when something matched and 1 when nothing did.

## Moving around the menu

Every screen starts with a line that shows where you are, such as `[familia > Hosts > page 2 of 2]` or `[familia > search 'skills']`, and ends with the same key hints at every level. Type a key, then Enter:

| Key | What it does |
| --- | --- |
| `1`-`N` | pick that item (`NAME=value` before it or values after it are passed on) |
| `b` | back one level; at the top menu it stays put |
| `q` | quit; the menu exits only on `q` |
| `<` `>` | previous / next page in a long group |
| `&word` | show only the items in this group whose key, label or command contains word (case ignored); `&` alone shows them all again |
| `/word` `?word` `n` `N` | search every group ([Search](#search)) |
| `h` | list these keys |

Numbers always refer to the items on the current screen, after any `&` filter. Arrow keys come from the key reader (#733 M1): when `scripts/menu-keys.sh` defines `menu_key_read`, a terminal menu reads through it and Esc or Backspace act as `b`. The menu tries that file once, and only when it is a regular file in the menu's own checkout (symlinks resolved), owned by the checkout's owner, with neither it, `scripts/` nor the checkout group- or world-writable or a symlink. With `--pipe`, `TERM` unset, `dumb`, `unknown` or `emacs`, `FAMILIA_NO_TTY=1`, `FAMILIA_LEGACY_MENU=1` or no terminal, the typed keys above are the whole interface. `NAME=value` sets the environment for items but never the menu's own state: names such as `ROOT`, `PIPE`, `DRY` and `ITEMS_FILE` are refused with a message.

## Recommended paths

The interactive menu and `--list` show these paths before the command groups. Follow the route for your goal; the listed commands still need their usual inputs, installed dependencies, and license acceptance.

| goal | path |
|---|---|
| Set up a new checkout and start its local server | `setup.first-time` (deps → licenses → configure → install → PATH) then `hosts.start` |
| Start a graph node | `models.check` -> `hosts.serve <NODE>` |
| Add and launch a model | `models.fetch` -> add its node to `graph.yaml` -> `models.check` -> `hosts.serve <NODE>` (or gum home → Find more models) |
| Run Hermes on the graph coder | `models.check` -> `agents.hermes` (license-gated) |

**Not done yet:** the FreeBSD llama.cpp 0.7.0 build and model-load smoke test on `angel` have not been run, and `angel` is measured in `graph.yaml` but still has no active nodes. FreeBSD currently has no package-based setup here: do not run `familia install` or install packages; build the pinned llama.cpp checkout from source using the already available toolchain. From `code-bootstraps-llama.cpp`, run `BUILD_DIR=build-freebsd GPU=off scripts/build-linux.sh`, then verify `build-freebsd/bin/llama-server --version`. Planned named large model nodes need the GGUF on disk before `status: active`.

## Menu items by group (legacy catalog)

Default front door is the home (`./familia`): the everyday tasks first, everything else under More. This catalog is the fallback and the CLI for every home action. Its top menu shows Everyday, Set up, Models, Hosts and Help; More shows every group.

### Everyday

| Key | Label | POSIX | Windows |
|---|---|---|---|
| `everyday.talk` | Talk to the model (starts it if it is not running) | `sh scripts/proto_chat.sh` | |
| `everyday.start` | Start the model | `python3 scripts/home_catalog.py models start --apply` | `python scripts\home_catalog.py models start --apply` |
| `everyday.stop` | Stop the model | `python3 scripts/home_catalog.py models stop --apply` | `python scripts\home_catalog.py models stop --apply` |
| `everyday.status` | Status: what is running | `python3 scripts/home_catalog.py models status` | `python scripts\home_catalog.py models status` |
| `everyday.selftest` | Check that the model gives a real answer | `python3 scripts/selftest.py` | `python scripts\selftest.py` |
| `everyday.size` | Change model or size (memory tier) | `sh install/lib/oneshot.sh` | `python install\lib\oneshot.py run` |
| `everyday.repair` | Update and repair this install (safe to repeat) | `sh scripts/update_repair.sh` | |

### Set up

| Key | Label | POSIX | Windows |
|---|---|---|---|
| `setup.first-time` | First-time setup on this machine (one-pass install) | `sh scripts/setup_goals.sh first-time` | `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\windows\setup-goals.ps1 -Goal first-time` |
| `setup.termux-worker` | Phone worker setup (same script as the Termux one-liner) | `sh install/termux/worker/setup.sh` | — |
| `setup.update` | Update this checkout (git pull --ff-only, then sync pins) | `python3 scripts/sync_pins.py --update` | `python scripts\sync_pins.py --update` |
| `setup.licenses` | Review / accept licenses | `python3 scripts/licenses.py review` | `python scripts\licenses.py review` |
| `setup.settings` | Choose the model tier and write launch parameters | `sh install/lib/oneshot.sh` | `python install\lib\oneshot.py run` |
| `setup.android-cockpit` | Android installer switches (on-device inference; gate, dry-run, key, host) | `sh scripts/android-cockpit-switches.sh` | — |
| `setup.sync-goal` | Sync pinned parts only (asks preview vs apply) | `sh scripts/setup_goals.sh sync-pins` | `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\windows\setup-goals.ps1 -Goal sync-pins` |
| `setup.safe-build` | Safe-mode / offline build help | `sh scripts/safe-build-help.sh` | `powershell -NoProfile -Command "Write-Host (Get-Content -Raw docs\safe-mode-bootstrap.md)"` |
| `setup.logon-task` | Windows: start the model server at logon (registers the task) | — | `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\windows\install-task.ps1 -Install -Model <MODEL>` |
| `setup.remove-path` | Remove familia from PATH (danger; ) | `sh scripts/setup_goals.sh remove-path` | `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\windows\setup-goals.ps1 -Goal remove-path` |

`setup.android-cockpit` defaults each device to serve its own webapp at `http://127.0.0.1:9941` (loopback; on-device inference only). A remote host is an explicit opt-in and uses HTTPS. An API key file (mode 0600) is always required, including on loopback (`127.0.0.0/8` and `::1`): other Termux apps and adb can reach those addresses. The literal name `localhost` counts as loopback for the HTTPS default only (plain HTTP is OK). Plain HTTP to a remote host is allowed only when the named dev switch `dev: allow plain HTTP` is on (off by default, marked `*` when on), or when `FAMILIA_DEV_ALLOW_HTTP=1`. The warning is shown in the menu, in `--show`/`--dump`, and before the run confirm. `http://` CBL URLs are always rejected.

### Skills

| Key | Label | POSIX | Windows |
|---|---|---|---|
| `skills.menu` | Bundled skills: switch skills on/off for an agent (license-checked) | `python3 scripts/skills.py menu --agent <AGENT>` | `python scripts\skills.py menu --agent <AGENT>` |
| `skills.list` | List every skill with its license and status | `python3 scripts/skills.py list` | `python scripts\skills.py list` |
| `skills.show` | Show one skill: license, where it lives, what it adds | `python3 scripts/skills.py show <SKILL>` | `python scripts\skills.py show <SKILL>` |
| `skills.vendor` | Bring a survey skill into green-zkillz | `python3 scripts/skills.py vendor <SKILL>` | `python scripts\skills.py vendor <SKILL>` |
| `skills.validate` | Check the skills catalog and the skills in graph.yaml | `python3 scripts/skills.py validate` | `python scripts\skills.py validate` |

### Reach tools (Agent-Reach)

| Key | Label | POSIX | Windows |
|---|---|---|---|
| `reach.status` | Agent-Reach: pin checkout, CLI, which agents are opted in | `python3 scripts/agent_reach.py status` | `python scripts\agent_reach.py status` |
| `reach.enable` | Opt an agent into Agent-Reach (writes reaches: in graph.yaml) | `python3 scripts/agent_reach.py enable --agent <AGENT>` | `python scripts\agent_reach.py enable --agent <AGENT>` |
| `reach.disable` | Remove an agent from Agent-Reach | `python3 scripts/agent_reach.py disable --agent <AGENT>` | `python scripts\agent_reach.py disable --agent <AGENT>` |
| `reach.link` | Link Agent-Reach skill + CLI wrapper into an agent's HERMES_HOME | `python3 scripts/agent_reach.py link --agent <AGENT>` | `python scripts\agent_reach.py link --agent <AGENT>` |
| `reach.mcp` | Print mcpServers JSON for llama UI / code-bootstraps | `python3 scripts/agent_reach.py mcp-example` | `python scripts\agent_reach.py mcp-example` |

### Models

| Key | Label | POSIX | Windows |
|---|---|---|---|
| `models.list-all` | List every graph model, unplaced option, and model-database entry | `python3 scripts/catalog.py models` | `python scripts\catalog.py models` |
| `models.add` | Add a model from a Hugging Face folder or a .gguf | `scripts/add-model.sh <PATH>` | `python scripts\add_model.py <PATH>` |
| `models.fetch` | Download and add a model from Hugging Face (asks you to accept its license) | `scripts/add-model.sh --fetch <REPO> --quant <QUANT>` | `python scripts\add_model.py --fetch <REPO> --quant <QUANT>` |
| `models.lfm3` | LFM3 family: download an optional LFM3 model (lfm3, lfm3-qad, lfm3-vl, lfm3-omni, lfm3-audio; vision/audio served with --mmproj; `lfm3-vl`/`lfm3-omni`/`lfm3-audio` are Linux/macOS only for now, Windows TODO #190) | `sh code-bootstraps-llama.cpp/scripts/fetch-models.sh --pick <PICK>` | `powershell -File code-bootstraps-llama.cpp\scripts\fetch-models.ps1 -Pick <PICK>` |
| `models.minicpm5` | MiniCPM5-1B: download the optional MiniCPM5 text model (option, not a platform default; LFM3 stays the default) | `scripts/add-model.sh --fetch openbmb/MiniCPM5-1B-GGUF@195bf3e132f23992a3966fa716c4937f17f5d860 --file MiniCPM5-1B-Q4_K_M.gguf` | -- |
| `models.cards` | Fetch only a model's card, config and license (no weights) | `python3 scripts/hf_fetch.py <REPO> --damp-run` | `python scripts\hf_fetch.py <REPO> --damp-run` |
| `models.license` | Show one model's license and what it obliges you to | `python3 scripts/model_license.py show <ID>` | `python scripts\model_license.py show <ID>` |
| `models.pick` | Choose the model tier (memory and backend) and write parameters | `sh install/lib/oneshot.sh` | `python install\lib\oneshot.py run` |
| `models.check` | Check graph.yaml: models, RAM budget, required launch parameters | `python3 scripts/validate_graph.py --graph graph.yaml` | `python scripts\validate_graph.py --graph graph.yaml` |
| `models.explain` | Show the exact launch parameters for one node | `python3 scripts/validate_graph.py --graph graph.yaml --explain <NODE>` | `python scripts\validate_graph.py --graph graph.yaml --explain <NODE>` |
| `models.licenses` | List model, skill and engine licenses (records nothing) | `python3 scripts/licenses.py list` | `python scripts\licenses.py list` |
| `home.models.install` | Home: install models | `python3 scripts/home_catalog.py models install` | `python scripts\home_catalog.py models install` |
| `home.models.list` | Home: list models | `python3 scripts/home_catalog.py models list` | `python scripts\home_catalog.py models list` |
| `home.models.start` | Home: start models (API key; --apply) | `python3 scripts/home_catalog.py models start` | `python scripts\home_catalog.py models start` |
| `home.models.stop` | Home: stop models (--apply) | `python3 scripts/home_catalog.py models stop` | `python scripts\home_catalog.py models stop` |
| `home.models.status` | Home: models status | `python3 scripts/home_catalog.py models status` | `python scripts\home_catalog.py models status` |

### Graphs

| Key | Label | POSIX | Windows |
|---|---|---|---|
| `graphs.list` | List every graph and the command that configures it | `python3 scripts/catalog.py graphs` | `python scripts\catalog.py graphs` |
| `graphs.configure` | Show nodes on one graph and the edit command (writes nothing) | `python3 scripts/catalog.py configure <GRAPH>` | `python scripts\catalog.py configure <GRAPH>` |

### Agents (hermes)

| Key | Label | POSIX | Windows |
|---|---|---|---|
| `agents.hermes-model` | Hermes: single model (pick model) | `scripts/hermes.sh --model <MODEL>` | — |
| `agents.hermes-graph` | Hermes: full graph | `scripts/hermes.sh --graph-mode` | — |
| `agents.hermes` | Hermes on the graph coder node (64K context) | `scripts/hermes.sh` | — |
| `agents.hermes-render` | Write the hermes config only; start nothing | `scripts/hermes.sh --render-only` | — |
| `agents.hermes-webapp` | Hermes webapp (desktop-in-browser via the gateway) | `scripts/hermes.sh --client webapp` | — |
| `agents.hermes-desktop` | Hermes Desktop (native frontend) | `scripts/hermes.sh --client desktop` | — |
| `agents.fleet-test` | Launch-test a role: validate, would-start, stop | `sh with-fleet.sh --role <ROLE> --launch-test` | — |
| `agents.fleet` | Launch a role from graph.yaml (guardian/defender: seatbelts on by default) | `sh with-fleet.sh --role <ROLE>` | — |
| `agents.guardian-launch-test` | Guardian/defender: launch-test (seatbelts on) | `sh with-fleet.sh --role guardian --launch-test` | — |
| `agents.guardian-start` | Guardian/defender: operator-confirmed model start (tools empty) | `env FAMILIA_OPERATOR_CONFIRM=yes sh with-fleet.sh --role guardian --operator-start` | — |
| `agents.guardian-weights` | Guardian: dry-run fetch/measure/activate path (Dolphin3 Q2_K; no seatbelt edits) | `python3 scripts/activate_guardian_weights.py` | `python scripts\activate_guardian_weights.py` |
| `agents.pentest-launch-test` | Legacy id → guardian launch-test | `sh with-fleet.sh --role guardian --launch-test` | — |
| `agents.pentest-start` | Legacy id → guardian operator-start | `env FAMILIA_OPERATOR_CONFIRM=yes sh with-fleet.sh --role guardian --operator-start` | — |
| `security.status` | Security node levels: which guardian/pentest nodes are on and why ([security-levels](security-levels.md)) | `python3 scripts/security_levels.py status` | `python scripts\security_levels.py status` |
| `security.list` | List the security levels (off, guardian, pentest, full) and their sets | `python3 scripts/security_levels.py list` | `python scripts\security_levels.py list` |
| `security.level` | Set the security level (local override; graph.yaml unchanged; pentest asks for a typed confirmation) | `python3 scripts/security_levels.py <LEVEL>` | `python scripts\security_levels.py <LEVEL>` |
| `security.tier-show` | Show one node's risk tier (default is low) | `python3 scripts/security_levels.py tier show --host <HOST> --node <NODE>` | `python scripts\security_levels.py tier show --host <HOST> --node <NODE>` |
| `security.tier-escalate` | Raise a node's risk tier (out-of-band confirm; a node cannot do this itself) | `python3 scripts/security_levels.py tier escalate --host <HOST> --node <NODE> --type <TYPE> --to <TO> --actor <ACTOR> --reason <REASON>` | `python scripts\security_levels.py tier escalate --host <HOST> --node <NODE> --type <TYPE> --to <TO> --actor <ACTOR> --reason <REASON>` |
| `security.tier-deescalate` | Lower a node's risk tier (local; no admin token) | `python3 scripts/security_levels.py tier de-escalate --host <HOST> --node <NODE> --to <TO> --actor <ACTOR> --reason <REASON>` | `python scripts\security_levels.py tier de-escalate --host <HOST> --node <NODE> --to <TO> --actor <ACTOR> --reason <REASON>` |
| `home.agents.install` | Home: install agents | `python3 scripts/home_catalog.py agents install` | `python scripts\home_catalog.py agents install` |
| `home.agents.list` | Home: list agents | `python3 scripts/home_catalog.py agents list` | `python scripts\home_catalog.py agents list` |
| `home.agents.start` | Home: start agents (API key; --apply) | `python3 scripts/home_catalog.py agents start` | `python scripts\home_catalog.py agents start` |
| `home.agents.stop` | Home: stop agents (--apply) | `python3 scripts/home_catalog.py agents stop` | `python scripts\home_catalog.py agents stop` |
| `home.agents.status` | Home: agents status | `python3 scripts/home_catalog.py agents status` | `python scripts\home_catalog.py agents status` |

### App catalog

The virtual app store (#397): `scripts/app_catalog.py`. It lists every app familia can run (menu apps by reference, and the gum-home tools the legacy catalog leaves out: web UI, ui_bridge dashboard, find models, X search, protomodel chat), and searches open issues labeled `applications` across public brianreborn repositories with a cache (`$XDG_CACHE_HOME/familia/app-catalog.json`, 45 min TTL, `FAMILIA_APP_CATALOG_TTL`; ETag revalidation when GitHub sends one; stale cache shown offline). The phone assistant rows moved here from Hosts; their keys are unchanged.

| Key | Label | POSIX | Windows |
|---|---|---|---|
| `apps.catalog` | Virtual app store: every app familia can run, plus open "applications" issues (cached search) | `python3 scripts/app_catalog.py menu` | `python scripts\app_catalog.py menu` |
| `apps.list` | List the apps (menu apps and the gum-home tools) and their ids | `python3 scripts/app_catalog.py list` | `python scripts\app_catalog.py list` |
| `apps.search` | Search open "applications" issues across brianreborn (public; cached, 45 min TTL) | `python3 scripts/app_catalog.py search <WORDS>` | `python scripts\app_catalog.py search <WORDS>` |
| `apps.refresh` | Refresh the app search cache now (one GitHub request) | `python3 scripts/app_catalog.py search --refresh` | `python scripts\app_catalog.py search --refresh` |
| `apps.run` | Run one app by id (see apps.list) | `python3 scripts/app_catalog.py run <APP>` | `python scripts\app_catalog.py run <APP>` |
| `hosts.phone-agents` | Phone assistants (Bixby, Gemini): which are set up and what leaves the phone | `python3 scripts/system_agents.py status` | `python scripts\system_agents.py status` |
| `hosts.phone-agents-licenses` | Phone assistants: Shizuku license and the terms each assistant brings | `python3 scripts/system_agents.py licenses` | `python scripts\system_agents.py licenses` |
| `hosts.phone-agent-probe` | On this phone (Termux): is Shizuku running, which assistants are installed | `python3 scripts/termux/system_agent.py probe` | — |
| `hosts.phone-agent-open` | On this phone: bring Gemini or Bixby to the front (sends nothing) | `python3 scripts/termux/system_agent.py open --provider <PROVIDER>` | — |
| `hosts.phone-agent-ask` | On this phone: ask Gemini (CLOUD: your text goes to Google; asks first) | `python3 scripts/termux/system_agent.py ask --provider gemini --text <TEXT>` | — |
| `hosts.phone-agent-consent` | On this phone: allow or withdraw cloud calls to an assistant | `python3 scripts/termux/system_agent.py consent --provider <PROVIDER> <CHOICE>` | — |

### Self-improving harness (Harness2)

| Key | Label | POSIX | Windows |
|---|---|---|---|
| `harness2.status` | Show which agents have Harness2 and in which mode | `python3 scripts/harness2.py status` | `python scripts\harness2.py status` |
| `harness2.set` | Set Harness² mode for any agent (hermes, llama UI, or other; off / propose / apply) | `python3 scripts/harness2.py set --agent <AGENT> --mode <MODE>` | `python scripts\harness2.py set --agent <AGENT> --mode <MODE>` |
| `harness2.review` | Review proposals: list, accept or revert | `python3 scripts/harness2.py review` | `python scripts\harness2.py review` |
| `harness2.terminal-rsi` | Terminal-RSI round for a harness target (proposals only; review with harness2.review) | `python3 scripts/terminal_rsi.py --target <TARGET>` | `python scripts\terminal_rsi.py --target <TARGET>` |
| `home.harnesses.install` | Home: install harnesses | `python3 scripts/home_catalog.py harnesses install` | `python scripts\home_catalog.py harnesses install` |
| `home.harnesses.list` | Home: list harnesses | `python3 scripts/home_catalog.py harnesses list` | `python scripts\home_catalog.py harnesses list` |
| `home.harnesses.start` | Home: start harnesses (--apply) | `python3 scripts/home_catalog.py harnesses start` | `python scripts\home_catalog.py harnesses start` |
| `home.harnesses.stop` | Home: stop harnesses (--apply) | `python3 scripts/home_catalog.py harnesses stop` | `python scripts\home_catalog.py harnesses stop` |
| `home.harnesses.status` | Home: harness status | `python3 scripts/home_catalog.py harnesses status` | `python scripts\home_catalog.py harnesses status` |

### Test & benchmark

| Key | Label | POSIX | Windows |
|---|---|---|---|
| `test.unit` | Run the unit tests (installs pytest into .cache/pylib once) | `sh scripts/run-tests.sh` | — |
| `ops.offline-improve` | Offline perf loop when fleet peers unreachable | `python3 scripts/offline_improve.py --loop` | — |
| `test.offline` | Offline test plan (prints live steps; RUN=1 to run them) | `bash scripts/offline-test-plan.sh` | — |
| `test.registry` | Benchmark records: best measured model per host and role | `python3 scripts/registry.py suggest --host <HOST> --role <ROLE>` | `python scripts\registry.py suggest --host <HOST> --role <ROLE>` |
| `test.registry-summary` | Summary of every benchmark record | `python3 scripts/registry.py summarize` | `python scripts\registry.py summarize` |
| `test.offline-secbench` | Opt-in offline security-model benches (#117); synthetic fixtures only | `python3 scripts/offline_secbench.py --enable --platform <PLATFORM> --answers-dir <DIR>` | `python scripts\offline_secbench.py --enable --platform <PLATFORM> --answers-dir <DIR>` |

### Hosts

| Key | Label | POSIX | Windows |
|---|---|---|---|
| `hosts.monitor` | Monitor hosts over SSH (read-only console; --once for one snapshot) | `sh familia-monitor` | `python scripts\monitor.py` |
| `hosts.monitor-once` | One snapshot of every host, then exit | `sh familia-monitor --once` | `python scripts\monitor.py --once` |
| `hosts.start` | Start the model server on this machine from graph.yaml | `sh start.sh` | `scripts\windows\start.bat` |
| `hosts.serve` | Start one graph node's model server (exact launch parameters from the graph) | `sh scripts/serve.sh <NODE>` | — |
| `hosts.measure-write` | Measure and write this host (identify kind; GPU inventory stays unknown until measured) | `python3 scripts/host_measure.py --name <HOST> --kind <KIND> --force` | `python scripts\host_measure.py --name <HOST> --kind <KIND> --force` |
| `hosts.pin` | Pin this machine's graph host name (menus/start auto-use it) | `python3 scripts/hostname_pin.py set <HOST>` | `python scripts\hostname_pin.py set <HOST>` |
| `hosts.pin-show` | Show pinned graph host (or empty) | `python3 scripts/hostname_pin.py get` | `python scripts\hostname_pin.py get` |
| `hosts.generate` | Write a per-host graph to generated/graph-HOST.yaml | `python3 scripts/generate_graph.py <HOST>` | `python scripts\generate_graph.py <HOST>` |
| `hosts.android` | Start the node on an Android phone over SSH | `bash android_start.sh <HOST>` | — |
| `hosts.phones` | Start every phone listed in graph.yaml | `bash android_multi_start.sh` | — |
| `hosts.watchdog` | Keep a phone's node running (restart it if it stops answering) | `bash watchdog_android.sh <HOST>` | — |

### Nexus chat (IRC)

Per user, ports above 1024, no sudo. Design and file layout: [docs/irc-nexus.md](irc-nexus.md).

| Key | Label | POSIX | Windows |
|---|---|---|---|
| `irc.setup` | Set up nexus chat: which hosts run IRC, the hub, TLS (3 questions; writes ~/.config/familia/irc.yaml) | `python3 scripts/irc_nexus.py setup` | - |
| `irc.install` | Install the IRC server (ircd-hybrid, pinned and checksum-checked; per user, no sudo) | `sh install/lib/ircd-hybrid.sh` | - |
| `irc.start` | Start this host's IRC server (runs as you, ports above 1024) | `python3 scripts/irc_nexus.py start` | - |
| `irc.stop` | Stop this host's IRC server | `python3 scripts/irc_nexus.py stop` | - |
| `irc.status` | IRC: show the topology and whether this host's server is running | `python3 scripts/irc_nexus.py show` | - |
| `irc.advanced` | IRC advanced: ports, addresses, uplinks, TLS mode, channels, operator, bots, pair channel | `python3 scripts/irc_nexus.py advanced` | - |
| `irc.service` | IRC: write a systemd --user unit for this host (no root) | `python3 scripts/irc_nexus.py service` | - |

### Advanced: models & graph

| Key | Label | POSIX | Windows |
|---|---|---|---|
| `adv.args` | validate_graph: the llama-server arguments for one node | `python3 scripts/validate_graph.py --graph graph.yaml --args <NODE>` | `python scripts\validate_graph.py --graph graph.yaml --args <NODE>` |
| `adv.routes` | graph_router (default gateway): check a routes file (single, pair, fallback, chain, router, remote, tools); see docs/graph-recipes.md | `python3 scripts/graph_router.py <ROUTES> --check` | `python scripts\graph_router.py <ROUTES> --check` |
| `adv.router-elevated-tools` | Router: allow nodes with elevated tools (off by default; asks for confirmation) | `python3 scripts/elevated_tools.py toggle` | `python scripts\elevated_tools.py toggle` |
| `adv.verify` | validate_graph: also verify model sha256 and runtimes (slow) | `python3 scripts/validate_graph.py --graph graph.yaml --verify-sha --check-runtimes` | `python scripts\validate_graph.py --graph graph.yaml --verify-sha --check-runtimes` |
| `adv.graph-edit` | modify_graph: assign a models: key to a type-named node | `python3 scripts/modify_graph.py --host angel --assign-model coder=removed-large-model` | `python scripts\modify_graph.py --host angel --assign-model coder=removed-large-model` |
| `adv.protograph` | protograph: recipe -> graph.yaml (dry run; skills/protograph/SKILL.md) | `python3 scripts/protograph.py <RECIPE>` | `python scripts\protograph.py <RECIPE>` |
| `adv.db-list` | Model database: list entries | `python3 scripts/model_db.py list` | `python scripts\model_db.py list` |
| `adv.db-show` | Model database: show one entry | `python3 scripts/model_db.py show <ID>` | `python scripts\model_db.py show <ID>` |
| `adv.db-damp` | Model database: add a repo without weights (damp) | `python3 scripts/model_db.py damp <REPO>` | `python scripts\model_db.py damp <REPO>` |
| `adv.db-backfill` | Model database: backfill entries for models in the manifest | `python3 scripts/model_db.py backfill` | `python scripts\model_db.py backfill` |
| `adv.llama-flags` | llama_flags: does a pinned llama.cpp build have a flag? | `python3 scripts/llama_flags.py show <BUILD> <FLAG>` | `python scripts\llama_flags.py show <BUILD> <FLAG>` |
| `adv.scale-down` | Scale-down (opt-in smaller models) — apply | `python3 scripts/scale_down.py` | `python scripts\scale_down.py` |
| `adv.inference-opt` | Inference optimisation: quick speed check of the running local server (pp and gen tok/s) | `python3 scripts/inference_opt.py` | `python scripts\inference_opt.py` |
| `adv.licenses-json` | All licenses as JSON (records nothing) | `python3 scripts/licenses.py list --json` | `python scripts\licenses.py list --json` |

### Advanced: agents

| Key | Label | POSIX | Windows |
|---|---|---|---|
| `adv.skills-paths` | Folders of the skills enabled for an agent | `python3 scripts/skills.py paths --agent <AGENT>` | `python scripts\skills.py paths --agent <AGENT>` |
| `adv.hermes-selftest` | Hermes: check that context compaction keeps facts | `scripts/hermes.sh --selftest-compaction` | — |
| `adv.hermes-escalate` | Hermes with escalation to a bigger model when stuck | `scripts/hermes.sh --escalate` | — |
| `adv.escalate-accept` | Escalation: accept the pending suggestion | `python3 scripts/escalate.py accept` | `python scripts\escalate.py accept` |
| `adv.escalate-consent` | Escalation: allow a node to hand off to another host | `python3 scripts/escalate.py consent --node <NODE> --target <TARGET>` | `python scripts\escalate.py consent --node <NODE> --target <TARGET>` |

### Advanced: hosts & benchmarks

| Key | Label | POSIX | Windows |
|---|---|---|---|
| `adv.registry-query` | Benchmark records for one host | `python3 scripts/registry.py query --host <HOST>` | `python scripts\registry.py query --host <HOST>` |
| `adv.registry-match` | Hardware profile that matches a host | `python3 scripts/registry.py match --graph graph.yaml --host <HOST>` | `python scripts\registry.py match --graph graph.yaml --host <HOST>` |
| `adv.registry-power` | Power use recorded per host | `python3 scripts/registry.py power` | `python scripts\registry.py power` |
| `adv.registry-lint` | Check the benchmark records | `python3 scripts/registry.py lint` | `python scripts\registry.py lint` |
| `adv.power-probe` | One power reading of this machine (read-only) | `sh scripts/power_probe.sh <SECONDS>` | — |
| `adv.cpu-level` | This CPU's x86-64 level and the numpy it needs | `python3 scripts/cpu_level.py` | `python scripts\cpu_level.py` |
| `adv.phone-target` | Phones in graph.yaml and how they are reached | `python3 scripts/android_target.py --list` | `python scripts\android_target.py --list` |
| `adv.monitor-deaths` | Monitor: alert on crashed or killed model servers | `sh familia-monitor --watch-deaths` | `python scripts\monitor.py --watch-deaths` |
| `adv.c2c-loopback` | C2C test: move a KV cache between two local servers | `sh scripts/c2c/loopback_test.sh <SERVER> <GGUF>` | — |
| `adv.uninstall` | Uninstall from this host (models are kept) | `sh `INSTALLER` --uninstall` | `powershell -NoProfile -ExecutionPolicy Bypass -File install\windows\install.ps1 -Uninstall` |
| `adv.logon-task-remove` | Windows: remove the logon task | — | `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\windows\install-task.ps1 -Uninstall` |
| `adv.numpy-wheel` | Windows: build numpy for CPUs without SSE4 (long; needs MSYS2) | — | `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\build_numpy_wheel.ps1 -Version <VERSION>` |
| `adv.poudriere` | FreeBSD: build the familia package with poudriere | `sh scripts/freebsd/poudriere-build.sh` | — |
| `setup.configure` | Low-level: set up this checkout (sync pins + git-pull hooks) | `sh scripts/configure.sh` | — |
| `setup.sync` | Low-level: bring every pinned part to its pin | `python3 scripts/sync_pins.py` | `python scripts\sync_pins.py` |
| `setup.deps` | Low-level: install local OS packages this host needs | `sh install/deps.sh --install` | `powershell -NoProfile -ExecutionPolicy Bypass -File install\windows\deps.ps1 -Install` |
| `setup.install` | Low-level: install or update this host for real | `sh `INSTALLER`` | `powershell -NoProfile -ExecutionPolicy Bypass -File install\windows\install.ps1` |
| `setup.install-cli` | Low-level: put familia on PATH for real | `sh scripts/install-cli.sh` | `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\windows\install-cli.ps1` |
| `setup.path-add` | Low-level: add ~/.local/bin to PATH in ~/.profile | `sh scripts/install-cli.sh path --add` | — |
| `setup.path-remove` | Low-level: remove familia PATH block from ~/.profile | `sh scripts/install-cli.sh path --remove` | — |
| `setup.cli-status` | Low-level: show where familia is on PATH | `sh scripts/install-cli.sh status` | `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\windows\install-cli.ps1 -Status` |
| `setup.uninstall-cli` | Low-level: take familia off PATH (asks first) | `sh scripts/install-cli.sh uninstall` | `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\windows\install-cli.ps1 -Uninstall` |

### ◆ Proving grounds (graded)

| Key | Label | POSIX | Windows |
|---|---|---|---|
| `test.proving-grounds` | Graded progress on the three top-level proving grounds (fleet + nexus + bt); not pass/fail | `sh scripts/proving_grounds.sh` | — |

### MCP servers

| Key | Label | POSIX | Windows |
|---|---|---|---|
| `home.mcp.install` | Home: install MCP servers (no listener) | `python3 scripts/home_catalog.py mcp install` | `python scripts\home_catalog.py mcp install` |
| `home.mcp.list` | Home: list MCP servers | `python3 scripts/home_catalog.py mcp list` | `python scripts\home_catalog.py mcp list` |
| `home.mcp.start` | Home: start MCP servers (refuses to bind) | `python3 scripts/home_catalog.py mcp start` | `python scripts\home_catalog.py mcp start` |
| `home.mcp.stop` | Home: stop MCP servers | `python3 scripts/home_catalog.py mcp stop` | `python scripts\home_catalog.py mcp stop` |
| `home.mcp.status` | Home: MCP server status | `python3 scripts/home_catalog.py mcp status` | `python scripts\home_catalog.py mcp status` |

### Tool sets

| Key | Label | POSIX | Windows |
|---|---|---|---|
| `home.tools.install` | Home: install tool sets | `python3 scripts/home_catalog.py tools install` | `python scripts\home_catalog.py tools install` |
| `home.tools.list` | Home: list tool sets | `python3 scripts/home_catalog.py tools list` | `python scripts\home_catalog.py tools list` |
| `home.tools.start` | Home: start tool sets (not a process) | `python3 scripts/home_catalog.py tools start` | `python scripts\home_catalog.py tools start` |
| `home.tools.stop` | Home: stop tool sets | `python3 scripts/home_catalog.py tools stop` | `python scripts\home_catalog.py tools stop` |
| `home.tools.status` | Home: tool set status | `python3 scripts/home_catalog.py tools status` | `python scripts\home_catalog.py tools status` |

### App store

| Key | Label | POSIX | Windows |
|---|---|---|---|
| `home.apps.install` | Home: install from the app store (no download) | `python3 scripts/home_catalog.py apps install` | `python scripts\home_catalog.py apps install` |
| `home.apps.list` | Home: list the app store | `python3 scripts/home_catalog.py apps list` | `python scripts\home_catalog.py apps list` |
| `home.apps.start` | Home: start app store (no listener) | `python3 scripts/home_catalog.py apps start` | `python scripts\home_catalog.py apps start` |
| `home.apps.stop` | Home: stop the app store | `python3 scripts/home_catalog.py apps stop` | `python scripts\home_catalog.py apps stop` |
| `home.apps.status` | Home: app store status | `python3 scripts/home_catalog.py apps status` | `python scripts\home_catalog.py apps status` |
| `home.apps.browse` | Home: browse the app store (tweet cards; gum or plain text) | `sh scripts/appstore.sh` | `python scripts\appstore.py text` |
| `home.apps.web` | Home: write the app store web page (static HTML, no remote loads) | `python3 scripts/appstore.py html` | `python scripts\appstore.py html` |

The app store shows tweets that promote apps: app name, pitch, link and platform first, the tweet and its author below. Data ships in the release package as `appstore/data/feed.json` plus `appstore/data/media/` (checked by `appstore/data/SHA256SUMS`); with no release items the example fixture `examples/appstore/feed.sample.json` (fake data) is shown. See [appstore.md](appstore.md).

### Front door

| Key | Label | POSIX | Windows |
|---|---|---|---|
| `home.talk` | Talk to the protomodel | `sh scripts/proto_chat.sh` | - |
| `home.find-models` | Find more models | `sh scripts/find_models.sh` | - |
| `home.search-x` | Search my X / Twitter posts | `sh scripts/search_x.sh` | - |

### Help

| Key | Label | POSIX | Windows |
|---|---|---|---|
| `help.quickstart` | Read the quick start | `QUICKSTART.md` | `more QUICKSTART.md` |
| `help.search` | Search every group for a word (in the menu: /word, then n / N) | `./familia-menu.sh --search <WORD>` | `familia.cmd -Search <WORD>` |
| `help.cli` | Every menu item as a command (same as --list) | `./familia-menu.sh --list` | `familia.cmd -List` |
| `help.man` | The familia(1) manual: every command, option, setting and file | `./familia help --man` | — |
| `help.internal` | Scripts the menu leaves out on purpose, and why | `scripts/menu-internal.txt` | `more scripts\menu-internal.txt` |

## Left out of the menu on purpose

These are called by other scripts or are developer-only. The list is `scripts/menu-internal.txt`; a new script must go in the menu or in that list, or the tests fail.

| script | why it's not in the menu |
|---|---|
| `install.sh` | bootstrap you run before familia is on disk (download, then sh ./install-familia.sh); inside a checkout use Set up -> Install |
| `install/unix/install.sh` | unified Unix installer (Linux, FreeBSD, macOS, Termux); called directly or by install/unix wrappers |
| `scripts/channel.py` | release-channel resolver (docs/release-channels.md); installers and hf_fetch call it, pick the channel with --channel or FAMILIA_CHANNEL |
| `scripts/fleet_greeting.py` | fleet greeting helper; called by hermes.sh, proto_chat.sh and start_graph at startup |
| `scripts/windows/familia-menu.ps1` | the Windows menu itself (started by familia.cmd) |
| `scripts/monitor.sh` | the same console as ./familia-monitor, which the menu runs |
| `scripts/menu_registry.py` | Checks and prints the six-category menu registry `scripts/menu-categories.txt` (epic #733); run through `python3 scripts/home_catalog.py --tree` and the tests |
| `scripts/hermes_harness.py` | always run through scripts/hermes.sh, which the menu runs |
| `scripts/server_tools_mcp.py` | stdio MCP bridge for llama-server Server Tools; launched by Hermes from the rendered config (docs/hermes-mcp.md) |
| `scripts/hermes_modes.py` | the graph/single-model front end scripts/hermes.sh execs; run hermes.sh |
| `scripts/runtime_dir.py` | helper module the launchers and admission ledger import (private runtime dir); not run directly |
| `scripts/runtime_dir.sh` | helper sourced by the shell launchers (private runtime dir); not run directly |
| `install/windows/install.bat` | double-click wrapper for install\windows\install.ps1, which the Windows menu runs |
| `start-green-roomz.sh` | guard stub; the real one is deployed onto the phone by android_start.sh |
| `scripts/monitor/probe.py` | read-only probe the monitor pipes to each host over SSH |
| `scripts/monitor/probe.ps1` | Windows version of the probe the monitor pipes over SSH |
| `scripts/bench_parse.py` | filter for llama-bench output (pipe llama-bench -o csv into it); nothing to do on its own |
| `scripts/bench_guard.py` | library for perf/bench drivers: GGUF metadata validation, current llama.cpp flag spellings, encoder ubatch rule, per-run memory cap (`meta FILE`, `memcap PEAK_MIB`) |
| `scripts/install-gum.sh` | install helper: put Charm gum in ~/.local/bin; called by install.sh / setup_goals |
| `scripts/pilot_hud.sh` | pilot HUD helpers sourced by familia_home / setup_goals |
| `scripts/prefetch-first-models.sh` | first-try model fetch kicked by gum home / setup / proto_chat |
| `scripts/windows/install-gum.ps1` | Windows gum installer called by install.ps1 |
| `scripts/windows/prefetch-first-models.ps1` | Windows wrapper for prefetch-first-models |
| `scripts/windows/launch_server.py` | Windows helper start.bat runs after the license gate; writes the llama-server pid and waits. Not a menu item |
| `scripts/offline_improve.py` | on-host offline perf loop (docs/offline-improve.md) |
| `scripts/activate_guardian_weights.py` | menu item `agents.guardian-weights`; guardian weight fetch/measure/activate (Dolphin3-Cyber Q2_K); docs/guardian-weights.md |
| `scripts/activate_guardian_weights.sh` | thin wrapper for scripts/activate_guardian_weights.py |
| `scripts/config_docs.py` | developer tool: generates/checks docs/config (CFG-* ids); not an end-user action |
| `scripts/check_pins.py` | CI-only verifier for full-SHA repository pins; invoked by the pin-integrity workflow, not a user command |
| `scripts/familia_auth.py` | library: per-instance API key headers for proxies and probes |
| `scripts/bind_auth_guard.py` | pre-start auth guard called by scripts/serve.sh and scripts/windows/start.bat; refuses a launch argv that would bind without a valid --api-key-file (DESIGN.md Security) |
| `scripts/graph_samples.py` | builds the sample graph types generated/graph-TYPE.yaml from graph.yaml (#848); developer/operator helper |
| `scripts/guardian_ready.py` | offline guardian/defender readiness check (#147); developer/CI helper |
| `scripts/hosts_overlay.py` | library: local host connection overlay (#104) used by graph loaders |
| `scripts/offline_improve.sh` | thin wrapper for scripts/offline_improve.py |
| `scripts/osc7501.sh` | library: emits OSC 7501 status reports; sourced by setup_goals.sh / proto_chat.sh |
| `scripts/reconnect_selfheal.py` | host probe + reconnect/self-repair loop (seatbelted); operator/daemon helper |
| `scripts/reconnect_selfheal.sh` | thin wrapper for scripts/reconnect_selfheal.py |
| `scripts/refuse_soname_skew.py` | pre-start guard called by scripts/serve.sh; fails closed on bin/lib skew |
| `scripts/serve_argv.py` | internal argv builder and executor called by scripts/serve.sh; not a menu action |
| `scripts/sec_assess.py` | operator-authorized security assessment mode (#116); deliberately not one click from the menu |
| `scripts/swarm/a57_ssh_dispatch.py` | opt-in A57 python/compile smoke over SSH from the miryam swarm runner; not a phone Actions runner; see docs/ci/a57-ssh-dispatch.md |
| `scripts/swarm/deploy_fleet.py` | CI deployment controller; invoked by fleet-deploy workflow, not an interactive menu action |
| `scripts/swarm/configure-fleet-role.sh` | Validated writer used by the Android cockpit fleet-role screen |
| `scripts/fleet/hostid.sh` | Fleet host ID helper (docs/fleet-host-ids.md); prints this host's canonical ID, not a menu action |
| `scripts/fleet/hostid.py` | Fleet host ID helper (docs/fleet-host-ids.md); prints this host's canonical ID, not a menu action |
| `scripts/fleet/hostid.ps1` | Fleet host ID helper (docs/fleet-host-ids.md); prints this host's canonical ID, not a menu action |
| `scripts/fleet/hostid.cmd` | Fleet host ID helper (docs/fleet-host-ids.md); prints this host's canonical ID, not a menu action |
| `scripts/menu_keys.py` | arrow-key picker and tty layer behind scripts/menu-keys.sh; keys come from scripts/menu_input.py (epic #733 M1); not a menu item itself |
| `scripts/menu-keys.sh` | menu_key_read for familia-menu.sh nav_read (epic #733 M1); sourced, not run |
| `scripts/swarm/bench.sh` | swarm /run bench entry point (#183); run by swarm workers, not people; see docs/swarm-bench.md |
| `scripts/swarm/bench_idle.py` | opt-in run-when-idle trigger for scripts/swarm/bench.sh (per host:user, nice 19, CPU only); run by a user timer or crontab; see docs/swarm-bench.md |
| `scripts/swarm/swarm-model-server.sh` | opt-in restart supervisor for the swarm loop's local llama-server (loopback, CPU, key file required); plain loop or the user unit packaging/systemd-user/familia-swarm-model.service; not installed by anything; see docs/swarm-model-server.md |
| `scripts/models/qualify.py` | model qualification: run fixed tasks per purpose (pr-review, triage, chat, code) against a loopback llama-server, record PASS/FAIL per host+model+purpose in config/qualified-models.json; `gate` is the fail-closed check swarm-pull uses; `profile` prints the server args from config/model-serving.json; see docs/model-qualification.md |
| `scripts/models/qual_code_sandbox.py` | sandbox runner for the code purpose of qualify.py (inside bubblewrap: namespaces, seccomp, trusted supervisor checks a per-run token); started by qualify.py, not run by hand |
| `scripts/models/jail/familia-jail-create` | FreeBSD only: runs the code worker in the fixed jail, no arguments; sudo-allowed, run by qualify.py, not by hand |
| `scripts/models/jail/familia-jail-remove` | FreeBSD only: removes the fixed jail and unmounts, no arguments; sudo-allowed, run by qualify.py, not by hand |
| `scripts/models/jail/familia-jail-lib.sh` | sourced by the two familia-jail scripts; fixed names and paths |
| `scripts/models/jail/install-familia-jail.sh` | FreeBSD only: root installer for the jail scripts (`sh install-familia-jail.sh USER`); never edits sudoers |
| `scripts/mailwake/central_waiter.py` | fleet mail waiter run by the crew waiter service; not a menu action; see scripts/mailwake/README.md |
| `scripts/mailwake/tests/test_central_waiter.py` | unit tests for the mail waiter; run by pytest |
| `scripts/miryam_perf_seatbelts.py` | Race seatbelts library (CPU-pack preference, soname-skew and fingerprint checks); imported by validate_graph and start_graph, called by serve.sh; see docs/miryam-perf-race.md |
| `scripts/promoted_models.py` | promoted-models registry reader (registry/promoted-models.yaml): select, picks, check; imported by install/lib/oneshot.py |
| `scripts/card_tree.py` | Hugging Face card-tree walker and example-command check; imported by add_model.py, runnable as `card_tree.py ORG/NAME[@REV]` |
| `scripts/repair_download.py` | chunk-level repair of a damaged Hugging Face (Xet) download; reached through `scripts/add-model.sh --fetch ORG/NAME@REV --file NAME --repair` |
| `scripts/swarm/forge.sh` | swarm forge adapter library; sourced by swarm scripts |
| `scripts/swarm/forge/forgejo.sh` | Forgejo adapter stub sourced by scripts/swarm/forge.sh |
| `scripts/swarm/forge/github.sh` | GitHub adapter sourced by scripts/swarm/forge.sh |
| `scripts/swarm/swarm-bench-runner.sh` | registers this host as a self-hosted swarm worker; one-time operator setup |
| `scripts/swarm/swarm-bootstrap.sh` | fresh swarm worker checkout; one-time operator setup |
| `scripts/task_suite_promote.py` | promote gate for model configs (#119); used by bench/CI flows |
| `scripts/task_suite_runner.py` | fixed task suite runner (#119); used by bench/CI flows |
| `scripts/tools_persist.py` | familia-start helper that saves and reloads --tools; not a menu action |
| `scripts/bfcl_adapter.py` | BFCL -> task-suite adapter and scorer (bench-adapters); used by bench/CI flows |
| `scripts/routerbench_pickle_to_parquet.py` | one-time RouterBench pickle -> parquet converter; operator data prep |
| `scripts/routerbench_scorer.py` | offline RouterBench routing-policy scorer (bench-adapters); used by bench/CI flows |
| `scripts/prompt_cache.py` | library: prefill an agent's fixed prompt prefix once, save it with llama-server slot save, restore it on later starts (#85); used by hermes.sh |
| `scripts/system_prompt_check.py` | offline system-prompt path checks (#115); developer/CI helper, not an end-user menu action |
| `scripts/familia_agent_reach.py` | thin wrapper / library around Agent-Reach; menu uses scripts/agent_reach.py |
| `scripts/android-model-trials.py` | developer harness that benchmarks CPU vs Vulkan llama-server configs on an attached Android phone over adb; not a menu action |
| `scripts/perf/ctx_overflow_smoke.py` | live smoke for context-overflow handling (throwaway llama-server behind graph_router); developer harness, not a menu action |
| `install/lib/host-name.sh` | sourced host-name resolver (saved name, device model or hostname, else fresh); sourced by install/{unix,linux,termux}/install.sh, not run directly |
| `install/lib/call-oneshot.sh` | sourced helper the installers use to run install/lib/oneshot.sh |
| `install/lib/host-graph.py` | helper the generated familia-start runs to write the host graph before start_graph.py; not run directly |
| `scripts/storage.py` | storage roots by intent (`~/.config/familia/storage.yaml`): `detect`, `resolve`, installer `setup`; see docs/storage.md |
| `install/lib/tools-hook.sh` | launcher hook for the Android tool-call fix; sourced, default adds no flags |
| `scripts/model_pick.py` | catalog browser; the menu runs install/lib/oneshot.sh instead |
| `scripts/retry_wrapper.py` | library for agent model calls; its main is only a self-demo |
| `scripts/isolated/hfchat.py` | adapter that graph nodes of kind isolated_remote call; not run by hand |
| `scripts/c2c/kv_ship.py` | step of the C2C loopback test (Advanced menu), needs two running servers |
| `scripts/nexus/nexus.py` | SSH nexus proof of concept (#22); exercised by proving_grounds/nexus_localhost.sh |
| `scripts/bt/fetch.sh` | BitTorrent transport proof of concept; exercised by proving_grounds/bt_loopback.sh |
| `scripts/bt/seed.sh` | BitTorrent transport proof of concept; exercised by proving_grounds/bt_loopback.sh |
| `scripts/bt/tracker.py` | BitTorrent transport proof of concept; exercised by proving_grounds/bt_loopback.sh |
| `scripts/bt/mktorrent.py` | BitTorrent transport proof of concept; exercised by proving_grounds/bt_loopback.sh |
| `scripts/bt/key.py` | BitTorrent transport proof of concept; exercised by proving_grounds/bt_loopback.sh |
| `scripts/littlebit/convert.py` | LittleBit backend step; run through scale_down.py (Advanced menu) |
| `scripts/littlebit/lbref.py` | LittleBit reference runtime used by scale_down.py and its checks |
| `scripts/littlebit/check_ref.py` | LittleBit developer check against upstream PyTorch (needs torch) |
| `scripts/littlebit/hfllama.py` | LittleBit developer helper (needs transformers) |
| `scripts/littlebit/produce_tiny.py` | LittleBit pipeline exercise only (docs/littlebit.md) |
| `scripts/littlebit/lbformat.py` | LittleBit file format library |
| `scripts/familia_cli.py` | engine behind ./familia: subcommand names, help, man page, completion (run as familia help / familia completion) |
| `scripts/with-host-lock` | wrapper: flock ~/.local/state/familia/big.lock around one live/big job per host |
| `scripts/dogfood/dispatch.py` | dogfood: real hermes single/graph + Harness² propose (#110); `--smoke` = render-only/dry-run (via loop.sh) |
| `scripts/dogfood/loop.sh` | dogfood fix loop driver, run by the operator on a dev node, not an end-user task |
| `scripts/dogfood/pytest_vs_baseline.sh` | dogfood loop internals: compares a candidate fix's pytest results to the baseline |
| `scripts/terminal_rsi.py` | Terminal-RSI self-improvement round for a harness target (#88); proposals only, review with scripts/harness2.py |
| `scripts/self_improve_attach.py` | shared Harness² / Terminal-RSI attach hook called by hermes.sh and start_graph.py; not a standalone menu action |
| `scripts/perf/spec_bench.py` | draft/n-gram speculative decoding bench, lossless check, one host (#91) |
| `scripts/launch_matrix.py` | dev launch matrix: every engine x local model through bench_guard, classifies launch failures vs crashes |
| `scripts/stop_thrashing_tune.py` | operator probe for paging and a suggested step-down; `--apply` writes panel settings |
| `scripts/launch_status.py` | library + CLI for launch status protocol v1 and fleet memory admission budget; called by launchers |
| `scripts/measure_prompt.py` | dev measurement of fixed-prompt size for hermes / Harness2 (#89, #85) |
| `scripts/perf/bench_capped.sh` | perf helper: one capped llama-bench run, called by sweep drivers |
| `scripts/perf/bonsai_check.sh` | perf/dev check for Ternary-Bonsai-2 models (#93); needs the PrismML llama.cpp fork |
| `scripts/perf/centos_sweep_driver.sh` | operator's unattended sweep driver for one dev host, not an end-user task |
| `scripts/perf/harness_driver.sh` | perf comparison of plain llama.cpp vs hermes vs Harness2 on one server |
| `scripts/perf/validate_layer_stream.sh` | dev validation of layer streaming vs plan_placement predictions (#90) |
| `scripts/plan_placement.py` | dev predictor ranking placements from measured links (#90); not yet user-facing |
| `scripts/probe_links.py` | dev link probe that feeds plan_placement.py (#90); not yet user-facing |
| `scripts/probe_tool_roundtrip.py` | protocol probe for a running graph gateway (docs/graph-recipes.md); run from the checkout with a gateway URL, not a menu action |
| `scripts/rerun_all.sh` | operator rerun of results invalidated by the memcg cap bug (#95); one-off |
| `scripts/tune/centos-memory.sh` | root-only OS memory-killer tuning, run once by the operator with sudo; not a menu action |
| `scripts/tune/linux-memory.sh` | root-only OS memory-killer tuning, run once by the operator with sudo; not a menu action |
| `scripts/watchdog/display-watchdog.sh` | root watchdog run by a system timer, never interactively |
| `scripts/watchdog/install-kill-watch.sh` | operator installer for the kill-watch user unit |
| `scripts/watchdog/kill-watch.sh` | long-running journal follower started by its systemd user unit |
| `scripts/watchdog/mem-snapshot.sh` | helper called by kill-watch.sh |
| `scripts/dogfood/install-loop-unit.sh` | operator installer for the dogfood loop systemd user unit (#112) |
| `build-automation.sh` | Legacy llama.cpp v0.7.0 patch/build helper (not menu) | — | — |
| `install/deps.sh` | Unified OS-deps dispatcher (safe-mode bootstrap; [safe-mode-bootstrap.md](safe-mode-bootstrap.md)) | — | — |
| `install/linux/deps.sh` | Linux/macOS OS-deps helper (apt/dnf/pacman/zypper/brew); called via `install/deps.sh` | — | — |
| `install/termux/deps.sh` | Termux OS-deps helper (`getconf`, pytest, …) | — | — |
| `install/freebsd/deps.sh` | FreeBSD OS-deps helper (opt-in `pkg install`) | — | — |
| `install/freebsd/install-familia.sh` | FreeBSD installer, invoked by curl/fetch or sh install-familia.sh | — | — |
| `install/windows/deps.ps1` | Windows deps check + winget/choco hints | — | `install\windows\deps.ps1` |
| `scripts/build_appimage.sh` | Operator AppImage packaging (not menu) | — | — |
| `scripts/perf/box_multi_size_smoke.py` | Perf/dev multi-size smoke (not menu) | — | — |
| `scripts/perf/hvvram_sparse_gather.py` | Operator-only bounded HVVRAM sparse-gather benchmark; emits JSON metrics and an optional chart | — | — |
| `scripts/perf/plot_recent_performance.py` | Operator-only chart generator for measured performance ledgers | — | — |
| `scripts/familia_home.sh` | interactive home (Talk first, six equal items, Legacy menu last); actions are legacy rows via `scripts/home_catalog.py` |
| `scripts/open_ui.sh` | open running llama web UI in default browser | — | — |
| `scripts/ui_bridge.py` | terminal dashboard bridge inspecting running llama-ui slots and routes | — | — |
| `scripts/windows/familia-home.ps1` | Windows mirror of familia_home.sh (started by familia.cmd) |
| `scripts/start_graph.py` | graph dry-run helper (prints `via graph_router` = default gateway, or `via graph-proxy` with `router: false`); hosts.start-preview twin retired — use hosts.start / start.sh |
| `scripts/hermes-escalation-config.sh` | default environment settings for escalation-ready hermes runs |
| `scripts/watchdog_test.sh` | test helper running a command under a timeout watchdog for CI/local testing |
| `install/lib/model-tier.sh` | sourced lib (model picker, primary/sidecar budgets); not run directly |
| `install/termux/bootstrap.sh` | Termux phone bootstrap you download and run before familia is on disk |
| `install/termux/boot/familia-worker.sh` | Termux:Boot hook; started by the phone at boot |
| `install/termux/worker/doctor.sh` | Termux worker internals; driven by bootstrap.sh/setup.sh |
| `install/termux/worker/ensure-role.sh` | Termux worker internals; driven by bootstrap.sh/setup.sh |
| `install/termux/worker/guard.sh` | Termux worker internals; driven by bootstrap.sh/setup.sh |
| `install/termux/worker/phone_graph.py` | Termux worker internals; writes the one-node role graph for the serve scripts |
| `install/termux/worker/lib.sh` | Termux worker internals; driven by bootstrap.sh/setup.sh |
| `install/termux/worker/start.sh` | Termux worker internals; driven by bootstrap.sh/setup.sh |
| `install/termux/worker/stop.sh` | Termux worker internals; driven by bootstrap.sh/setup.sh |
| `install/termux/worker/update-loop.sh` | Termux worker internals; driven by bootstrap.sh/setup.sh |
| `install/termux/worker/update.sh` | Termux worker internals; driven by bootstrap.sh/setup.sh |
| `scripts/menu_input.py` | key input layer (#733 M2) the arrow-key menu imports; probe/decode subcommands are for the menu and tests |
| `scripts/inference_opt_agent.py` | agent loop: a tool-enabled local model runs the inference-optimisation skill steps on another host over ssh; run by hand |
| `scripts/swarm_jobs.py` | queue a job for the swarm workers; reached as familia swarm, familia remote and familia swarm list (docs/swarm-job-transport.md) |
| `scripts/familia-job` | sshd forced command for the swarm job transport (enqueues one job, nothing else) |
| `scripts/tdd_loop.py` | TDD loop: a tool-enabled local model fixes a failing existing test on another host over ssh; run by hand beside adv.inference-opt |
| `install/lib/preflight.sh` | sourced by install.sh: tools, locale, disk and memory checks before anything changes |
| `install/lib/llama-runtime.sh` | sourced by install.sh and start.sh: refuses a known-bad llama-server (package 1.0.0) |
