import { listen, type UnlistenFn } from "@tauri-apps/api/event";
import {
  apiAudioPauseCapture,
  apiAudioResumeCapture,
  apiAudioStartCapture,
  apiAudioStopCapture,
  apiIngestInternalNotification,
  apiLockMonitorSetRecording,
  sidecarAudioPauseSession,
  sidecarAudioResumeSession,
  sidecarAudioStartSession,
  sidecarAudioStatus,
  sidecarAudioStopSession,
  sidecarStartHfDownload,
  sidecarStreamAudioSession,
} from "./api";
import { icon } from "./design-system/icons";
import { t } from "./i18n";
import { appendLiveSegmentToNotesDom, refreshNotesWorkspace } from "./notes";
import { escapeHtml, formatClockSecs, isAppLocked, isNotificationsV1Enabled, signalOnboardingChecklist, state } from "./state";
import type { AudioLevelEvent, AudioRecordingMode, NoteDetail, NoteTranscriptSegment } from "./types";
import type { PendingNoteSaveSnapshot } from "./notes_v2";

export interface AudioUiCallbacks {
  onRenderAll: () => void;
  onRenderChrome: () => void;
  onRenderViewport: () => void;
  onSyncWebviews: () => void;
  onOpenNoteById: (noteId: string) => Promise<void>;
  onOpenSettingsModels: () => Promise<void>;
  onPromptUnlock: () => void;
  onToast: (msg: string, variant?: "info" | "danger") => void;
}

const DEFAULT_WHISPER_REPO = "Systran/faster-whisper-small";

let audioStreamAbort: AbortController | null = null;
let audioClockTimer: number | null = null;
let whisperPollTimer: number | null = null;
let whisperPendingStartFn: (() => void) | null = null;
let levelUnlisten: UnlistenFn | null = null;
let activeRecordingSegments: NoteTranscriptSegment[] = [];

export async function initAudioCaptureListeners(cb: AudioUiCallbacks): Promise<void> {
  if (!levelUnlisten) {
    try {
      levelUnlisten = await listen<AudioLevelEvent>("satz://audio-level", (ev) => {
        const p = ev.payload;
        if (!p || !state.audioRecording || state.audioRecording.session_id !== p.session_id) {
          return;
        }
        if (p.channel === "system") {
          state.audioSystemRms = p.rms;
        } else {
          state.audioMicRms = p.rms;
        }
        const rmsBar = document.getElementById("top-rec-rms-fill");
        if (rmsBar) {
          const peak = Math.max(state.audioMicRms, state.audioSystemRms);
          const pct = p.paused ? 0 : Math.min(100, Math.max(6, Math.round(peak * 650)));
          rmsBar.style.width = `${pct}%`;
        }
      });
    } catch {
      // Non-Tauri browser preview ignores event registration
    }
  }
  const st = await sidecarAudioStatus();
  if (st) {
    state.whisperStatus = st;
    if (st.active_session && (st.active_session.state === "recording" || st.active_session.state === "paused")) {
      state.audioRecording = st.active_session;
      void apiLockMonitorSetRecording(true);
      ensureAudioClockRunning();
      cb.onRenderChrome();
    }
  }
}

function stopAudioClock(): void {
  if (audioClockTimer !== null) {
    window.clearInterval(audioClockTimer);
    audioClockTimer = null;
  }
}

function ensureAudioClockRunning(): void {
  if (audioClockTimer !== null) return;
  audioClockTimer = window.setInterval(() => {
    const rec = state.audioRecording;
    if (!rec) {
      stopAudioClock();
      return;
    }
    if (rec.state === "recording") {
      rec.elapsed_secs = (rec.elapsed_secs || 0) + 1;
      const clockEl = document.getElementById("top-rec-timer");
      if (clockEl) {
        clockEl.textContent = formatClockSecs(rec.elapsed_secs);
      }
      const nv2ClockEl = document.getElementById("nv2-rec-timer");
      if (nv2ClockEl) {
        nv2ClockEl.textContent = formatClockSecs(rec.elapsed_secs);
      }
    }
  }, 1000);
}

function stopWhisperDownloadPoll(): void {
  if (whisperPollTimer !== null) {
    window.clearInterval(whisperPollTimer);
    whisperPollTimer = null;
  }
}

