# Satz v0.25 Notes: Local Whisper Voice Interaction, Meeting Transcription & Pinned Brain Notes

Plan: `dev/plans/v0.25-whisper-voice-notes/v1.md` · Target Version: `v0.6.0` · Platform verified: Windows (Rust, Python, TypeScript/Vite build & unit suites); macOS CoreAudio Process Tap paths compiled cleanly behind `#[cfg(target_os = "macos")]`

## Milestone Log

### W1 · Brain Notes Storage, Search Index & Pinned `conv-notes` Shell
- **Files:** `sidecar/satz_brain.py`, `sidecar/satz_notes.py`, `src-tauri/src/db.rs`, `src-tauri/src/lib.rs`, `src/types.ts`, `src/api.ts`, `src/rail.ts`, `src/main.ts`, `src/i18n/catalog.ts`, `src/design-system/components.css`
- Extended `ENTITY_TYPE_DIRS` with `"meeting_note": "Notes/Meetings"` and Tier 1 hot promotion in `BRAIN.md` / `load_hot_entities` when pinned or updated within 7 days.
- Implemented `NotesManager` with YAML frontmatter Markdown files under `<profile>/brain/Notes/` and `Notes/Meetings/`, SQLite `satz_notes_meta` + `satz_notes_fts` (FTS5) + Planck13 hybrid search, incremental live segment append, and startup `reconcile_from_disk`.
- Added pinned `conv-notes` (`origin = "notes"`, ordered between Settings and Drives) protected from unpin/archive/delete, plus left-rail live `.dot.rec` badge.

### W2 · Local Whisper Speech Engine & Model Management
- **Files:** `sidecar/satz_whisper.py`, `sidecar/satz_local_models.py`, `sidecar/satz_models.py`, `sidecar/requirements-runtime.txt`
- Added `faster-whisper>=1.1.0` primary local runtime (`int8` CPU / CUDA) with `transformers` Whisper fallback and optional opt-in cloud STT only when explicitly configured.
- Configured on-demand Hugging Face downloads into `<app_data_dir>/models/whisper/` (`tiny.en`, `small` recommended, `medium`, `large-v3-turbo`) and `role_whisper` slot routing; zero Whisper weights bundled in repo.
- Implemented RAM-only `TranscriptionSession` (16 kHz resampling, energy VAD, adaptive 3-7.5s chunking, acoustic echo bleed gate, `You`/`Meeting` dual-channel speaker attribution, zero `.wav`/`.mp3` files on disk, crash-safe incremental Markdown flushing, and post-recording extractive + LLM summarization with `[[Entity]]` Brain links).
- Exposed `/audio/status`, `/audio/session/{start,chunk,stream,pause,resume,stop}`, and `/notes{,/detail,/summarize,/delete}` endpoints.

### W3 · Native Cross-Platform Rust Audio Capture
- **Files:** `src-tauri/Cargo.toml`, `src-tauri/src/audio_capture.rs`, `src-tauri/src/lib.rs`
- Added `cpal = "=0.15.3"` and Windows `windows = "=0.61.3"` + `windows-core = "=0.61.2"` Audio/COM features.
- Implemented `AudioCaptureState`: `cpal` mic capture, Windows WASAPI Process Loopback (`ActivateAudioInterfaceAsync` scoped to `PROCESS_LOOPBACK_MODE_INCLUDE_TARGET_PROCESS_TREE` with default render loopback fallback), macOS CoreAudio Process Tap dynamic probe with graceful mic-only fallback, zero-dep linear 16 kHz mono i16 resampler, raw HTTP/1.1 500ms chunk streamer, `satz://audio-level` RMS events, and clean capture teardown on exit / updater restart.

### W4 · Browser Chrome Controls, Voice Prompting & Pinned Notes UI
- **Files:** `src/notes.ts`, `src/audio.ts`, `src/tabs.ts`, `src/chat.ts`, `src/start.ts`, `src/keys.ts`, `src/state.ts`, `src/api.ts`, `src/types.ts`, `src/main.ts`, `src/design-system/icons.ts`, `src/design-system/components.css`, `src/i18n/catalog.ts`
- Added `[Rec]` browser-chrome trigger (`Record Meeting (Mic + Tab)` / `Record Voice Note (Mic only)`) with passive meeting-URL highlighting and live `REC mm:ss · Pause · Stop · Open note` pill.
- Added `[Mic]` voice prompting in Chat Composer and Start/Overlay Command Bars plus `Mod+Shift+Space` shortcut with first-run Whisper Small 1-click download modal.
- Built `src/notes.ts` Notes workspace (filter pills `All` / `Meetings` / `Thoughts` / `Notes` / `Pinned`, debounced hybrid search, Markdown + Summary + Action Items editor with 600ms autosave, live SSE transcript view, `[Summarize & Extract Actions]`, `[Draft follow-up email]`, two-click Delete, and grounded `conv-notes` Chat).
- Verified zero raw hex colors in CSS, zero em/en dashes in UI copy, and complete i18n coverage (`node scripts/i18n_extract.mjs --check`).

### W5 · Cross-Chat Note Tools, Settings, Verification & Closeout
- **Files:** `sidecar/satz_web_harness.py`, `sidecar/satz_models.py`, `sidecar/satz_tools/settings_models.py`, `src/knowledge.ts`, `sidecar/test_whisper_notes.py`, `sidecar/test_evals_and_redteam.py`
- Wired `search_notes`, `read_note`, and user-intent Read/Act-gated `save_note` in `WebSearchSessionHarness`, pre-hydrated matching Notes in `conv-notes` and notes queries, and ensured zero AI/webpage path can trigger audio recording.
- Exposed `whisper` role routing, Whisper catalog download cards, and local Whisper folder linking in `settings_models.py` tools and `src/knowledge.ts`.
- Verified prompt-injection red-team gates, Markdown/FTS5 CRUD, dual-channel transcription, echo suppression, RAM-only audio handling, and Settings tools via `test_whisper_notes.py` and `test_evals_and_redteam.py`.

## Not Done / Pending Manual Interactive Smoke
- Live interactive audio recording click-through on a desktop Google Meet / YouTube tab with real microphone & speaker hardware (Windows audio capture runtime & macOS ScreenCaptureKit / CoreAudio Process Tap hardware smoke remain for interactive user validation).
