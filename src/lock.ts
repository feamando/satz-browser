import { abortUnlockTail } from "./unlock_panel";
import {
  apiDeleteEphemeralConversations,
  apiLockMonitorSetLocked,
  apiSyncTabWebviews,
  sidecarSaveNoteV2,
  sidecarSetGuestMode,
} from "./api";
import { captureAndFinalizeRecordingBeforeLock } from "./audio";
import { setPendingChatScrollRestore } from "./chat";
import { closeFindBar } from "./find_bar";
import { clearHistorySuggestCaches } from "./history_suggest";
import { resetHistoryViewForLock } from "./history_view";
import { resetOnboardingV2ForLock } from "./onboarding_v2";
import {
  formatLockReasonLabel,
  paintLockScreenWordmark,
  refreshLockScreenDeviceAuth,
  registerLockScreenCallbacks,
  renderLockScreen,
  renderLockSoonBar,
  resetLockScreenRuntime,
  syncLockoutFromProfile,
} from "./lock_screen";
import { t } from "./i18n";
import { normalizeRestoredNewsLane, normalizeRestoredTabId } from "./news_article";
export { normalizeRestoredNewsLane, normalizeRestoredTabId };
import { capturePendingNoteSave, type PendingNoteSaveSnapshot, updateNotesSaveStatusPill } from "./notes_v2";
import { pruneProfileAvatarCacheOnLock } from "./profile_avatar";
import { clearPendingCreatePhotos } from "./profile_photo_ui";
import {
  createInitialLockState,
  isAppLocked,
  isLockScreenEnabled,
  state,
} from "./state";
import type {
  LockReason,
  MailComposeDraft,
  NewsLane,
  NoteDetail,
} from "./types";

export interface LockHooks {
  onRenderAllRegions: () => void;
  onRenderNotifBanners: () => void;
  onRenderNotifFeed: () => void;
  onRenderProfilePromptOrOnboarding: () => void;
  onStopTaskPolling: () => void;
  onSyncAfterProfileAuthChange: (unlocked: boolean) => Promise<void>;
  onRestoreConversation: (convId: string) => Promise<void>;
  onRefreshNotesWorkspace: () => Promise<void>;
  onResetToHomeOnDifferentProfile: () => void;
  onUnlockSubmit: (opts: {
    profileId: string;
    pin?: string;
    mode: "unlock" | "keychain";
  }) => Promise<{
    ok: boolean;
    error: string;
    cancelled?: boolean;
    retryAfterSeconds?: number;
    lockoutUntil?: number;
  }>;
  onScheduleWebviewLayoutSync: () => void;
  onStayUnlocked?: () => void;
  onLockNow?: () => void;
  onStartupGuest?: () => void;
  onStartupCreateProfile?: () => void;
  onStartupImportProfile?: () => void;
}

export type PendingSettingsSaveJob = () => Promise<boolean>;

export interface SessionSnapshot {
  profileId: string;
  activeConversationId: string | null;
  activeTabId: string;
  compareMode: boolean;
  compareTabIds: string[];
  showKnowledgeView: boolean;
  showBrainView: boolean;
  settingsAccordionOpen: typeof state.settingsAccordionOpen;
  newsLane: NewsLane;
  mailSelection: {
    accountId: string | null;
    lane: "inbox" | "pings" | "orders" | "promos";
    selectedRowIdx: number;
  };
  notesSelectedId: string | null;
  chatPinToBottom: boolean;
  scrollPositions: Record<string, number>;
  composerDraft: string;
  inlineChatDrafts: Record<string, MailComposeDraft>;
  mailComposeDrafts: Record<string, MailComposeDraft>;
  mailComposeModalDraft: MailComposeDraft | null;
  mailComposeModalOpen: boolean;
  pendingNoteSaves: PendingNoteSaveSnapshot[];
  pendingSettingsSaves: PendingSettingsSaveJob[];
  focusedElementId: string | null;
  replayedNotesSavedCount: number;
  replayedLastSavedNote: NoteDetail | null;
  capturedAtMs: number;
}

const SCROLL_SNAPSHOT_SELECTORS = [
  "#chat-messages-list",
  "#region-viewport",
  ".home",
  ".nv2-list",
  ".nv2-sheet",
  ".mail-list",
  ".mail-read",
  "#region-rail .rail-scroll",
];

