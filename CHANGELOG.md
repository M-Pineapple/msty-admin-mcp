# Msty Admin MCP — Changelog

## Unreleased

## v6.5.0 - 2026-12-29

### Added

- `msty-local-desk` — a second MCP process for a local-model desk. Version one tools are `ask_frontier`, workspace read, workspace write only on a scratch branch, delete and move only when the operator's own Msty turn names the path and says yes, Brave search, Memory Service search, and GitHub read (#36).
- Push, merge, mail, trading, and live database writes are not in this process. Later gates must refuse unless the user message names the action and says yes.
- The frontier process is unchanged and still exposes only `ask_frontier`.

### Fixed

- `BloomEvaluator._run_bloom_pipeline` now invokes `sys.executable` instead of hardcoded `"python"`, checks `returncode != 0`, and returns a structured `{"error": ..., "returncode": ...}` containing truncated `stderr` (or `stdout` fallback) instead of hiding failures behind `"Bloom returned no overall_score"`. It also falls back to JSON (valid YAML 1.2) when PyYAML is not installed and preserves `self.adapter.api_base` via `OLLAMA_API_BASE` (#34, #35, #37).
- `bloom_child_env` now preserves `OLLAMA_API_BASE` while continuing to drop unrelated API keys, and `OllamaModelAdapter` resolves the configured Msty local AI port (default `11964`) instead of hardcoding `11434` when `msty_host` is set (#35, #37).
- `secure_write` and `secure_create` in `src/safe_io.py` now loop `os.write` over a `memoryview` until all bytes are written, preventing silent truncation on short writes (#35, #37).

## v6.4.0 - 2026-12-17

### Added

- Live memory-pressure telemetry on `get_hardware_profile` (`available_ram_gb`, `used_ram_gb`, `wired_ram_gb`, `compressed_ram_gb`, `swap_used_gb`, `memory_pressure`, `memory_pressure_free_percent`) via macOS `psutil`, `vm_stat`, `sysctl vm.swapusage` (locale-safe for comma decimals), and `memory_pressure -Q`, with `psutil` fallback on Linux and Windows (#31, #32).
- Live headroom clamping (`live_memory_budget_gb`) and MLX/GGUF quantisation + 4K/8K/16K/32K KV-cache advisor (`advise_quantisation`) in `recommend_model`, preventing swap thrashing on Apple Silicon unified memory while keeping static profiles and discrete VRAM backwards-compatible.

## v6.3.2 - 2026-12-16

### Added

- Verified Msty Studio 3.0.1 and 3.0.2 compatibility against a real macOS Studio 3.0.2 installation (`languageModelsProviders` and `languageModelConfigs` schemas verified, closes #24).
- `get_model_providers` now returns `model_configs` from Studio's `languageModelConfigs` table (exposing per-model parameter and thinking settings, including DeepSeek thinking effort overrides, with credentials redacted) and adds `model_configs` to `ENTITY_CATALOG`.
- Added `SECURITY.md` with private vulnerability reporting instructions and data-handling rules, plus a standard no-warranty note in `README.md`.
- Added `.github/workflows/publish.yml` for automated PyPI Trusted Publishing (GitHub Actions OIDC) and Official MCP Registry updates on `v*` tags.

### Changed

- Raised the `mcp` dependency floor from `mcp>=1.27.2,<2` to `mcp>=1.30.0,<2` in `pyproject.toml` and `requirements.txt` to exclude upstream advisories.

## v6.3.1 - 2026-11-30

### Added

- Official MCP Registry metadata. `server.json` names the server `io.github.M-Pineapple/msty-admin-mcp`, and the README carries a hidden `mcp-name` marker so this PyPI release can be published to the registry.

## v6.3.0 - 2026-11-13

Msty Studio 3.0 support. Studio 2.4 to 2.9.x and 3.0.x are supported. Studio 3.1 and later are refused until their storage is checked.

### Added

- Studio 3.0 workspace discovery. The server reads the workspace list and the active workspace from the Home database, finds each workspace in file-based storage (`data/workspaces/<slug>/msty.cloud.db`), in a custom folder from `data/workspace-locations.json`, or for Home in browser storage.
- Stale-copy detection. When Home has moved to file-based storage, the browser-storage copy Studio leaves behind is listed under `stale_copies` and never read.
- Optional `workspace` argument (name, slug or id) on the Phase 7 inventory tools, `read_msty_database`, `list_configured_tools` and `export_tool_config`. Omit it for the active workspace. An unknown or unreadable workspace returns an error with the valid choices.
- `get_msty_installation` reports `active_workspace`, `workspaces`, `stale_copies` and `schema_fingerprint`. The fingerprint is matched against real Studio 2.9.12 and 3.0.0 schemas.
- `list_workspaces` adds a `storage` key on Studio 3.0.
- `list_configured_tools` and `export_tool_config` add a `connection` summary per tool: transport, auth type, OAuth mode, URL host, header names and env names. No value is returned. OAuth status reads as `not_stored_in_workspace`, because Studio keeps OAuth tokens in its encrypted secrets store.
- Crew folders (Studio 3.0). `list_crews` adds `folders`, and `crew_folders` is a catalogue entity.
- `sync_claude_preferences` reads the Claude Desktop config on Windows and Linux as well as macOS, and adds `missing_in_msty`.
- `docs/msty-3-layout.md` describes the Studio 3.0 storage layout, with what was checked on Linux and what is assumed for macOS and Windows.
- Test fixtures from disposable Studio 2.9.12 and 3.0.0 installs: schema dumps and Studio-created rows, with fake secrets only.

### Changed

- Persona and prompt writes run on a detected Studio 3.0.x when all of these hold: the target is the active workspace's current database (an explicit path cannot point anywhere else, and a stale copy is refused), the persona and prompt tables match the shape verified on Studio 3.0.0, the latest migration matches, every column Studio fills is present, and no Studio process is running. Every new row is read back inside the transaction (required columns set, JSON valid, persona linked to its version, prompt linked to its version, foreign keys and `quick_check` clean) and the transaction is rolled back if any check fails.
- Prompts written by this MCP are marked `source = custom`, as Studio marks its own. They were left at the column default `ootb`, which Studio uses for the prompts it ships. On Studio 3.0 the prompt row and its version also match Studio's own row shape.
- Inventory reads select only the columns a table really has. A missing column is skipped and listed in `missing_columns` instead of failing the read.
- Name and value pairs, such as header and env lists, keep the name and hide the value when the name looks like a credential (for example `Authorization` or `X-Api-Key`). A `key` label no longer hides the name while the value showed. `bearer` is treated as a credential name.
- `get_status(scope=server)` reports `studio_target` as 2.4 to 2.9.x and 3.0.x, with Studio 3.1 and later refused.
- The refusal message now names Studio 3.1 and later.
- The Studio 2.5 upgrade hint compares versions as numbers, not strings.
- Windows and Linux paths no longer use an empty path for the app bundle, which resolved to the working directory.

### Review fixes

- A 3.0 write to a Home workspace still in browser storage was tested on a real Studio 3.0.0 upgraded from 2.9.12. Studio listed, opened, edited and saved the persona and prompt after a relaunch, so the case stays allowed. See `docs/msty-3-layout.md`.
- The schema, migration and Studio-running checks run again on the writing connection after `BEGIN IMMEDIATE`, and Studio-running is checked again just before `COMMIT`. A change in between rolls the write back.
- Pair redaction also hides values for `jwt`, `passphrase`, `pat`, `sid`, licence, webhook and subscription labels, and recognises `label`/`value`, `headerName`/`headerValue` and `k`/`v` pairs. JWT-shaped values are hidden wherever they appear.
- Every value under an `env` or `environment` key is hidden. Variable names stay.
- Version parsing is strict: ASCII digits, 2 to 4 dotted parts and an optional `-` or `+` suffix. Anything else is unknown.
- On an unknown version, reads add "Schema not verified" to the warning when the database matches no checked release.
- `connection` reports transport, auth type and OAuth mode from a fixed list, and `other` for anything else.
- When more than one workspace is marked active, results carry `storage_warnings`. The earliest created is still used.

### Not changed

- On Windows and Linux the Studio version still cannot be read, so persona and prompt writes stay refused there. Reads of Studio 3.0 file-based storage work and carry a warning that names the storage found.
- Workspaces other than Home that are still in browser storage are listed but not read.
- Agent Mode sessions are files outside the workspace database and are not read. Provider fields new in 3.0 were not checked and are returned as stored.
- Tool contracts are unchanged. New arguments are optional and new keys are additive.

## v6.2.2 - 2026-11-10

Safety release for Msty Studio 3.0.

### Added

- Studio version gate. The app version is parsed as numbers, so 10.0.0 sorts above 2.9.12. Studio 2.4 to 2.9.x is supported. Versions below 2.4 and from 3.0 on are unsupported. A missing, unreadable or over-long version is unknown.
- `get_msty_installation` reports `layout` and `layout_status`.
- Studio read results carry a warning when the version is unknown, because the data may be a stale copy.
- macOS detection also looks for `~/Applications/MstyStudio.app`.

### Changed

- On Studio 3.x and below 2.4 every Studio storage read and write is refused with one clear message. Detection no longer falls back to the legacy `msty.db` files or a search of the `File System` folder, because after a 3.0 migration those may be stale copies.
- Persona and prompt writes need a detected Studio 2.4 to 2.9.x. They are refused on other versions and when the version is unknown, and an explicit database path cannot bypass this. The JSON pack is still saved for import in Persona Studio.
- On Windows and Linux the Studio version cannot be read yet, so Studio writes are refused there. Reads work as before and carry the stale-copy warning.
- `recommend_model` still works on Studio 3.x. It recommends from hardware alone and notes that Studio usage was not used.
- `get_status(scope=server)` reports `studio_target` as 2.4 to 2.9.x, with Studio 3.x detected and refused.
- README warning about Studio 3.x, and the write conditions in the README name the Studio version check and Windows and Linux.

Model, service, Nexus, calibration and Bloom tools are unchanged.

## v6.2.1 - 2026-11-02

Glama tool-quality pass. 61 tools become 54.

### Breaking changes

| Old name | New name |
|---|---|
| `get_server_status` | `get_status(scope=server)` |
| `analyse_msty_health` | `get_status(scope=install)` |
| `get_service_status` | `get_status(scope=services)` |
| Combined health call | `get_status(scope=all)` (default) |
| `chat_with_local_model` | `chat_with_model(backend=local_ai)` |
| `chat_with_mlx_model` | `chat_with_model(backend=mlx)` |
| `chat_with_llamacpp_model` | `chat_with_model(backend=llamacpp)` |
| `list_available_models` | `list_models(backend=all)` |
| `list_mlx_models` | `list_models(backend=mlx)` |
| `list_llamacpp_models` | `list_models(backend=llamacpp)` |
| `list_nexus_models` | `list_models(backend=nexus)` |
| `detect_msty_installation` | `get_msty_installation` |
| `detect_nexus` | `get_nexus` |
| `analyse_conversation_patterns` | `get_conversation_patterns` |

`ask_frontier` is unchanged.

### Added

- MCP `ToolAnnotations` (`readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint`, `title`) on every tool.
- TDQS-style descriptions and a description on every parameter.
- `glama.json` maintainer record and a `python:3.12-slim` Dockerfile for Glama Firecracker builds.
- Persona `colorIcon` allow-list (`{"name":"tabler:[a-z0-9-]{1,64}"}`). Other values fall back to `tabler:user-scan`.
- Length caps on persona name (100), title (100), description (500), system prompt (20000) and prompt text (20000). Over-length fields are refused with a clear error.
- `install_model` pulls only bare Ollama names (`registry.ollama.ai`) and `hf.co/` paths. Other hosts are refused.

### Changed

- README tool list, architecture phase counts and Git install pin match 54 tools and v6.2.1.

## v6.2.0 - 2026-11-01

Hybrid local and cloud tools on top of 6.1.5.

### Security

- Tools, toolsets and skills are never inserted into Studio SQLite from MCP. `import_tool_config` and `import_studio_pack` save those kinds as a JSON pack for Toolbox import.
- Personas and prompts need both `confirm=true` and operator env `MSTY_ALLOW_STUDIO_WRITES=1` (off by default, not a tool argument).
- Tool configs with `command`, `args` or `env` are refused for SQLite apply and flagged as running a program on your machine.
- `is_process_running` fails closed when psutil is missing or errors, and matches the live `MstyStudio` process name.
- Model names for pull and create must match `^[A-Za-z0-9._:/-]+$`. `set_model_settings` never overwrites a name already in `/api/tags`.
- Sidecar dirs are `0700`. Session files, import packs, DB backups and Bloom history are written `0600` with `O_NOFOLLOW`.
- `query_local_ai_service` sends the allow-list's normalised method.
- Bloom subprocess gets a minimal environment and its temp YAML is deleted.
- Model names are lowercased, URI schemes are stripped, and `registry.ollama.ai` with an optional port plus `library/` is stripped before the create existence check. Untagged names get `:latest`. Leftover `://` is refused. Names with `..`, a leading `/` or `~`, or a local-path shape are refused.
- Database backups use `sqlite3.Connection.backup()`, so WAL contents are included, written `0600`. The read-only source URI comes from `Path.as_uri()`.
- Skills are JSON-pack only. Free-form skill content can carry `command`, `args` or `env`.
- Hardware binaries try known absolute paths first, then `shutil.which`.

### Added

- `get_hardware_profile`: chip, cores, RAM, GPU/VRAM, Apple Silicon generation (sysctl and system_profiler on macOS).
- Hardware-aware `recommend_model` with a Q4 catalog and a memory budget (about 60% of unified RAM).
- `install_model` (`/api/pull`) and `set_model_settings` (Ollama `/api/create`), both gated on `confirm=true`.
- `import_studio_pack` for personas, prompts, skills, toolsets and tools.
- `escalate_if_needed`. `ask_frontier` accepts `provider` of `cursor`, `grok`, or `claude`.
- Bloom MCP tools call `BloomEvaluator.evaluate()` and persist history. They invent no score.

### Changed

- `generate_persona` and `import_studio_pack` insert personas and prompts only with `confirm=true` and `MSTY_ALLOW_STUDIO_WRITES=1`. Tools, toolsets and skills are JSON-pack only. JSON packs always land under `~/.msty-admin/imports/`.
- `query_local_ai_service` is allow-listed. Pull and create are no longer a generic side door.
- README hybrid section and tool list match the 61 tools that exist.

### Fixed

- `set_model_settings` posts the current Ollama `/api/create` body (`model`, `from`, `parameters`, `system`) instead of the retired `name` and `modelfile` fields, which returned HTTP 400 on Ollama 0.20.3. `install_model` posts `model` on `/api/pull`. The Modelfile text stays in the preview response only.
- Persona inserts now match Studio 2.9.12: ULID id, orphanage `folderId`, `colorIcon`, `extras`, `activeVersionId`, and a matching `personaVersions` row. Duplicate names are refused. Prompts need a `promptsLibraryFolders` row and a `promptsVersions` row. Import pack names use microseconds and a random suffix so two calls in the same second cannot collide.
- Persona and prompt rows now match the Studio 2.9.12 gold shape: `systemPrompt` is compact JSON `{"text","mode"}` (default mode append), `createdAt` is UTC `YYYY-MM-DD HH:MM:SS`, `partialSelectableAttachments` is `[]`, persona `extras` is `{"attachmentsStudioDynamicSelection":null}`, `personaVersions` uses a separate ULID with `tags` `[]` and other unlisted columns NULL, and `partialModelInfo` is lookup-only. Caller-supplied ids are ignored. `generate_persona` no longer writes a synthetic description.

## v6.1.5 — 2026-10-15

### Security

- Hardened the free-form SQL tool's credential handling and added a query time limit. Details are in a private advisory and will be published after release.
- Credential values in `args` command lines (for example `--api-key …`) are redacted in entity and table reads.
- The Cursor agent API key is passed through the environment instead of the command line.
- Raised dependency floors to `mcp>=1.27.2,<2` and (http extra) `starlette>=1.3.1`.

### Fixed

- `--transport streamable-http` works on current Starlette and serves MCP (#17).

### Changed

- Removed the third-party MseeP badge from the README (#18).

## v6.1.4 — 2026-10-15

### Fixed

- `get_calibration_history` no longer queries a `created_at` column. The sidecar metrics table uses `timestamp` (Studio 2.9 entity tables use camelCase `createdAt`). The tool now picks whichever time column exists.
- MCP `initialize` `serverInfo.version` is the package version, not the MCP SDK version. FastMCP 1.x does not take a `version=` argument, so the inner server version is set from the same source as `pyproject.toml`.
- `get_studio_entity` accepts singular names (`persona`, `crew`, …) as aliases for the plural catalogue keys.
- Tests cover `get_calibration_history` with `model_id` against a `timestamp`-only table, and `list_entities("persona")`.

### Changed

- README: Python 3.10+ requirement called out against macOS system `python3` 3.9, with a Homebrew example. Claude Desktop and Cursor `mcp.json` snippets for the admin server. Removed the stale "Latest: v6.1.1" line.

## v6.1.3 — 2026-10-14

### Added

- Tests that check the SQLite-level credential guard directly, so a regression there is caught even if the SQL-text check still passes.

## v6.1.2 — 2026-10-14

### Fixed

- Fresh installs work again. The MCP Python SDK 2.x renamed `FastMCP`, so a new install picked up 2.x and the server could not start. The dependency is now `mcp>=1.0.0,<2`.
- README install steps corrected (Python 3.10+, GitHub install fallback, from-source steps).

### Added

- Packaging tests: the server modules and both console entry points must import, and the installed MCP SDK must be 1.x.

## v6.1.1 — 2026-10-13

### Security

- Stored API keys are now better protected in `read_msty_database`. Please update to this release.

## v6.1.0 — 2026-10-04

### Added

- `ask_frontier` on a one-tool server (`msty-frontier` / `python -m src.frontier_main`). A local model in Msty calls it. The tool runs `cursor-agent` in ask mode and returns the text in that Msty chat. A follow-up resumes the same Cursor chat.
- Session id stored in `~/.msty-admin/frontier-session.json` (mode `0600`).
- Optional `MSTY_FRONTIER_WORKSPACE` so the agent can read one project folder. The default folder is empty.
- `CURSOR_API_KEY` (a Cursor **user** API key) is read from the server environment. It is not stored in this repo.

### Notes

- Ask mode does not send mail, move or delete files, or use trading tools.
- The local-model toolset should contain only the frontier server. Other toolbox servers in the same toolset will be called as well.
- The local model must emit a real tool call. A model that only writes prose never reaches Cursor. `identify_handoff_triggers` still only scores past Studio metrics. It does not send the question.
- `cursor-agent status` does not show an API-key login. Ask mode uses the key when `CURSOR_API_KEY` is set.

## v6.0.0 — 2026-08-01

### Major Changes

#### P0: Studio 2.9 path and database detection
- Detect `/Applications/MstyStudio.app` and read version from `Info.plist`
- Resolve workspace SQLite under Chromium File System (`…/File System/000/t/00/00000000`)
- Read service ports/model paths from `Gifnoc.nosj`
- Open Studio DB **read-only** with SELECT/WITH/PRAGMA-only query guard
- Precise API-key redaction that does not corrupt `promptTokens` / `completionTokens`

#### Phase 7: Studio entity inventory (15 tools)
- Catalogue, workspaces, personas, shadow personas, crews
- Knowledge Stacks, turnstiles, skills, live contexts, prompts
- Context Studio attachments/folders, Agent Mode plans
- `get_studio_entity`, `get_schema_migrations`, `export_workflow_pack`

#### Phase 8: Nexus bridge (4 tools)
- `detect_nexus`, `list_nexus_models`, `query_nexus`, `get_insights_usage`
- `MSTY_NEXUS_PORT` (default 11434)

#### Intelligence layer now uses live Studio data
- `get_model_performance_metrics` / insights from `insightsLanguageModelUsage`
- `optimise_knowledge_stacks` and `suggest_persona_improvements` no longer stubs
- `recommend_model` prefers 30-day insights when present
- `analyse_conversation_patterns` reads conversation + insights tables

### Tool Summary (55 Total)
Phases 1–6 retained and rewired; Phase 7 (15) + Phase 8 (4) added.

### Tests
- Rewrote `tests/test_server.py` for v6 contracts
- 32 unit tests covering paths, DB safety, inventory, analytics, MCP JSON tools
- Live smoke verified on Studio **2.9.2** (detection, tools, personas, 68 insight rows)

### Breaking
- Requires Msty Studio Desktop layout used by 2.4+ / 2.9 (File System SQLite)
- `read_msty_database` default query mode is `stats` (or pass SQL / `tables`)
- `import_tool_config` no longer writes the live Studio DB by default

---

## v5.0.0 — 2024

### Major Changes

#### Architecture: Msty 2.4.0+ Port-Based Service Discovery
- Replaced process-based service detection with port-based discovery
- Services now exposed via ports: Local AI (11964), MLX (11973), LLaMA.cpp (11454), Vibe CLI Proxy (8317)
- Environment variables: `MSTY_HOST`, `MSTY_AI_PORT`, `MSTY_MLX_PORT`, `MSTY_LLAMACPP_PORT`, `MSTY_VIBE_PORT`
- Fully backwards compatible with Msty 2.4.0+ installations

#### Phase 3 Expansion: New Service Backend Tools
- **MLX Integration** (2 tools):
  - `list_mlx_models`: Enumerate MLX models available locally
  - `chat_with_mlx_model`: Chat with MLX models
- **LLaMA.cpp Integration** (2 tools):
  - `list_llamacpp_models`: Enumerate LLaMA.cpp models
  - `chat_with_llamacpp_model`: Chat with LLaMA.cpp models
- **Vibe CLI Proxy** (2 tools):
  - `get_vibe_proxy_status`: Check Vibe CLI proxy health
  - `query_vibe_proxy`: Query Vibe proxy services

#### Phase 6: Bloom Behavioral Evaluation
- Complete Bloom integration for evaluating local LLM behaviors
- Detects: sycophancy, hallucination, overconfidence, scope-creep, task-quality-degradation, certainty-calibration, context-window-degradation, instruction-following
- Custom behavior definitions via `cv_behaviors.py`
- Quality thresholds by task category (research_analysis, data_processing, advisory_tasks, general_tasks)
- Handoff triggers for escalation to Claude
- Requires Anthropic API key for judge model (Claude Sonnet 4 recommended)
- Tools: `bloom_evaluate_model`, `bloom_check_handoff`, `bloom_get_history`, `bloom_list_behaviors`, `bloom_get_thresholds`, `bloom_validate_model`

#### Transport: Streamable HTTP
- Run MCP server as standalone HTTP endpoint
- `--transport streamable-http` flag
- Remote access to MCP tools via HTTP
- Uvicorn/Starlette backend
- Perfect for distributed Msty deployments

### Tool Summary (36 Total)

**Phase 1: Foundational (6 tools)**
- `detect_msty_installation`: Locate Msty installation and configuration
- `read_msty_database`: Query Msty SQLite database directly
- `list_configured_tools`: List all Msty tools
- `get_model_providers`: List available model providers
- `analyse_msty_health`: Get comprehensive system health report
- `get_server_status`: Check MCP server health

**Phase 2: Configuration (4 tools)**
- `export_tool_config`: Export Msty tool configurations
- `sync_claude_preferences`: Sync Claude preferences with Msty
- `generate_persona`: Create AI personas for Msty
- `import_tool_config`: Import tool configurations

**Phase 3: Service Integration (11 tools)**
- `get_service_status`: Check all service backends
- `list_available_models`: List all available models across services
- `query_local_ai_service`: Query Local AI (Ollama) service
- `chat_with_local_model`: Chat with Local AI models
- `recommend_model`: Get model recommendations
- `list_mlx_models`: List MLX models
- `chat_with_mlx_model`: Chat with MLX models
- `list_llamacpp_models`: List LLaMA.cpp models
- `chat_with_llamacpp_model`: Chat with LLaMA.cpp models
- `get_vibe_proxy_status`: Check Vibe proxy
- `query_vibe_proxy`: Query Vibe services

**Phase 4: Intelligence Layer (5 tools)**
- `get_model_performance_metrics`: Get model performance analytics
- `analyse_conversation_patterns`: Analyze conversation data
- `compare_model_responses`: Compare outputs from different models
- `optimise_knowledge_stacks`: Suggest stack optimizations
- `suggest_persona_improvements`: Improve persona definitions

**Phase 5: Tiered AI Workflow / Calibration (4 tools)**
- `run_calibration_test`: Test model capabilities with scoring
- `evaluate_response_quality`: Evaluate response quality (0.0-1.0)
- `identify_handoff_triggers`: Identify patterns requiring escalation
- `get_calibration_history`: Get historical calibration results

**Phase 6: Bloom Behavioral Evaluation (6 tools)**
- `bloom_evaluate_model`: Run Bloom evaluation on local model
- `bloom_check_handoff`: Check if model should hand off to Claude
- `bloom_get_history`: Get past Bloom evaluation results
- `bloom_list_behaviors`: List available behaviors
- `bloom_get_thresholds`: Get quality thresholds by category
- `bloom_validate_model`: Validate model suitability

### Bug Fixes
- Fixed `run_calibration_test` broken import referencing nonexistent `register_phase5_tools` — rewired to use `CALIBRATION_PROMPTS`, `evaluate_response_heuristic`, `init_metrics_db`, and `save_calibration_result` from `phase4_5_tools`
- Fixed `evaluate_response_quality` criteria scoring
- Fixed `import_tool_config` database transaction handling
- Fixed `generate_persona` prompt injection vulnerability
- Improved error handling for service connection timeouts
- Fixed metrics database initialization on first run

### Known Limitations
- `chat_with_local_model`, `chat_with_mlx_model`, and `run_calibration_test` may timeout (30s) if the model is not already loaded in memory due to cold-start latency

### Documentation
- Complete README.md rewrite with installation, usage, architecture
- 8 comprehensive use cases with examples
- Hardware recommendations and performance expectations
- FAQ with common questions
- Architecture diagram showing service components

### Dependencies
- Python 3.10+ (strict requirement)
- MCP SDK v1.0.0+
- psutil 5.9.0+
- Optional: uvicorn, starlette (for HTTP transport)

### Database
- SQLite metrics database at `~/.msty-admin/msty_admin_metrics.db`
- Tables: model_metrics, calibration_tests, handoff_triggers, conversation_analytics
- Automatic initialization on first run

---

## v4.2.0 — 2024

### Added
- Phase 5 Calibration Tools: `run_calibration_test`, `evaluate_response_quality`, `identify_handoff_triggers`, `get_calibration_history`
- SQLite metrics database for storing calibration results and performance metrics
- Quality rubric for response evaluation
- Handoff trigger patterns for escalation

### Improved
- Model recommendation logic with performance metrics
- Error messages for service connection issues
- Documentation for calibration workflow

---

## v4.1.0 — 2024

### Added
- Phase 4 Intelligence Layer: `get_model_performance_metrics`, `analyse_conversation_patterns`, `compare_model_responses`, `optimise_knowledge_stacks`, `suggest_persona_improvements`
- Conversation analytics and pattern detection
- Model comparison capabilities

---

## v4.0.0 — 2024

### Major Changes
- Phase 3 Service Integration redesigned for multiple backends
- Local AI service (Ollama) as primary backend
- Comprehensive health monitoring
- Service status and model availability endpoints

### Added
- Phase 3 Tools (6): `get_service_status`, `list_available_models`, `query_local_ai_service`, `chat_with_local_model`, `recommend_model`
- Service health reports
- Model recommendation system

---

## v3.0.0 — 2024

### Major Changes
- Phase 2 Configuration tools for Msty integration
- Tool export/import functionality
- Persona generation system

### Added
- Phase 2 Tools (4): `export_tool_config`, `sync_claude_preferences`, `generate_persona`, `import_tool_config`
- Configuration synchronization
- Persona management

---

## v2.0.0 — 2024

### Major Changes
- Phase 1 Foundational tools for Msty detection and database access
- Core infrastructure for MCP server

### Added
- Phase 1 Tools (6): `detect_msty_installation`, `read_msty_database`, `list_configured_tools`, `get_model_providers`, `analyse_msty_health`, `get_server_status`
- Msty database query capabilities
- System health analysis

---

## v1.0.0 — 2024

### Initial Release
- MCP server for Msty Studio Desktop
- Basic service integration
- Foundation for tool framework