function ensureWhisperDownloadPoll(cb: AudioUiCallbacks): void {
  if (whisperPollTimer !== null) return;
  let lastFailedDlId = "";
  whisperPollTimer = window.setInterval(() => {
    void (async () => {
      const st = await sidecarAudioStatus();
      if (!st) return;
      state.whisperStatus = st;
      renderWhisperSetupModal(cb);
      const catalog = st.whisper_catalog ?? [];
      const defaultItem = catalog.find((c) => c.repo_id === DEFAULT_WHISPER_REPO) ?? catalog[0];
      const dl = defaultItem?.download;
      if (dl && dl.state === "error" && dl.download_id !== lastFailedDlId) {
        lastFailedDlId = dl.download_id;
        stopWhisperDownloadPoll();
        if (isNotificationsV1Enabled()) {
          void apiIngestInternalNotification("system", {
            source_id: "voice_download",
            title: t("notif.sys_voice_err_title"),
            body: dl.error || "",
            tag: `voice:${dl.download_id}`,
          });
        }
        return;
      }
      if (st.model_ready) {
        stopWhisperDownloadPoll();
        if (isNotificationsV1Enabled()) {
          const repoName = defaultItem?.repo_id || DEFAULT_WHISPER_REPO;
          void apiIngestInternalNotification("system", {
            source_id: "voice_download",
            title: t("notif.sys_voice_done_title", { repo: repoName }),
            body: t("notif.sys_voice_done_body"),
            tag: `voice:${repoName}`,
          });
        }
        const pending = whisperPendingStartFn;
        whisperPendingStartFn = null;
        state.whisperSetupModalOpenSafe = false;
        state.whisperPromptModalOpen = false;
        renderWhisperSetupModal(cb);
        cb.onSyncWebviews();
        if (pending) pending();
      }
    })();
  }, 1200);
}

// Local helper on state is whisperPromptModalOpen; clean up helper property avoid unused
declare module "./state" {
  interface AppState {
    whisperSetupModalOpenSafe?: boolean;
  }
}

export function closeWhisperSetupModal(cb: AudioUiCallbacks): void {
  stopWhisperDownloadPoll();
  whisperPendingStartFn = null;
  state.whisperPromptModalOpen = false;
  renderWhisperSetupModal(cb);
  cb.onSyncWebviews();
}

export function renderWhisperSetupModal(cb: AudioUiCallbacks): void {
  const existing = document.getElementById("whisper-setup-overlay");
  if (!state.whisperPromptModalOpen || isAppLocked()) {
    existing?.remove();
    return;
  }

  const host = existing ?? document.createElement("div");
  host.id = "whisper-setup-overlay";
  host.className = "modal-backdrop";

  const catalog = state.whisperStatus?.whisper_catalog ?? [];
  const defaultItem =
    catalog.find((c) => c.repo_id === DEFAULT_WHISPER_REPO) ?? catalog[0];
  const dl = defaultItem?.download;
  const isDownloading = dl && (dl.state === "queued" || dl.state === "downloading");
  const isErr = dl && dl.state === "error";

  host.innerHTML = `
    <div class="modal-card whisper-modal" role="dialog" aria-modal="true" aria-label="${escapeHtml(t("voice.setup_title"))}">
      <div class="modal-head">
        <div class="modal-title-wrap">
          ${icon("mic", "ico-sm")}
          <strong>${escapeHtml(t("voice.setup_title"))}</strong>
        </div>
        <button id="whisper-modal-close-btn" class="ibtn ibtn--s" type="button" title="${escapeHtml(t("common.close"))}">
          ${icon("x", "ico-sm")}
        </button>
      </div>
      <div class="modal-body">
        <p>${escapeHtml(t("voice.setup_desc"))}</p>
        ${
          isDownloading
            ? `
              <div class="whisper-dl-box">
                <div class="whisper-dl-meta">
                  <span>${escapeHtml(dl.current_file || t("voice.downloading"))}</span>
                  <span>${escapeHtml(`${Math.round(dl.pct || 0)}%`)}</span>
                </div>
                <div class="whisper-progress-track">
                  <div class="whisper-progress-fill" style="width:${Math.min(100, Math.max(3, Math.round(dl.pct || 0)))}%"></div>
                </div>
              </div>
            `
            : ""
        }
        ${isErr ? `<div class="badge danger">${escapeHtml(dl.error || t("voice.download_failed"))}</div>` : ""}
      </div>
      <div class="modal-foot">
        <button id="whisper-modal-settings-btn" class="btn" type="button">
          ${icon("settings", "ico-sm")}
          <span>${escapeHtml(t("voice.open_models"))}</span>
        </button>
        <div class="modal-foot-end">
          <button id="whisper-modal-cancel-btn" class="btn" type="button">${escapeHtml(t("common.cancel"))}</button>
          <button
            id="whisper-modal-download-btn"
            class="btn btn--primary"
            type="button"
            ${isDownloading ? "disabled" : ""}
          >
            ${icon("upload", "ico-sm")}
            <span>${escapeHtml(isDownloading ? t("voice.downloading") : t("voice.download_small"))}</span>
          </button>
        </div>
      </div>
    </div>
  `;

  if (!existing) {
    document.body.appendChild(host);
  }

  host.addEventListener("click", (e) => {
    if (e.target === host) {
      closeWhisperSetupModal(cb);
    }
  });
  host.querySelector("#whisper-modal-close-btn")?.addEventListener("click", () => {
    closeWhisperSetupModal(cb);
  });
  host.querySelector("#whisper-modal-cancel-btn")?.addEventListener("click", () => {
    closeWhisperSetupModal(cb);
  });
  host.querySelector("#whisper-modal-settings-btn")?.addEventListener("click", () => {
    closeWhisperSetupModal(cb);
    void cb.onOpenSettingsModels();
  });
  host.querySelector("#whisper-modal-download-btn")?.addEventListener("click", () => {
    void (async () => {
      const res = await sidecarStartHfDownload({
        repo_id: DEFAULT_WHISPER_REPO,
        role_slot: "whisper",
        use_as_chat: true,
      });
      if (!res.ok) {
        cb.onToast(res.error || t("voice.download_failed"), "danger");
        return;
      }
      const st = await sidecarAudioStatus();
      if (st) state.whisperStatus = st;
      ensureWhisperDownloadPoll(cb);
      renderWhisperSetupModal(cb);
    })();
  });
}