let hooks: LockHooks | null = null;
const activeStreamControllers = new Map<string, AbortController>();
let sessionSnapshot: SessionSnapshot | null = null;
const registeredSettingsSaves: PendingSettingsSaveJob[] = [];
let unloadCleanupBound = false;

export { formatLockReasonLabel as formatLockReasonText, paintLockScreenWordmark };

export function registerPendingSettingsSave(job: PendingSettingsSaveJob): void {
  registeredSettingsSaves.push(job);
}

export function getSessionSnapshotForDebug(): {
  present: boolean;
  profileId: string | null;
  pendingNoteCount: number;
  pendingSettingsCount: number;
  keys: string[];
} {
  return {
    present: Boolean(sessionSnapshot),
    profileId: sessionSnapshot?.profileId ?? null,
    pendingNoteCount: sessionSnapshot?.pendingNoteSaves.length ?? 0,
    pendingSettingsCount: sessionSnapshot?.pendingSettingsSaves.length ?? 0,
    keys: sessionSnapshot ? Object.keys(sessionSnapshot) : [],
  };
}

export function registerLockHooks(nextHooks: LockHooks): void {
  hooks = nextHooks;
  if (!unloadCleanupBound && typeof window !== "undefined") {
    unloadCleanupBound = true;
    window.addEventListener("beforeunload", () => {
      sessionSnapshot = null;
      registeredSettingsSaves.length = 0;
    });
  }
  registerLockScreenCallbacks({
    onUnlockSubmit: nextHooks.onUnlockSubmit,
    onAfterStateChange: () => {
      renderLockRegion();
    },
    onStayUnlocked: nextHooks.onStayUnlocked,
    onLockNow: nextHooks.onLockNow,
    onWarningVisibilityChange: nextHooks.onScheduleWebviewLayoutSync,
    onStartupGuest: nextHooks.onStartupGuest,
    onStartupCreateProfile: nextHooks.onStartupCreateProfile,
    onStartupImportProfile: nextHooks.onStartupImportProfile,
  });
}

export function registerActiveStreamController(
  convId: string,
  ctrl: AbortController
): () => void {
  activeStreamControllers.set(convId, ctrl);
  return () => {
    if (activeStreamControllers.get(convId) === ctrl) {
      activeStreamControllers.delete(convId);
    }
  };
}

export function cancelActiveStreams(): number {
  let count = 0;
  for (const [, ctrl] of activeStreamControllers.entries()) {
    try {
      ctrl.abort();
      count += 1;
    } catch {
      // Ignore abort errors on already closed controllers
    }
  }
  activeStreamControllers.clear();
  return count;
}

export function setShellInert(inert: boolean): void {
  const shell = document.getElementById("region-shell");
  if (!shell) return;
  if (inert) {
    shell.setAttribute("inert", "");
    shell.setAttribute("aria-hidden", "true");
  } else {
    shell.removeAttribute("inert");
    shell.removeAttribute("aria-hidden");
  }
}

function clearTransientBodyOverlays(): void {
  closeFindBar();
  const idsToRemove = [
    "link-preview-popover",
    "telemetry-popover",
    "region-error-log-overlay",
    "command-bar-overlay",
    "profile-unlock-overlay",
    "onboarding-overlay",
    "onboard-tour-popover",
    "feedback-modal-overlay",
    "mail-compose-overlay",
    "whisper-setup-overlay",
    "chat-image-preview-overlay",
    "export-save-overlay",
  ];
  for (const id of idsToRemove) {
    document.getElementById(id)?.remove();
  }
  const toastHost = document.getElementById("region-toast");
  if (toastHost) {
    toastHost.innerHTML = "";
  }
}

function captureDomScrollPositions(): Record<string, number> {
  const out: Record<string, number> = {};
  if (typeof document === "undefined") return out;
  for (const sel of SCROLL_SNAPSHOT_SELECTORS) {
    const el = document.querySelector(sel) as HTMLElement | null;
    if (el && (el.scrollTop > 0 || sel === "#chat-messages-list")) {
      out[sel] = Math.round(el.scrollTop);
    }
  }
  return out;
}

