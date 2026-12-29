<div align="center">

# Satz

### The browser that reads with you, not for advertisers.

**Conversations instead of tab chaos. Local AI that cites its sources. News you can't bend to agree with you.**

[![Latest release](https://img.shields.io/github/v/release/feamando/satz-browser?label=release&color=7c5cff)](https://github.com/feamando/satz-browser/releases/latest)
![Platforms](https://img.shields.io/badge/platforms-macOS%20%C2%B7%20Windows-1f1f2e)
![Local first](https://img.shields.io/badge/AI-local%20first-2e7d5b)
![Built with Tauri v2](https://img.shields.io/badge/Tauri-v2-24c8db)

[**Download**](https://github.com/feamando/satz-browser/releases/latest) · [What makes it different](#why-satz) · [What's new](#whats-new-in-0712) · [Build from source](#build-from-source)

![Satz Home: one command bar for URLs, questions, mail, notes, and your Brain](docs/screenshots/home.png)

</div>

## Why Satz

Most browsers bolt a chatbot onto a tab bar. Satz starts from the other end: **every intent is a conversation**, and the web pages, emails, and notes you gather for it live inside that conversation as its sources. The assistant reads them with you, answers with inline citations, and never acts on your behalf without asking.

| | |
| :--- | :--- |
| 💬 **Conversations are the workspace** | Tabs, emails, drafts, and side-by-side Compare View (`Mod+M`, 2 to 4 panes) live inside a conversation. Your "research on night trains" stays together instead of drowning in 40 tabs. |
| 🧠 **Local AI that shows its work** | Ships with **Planck 3.0** on-device (reader + encoder weights included, no download needed). Every answer cites `[1]` `[2]` for pages and mail, `[B1]` for your Brain, and citations are checked against what was actually read. Empty pages are never quoted. |
| 🔌 **Your models, your call** | Every model role is selectable: bundled Planck, local Gemma / Qwen / any Hugging Face model, or bring-your-own-key cloud (Gemini, Claude, OpenAI, Mistral). Local by default; adaptive effort routing picks how hard each turn needs to think. |
| ⚖️ **News with a 30% trust cap** | Satz News clusters stories across **independent source families**, collapses wire copies (AP, Reuters, AFP, DPA), and scores confidence. You can tune how much you trust a source, but your personal weight is hard-capped at 30% (`0.7 × system + 0.3 × personal`), so you can't tune the news into an echo chamber. |
| 🗞️ **Follow stories, compare perspectives** | Pin an evolving story and Satz keeps its timeline updated from every synced source. Ask Perspectives how outlets in different countries frame the same event, and see who's missing from the conversation. |
| 📝 **Notes that know your sources** | Rich Markdown notes with `[[wikilinks]]`, `#tags`, tables and checklists, voice and meeting recordings transcribed on-device (Whisper), and page captures that keep their source. Ask across all your notes and transcripts from one bar. |
| 🕘 **History that finds things, privately** | A per-profile history of pages, searches and requests powers command bar and address bar suggestions with inline completion (`git` becomes `github.com/`). Open it with `Mod+Y` (`Ctrl+H` on Windows), forget a whole site, or clear a time range. Nothing is recorded while locked, in guest or private sessions. |
| ✉️ **Mail that sorts itself** | A built-in client (IMAP + POP3) with an on-device classifier that sorts **Inbox · Pings · Orders · Promos**, learns from your corrections, extracts tracking numbers and promo codes, and resolves contacts. Sending always goes through a confirm-and-undo gate. |
| 🛡️ **Agents that ask first** | Page, email, and drive text can never authorize an action. Every state-changing step (send, unsubscribe, delete) needs a single-use confirmation, and the agent stack is red-teamed against prompt injection. |
| 🔐 **Encrypted, portable profiles** | Each profile is its own world: vault, passwords, mail, Brain, history, and browsing store, sealed with AES-256-GCM (Argon2id PIN + OS keychain). A full lock screen with Touch ID or Windows Hello, inactivity and sleep lock, and an optional profile photo. Export a PIN-encrypted `.satzprofile`, carry it to another machine, and merge. |
| 🌍 **Speaks your language** | The whole UI translates with your chosen model, with RTL support. News, emails, and open pages translate on demand. |

## Satz News

<div align="center">

![Satz News: stories clustered by independent source families with corroborated confidence](docs/screenshots/news.png)

</div>

Top Stories, For You, Followed Stories, Perspectives, and a chat-driven **News Settings** where you just say what you care about:

> *"Add gaming, especially RPGs and 4X strategy. Tech scaleups and funding rounds. Cyberpunk. Japanese culture and history. Sci-fi movies."*

Satz turns that into six tracked topics with their own keywords, discovers verified RSS feeds for each beat (from a curated directory or live on the web), and offers them with one-click enable. It all keeps working when your cloud model is down.

## What's new in 0.7.12

- **Ask Mail what matters.** "What's the most important email from the last 24 hours?" now looks at exactly that time range and ranks it: people who need an answer first, then active conversations, deadlines and bookings, and promotions last. The answer says how many emails it looked at.

### Also new in 0.7.11

- **An unlock you can watch.** After your PIN or Touch ID / Windows Hello, the Satz disc fills dot by dot as each real step finishes (vault, notes and Brain, mail, news), then dissolves into the canvas as the app appears. Slow mail keeps loading in a small chip instead of holding you up.
- **Agent search without an API key.** The assistant reads your chosen search engine in a private, hidden tab. Your Brave or Kagi key stays as a fallback. It stops at CAPTCHAs and consent pages and never logs in or accepts anything for you.
- **New note from anywhere:** `Cmd+Option+N` / `Ctrl+Alt+N`, even with focus inside a web page.
- **Settings chat knows every setting.** Ask about your profile photo, Touch ID / Windows Hello, history, search engine or shortcuts and you get a card that opens the right place, typos included.
- **Fixes:**
  - Settings chat shows the real app version.
  - Empty model replies become a visible Retry.
  - The For you feed no longer crashes.
  - Re-linking a mail account keeps your mail.
  - Mail labels survive a re-sync.
  - A timed-out send is never sent twice.

### And in 0.7.10

- **One unlock, everywhere.** The lock screen, the startup unlock and the Mail, News, Drive and Notes gates now share one unlock panel, with the same animation, timing and error feedback.
- **Touch ID and Windows Hello after autolock.** The fingerprint or Windows Hello prompt is offered again when you come back to a Satz that locked itself from inactivity, sleep or startup, not only after a manual unlock.
- **Profile photos.** Add a photo to each profile (Settings > Profiles, or while creating a profile). It shows in the sidebar, the profile switcher and the lock screen; turn off "Show my photo on the lock screen" to keep it hidden while Satz is locked. Photos are cropped, resized and stripped of location and camera metadata before they are saved.
- **Notes look like the rest of Satz.** The Notes screen now sits on the dotted canvas with a frosted note page, in light and dark.

<div align="center">

| | |
| :---: | :---: |
| ![Notes on the dotted canvas with a frosted note page](docs/screenshots/notes.png) | ![The shared unlock panel](docs/screenshots/unlock.png) |
| **Notes** | **Unlock** |

</div>

### And in 0.7.9

- **Browsing history and autosuggest.** Past pages, searches and requests in the command bar and the address bar, a History view, reopen closed tabs (`Mod+Shift+T`), Clear browsing data, and imports from Chrome, Edge, Brave, Arc, Vivaldi, Firefox and Safari. Search-engine suggestions are off unless you turn them on.
- **A new first run.** Your language is detected, Touch ID or Windows Hello is offered right after you set a PIN, a recommended model is preselected, and one "Your defaults" screen shows every setting that learns from you or uses the cloud, with the same warnings as Settings. Bring passwords, bookmarks and history from your other browser, pick topics to follow, then finish with a Get started checklist.

<div align="center">

![First run: create a profile, import one, or try Satz without a profile](docs/screenshots/onboarding.png)

</div>

### Earlier in 0.7

Proper locked state with inactivity and sleep lock (0.7.8), an adaptive start feed with Brief, Needs you and For you, each item explaining why it is there (0.7.8), a WYSIWYG notes editor (0.7.7), and a password vault with autofill, unified notifications and per-site permissions (0.7.6).

Full history in [`dev/versions/CHANGELOG.md`](dev/versions/CHANGELOG.md).

## Download

Grab the latest build from [**Releases**](https://github.com/feamando/satz-browser/releases/latest). Installed copies update themselves through signed updates.

| Platform | File | First launch |
| :--- | :--- | :--- |
| **macOS** (Apple Silicon) | `satz_<version>_aarch64.dmg` | Drag `satz.app` to Applications, then run once: `xattr -cr /Applications/satz.app` (preview builds are unsigned) |
| **Windows 10 / 11** (x64) | `satz_<version>_x64-setup.exe` or `.msi` | If SmartScreen appears: **More info → Run anyway** |

Everything runs on your machine. No account and no cloud key are required, and nothing leaves your device unless you turn on web search or a cloud model.

<details>
<summary><b>Keyboard shortcuts</b> (<code>Mod</code> = <code>Cmd</code> on macOS, <code>Ctrl</code> on Windows)</summary>

### Browser
| Shortcut | Action |
| :--- | :--- |
| `Mod+K` | Command Bar: URL, question, `mail:` search, `brain:` search, or command |
| `Mod+B` | Satz Brain: entities, passages, timeline, domain trust |
| `Mod+N` / `Mod+T` | New conversation / new tab in this conversation |
| `Mod+Shift+T` | Reopen the last closed tab |
| `Mod+Y` (`Ctrl+H` on Windows) | History |
| `Mod+W` / `Mod+Shift+W` | Close tab / archive conversation |
| `Mod+1` to `Mod+9` | Jump to tab 1 to 9 |
| `Mod+L` | Focus the address bar |
| `Mod+Shift+L` | Fill credentials from the unlocked vault (exact host match, never auto-submits) |
| `Mod+J` | Toggle the assistant rail |
| `Mod+M` | Toggle Compare View (2 to 4 panes) |
| `Mod+D` | Bookmark and index the current page |
| `Mod+F` | Find in page |
| `Mod+Shift+H` | Home |
| `Cmd+Option+L` / `Ctrl+Alt+L` | Lock Satz |
| `Cmd+Option+N` / `Ctrl+Alt+N` | New note (works from anywhere, including inside a web page) |
| `Esc` | Close overlay or exit Compare View |

### Mail (when no input is focused)
| Shortcut | Action |
| :--- | :--- |
| `j` / `k` | Next / previous message |
| `Enter` | Open message |
| `r` / `c` | Reply / compose |
| `e` | Archive locally (never deletes on the server) |
| `1` to `4` | Relabel: Inbox, Pings, Orders, Promos |
| `/` | Search mail |
| `Mod+Enter` | Prepare send (confirm gate) |

</details>

<details>
<summary><b>Security & trust model</b></summary>

| Boundary | Enforcement |
| :--- | :--- |
| **Local sidecar** (`127.0.0.1`) | Per-launch CSPRNG `X-Satz-Token`, strict `Host` and `Origin` allowlists. |
| **Vault & exports** | `vault.enc` binds your PIN to an OS-keychain device key (AES-256-GCM, HKDF-SHA256 over Argon2id). `.satzprofile` exports use a standalone PIN-derived key with no plaintext headers. Wrong-PIN lockout, inactivity and sleep lock, Touch ID / Windows Hello re-unlock. |
| **Zero-secret boundary** | API keys and app passwords are staged in RAM only, wiped on lock or profile switch, and never written to chat history, logs, or prompts. |
| **Private by default** | Notes and Brain entries with passport, ID, IBAN, card or password details, and anything you mark Private, never go to cloud models, chat tools or Brain Connections. Names, emails, and booking codes from your Brain are scrubbed before any external web query. Telemetry stays local unless you opt in, and is scrubbed of tokens, emails, IBANs, and home paths. |
| **Safe fetching** | Dynamic feed discovery only reaches public hosts: private, loopback, link-local, and metadata addresses are blocked, DNS is checked fail-closed, and every redirect is re-validated. |
| **30% personal trust cap** | `effective = 0.7 × system + 0.3 × personal`, with a counterfactual system-only view and divergence badges. |
| **Read / act separation** | Untrusted page, email, and drive text never authorizes mutations. Sends, unsubscribes, and deletions need single-use confirmation. |

</details>

<details>
<summary><b>Under the hood</b></summary>

- **Shell:** Tauri v2 with native webviews (WKWebView on macOS, WebView2 on Windows), a Rust core, and a TypeScript frontend on a tokenized design system (light / dark / system themes, floating or flush layouts).
- **AI sidecar:** a bundled, relocatable Python runtime serving Planck 3.0 (sharded weights under 90 MB per file, no Git LFS), local LLMs, a DistilBERT mail classifier, and a bounded multi-step web + tool harness with adaptive effort routing across five tiers.
- **Storage:** per-profile SQLite stores with FTS5 and quantized Planck13 embeddings for hybrid search across mail, news, and your Brain. The Brain is a local graph database (typed relationships, history, saved search vectors) with every entry mirrored as human-readable Markdown you can open in any editor. Existing Brains upgrade automatically once, at unlock, with a backup.
- **Engineering hub:** [`dev/`](dev/README.md) holds architecture docs, versioned plans, release notes, agent instructions, hooks, skills, evals, and a searchable Dev Brain index of the project itself.

```text
satz-browser/
├── src/            TypeScript shell: chat, mail, news, brain, design system, i18n
├── src-tauri/      Rust core: webview manager, IPC, updater, native dialogs
├── sidecar/        Python AI sidecar: models, news, mail, brain, tools, tests
├── scripts/        Build, release, i18n, security audit, Dev Brain CLIs
├── dev/            Engineering hub: docs, plans, versions, agents, brain
└── docs/           Design system, evals, screenshots, smoke captures
```

</details>

## Build from source

Requires Node.js, a stable Rust toolchain, and Python 3.12 (`uv` recommended).

```bash
# Sidecar runtime
uv venv .venv --python 3.12 && uv pip install -r sidecar/requirements-runtime.txt

# Frontend + Rust
npm install
npm run build && node scripts/i18n_extract.mjs --check
cargo test --manifest-path src-tauri/Cargo.toml

# Full pre-release gate (build, i18n, Rust, sidecar suites, isolated runtime smoke, Dev Brain eval)
.venv/bin/python dev/agents/hooks/release_gate.py

# Local installers
./scripts/build_preview.sh                    # macOS: .app, .dmg, updater bundle
pwsh -File scripts/build_preview.ps1          # Windows: setup.exe, .msi
```

Contributor and agent workflows (plans, release gates, hooks, skills) live in [`dev/agents/INSTRUCTIONS.md`](dev/agents/INSTRUCTIONS.md).

<div align="center">
<sub>Satz is a prototype under active development. Built on Planck 3.0 from the SGS research line.</sub>
</div>
