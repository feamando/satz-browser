# Satz Browser High-Level System Overview & Harness Architecture

See also: [ARCHITECTURE.md](ARCHITECTURE.md) · [PLATFORMS.md](PLATFORMS.md) · [RELEASE_RUNBOOK.md](RELEASE_RUNBOOK.md) · [../agents/INSTRUCTIONS.md](../agents/INSTRUCTIONS.md)

## 1. Core Experience & Surface Separation

Satz organizes the desktop browser around **three cleanly separated conversational and execution surfaces**, enforced across [src/rail.ts](../../src/rail.ts), [src-tauri/src/db.rs](../../src-tauri/src/db.rs), and [sidecar/satz_tools/](../../sidecar/satz_tools/__init__.py):

1. **Sidebar Core Experiences & Harnesses (`systemPinned` in `src/rail.ts`):**
   Pinned at the top of the left sidebar above a separator (`origin` in `"mail"`, `"news"`, `"drives"`):
   - **Mail (`origin: "mail"`):** Local-first IMAP/POP3 email client & pipeline (`src/mail.ts`, `sidecar/satz_mail.py`, `sidecar/satz_mail_pipeline.py`) with 4-label classification (`email`, `ping`, `information`, `promotion`), extracted verification/tracking/promo pills, `satzmail://` rendering (with named inline HTML body support, inline-CID filtering, safe extracted `links` fallback, `<pre>` linkification, and `data-body-source` instrumentation), and confirmation-gated reply/unsubscribe actions.
   - **News (`origin: "news"`):** Multi-source read-weigh-write digest and perspective reader (`src/news.ts`, `src/news_article.ts`, `sidecar/satz_news.py`) with trust-blind extraction, source-family deduplication, hard `30%` personal trust cap (`0.7 * system + 0.3 * user`), collapsible story accordions with single structured article synthesis (`GET /news/story/article`, inline read-here sources), and unboxed framing-based inline Perspectives (`POST /news/story/perspectives`).
   - **Drives & Harnesses (`origin: "drives"` + command/action pipelines):** Workspace connectors and structured multi-step workflows separated cleanly from casual browsing threads.

2. **Core Chats Within Conversations (`userPinned`, `recent`, `archived`):**
   Each user conversation replaces traditional tab clutter with an intent-anchored workspace pairing live browser tabs (`WebView2` on Windows, `WKWebView` on macOS via `WebviewManagerState`) in single-tab Focus Mode or 2–4 tile Compare Mode with a grounded side chat ([src/chat.ts](../../src/chat.ts)):
   - Live authenticated DOM capture (`apiCaptureOpenTabs`) feeds the conversation context as numbered `SOURCES [1], [2], ...`.
   - Grounded web research runs through [sidecar/satz_web_harness.py](../../sidecar/satz_web_harness.py) (`WebSearchSessionHarness`, anaphora query resolution, tool-calling loops for `web_search` / `fetch_webpage`, `read_source` deep passage inspection, and citation validation).
   - User-selected local models (`gemma`, custom Hugging Face / local checkpoints via `sidecar/satz_local_models.py`), shipped Planck (`sidecar/planck_vendor/` + `sidecar/models/planck/`), or opt-in cloud models generate cited answers fused with `[B1], [B2]` memory from Satz Brain (`sidecar/satz_brain.py`).