function restoreDomScrollPositions(scrollPositions: Record<string, number>): void {
  if (typeof document === "undefined") return;
  const apply = () => {
    for (const [sel, top] of Object.entries(scrollPositions)) {
      if (typeof top !== "number" || !Number.isFinite(top)) continue;
      const el = document.querySelector(sel) as HTMLElement | null;
      if (el) {
        el.scrollTop = top;
      }
    }
  };
  apply();
  if (typeof window !== "undefined" && typeof window.requestAnimationFrame === "function") {
    window.requestAnimationFrame(() => apply());
  }
}

function cloneDraftsRecord(
  src: Record<string, MailComposeDraft>
): Record<string, MailComposeDraft> {
  const out: Record<string, MailComposeDraft> = {};
  for (const [k, v] of Object.entries(src)) {
    out[k] = { ...v };
  }
  return out;
}

export function captureSessionSnapshotIfUnlocked(profileIdOverride?: string | null): void {
  if (sessionSnapshot) return;
  const profileId =
    profileIdOverride ??
    state.knowledge.profile?.active_profile?.id ??
    state.knowledge.profile?.active_profile_id ??
    null;
  if (!profileId) return;

  const composerEl = document.getElementById("chat-composer-input") as
    | HTMLTextAreaElement
    | HTMLInputElement
    | null;
  const activeEl = document.activeElement as HTMLElement | null;
  const shell = document.getElementById("region-shell");
  const focusedId =
    activeEl && activeEl.id && shell?.contains(activeEl) ? activeEl.id : null;

  const pendingNote = capturePendingNoteSave();
  const pendingNotes: PendingNoteSaveSnapshot[] = pendingNote ? [pendingNote] : [];
  const pendingSettings = registeredSettingsSaves.splice(0, registeredSettingsSaves.length);

  sessionSnapshot = {
    profileId,
    activeConversationId: state.activeDetail?.conversation.id ?? null,
    activeTabId: state.activeTabId,
    compareMode: state.compareMode,
    compareTabIds: [...state.compareTabIds],
    showKnowledgeView: state.showKnowledgeView,
    showBrainView: state.showBrainView,
    settingsAccordionOpen: { ...state.settingsAccordionOpen },
    newsLane: normalizeRestoredNewsLane(state.newsActiveLane),
    mailSelection: {
      accountId: state.mailActiveAccountId,
      lane: state.mailActiveLane,
      selectedRowIdx: state.mailSelectedRowIdx,
    },
    notesSelectedId: state.notesSelectedId,
    chatPinToBottom: state.chatPinToBottom,
    scrollPositions: captureDomScrollPositions(),
    composerDraft: composerEl?.value ?? "",
    inlineChatDrafts: cloneDraftsRecord(state.inlineChatDrafts),
    mailComposeDrafts: cloneDraftsRecord(state.mailComposeDrafts),
    mailComposeModalDraft: state.mailComposeModalDraft
      ? { ...state.mailComposeModalDraft }
      : null,
    mailComposeModalOpen: Boolean(state.mailComposeModalOpen && state.mailComposeModalDraft),
    pendingNoteSaves: pendingNotes,
    pendingSettingsSaves: pendingSettings,
    focusedElementId: focusedId,
    replayedNotesSavedCount: 0,
    replayedLastSavedNote: null,
    capturedAtMs: Date.now(),
  };
}