async function ensureWhisperReady(cb: AudioUiCallbacks, onReady: () => void): Promise<void> {
  const st = await sidecarAudioStatus();
  if (st) state.whisperStatus = st;
  if (state.whisperStatus?.model_ready) {
    onReady();
    return;
  }
  whisperPendingStartFn = onReady;
  state.whisperPromptModalOpen = true;
  cb.onSyncWebviews();
  renderWhisperSetupModal(cb);
}

function insertTextIntoTargetInput(
  target: "chat" | "command_start" | "command_overlay",
  text: string
): void {
  const clean = text.trim();
  if (!clean) return;
  const selId =
    target === "chat"
      ? "chat-composer-input"
      : target === "command_overlay"
        ? "overlay-command-input"
        : "start-command-input";
  const inputEl = document.getElementById(selId) as HTMLInputElement | HTMLTextAreaElement | null;
  if (target === "command_start" || target === "command_overlay") {
    const prev = (inputEl?.value ?? state.commandBarInput ?? "").trim();
    const nextVal = prev ? `${prev} ${clean}` : clean;
    state.commandBarInput = nextVal;
    if (inputEl) {
      inputEl.value = nextVal;
      inputEl.focus();
      inputEl.dispatchEvent(new Event("input", { bubbles: true }));
    }
    return;
  }
  if (inputEl) {
    const start = inputEl.selectionStart ?? inputEl.value.length;
    const end = inputEl.selectionEnd ?? inputEl.value.length;
    const before = inputEl.value.slice(0, start);
    const after = inputEl.value.slice(end);
    const sepBefore = before && !/\s$/.test(before) ? " " : "";
    const sepAfter = after && !/^\s/.test(after) ? " " : "";
    const merged = `${before}${sepBefore}${clean}${sepAfter}${after}`;
    inputEl.value = merged;
    const caret = before.length + sepBefore.length + clean.length;
    inputEl.focus();
    inputEl.setSelectionRange?.(caret, caret);
    inputEl.dispatchEvent(new Event("input", { bubbles: true }));
  }
}

