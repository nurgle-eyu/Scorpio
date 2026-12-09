# Companion Core

> Open-source, **Local-First**, self-hosted cognitive & memory core for emotional companion and creative writing AI agents (*Companion Cognitive Core / Soul Engine*).
>
> [中文 README](./README.md) · [3-Minute Quick Start](./docs/quickstart.md) · [Client Integration](./docs/client_integration.md) · [Plugins & Middleware](./docs/plugins_and_middleware.md) · [Eval Reproduction](./docs/eval_reproduction.md)

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](./LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB.svg)](./pyproject.toml)
[![Local-First](https://img.shields.io/badge/Storage-Markdown%20%2B%20SQLite-22c55e.svg)](#key-capabilities)

---

## Why Companion Core?

Most open-source chat UIs stop at stuffing a persona into a system prompt and bolting on naive vector-chunk RAG. When a user casually says *"I'm back"* or *"forget it"*, pure vector search misses yesterday's unresolved conflict; long conversations degrade into repetitive "AI counselor" tone; and fiction/roleplay drafts leak into real-life memory.

**Companion Core** is a zero-ops, single-command local cognitive kernel:
- **Model-Agnostic Heterogeneous Routing**: Works with any OpenAI-compatible provider (DeepSeek, Kimi, GLM, OpenRouter, OpenAI, etc.) and local **Ollama** across separate `chat`, `memory`, `writing`, and optional `embedding` slots.
- **Open Ecosystem Interoperability**: Ships with a zero-Node static **Web Debug Console**, an **OpenAI-compatible API** (`/v1/models`, `/v1/chat/completions`), native **WebSocket** protocol, **CCv2 / CCv3** (`.png` / `.json` / `.charx`) + **Lorebook** importer, and a standard **MCP Client** (`stdio` / `SSE` / `Streamable HTTP`).
- **Local-First Portable Soul Bundle**: Human-readable Markdown truth files (`SOUL.md`, `USER.md`, thin `MEMORY.md`, `journal/`, `workspace/`) backed by single-file SQLite WAL + Jieba FTS5 + optional `sqlite-vec` + lightweight `memory_edges`. Delete `index.sqlite` anytime and rebuild 100% from Markdown + Append-Only archives.

---

## Key Capabilities

- **Hot / Warm / Cold 3-Tier Cognitive Memory**:
  - **Hot tier (always in context, compression-immune)**: `SOUL.md` + `USER.md` + `<= 180`-line `MEMORY.md` + single-entry `state.json`.
  - **Warm tier (offline consolidation)**: Silent `Pre-Compaction Memory Flush` + 4-step `Auto Dream` (conflict resolution, relative-to-absolute date normalization, deduplication, 3-level clarity decay `detail → summary → impression` with reconsolidation and high-salience/promise exemptions).
  - **Cold tier (on-demand hybrid recall)**: SQLite FTS5 with Jieba custom dictionary + optional `sqlite-vec` (graceful zero-crash fallback) + 1–2 hop `memory_edges` traversal + MMR reranking.
- **4-Segment Prompt Cache Discipline**: Strictly ordered `static_prefix` → `semi_static_hot` → `dynamic_inject` → `recent_window` for byte-stable prefix caching (56%–60% upstream cache hits measured in Phase 1).
- **Anti-AI-Tone Expression & Optional Friction**: `voice_anchors.md` + `skill_injected` persona assembly, natural multi-bubble pacing, burst-message debounce coalescing, 20-turn anti-repetition monitoring, and orthogonal `relationship_friction` toggle.
- **Strict Safety & Isolation Gates (G1–G6)**:
  - **G1**: Verified MCP tool truthfulness (never claims success without receipt) + HITL side-effect confirmation + real-world tools disabled in `writing`/`rp` modes.
  - **G2**: Physical isolation across companions and between fiction `workspace/<id>/` and real `USER.md`/`MEMORY.md`.
  - **G3**: Append-Only retraction/superseding (`valid_until` / `superseded_by`) — corrected facts never resurrect.
  - **G4**: `<memory_context trust="data_only">` prompt-injection boundary + output secret redaction.
  - **G5**: Configurable, transparent mental-crisis gentle guardrail (provides real help resources and blocks romantic state advancement).
  - **G6**: 100% SQLite index rebuild + rollback to any historical state snapshot version.
- **Modular Presets, Conversation Tree & RP Theater (v0.3)**:
  - Built-in mode presets (`companion_natural`, `theater_narrative`, `writing_coauthor`) + SillyTavern preset JSON import with segment-aware Prefix Diff diagnostics.
  - Conversation DAG tree with message Swipe regeneration, multi-greetings, and branch switching that automatically rolls back `state.json` & workspace MVU variables.
  - Dual-view regex pipeline with ReDoS guard + DOMPurify-sanitized pure HTML/CSS statusbars, declarative quick actions, isolated `workspace_vars` MVU state machine, and recursive/Sticky/Cooldown/AST-conditional Lorebook with exact `depth` injection.
- **Split-View Writing Studio (v0.3)**:
  - Dedicated `writing` mode split workspace (left co-creation chat, right live draft & `canon_sheet.md` editor) with single-pass / optional Critic→Rewriter deep rewrite, bilingual word-level diff, human-confirmed Canon Sync, and chapter consistency checks.
- **Built-In Static Web UI & Native Windows Desktop App**: Download one-click Windows Installer / Portable ZIP from [Releases](https://github.com/nurgle-eyu/Scorpio/releases/latest), or run `uv run companion desktop` / `uv run companion serve` directly from source.

---

## 3-Minute Quick Start

Prerequisites: **Python 3.11+** and [`uv`](https://docs.astral.sh/uv/) (no Docker, no external database). See [docs/quickstart.md](./docs/quickstart.md) for full OS-specific walkthroughs.

```bash
# 1. Clone and install
git clone https://github.com/nurgle-eyu/Scorpio.git
cd Scorpio
uv sync --locked --no-dev

# 2. Copy config and environment template
cp config.example.yaml config.yaml
cp .env.example .env
# Edit .env and set COMPANION_SERVER_TOKEN (plus LLM API keys if switching provider from "mock")

# 3. Initialize from an included open-source companion template
uv run --no-sync companion init linwan --from-template daily_companion
# Or try the writing co-creation partner:
# uv run --no-sync companion init shenyan --from-template novel_partner

# 4. Start the server + built-in static Web Debug Console (loopback 127.0.0.1:8000 by default)
uv run --no-sync companion serve --config config.yaml
```

Open **`http://127.0.0.1:8000/`**, enter `COMPANION_SERVER_TOKEN` in the top-right bar, and click **Connect**.

If downloads from PyPI are slow or restricted, use the [PyPI mirror instructions](./docs/quickstart.md#使用-pypi-镜像).

---

## Included Open-Source Example Templates

Located under `companions/examples/` (100% sanitized, zero personal data):
1. **`daily_companion` (林晚 / Lin Wan)** — Warm, grounded daily emotional companion with tuned `voice_anchors.md` and `skills/daily_pacing.md`.
2. **`novel_partner` (沈砚 / Shen Yan)** — Creative writing & story co-creation partner with a sample `lorebook.json` and isolated `workspace/demo_story/` (`canon_sheet.md` + `ch01_draft.md`).
3. **`theater_showcase` (雾港剧场 / Mist Harbor Theater)** — Full RP theater showcase featuring multi-greetings, dual-view regex HTML statusbar, MVU schema variables, and recursive/conditional Lorebook entries.

---

## CLI Reference

```bash
uv run companion init <name> [--from-template daily_companion|novel_partner] [--from-card card.png]
uv run companion import <card.png|card.json|card.charx> [--id <name>] [--lorebook lore.json]
uv run companion export <name> --strip-memory -o template.zip
uv run companion serve [--host 127.0.0.1] [--port 8000] --config config.yaml
uv run companion dream <name>
uv run companion rebuild-index <name>
uv run companion eval run --suite <diag|ab|longrun> --mode <mock|real>
uv run companion eval report <run_id> --blind-export
```

---

## Benchmarks & Documentation

- **Phase 1 Controlled Selection Report**: [docs/reports/phase1_selection_report.md](./docs/reports/phase1_selection_report.md) — `r2_hybrid + auto_prefetch + persona_note + skill_injected` achieved 36/36 checkpoints, 60.5% cache hit rate, 0% AI-tone rate, and 200-turn closed-loop stability with only 3.4% background memory token overhead.
- **v0.1.0 Release Checklist**: [docs/reports/v0.1_release_checklist.md](./docs/reports/v0.1_release_checklist.md) — P95 local sync latency <= 80ms, 100-turn P1 regression, full P0 G1–G6 gates, and security boundary verification.
- **Integration Guide (SillyTavern / Open WebUI / OpenAI SDK)**: [docs/client_integration.md](./docs/client_integration.md)
- **Plugin & 8-Stage Middleware Developer Guide**: [docs/plugins_and_middleware.md](./docs/plugins_and_middleware.md)
- **Evaluation Suite Reproduction Guide**: [docs/eval_reproduction.md](./docs/eval_reproduction.md)

## License

Released under the [MIT License](./LICENSE).