async function flushSnapshotSavesWithinBudget(budgetMs: number): Promise<void> {
  if (!sessionSnapshot) return;
  const deadline = Date.now() + Math.max(0, budgetMs);

  const recRes = await captureAndFinalizeRecordingBeforeLock(
    Math.max(50, deadline - Date.now())
  );
  if (recRes?.pendingNoteFallback && sessionSnapshot) {
    const existingIdx = sessionSnapshot.pendingNoteSaves.findIndex(
      (n) => n.note_id && n.note_id === recRes.pendingNoteFallback!.note_id
    );
    if (existingIdx >= 0) {
      sessionSnapshot.pendingNoteSaves[existingIdx] = recRes.pendingNoteFallback;
    } else {
      sessionSnapshot.pendingNoteSaves.push(recRes.pendingNoteFallback);
    }
  }
  if (recRes?.voiceDraftFallback && sessionSnapshot && recRes.voiceDraftFallback.target === "chat") {
    const existingDraft = sessionSnapshot.composerDraft.trim();
    const dictated = recRes.voiceDraftFallback.text.trim();
    if (dictated) {
      sessionSnapshot.composerDraft = existingDraft ? `${existingDraft} ${dictated}` : dictated;
    }
  }

  const remainingMs = () => Math.max(0, deadline - Date.now());
  if (
    sessionSnapshot.pendingNoteSaves.length === 0 &&
    sessionSnapshot.pendingSettingsSaves.length === 0
  ) {
    return;
  }

  const tryWithBudget = async <T>(p: Promise<T>): Promise<T | null> => {
    const rem = remainingMs();
    if (rem <= 15) return null;
    return await Promise.race([
      p,
      new Promise<null>((resolve) => window.setTimeout(() => resolve(null), rem)),
    ]);
  };

  const keptNotes: PendingNoteSaveSnapshot[] = [];
  for (const notePayload of sessionSnapshot.pendingNoteSaves) {
    if (remainingMs() <= 15) {
      keptNotes.push(notePayload);
      continue;
    }
    try {
      const res = await tryWithBudget(sidecarSaveNoteV2(notePayload));
      if (!res || !res.ok) {
        keptNotes.push(notePayload);
      }
    } catch {
      keptNotes.push(notePayload);
    }
  }
  sessionSnapshot.pendingNoteSaves = keptNotes;

  const keptSettings: PendingSettingsSaveJob[] = [];
  for (const job of sessionSnapshot.pendingSettingsSaves) {
    if (remainingMs() <= 15) {
      keptSettings.push(job);
      continue;
    }
    try {
      const ok = await tryWithBudget(job());
      if (!ok) keptSettings.push(job);
    } catch {
      keptSettings.push(job);
    }
  }
  sessionSnapshot.pendingSettingsSaves = keptSettings;
}

export async function flushBeforeLock(
  budgetMs: number,
  profileIdOverride?: string | null
): Promise<void> {
  captureSessionSnapshotIfUnlocked(profileIdOverride);
  await flushSnapshotSavesWithinBudget(budgetMs);
}

export async function replayPendingSavesOnUnlock(profileId: string | null): Promise<number> {
  if (!sessionSnapshot) return 0;
  if (!profileId || sessionSnapshot.profileId !== profileId) {
    sessionSnapshot = null;
    return 0;
  }
  let replayedNotes = 0;
  const remainingNotes: PendingNoteSaveSnapshot[] = [];
  for (const notePayload of sessionSnapshot.pendingNoteSaves) {
    try {
      const res = await sidecarSaveNoteV2(notePayload);
      if (res.ok) {
        replayedNotes += 1;
        if (res.note) {
          sessionSnapshot.replayedLastSavedNote = res.note;
          state.notesSelectedId = res.note.note_id;
          state.notesActiveDetail = res.note;
        }
      } else {
        remainingNotes.push(notePayload);
      }
    } catch {
      remainingNotes.push(notePayload);
    }
  }
  sessionSnapshot.pendingNoteSaves = remainingNotes;
  sessionSnapshot.replayedNotesSavedCount += replayedNotes;

  const remainingSettings: PendingSettingsSaveJob[] = [];
  for (const job of sessionSnapshot.pendingSettingsSaves) {
    try {
      const ok = await job();
      if (!ok) remainingSettings.push(job);
    } catch {
      remainingSettings.push(job);
    }
  }
  sessionSnapshot.pendingSettingsSaves = remainingSettings;

  return replayedNotes;
}

export function renderLockRegion(): void {
  renderLockScreen();
  renderLockSoonBar();
}

export function enterGuestSessionFromStartupLock(): void {
  if (!isAppLocked() || state.lock.reason !== "startup" || state.lock.unlocking) return;
  sessionSnapshot = null;
  resetLockScreenRuntime();
  state.lock = {
    ...createInitialLockState(),
    locked: false,
    guestSession: true,
  };
  setShellInert(false);
  renderLockRegion();
  void apiLockMonitorSetLocked(false);
  void sidecarSetGuestMode(true);
}

/**
 * v0.42 M1 (A12, SATZ-54): "Try without a profile" is always a guest session, also with 0 profiles and also after
 * onboarding was entered from the startup lock. Sets the guest flag directly instead of depending on `isAppLocked()`.
 */