export async function startRecordingFlow(
  mode: AudioRecordingMode,
  cb: AudioUiCallbacks,
  opts?: {
    sourceUrl?: string;
    sourceTitle?: string;
    conversationId?: string;
    voiceTarget?: "chat" | "command_start" | "command_overlay";
  }
): Promise<void> {
  state.recPopoverOpen = false;
  if ((mode === "meeting" || mode === "thought") && !state.knowledge.profile?.unlocked) {
    cb.onToast(t("voice.unlock_required"), "danger");
    cb.onPromptUnlock();
    return;
  }
  if (state.audioRecording && (state.audioRecording.state === "recording" || state.audioRecording.state === "paused")) {
    cb.onToast(t("voice.already_active"), "danger");
    return;
  }

  await ensureWhisperReady(cb, () => {
    void (async () => {
      const started = await sidecarAudioStartSession({
        mode,
        source_url: opts?.sourceUrl ?? "",
        source_title: opts?.sourceTitle ?? "",
        conversation_id: opts?.conversationId ?? "",
      });
      if (!started.ok || !started.session) {
        cb.onToast(started.error || t("voice.start_failed"), "danger");
        cb.onRenderAll();
        return;
      }

      const sess = started.session;
      state.audioRecording = sess;
      // v0.42 ob.checklist "Record a voice note": a meeting, thought or dictation recording counts.
      signalOnboardingChecklist("voice");
      void apiLockMonitorSetRecording(true);
      state.audioMicRms = 0;
      state.audioSystemRms = 0;
      if (opts?.voiceTarget) {
        state.audioVoiceTarget = {
          target: opts.voiceTarget,
          sessionId: sess.session_id,
          partialText: "",
        };
      } else {
        state.audioVoiceTarget = null;
      }

      if (started.note) {
        state.notesSelectedId = started.note.note_id;
        state.notesActiveDetail = started.note;
        state.notesTotalCount = Math.max(state.notesTotalCount + 1, 1);
      }

      // Open SSE transcript/status stream cleanly
      audioStreamAbort?.abort();
      const ac = new AbortController();
      audioStreamAbort = ac;
      activeRecordingSegments = [];
      void sidecarStreamAudioSession(
        sess.session_id,
        (ev) => {
          if (ev.type === "segment" && ev.segment) {
            activeRecordingSegments.push(ev.segment);
            if (sess.note_id) {
              appendLiveSegmentToNotesDom(sess.note_id, ev.segment);
            }
            if (state.audioVoiceTarget?.sessionId === sess.session_id) {
              const prev = state.audioVoiceTarget.partialText;
              state.audioVoiceTarget.partialText = prev
                ? `${prev} ${ev.segment.text}`
                : ev.segment.text;
            }
          } else if (ev.type === "error" && ev.error) {
            cb.onToast(ev.error, "danger");
          }
        },
        ac.signal
      ).catch(() => {
        // Ignore stream abort/close on stop
      });

      // Start native Rust capture
      try {
        const capRes = await apiAudioStartCapture(sess.session_id, mode);
        if (capRes.fallback_notice) {
          cb.onToast(capRes.fallback_notice, "info");
        }
      } catch (capErr) {
        audioStreamAbort?.abort();
        audioStreamAbort = null;
        await sidecarAudioStopSession(sess.session_id, false);
        state.audioRecording = null;
        void apiLockMonitorSetRecording(false);
        state.audioVoiceTarget = null;
        cb.onToast(String(capErr || t("voice.start_failed")), "danger");
        cb.onRenderAll();
        return;
      }

      ensureAudioClockRunning();
      if (mode === "meeting" || mode === "thought") {
        void refreshNotesWorkspace(true).then(() => {
          cb.onRenderAll();
        });
      }
      cb.onRenderAll();
    })();
  });
}

export async function pauseOrResumeRecordingFlow(cb: AudioUiCallbacks): Promise<void> {
  const rec = state.audioRecording;
  if (!rec) return;
  if (rec.state === "recording") {
    await apiAudioPauseCapture().catch(() => {});
    await sidecarAudioPauseSession(rec.session_id);
    rec.state = "paused";
  } else if (rec.state === "paused") {
    await apiAudioResumeCapture().catch(() => {});
    await sidecarAudioResumeSession(rec.session_id);
    rec.state = "recording";
  }
  cb.onRenderAll();
}

export async function stopRecordingFlow(cb: AudioUiCallbacks): Promise<void> {
  const rec = state.audioRecording;
  if (!rec) return;
  const sid = rec.session_id;
  const voiceTgt = state.audioVoiceTarget;
  const isNoteRec = rec.mode === "meeting" || rec.mode === "thought";

  rec.state = "stopping";
  cb.onRenderChrome();

  await apiAudioStopCapture();
  const stopRes = await sidecarAudioStopSession(sid, isNoteRec);

  audioStreamAbort?.abort();
  audioStreamAbort = null;
  activeRecordingSegments = [];
  stopAudioClock();
  state.audioRecording = null;
  void apiLockMonitorSetRecording(false);
  state.audioMicRms = 0;
  state.audioSystemRms = 0;
  state.audioVoiceTarget = null;

  if (voiceTgt && voiceTgt.sessionId === sid) {
    const dictated = (stopRes.transcript_text || voiceTgt.partialText || "").trim();
    if (dictated) {
      insertTextIntoTargetInput(voiceTgt.target, dictated);
    }
    cb.onRenderAll();
    return;
  }

  if (isNoteRec) {
    const savedNote: NoteDetail | null | undefined = stopRes.note;
    if (savedNote) {
      state.notesSelectedId = savedNote.note_id;
      state.notesActiveDetail = savedNote;
    }
    await refreshNotesWorkspace(true);
    cb.onRenderAll();
    if (savedNote) {
      cb.onToast(t("voice.saved_note", { title: savedNote.title }), "info");
    }
    return;
  }
  cb.onRenderAll();
}