3. **Dedicated Local Chats for Settings & News Management (`origin` in `"settings"`, `"news_settings"`, `"news_perspectives"`):**
   Excluded from the sidebar conversation list ([src/rail.ts](../../src/rail.ts#L64-L70)) so configuration stays focused and isolated from untrusted web/email inputs:
   - Opened intentionally from footer Settings (`conv-settings`) or News management headers (`news_settings`, `news_perspectives`).
   - Executed via declarative `@satz_tool` / `ToolRegistry` modules in [sidecar/satz_tools/](../../sidecar/satz_tools/__init__.py) (`settings_models.py`, `settings_i18n.py`, `settings_mail.py`, `settings_oauth.py`, `settings_profiles.py`, `settings_providers.py`, `settings_status.py`, and `news_settings.py`).
   - Enforces origin-isolation guards (`conversation_origin` checks), RAM-only secret staging cleared on `/profile/lock`, interactive inline `ui_cards`, and single-use `confirm_gate` tokens.

```mermaid
flowchart LR
    Rail["Left Rail (src/rail.ts)"] --> CoreExp["Sidebar Core Experiences: mail · news · drives"]
    Rail --> UserConv["User Conversations: Webviews + Focus/Compare + Core Chat"]
    Rail -.->|"Excluded (dedicated entrypoints)"| LocalMgmt["Local Mgmt Chats: settings · news_settings · news_perspectives"]
    CoreExp --> Sidecar["Sidecar Harnesses (satz_mail · satz_news · satz_web_harness · satz_brain)"]
    UserConv --> Sidecar
    LocalMgmt --> Tools["Declarative ToolRegistry (sidecar/satz_tools/)"]
```

---

## 2. Core Components & Runtime Harnesses

| Layer | Component | Responsibility |
| :--- | :--- | :--- |
| **Desktop Shell (`src-tauri/`)** | `lib.rs`, `webview_manager.rs`, `db.rs` | Tauri v2 window/child-webview bounds, `satz.db` persistence, OS keychain/Credential Manager bridges, `satzmail://`, `prepare_for_update` sidecar teardown, `tauri-plugin-updater`. |
| **Frontend UI (`src/`)** | `main.ts`, `rail.ts`, `tabs.ts`, `chat.ts`, `mail.ts`, `news.ts`, `news_article.ts`, `notes_v2.ts`, `knowledge.ts`, `updater.ts` | Tokenized CSS design system (`src/design-system/`), `EN_CATALOG` + live localized bundles (`src/i18n/`), sidebar + conversation views (chat answer blocks, stop generation, safe note export/share), Settings cards, updater UI. |
| **Model & Search Harnesses (`sidecar/`)** | `satz_models.py`, `satz_local_models.py`, `satz_web_harness.py`, `satz_chat_guard.py` | Local + cloud model routing, shipped Planck (`<90 MB` shards, zero `../sgs`), HF downloader, web search/fetch tool loops, DOM capture hydration, citation checks, cooperative active-turn cancellation (`POST /chat/cancel`). |
| **Knowledge, Mail, News & Notes (`sidecar/`)** | `satz_brain.py`, `satz_brain_store.py`, `satz_brain_migration.py`, `satz_mail_pipeline.py`, `satz_mail.py`, `satz_news.py`, `satz_notes.py` | Personal Brain graph: since v0.48 a per-profile SQLite graph store (`brain/brain_graph.sqlite`: entities, aliases, typed relationships, events, persisted Planck13 vectors, proposals; WAL, FTS5) with human-readable Markdown mirrors in the PM-OS layout plus `registry.yaml` and `BRAIN.md` regenerated in the background; migrated automatically once at unlock. Sensitive and private entries never reach cloud models, chat tools, Brain Connections or `BRAIN.md`. IMAP/POP3 classifier & link-safe extractors, consolidated News article/perspectives engine, safe `.md`/`.zip` note exporter. |
| **Profile Harness & Unified Feed (`sidecar/`)** | `satz_profile_model.py`, `satz_profile_context.py`, `satz_feed.py`, `satz_agenda.py`, `satz_text_clean.py`, `satz_scheduler.py` | Per-profile interests learned only from user actions (`satz_behavior_events` v2, provenance rule, label rules, anti-binge, sensitive tagging), mail agenda and trips, Needs you / Coming up / Brief / For you ranking with reasons, and one fenced profile context block for local models (full) and cloud models (scrubbed, disclosed). |
| **Browsing History & Autosuggest (v0.41)** | `sidecar/satz_history.py`, `satz_history_import.py`, `satz_browser_sources.py`, `src-tauri/src/history.rs`, `src/history_suggest.ts`, `src/history_view.ts` | Per-profile `hist_*` store in `planck_store.sqlite` (visits, typed searches and requests, closed tabs, FTS5), recorded from Rust page loads and SPA URL changes with guards (locked, guest, ephemeral, private, Settings, disabled). Frecency-ranked suggestions in the command bar and the address combobox with inline completion, History view (`Cmd+Y` / `Ctrl+H`), Clear browsing data, 90-day default retention, opt-in engine suggestions via `satz_safe_fetch`, imports from Chromium, Firefox and Safari, `.satzprofile` merge. Never read by the profile model; reaches a cloud model only through the private-tainted `history_search` tool. |
| **Onboarding v2 (v0.42)** | `src/onboarding_steps.ts`, `src/onboarding_v2.ts`, `src/onboarding.ts`, `sidecar/satz_onboarding.py`, `sidecar/satz_bookmark_import.py`, `scripts/onboarding_surface_check.py` | Versioned step registry (ids match `dev/docs/ONBOARDING.md`; surface check in the release gate) driving language, profile, Touch ID / Windows Hello, models (recommended cloud model), one privacy screen reusing the Settings warnings (`DEFAULT_ON_DATA_SETTINGS`), imports (passwords CSV, bookmarks, history), interest follows, a Get started checklist, a "New to set up" card for existing profiles and a re-anchored tour. Per-profile state in `satz_meta.onboarding` (bundle-merged); every plan from v0.41 declares its onboarding impact (`plan_onboarding_check.py`). |
| **Safety, Evals & Telemetry (`sidecar/`)** | `satz_tools/`, `satz_evals.py`, `satz_telemetry.py` | Declarative Settings/News tools, prompt-injection red-team gates, regression capture, per-instance `<app_data_dir>/dev/` telemetry. |
| **Dev Pipeline (`dev/` & `scripts/`)** | `dev_brain.py`, `release_version.py`, `agent_background_worker.py`, `dev/agents/` | Dev Brain graph index, Windows/macOS release & semver CLI, cross-harness Antigravity/Claude hooks, skills, behavior/error learning, and eval gates. |