export function enterGuestSessionWithoutProfile(): void {
  if (isAppLocked()) {
    enterGuestSessionFromStartupLock();
    if (state.lock.guestSession) return;
  }
  if (state.knowledge.profile?.unlocked && state.knowledge.profile?.active_profile) return;
  sessionSnapshot = null;
  state.lock = {
    ...createInitialLockState(),
    locked: false,
    guestSession: true,
  };
  setShellInert(false);
  renderLockRegion();
  void sidecarSetGuestMode(true);
}

export function exitStartupLockForOnboarding(): void {
  if (!isAppLocked() || state.lock.reason !== "startup" || state.lock.unlocking) return;
  sessionSnapshot = null;
  resetLockScreenRuntime();
  // SATZ-54: keep an explicit "onboarding from the startup lock" marker so the shell stays in
  // "no profile unlocked" mode (no saved conversations or bookmarks) until a profile is unlocked.
  state.lock = { ...createInitialLockState(), onboardingFromStartup: true };
  setShellInert(false);
  renderLockRegion();
  void apiLockMonitorSetLocked(false);
  void sidecarSetGuestMode(true);
}

/** v0.42 A5: onboarding UI state saved in RAM while locked; restored after unlocking the same profile. */
interface SavedOnboardingUi {
  profileId: string | null;
  step: typeof state.onboardingStep;
  mode: typeof state.onboardingMode;
  modelTab: typeof state.onboardingModelTab;
  tourStep: number | null;
  flow: typeof state.onboardingFlow;
}
let savedOnboardingUi: SavedOnboardingUi | null = null;

function saveAndClearOnboardingUi(profileId: string | null): void {
  const hasUi = state.onboardingStep !== null || state.onboardingTourStep !== null || state.onboardingFlow !== null;
  if (hasUi && profileId) {
    savedOnboardingUi = {
      profileId,
      step: state.onboardingStep,
      mode: state.onboardingMode,
      modelTab: state.onboardingModelTab,
      tourStep: state.onboardingTourStep,
      flow: state.onboardingFlow ? { ...state.onboardingFlow, stepIds: [...state.onboardingFlow.stepIds] } : null,
    };
  } else if (!profileId) {
    savedOnboardingUi = null;
  }
  state.onboardingStep = null;
  state.onboardingTourStep = null;
  state.onboardingFlow = null;
  state.onboardingValidationMsg = "";
  // The onboarding PIN (held for ob.unlock) and the per-profile record never survive a lock.
  resetOnboardingV2ForLock();
}

function restoreOnboardingUiAfterUnlock(profileId: string | null): void {
  const saved = savedOnboardingUi;
  savedOnboardingUi = null;
  if (!saved || !profileId || saved.profileId !== profileId) return;
  state.onboardingMode = saved.mode;
  state.onboardingModelTab = saved.modelTab;
  state.onboardingFlow = saved.flow;
  state.onboardingStep = saved.step === "welcome" ? null : saved.step;
  state.onboardingTourStep = saved.tourStep;
  if (state.onboardingStep !== null) {
    state.profilePromptOpen = true;
    state.profilePromptDismissed = false;
  }
}

export function hasSavedOnboardingUiForTest(): boolean {
  return savedOnboardingUi !== null;
}