export async function captureAndFinalizeRecordingBeforeLock(
  budgetMs: number
): Promise<{
  pendingNoteFallback?: PendingNoteSaveSnapshot;
  voiceDraftFallback?: { target: "chat" | "command_start" | "command_overlay"; text: string };
} | null> {
  const rec = state.audioRecording;
  if (!rec) return null;

  const sid = rec.session_id;
  const isNoteRec = rec.mode === "meeting" || rec.mode === "thought";
  const voiceTgt = state.audioVoiceTarget ? { ...state.audioVoiceTarget } : null;
  const segments = [...activeRecordingSegments];
  const segmentLines = segments.map((s) => s.text.trim()).filter(Boolean);

  audioStreamAbort?.abort();
  audioStreamAbort = null;
  activeRecordingSegments = [];
  stopAudioClock();
  state.audioRecording = null;
  void apiLockMonitorSetRecording(false);
  state.audioMicRms = 0;
  state.audioSystemRms = 0;
  state.audioVoiceTarget = null;

  await apiAudioStopCapture().catch(() => {});

  if (isNoteRec) {
    try {
      const stopResult = await Promise.race([
        sidecarAudioStopSession(sid, true),
        new Promise<{ ok: false; timedOut: true }>((resolve) => {
          window.setTimeout(() => resolve({ ok: false, timedOut: true }), Math.max(100, budgetMs));
        }),
      ]);
      if ("ok" in stopResult && stopResult.ok && stopResult.note) {
        state.notesSelectedId = stopResult.note.note_id;
        state.notesActiveDetail = stopResult.note;
        return {};
      }
    } catch {
      // Fall through to pending-note queue snapshot
    }
    const bodyText = segmentLines.join("\n");
    const activeDetail =
      state.notesActiveDetail && state.notesActiveDetail.note_id === rec.note_id
        ? state.notesActiveDetail
        : null;
    const combinedBody = [activeDetail?.notes_body ?? "", bodyText]
      .filter((part) => Boolean(part.trim()))
      .join("\n\n");
    return {
      pendingNoteFallback: {
        note_id: rec.note_id || activeDetail?.note_id || "",
        title: activeDetail?.title || rec.note_slug || t("notes.untitled"),
        notes_body: combinedBody,
        blocks: combinedBody ? [{ type: "text", text: combinedBody }] : [],
        tags: [...(activeDetail?.tags ?? [])],
        kind: rec.mode === "meeting" ? "meeting" : "voice",
        schema_version: 2,
        transcript: segments,
      },
    };
  }

  let dictated = voiceTgt?.partialText?.trim() || "";
  try {
    const stopResult = await Promise.race([
      sidecarAudioStopSession(sid, false),
      new Promise<{ ok: false }>((resolve) => {
        window.setTimeout(() => resolve({ ok: false }), Math.max(100, Math.min(budgetMs, 400)));
      }),
    ]);
    if ("ok" in stopResult && stopResult.ok && "transcript_text" in stopResult && stopResult.transcript_text) {
      dictated = stopResult.transcript_text.trim() || dictated;
    }
  } catch {
    // Keep partial text
  }
  if (voiceTgt && dictated) {
    return { voiceDraftFallback: { target: voiceTgt.target, text: dictated } };
  }
  return {};
}

export async function toggleVoicePromptDictation(
  target: "chat" | "command_start" | "command_overlay",
  cb: AudioUiCallbacks
): Promise<void> {
  const rec = state.audioRecording;
  if (rec && (rec.state === "recording" || rec.state === "paused")) {
    if (rec.mode === "voice_prompt" || rec.mode === "command_prompt") {
      await stopRecordingFlow(cb);
    } else {
      cb.onToast(t("voice.stop_active_first"), "danger");
    }
    return;
  }
  const mode: AudioRecordingMode =
    target === "chat" ? "voice_prompt" : "command_prompt";
  await startRecordingFlow(mode, cb, { voiceTarget: target });
}