export function enterLockedState(reason: LockReason): void {
  if (!isLockScreenEnabled()) return;

  const wasGuestSession = Boolean(state.lock.guestSession);
  const wasOnboardingFromStartup = Boolean(state.lock.onboardingFromStartup);
  if (!wasGuestSession) {
    captureSessionSnapshotIfUnlocked();
  }

  const wasLocked = state.lock.locked;
  if (!wasLocked) {
    const unlockedPid = state.knowledge.profile?.unlocked
      ? state.knowledge.profile?.active_profile?.id ?? state.knowledge.profile?.active_profile_id ?? null
      : null;
    saveAndClearOnboardingUi(unlockedPid);
  }
  if (wasOnboardingFromStartup && !wasGuestSession) {
    void sidecarSetGuestMode(false);
  }
  if (wasGuestSession) {
    sessionSnapshot = null;
    state.activeDetail = null;
    state.conversations = [];
    void apiDeleteEphemeralConversations();
    void sidecarSetGuestMode(false);
  }
  const profiles = state.knowledge.profile?.profiles ?? [];
  const prevProfileId = wasLocked
    ? state.lock.profileId
    : state.knowledge.profile?.active_profile?.id ??
      state.knowledge.profile?.active_profile_id ??
      sessionSnapshot?.profileId ??
      profiles[0]?.id ??
      null;
  const defaultSelectedProfileId =
    (wasLocked ? state.lock.selectedProfileId : null) ??
    prevProfileId ??
    profiles[0]?.id ??
    null;

  const selectedProf =
    profiles.find((p) => p.id === defaultSelectedProfileId) ?? profiles[0] ?? null;

  state.lock = {
    locked: true,
    reason:
      wasLocked && state.lock.reason === "manual" && reason === "backstop"
        ? "manual"
        : reason,
    lockedAt: wasLocked && state.lock.lockedAt ? state.lock.lockedAt : Date.now(),
    profileId: prevProfileId,
    warningUntil: null,
    biometricOfferedThisLock: wasLocked ? state.lock.biometricOfferedThisLock : false,
    unlocking: false,
    error: wasLocked ? state.lock.error : "",
    lockoutUntil: wasLocked ? state.lock.lockoutUntil : null,
    guestSession: false,
    selectedProfileId: defaultSelectedProfileId,
    onboardingFromStartup: false,
  };
  if (!wasLocked) {
    syncLockoutFromProfile(selectedProf);
  }

  cancelActiveStreams();
  hooks?.onStopTaskPolling();

  state.revealedPasswords = {};
  state.profileImportDraft = null;
  state.notifFeedOpen = false;
  state.profileMenuOpen = false;
  state.profilePromptOpen = false;
  state.profilePromptDismissed = false;
  state.telemetryOpen = false;
  state.showErrorLog = false;
  state.commandBarOpen = false;
  state.mailComposeModalOpen = false;
  state.feedbackModalOpen = false;
  state.whisperPromptModalOpen = false;
  state.recPopoverOpen = false;
  state.loginChooserOpen = false;
  state.chatImagePreview = null;
  state.postUnlockLoading = false;
  // v0.45 (v0.39 rule): locking again aborts the unlock run and the shell chip tail.
  state.unlockRunGen += 1;
  abortUnlockTail();
  state.unlockSteps = [];
  state.digestItems = [];
  state.digestSections = null;
  state.digestNextCursor = null;
  state.digestLoadingMore = false;
  state.digestHiddenIds = {};
  state.digestDoneIds = {};
  state.feedLearning = false;
  state.feedMenuOpenId = null;
  state.feedWhyOpenId = null;
  // v0.41: drop the suggestion snapshot, remote cache, address snapshot image and History view.
  clearHistorySuggestCaches();
  resetHistoryViewForLock();
  // v0.43: photos whose "Show my photo on the lock screen" option is off leave the in-memory cache on lock.
  pruneProfileAvatarCacheOnLock(profiles);
  clearPendingCreatePhotos();

  setShellInert(true);
  clearTransientBodyOverlays();
  renderLockRegion();
  hooks?.onRenderNotifBanners();
  hooks?.onRenderNotifFeed();
  hooks?.onRenderAllRegions();
  hooks?.onRenderProfilePromptOrOnboarding();
  void apiSyncTabWebviews([]);

  const pinInput = document.getElementById("lock-pin-input") as HTMLInputElement | null;
  if (pinInput && !pinInput.disabled && !wasLocked) {
    pinInput.focus();
  }
  // Touch ID / Windows Hello: re-read every profile's enrollment for this lock (all reasons, incl. startup), so the
  // biometric button and the auto-prompt never depend on a partial refresh from elsewhere. Never prunes.
  if (!wasLocked || reason === "startup") {
    void refreshLockScreenDeviceAuth();
  }

  if (!wasLocked && hooks) {
    void hooks.onSyncAfterProfileAuthChange(false);
  }
  if (!wasLocked) {
    void apiLockMonitorSetLocked(true);
  }
  void apiDeleteEphemeralConversations();
}

export async function exitLockedState(profileId: string | null): Promise<void> {
  const snap = sessionSnapshot;
  sessionSnapshot = null;
  const sameProfile = Boolean(snap && profileId && snap.profileId === profileId);

  resetLockScreenRuntime();
  state.lock = createInitialLockState();
  setShellInert(false);
  renderLockRegion();
  void apiLockMonitorSetLocked(false);
  void apiDeleteEphemeralConversations();
  restoreOnboardingUiAfterUnlock(profileId);

  if (sameProfile && snap) {
    state.showKnowledgeView = snap.showKnowledgeView;
    state.showBrainView = snap.showBrainView;
    state.settingsAccordionOpen = { ...snap.settingsAccordionOpen };
    state.newsActiveLane = normalizeRestoredNewsLane(snap.newsLane);
    state.mailActiveAccountId = snap.mailSelection.accountId;
    state.mailActiveLane = snap.mailSelection.lane;
    state.mailSelectedRowIdx = snap.mailSelection.selectedRowIdx;
    state.notesSelectedId = snap.notesSelectedId;
    state.activeTabId = normalizeRestoredTabId(snap.activeTabId);
    state.compareMode = snap.compareMode;
    state.compareTabIds = [...snap.compareTabIds];
    state.chatPinToBottom = snap.chatPinToBottom;
    state.inlineChatDrafts = cloneDraftsRecord(snap.inlineChatDrafts);
    state.mailComposeDrafts = cloneDraftsRecord(snap.mailComposeDrafts);
    state.mailComposeModalDraft = snap.mailComposeModalDraft
      ? { ...snap.mailComposeModalDraft }
      : null;
    state.mailComposeModalOpen = snap.mailComposeModalOpen;

    if (snap.activeConversationId && state.activeDetail?.conversation.id !== snap.activeConversationId) {
      await hooks?.onRestoreConversation(snap.activeConversationId);
    } else if (!snap.activeConversationId) {
      state.activeDetail = null;
    }

    if (snap.replayedLastSavedNote) {
      const savedNote = snap.replayedLastSavedNote;
      state.notesSelectedId = savedNote.note_id;
      state.notesActiveDetail = savedNote;
      const idx = state.notesList.findIndex((n) => n.note_id === savedNote.note_id);
      if (idx >= 0) {
        state.notesList[idx] = { ...state.notesList[idx], ...savedNote };
      } else {
        state.notesList = [savedNote, ...state.notesList];
      }
    }
    // The lock cleared the notes list; always reload it from the sidecar when the restored view is Notes
    // (a replayed save alone would otherwise leave only that one note, and nothing else re-fetches the list).
    if (state.activeDetail?.conversation.origin === "notes") {
      await hooks?.onRefreshNotesWorkspace();
    }

    if (snap.replayedNotesSavedCount > 0) {
      state.notesSaveStatus = t("lock.saved_after_unlock");
    }

    if (snap.activeConversationId && !snap.chatPinToBottom) {
      setPendingChatScrollRestore(
        snap.activeConversationId,
        snap.scrollPositions["#chat-messages-list"]
      );
    }

    hooks?.onRenderAllRegions();
    hooks?.onRenderNotifBanners();
    hooks?.onRenderNotifFeed();
    hooks?.onRenderProfilePromptOrOnboarding();

    if (snap.replayedNotesSavedCount > 0) {
      updateNotesSaveStatusPill(
        state.notesSaveStatus || t("lock.saved_after_unlock"),
        false
      );
    }

    if (snap.composerDraft) {
      const comp = document.getElementById("chat-composer-input") as
        | HTMLTextAreaElement
        | HTMLInputElement
        | null;
      if (comp && comp.value !== snap.composerDraft) {
        comp.value = snap.composerDraft;
      }
    }

    restoreDomScrollPositions(snap.scrollPositions);
    if (snap.focusedElementId) {
      const foc = document.getElementById(snap.focusedElementId) as HTMLElement | null;
      foc?.focus();
    }
    hooks?.onScheduleWebviewLayoutSync();
    return;
  }

  hooks?.onResetToHomeOnDifferentProfile();
  hooks?.onRenderAllRegions();
  hooks?.onRenderNotifBanners();
  hooks?.onRenderNotifFeed();
  hooks?.onRenderProfilePromptOrOnboarding();
  hooks?.onScheduleWebviewLayoutSync();
}
