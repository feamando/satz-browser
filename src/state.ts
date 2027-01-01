import { applyUiLocalePreferences, formatLocaleRelativeTime, normalizeLangTag, t } from "./i18n";

// v0.45: the unlock rows. `vault` and `brain` are required (they gate the hand-off), `mail` and `news` are optional
// and visible, `drives` and `digest` are optional and hidden (they only show in the shell chip after hand-off).
export type UnlockStepId = "vault" | "brain" | "mail" | "news" | "drives" | "digest";
export type UnlockStepStatus = "pending" | "running" | "done" | "error";

export interface UnlockProgressStep {
  id: UnlockStepId;
  label: string;
  status: UnlockStepStatus;
  detail?: string;
  /** Required rows gate the hand-off; optional rows get the grace window and then continue in the shell chip. */
  required: boolean;
  /** Hidden rows never render on the panel (drives, digest). */
  hidden?: boolean;
  /** Time (ms) of the last real event for this row; a running row with no event for 1.5 s is "slow". */
  updatedAt?: number;
  /** The detail is a real count (mail indexing), so a slow row keeps it and adds "continues after unlock". */
  countDetail?: boolean;
}

import type {
  AgentTaskCard,
  AnswerMeta,
  AudioCapabilities,
  AudioRecordingSession,
  AudioStatusResponse,
  BookmarkItem,
  HistorySettings,
  NoteAssistPreview,
  NoteAssistResult,
  NoteDetail,
  NoteFilterMode,
  NoteKind,
  NoteSearchHit,
  NoteSummary,
  NoteVersionItem,
  NotificationItem,
  NotificationSettings,
  PendingNotificationPermRequest,
  SitePermissionItem,
  BrainCitationItem,
  BrainProposalItem,
  BrainSearchResponse,
  BrowserTab,
  ChatEmailCard,
  ChatImageAttachment,
  ChatResultShape,
  CitedSourcePreview,
  CommandBarActionId,
  CommandBarRoute,
  ContactSuggestion,
  ContactsCleanupReport,
  ContentTranslationConfig,
  ConvStreamState,
  Conversation,
  ConversationDetail,
  DigestEntry,
  DoctorRoleEntry,
  DriveBreadcrumb,
  DriveCreateTarget,
  DriveFileTypeFilter,
  DriveItem,
  DriveNavSnapshot,
  DriveOwnerFacet,
  DriveProviderFilter,
  DrivesStatusResponse,
  EffortLevel,
  EvalLogsSummaryResponse,
  EvalSuiteRunSummary,
  FeedbackDraftState,
  FeedV2Sections,
  FindingItem,
  GoogleOAuthStatus,
  HfDownloadJob,
  HfRepoSearchEntry,
  I18nStatusResponse,
  KnowledgeSummary,
  LocalModelId,
  LockReason,
  LockState,
  LoginEntryMetadata,
  ProfileAutolockConfig,
  MailAccountItem,
  MailComposeDraft,
  MailContact,
  MailLaneCounts,
  MailPreset,
  ModelManagementConfig,
  NewsCategoryEntry,
  NewsFollowedStory,
  NewsLane,
  NewsPerspectiveMatrix,
  NewsSourceEntry,
  NewsStoryCluster,
  NewsTopicItem,
  PasswordMatchResult,
  PasswordImportPreview,
  PendingLoginItem,
  ProviderRegistryState,
  RoutingDecisionInfo,
  RoutingSuggestionItem,
  SettingsLane,
  SettingsUiCard,
  StagedSettingsFile,
  RoutingPolicySummary,
  SidecarErrorEntry,
  SidecarHealth,
  SitePermissionState,
  SourceStatEntry,
  TabTranslationState,
  TelemetrySummaryResponse,
  WatchItem,
} from "./types";

export type UiThemePref = "system" | "light" | "dark";
export type UiLayoutPref = "floating" | "flush";

const THEME_STORAGE_KEY = "satz.ui.theme";
const LAYOUT_STORAGE_KEY = "satz.ui.layout";

export function getUiThemePref(): UiThemePref {
  try {
    const v = window.localStorage.getItem(THEME_STORAGE_KEY);
    if (v === "light" || v === "dark" || v === "system") return v;
  } catch {
    // Ignore storage access errors
  }
  return "system";
}

export function setUiThemePref(pref: UiThemePref): void {
  try {
    window.localStorage.setItem(THEME_STORAGE_KEY, pref);
  } catch {
    // Ignore storage access errors
  }
  applyUiPreferences();
}

export function getUiLayoutPref(): UiLayoutPref {
  try {
    const v = window.localStorage.getItem(LAYOUT_STORAGE_KEY);
    if (v === "flush" || v === "floating") return v;
  } catch {
    // Ignore storage access errors
  }
  return "floating";
}

export function setUiLayoutPref(pref: UiLayoutPref): void {
  try {
    window.localStorage.setItem(LAYOUT_STORAGE_KEY, pref);
  } catch {
    // Ignore storage access errors
  }
  applyUiPreferences();
}

const CHAT_ARTIFACTS_FLAG_KEY = "chat.artifacts.v1";
let chatArtifactsFlagOverride: boolean | null = null;

export function isChatArtifactsEnabled(): boolean {
  if (chatArtifactsFlagOverride !== null) return chatArtifactsFlagOverride;
  try {
    if (typeof window === "undefined") return true;
    const raw = window.localStorage.getItem(CHAT_ARTIFACTS_FLAG_KEY);
    if (raw === "false" || raw === "0") return false;
  } catch {
    // Ignore storage access errors
  }
  return true;
}

export function setChatArtifactsEnabled(enabled: boolean): void {
  chatArtifactsFlagOverride = Boolean(enabled);
  try {
    if (typeof window !== "undefined") {
      window.localStorage.setItem(CHAT_ARTIFACTS_FLAG_KEY, enabled ? "true" : "false");
    }
  } catch {
    // Ignore storage access errors
  }
}

const CHAT_ANSWER_BLOCKS_FLAG_KEY = "chat.answer_blocks";
let chatAnswerBlocksFlagOverride: boolean | null = null;

export function isChatAnswerBlocksEnabled(): boolean {
  if (chatAnswerBlocksFlagOverride !== null) return chatAnswerBlocksFlagOverride;
  try {
    if (typeof window === "undefined") return true;
    const raw = window.localStorage.getItem(CHAT_ANSWER_BLOCKS_FLAG_KEY);
    if (raw === "false" || raw === "0") return false;
  } catch {
    // Ignore storage access errors
  }
  return true;
}

export function setChatAnswerBlocksEnabled(enabled: boolean): void {
  chatAnswerBlocksFlagOverride = Boolean(enabled);
  try {
    if (typeof window !== "undefined") {
      window.localStorage.setItem(CHAT_ANSWER_BLOCKS_FLAG_KEY, enabled ? "true" : "false");
    }
  } catch {
    // Ignore storage access errors
  }
}

const NOTES_V2_FLAG_KEY = "notes.v2";
let notesV2FlagOverride: boolean | null = null;

export function isNotesV2Enabled(): boolean {
  if (notesV2FlagOverride !== null) return notesV2FlagOverride;
  try {
    if (typeof window !== "undefined") {
      const raw = window.localStorage.getItem(NOTES_V2_FLAG_KEY);
      if (raw === "false" || raw === "0") return false;
    }
  } catch {
    // Ignore storage access errors
  }
  return true;
}

export function setNotesV2Enabled(enabled: boolean): void {
  notesV2FlagOverride = Boolean(enabled);
  try {
    if (typeof window !== "undefined") {
      window.localStorage.setItem(NOTES_V2_FLAG_KEY, enabled ? "true" : "false");
    }
  } catch {
    // Ignore storage access errors
  }
}

const NOTES_WYSIWYG_FLAG_KEY = "notes.wysiwyg";
let notesWysiwygFlagOverride: boolean | null = null;

export function isNotesWysiwygEnabled(): boolean {
  if (notesWysiwygFlagOverride !== null) return notesWysiwygFlagOverride;
  try {
    if (typeof window !== "undefined") {
      const raw = window.localStorage.getItem(NOTES_WYSIWYG_FLAG_KEY);
      if (raw === "true" || raw === "1") return true;
      if (raw === "false" || raw === "0") return false;
    }
  } catch {
    // Ignore storage access errors
  }
  return true;
}

export function setNotesWysiwygEnabled(enabled: boolean): void {
  notesWysiwygFlagOverride = Boolean(enabled);
  try {
    if (typeof window !== "undefined") {
      window.localStorage.setItem(NOTES_WYSIWYG_FLAG_KEY, enabled ? "true" : "false");
    }
  } catch {
    // Ignore storage access errors
  }
}

const NOTES_EDITOR_MODE_KEY = "satz.notes.editorMode";

export function getNotesEditorMode(): "rich" | "markdown" {
  try {
    if (typeof window !== "undefined") {
      const raw = window.localStorage.getItem(NOTES_EDITOR_MODE_KEY);
      if (raw === "markdown") return "markdown";
    }
  } catch {
    // Ignore storage access errors
  }
  return "rich";
}

export function setNotesEditorMode(mode: "rich" | "markdown"): void {
  try {
    if (typeof window !== "undefined") {
      window.localStorage.setItem(NOTES_EDITOR_MODE_KEY, mode === "markdown" ? "markdown" : "rich");
    }
  } catch {
    // Ignore storage access errors
  }
}

const NOTES_SHARE_SHEET_FLAG_KEY = "notes.share_sheet";
let notesShareSheetFlagOverride: boolean | null = null;

export function isNativeShareSheetPlatform(): boolean {
  try {
    if (typeof navigator === "undefined") return true;
    const plat = `${navigator.platform || ""} ${navigator.userAgent || ""}`.toLowerCase();
    if (plat.includes("linux") && !plat.includes("android")) return false;
  } catch {
    // Ignore navigator errors
  }
  return true;
}

export function isNotesShareSheetEnabled(): boolean {
  if (!isNativeShareSheetPlatform()) return false;
  if (notesShareSheetFlagOverride !== null) return notesShareSheetFlagOverride;
  try {
    if (typeof window !== "undefined") {
      const raw = window.localStorage.getItem(NOTES_SHARE_SHEET_FLAG_KEY);
      if (raw === "false" || raw === "0") return false;
      if (raw === "true" || raw === "1") return true;
    }
  } catch {
    // Ignore storage access errors
  }
  return true;
}

export function setNotesShareSheetEnabled(enabled: boolean): void {
  notesShareSheetFlagOverride = Boolean(enabled);
  try {
    if (typeof window !== "undefined") {
      window.localStorage.setItem(NOTES_SHARE_SHEET_FLAG_KEY, enabled ? "true" : "false");
    }
  } catch {
    // Ignore storage access errors
  }
}

const PASSWORDS_V2_FLAG_KEY = "passwords.v2";
let passwordsV2FlagOverride: boolean | null = null;

export function isPasswordsV2Enabled(): boolean {
  if (passwordsV2FlagOverride !== null) return passwordsV2FlagOverride;
  try {
    if (typeof window !== "undefined") {
      const raw = window.localStorage.getItem(PASSWORDS_V2_FLAG_KEY);
      if (raw === "true" || raw === "1") return true;
      if (raw === "false" || raw === "0") return false;
    }
  } catch {
    // Ignore storage access errors
  }
  return true;
}

export function setPasswordsV2Enabled(enabled: boolean): void {
  passwordsV2FlagOverride = Boolean(enabled);
  try {
    if (typeof window !== "undefined") {
      window.localStorage.setItem(PASSWORDS_V2_FLAG_KEY, enabled ? "true" : "false");
    }
  } catch {
    // Ignore storage access errors
  }
}

const NOTIFICATIONS_V1_FLAG_KEY = "notifications.v1";
let notificationsV1FlagOverride: boolean | null = null;

export function isNotificationsV1Enabled(): boolean {
  if (notificationsV1FlagOverride !== null) return notificationsV1FlagOverride;
  try {
    if (typeof window !== "undefined") {
      const raw = window.localStorage.getItem(NOTIFICATIONS_V1_FLAG_KEY);
      if (raw === "true" || raw === "1") return true;
      if (raw === "false" || raw === "0") return false;
    }
  } catch {
    // Ignore storage access errors
  }
  return true;
}

export function setNotificationsV1Enabled(enabled: boolean): void {
  notificationsV1FlagOverride = Boolean(enabled);
  try {
    if (typeof window !== "undefined") {
      window.localStorage.setItem(NOTIFICATIONS_V1_FLAG_KEY, enabled ? "true" : "false");
    }
  } catch {
    // Ignore storage access errors
  }
}

const SECURITY_LOCK_SCREEN_FLAG_KEY = "security.lock_screen";
let lockScreenFlagOverride: boolean | null = null;

export function createInitialLockState(): LockState {
  return {
    locked: false,
    reason: null,
    lockedAt: null,
    profileId: null,
    warningUntil: null,
    biometricOfferedThisLock: false,
    unlocking: false,
    error: "",
    lockoutUntil: null,
    guestSession: false,
    selectedProfileId: null,
    onboardingFromStartup: false,
  };
}

export function isLockScreenEnabled(): boolean {
  if (lockScreenFlagOverride !== null) return lockScreenFlagOverride;
  try {
    if (typeof window !== "undefined") {
      const raw = window.localStorage.getItem(SECURITY_LOCK_SCREEN_FLAG_KEY);
      if (raw === "true" || raw === "1") return true;
      if (raw === "false" || raw === "0") return false;
    }
  } catch {
    // Ignore storage access errors
  }
  return true;
}

const FEED_V2_FLAG_KEY = "feed.v2";
let feedV2FlagOverride: boolean | null = null;

export function isFeedV2Enabled(): boolean {
  if (feedV2FlagOverride !== null) return feedV2FlagOverride;
  try {
    if (typeof window !== "undefined") {
      const raw = window.localStorage.getItem(FEED_V2_FLAG_KEY);
      if (raw === "true" || raw === "1") return true;
      if (raw === "false" || raw === "0") return false;
    }
  } catch {
    // Ignore storage access errors
  }
  // v0.40 M10: unified feed on by default.
  return true;
}

export function setFeedV2Enabled(enabled: boolean): void {
  feedV2FlagOverride = Boolean(enabled);
  try {
    if (typeof window !== "undefined") {
      window.localStorage.setItem(FEED_V2_FLAG_KEY, feedV2FlagOverride ? "true" : "false");
    }
  } catch {
    // Ignore storage access errors
  }
}

const PROFILE_MODEL_FLAG_KEY = "profile.model";
let profileModelFlagOverride: boolean | null = null;

export function isProfileModelEnabled(): boolean {
  if (profileModelFlagOverride !== null) return profileModelFlagOverride;
  try {
    if (typeof window !== "undefined") {
      const raw = window.localStorage.getItem(PROFILE_MODEL_FLAG_KEY);
      if (raw === "true" || raw === "1") return true;
      if (raw === "false" || raw === "0") return false;
    }
  } catch {
    // Ignore storage access errors
  }
  // v0.40 M10: adaptive profile on by default (learning still honours lock, guest and pause).
  return true;
}

export function setProfileModelEnabled(enabled: boolean): void {
  profileModelFlagOverride = Boolean(enabled);
  try {
    if (typeof window !== "undefined") {
      window.localStorage.setItem(PROFILE_MODEL_FLAG_KEY, profileModelFlagOverride ? "true" : "false");
    }
  } catch {
    // Ignore storage access errors
  }
}

// v0.41 Browsing History & Autosuggest (CONTRACT.md §5). On by default since M10 (2026-12-26);
// localStorage `history.v1 = "false"` turns it off for debugging (same pattern as `feed.v2`).
const HISTORY_V1_FLAG_KEY = "history.v1";
const HISTORY_V1_DEFAULT = true;
let historyV1FlagOverride: boolean | null = null;

export function isHistoryV1Enabled(): boolean {
  if (historyV1FlagOverride !== null) return historyV1FlagOverride;
  try {
    if (typeof window !== "undefined") {
      const raw = window.localStorage.getItem(HISTORY_V1_FLAG_KEY);
      if (raw === "true" || raw === "1") return true;
      if (raw === "false" || raw === "0") return false;
    }
  } catch {
    // Ignore storage access errors
  }
  return HISTORY_V1_DEFAULT;
}

export function setHistoryV1Enabled(enabled: boolean): void {
  historyV1FlagOverride = Boolean(enabled);
  try {
    if (typeof window !== "undefined") {
      window.localStorage.setItem(HISTORY_V1_FLAG_KEY, historyV1FlagOverride ? "true" : "false");
    }
  } catch {
    // Ignore storage access errors
  }
}

/** v0.41 M8: default search engines (`search.engine`). DuckDuckGo keeps today's URLs unchanged. */
export const SEARCH_ENGINE_IDS = ["duckduckgo", "google", "bing", "brave", "startpage", "ecosia", "kagi"] as const;
export type SearchEngineId = (typeof SEARCH_ENGINE_IDS)[number];
const SEARCH_ENGINE_TEMPLATES: Record<SearchEngineId, { label: string; search: string }> = {
  duckduckgo: { label: "DuckDuckGo", search: "https://duckduckgo.com/?q=" },
  google: { label: "Google", search: "https://www.google.com/search?q=" },
  bing: { label: "Bing", search: "https://www.bing.com/search?q=" },
  brave: { label: "Brave Search", search: "https://search.brave.com/search?q=" },
  startpage: { label: "Startpage", search: "https://www.startpage.com/do/search?q=" },
  ecosia: { label: "Ecosia", search: "https://www.ecosia.org/search?q=" },
  kagi: { label: "Kagi", search: "https://kagi.com/search?q=" },
};

export function getSearchEngineId(): SearchEngineId {
  const raw = state.historySettings?.search_engine;
  if (isHistoryV1Enabled() && raw && (SEARCH_ENGINE_IDS as readonly string[]).includes(raw)) {
    return raw as SearchEngineId;
  }
  return "duckduckgo";
}

export function getSearchEngineLabel(id: SearchEngineId = getSearchEngineId()): string {
  return SEARCH_ENGINE_TEMPLATES[id]?.label ?? SEARCH_ENGINE_TEMPLATES.duckduckgo.label;
}

export function buildEngineSearchUrl(query: string, id: SearchEngineId = getSearchEngineId()): string {
  const tpl = SEARCH_ENGINE_TEMPLATES[id] ?? SEARCH_ENGINE_TEMPLATES.duckduckgo;
  return `${tpl.search}${encodeURIComponent(query)}`;
}

export function setLockScreenEnabled(enabled: boolean): void {
  lockScreenFlagOverride = Boolean(enabled);
  try {
    if (typeof window !== "undefined") {
      window.localStorage.setItem(SECURITY_LOCK_SCREEN_FLAG_KEY, enabled ? "true" : "false");
    }
  } catch {
    // Ignore storage access errors
  }
}

export function isAppLocked(): boolean {
  return isLockScreenEnabled() && Boolean(state.lock.locked);
}

/**
 * v0.45: a non-lock unlock prompt (Home card, first-run modal, Mail/News/Drive/Notes gates) keeps showing its
 * panel, now streaming the unlock steps, until the hand-off rule fires. Replaces the retired glass overlay.
 */
export function unlockProgressHoldsPrompt(): boolean {
  return Boolean(state.postUnlockLoading) && !isAppLocked();
}

export function isGuestSession(): boolean {
  return Boolean(state.lock.guestSession && !state.lock.locked);
}

/**
 * v0.42 M1 (SATZ-54): the lock screen is on and no profile is unlocked (startup-lock onboarding, Welcome, guest,
 * demo). Saved conversations and bookmarks must never be listed in this state.
 */
export function isNoProfileUnlockedShell(): boolean {
  const prof = state.knowledge.profile;
  const unlocked = Boolean(prof?.unlocked && prof?.active_profile);
  if (unlocked) return false;
  if (state.lock.onboardingFromStartup) return true;
  // Profile state not known yet (sidecar offline, browser-only preview): keep the pre-v0.42 listing.
  if (!prof) return false;
  // With the lock screen on, nothing saved is listed before a profile is unlocked (0 profiles included: the
  // install-wide conversation store may hold chats from an older demo session).
  return isLockScreenEnabled();
}

// v0.42 Onboarding Refresh (v1.md §2.8). Gates the registry flow, checklist, whatsnew and the second-profile sheet.
// M1 fixes are unflagged. On by default since M9 (2026-12-26); localStorage `onboarding.v2 = "false"`
// turns it off for debugging.
const ONBOARDING_V2_FLAG_KEY = "onboarding.v2";
const ONBOARDING_V2_DEFAULT = true;
let onboardingV2FlagOverride: boolean | null = null;

export function isOnboardingV2Enabled(): boolean {
  if (onboardingV2FlagOverride !== null) return onboardingV2FlagOverride;
  try {
    if (typeof window !== "undefined") {
      const raw = window.localStorage.getItem(ONBOARDING_V2_FLAG_KEY);
      if (raw === "true" || raw === "1") return true;
      if (raw === "false" || raw === "0") return false;
    }
  } catch {
    // Ignore storage access errors
  }
  return ONBOARDING_V2_DEFAULT;
}

export function setOnboardingV2Enabled(enabled: boolean): void {
  onboardingV2FlagOverride = Boolean(enabled);
  try {
    if (typeof window !== "undefined") {
      window.localStorage.setItem(ONBOARDING_V2_FLAG_KEY, enabled ? "true" : "false");
    }
  } catch {
    // Ignore storage access errors
  }
}

/** v0.42 `ob.checklist`: a real-use signal (e.g. "history", "command_bar", "voice"); src/onboarding_v2.ts listens. */
export const ONBOARDING_CHECKLIST_EVENT = "satz:onboarding-checklist";

export function signalOnboardingChecklist(item: string): void {
  try {
    if (typeof window !== "undefined") {
      window.dispatchEvent(new CustomEvent(ONBOARDING_CHECKLIST_EVENT, { detail: { item } }));
    }
  } catch {
    // Ignore event dispatch errors
  }
}

/**
 * v0.42 invariant "no network the user did not start during onboarding": set while a v2 profile creation and its
 * per-profile flow run; the first automatic news warm-up waits until the flow closes.
 */
let onboardingNetworkHold = false;

export function setOnboardingNetworkHold(hold: boolean): void {
  onboardingNetworkHold = Boolean(hold);
}

export function isOnboardingNetworkHold(): boolean {
  return onboardingNetworkHold;
}

/** v0.42 install-wide onboarding state (`localStorage["satz.ui.onboarding"]`, v1.md §2.6). Never holds a PIN or a name. */
export const ONBOARDING_INSTALL_KEY = "satz.ui.onboarding";
export const ONBOARDING_SCHEMA_VERSION = 2;

export interface OnboardingInstallState {
  version: number;
  language_done: boolean;
}

export function getOnboardingInstallState(): OnboardingInstallState {
  try {
    const raw = window.localStorage.getItem(ONBOARDING_INSTALL_KEY);
    if (raw) {
      const parsed = JSON.parse(raw) as Partial<OnboardingInstallState>;
      return {
        version: Number(parsed.version) || ONBOARDING_SCHEMA_VERSION,
        language_done: Boolean(parsed.language_done),
      };
    }
  } catch {
    // Ignore storage / parse errors
  }
  return { version: ONBOARDING_SCHEMA_VERSION, language_done: false };
}

export function setOnboardingInstallState(patch: Partial<OnboardingInstallState>): void {
  const next = { ...getOnboardingInstallState(), ...patch, version: ONBOARDING_SCHEMA_VERSION };
  try {
    window.localStorage.setItem(
      ONBOARDING_INSTALL_KEY,
      JSON.stringify({ version: next.version, language_done: Boolean(next.language_done) })
    );
  } catch {
    // Ignore storage access errors
  }
}

export function isNotifDndCurrentlyActive(settings?: NotificationSettings | null): boolean {
  const s = settings ?? state.notifSettings;
  if (!s) return false;
  if (s.dnd_enabled) {
    if (s.dnd_until) {
      const untilMs = Date.parse(s.dnd_until);
      if (Number.isFinite(untilMs) && Date.now() < untilMs) return true;
    } else {
      return true;
    }
  }
  if (s.dnd_schedule_enabled) {
    const parseHm = (raw: string): number | null => {
      const parts = raw.trim().split(":");
      if (parts.length !== 2) return null;
      const hh = Number(parts[0]);
      const mm = Number(parts[1]);
      if (!Number.isInteger(hh) || !Number.isInteger(mm) || hh < 0 || hh > 23 || mm < 0 || mm > 59) {
        return null;
      }
      return hh * 60 + mm;
    };
    const start = parseHm(s.dnd_schedule_start);
    const end = parseHm(s.dnd_schedule_end);
    if (start !== null && end !== null) {
      const now = new Date();
      const mins = now.getHours() * 60 + now.getMinutes();
      if (start < end) return mins >= start && mins < end;
      if (start > end) return mins >= start || mins < end;
    }
  }
  return false;
}

export type RailAccordionKey = "pinned" | "conversations" | "sources" | "archived";

const RAIL_ACCORDION_KEY = "satz.ui.railAccordion";
const AGENT_FOLDED_KEY = "satz.ui.agentFolded";
const TAB_AGENT_FOLDED_KEY = "satz.ui.tabAgentFolded";
const RAIL_WIDTH_KEY = "satz.ui.railWidth";
const AGENT_WIDTH_KEY = "satz.ui.agentWidth";
const ONBOARDING_TOUR_DONE_KEY = "satz.ui.onboardingTourDone";

export const DEFAULT_RAIL_WIDTH_PX = 232;
export const DEFAULT_AGENT_WIDTH_PX = 318;
export const MIN_RAIL_WIDTH_PX = 180;
export const MAX_RAIL_WIDTH_PX = 480;
export const MIN_AGENT_WIDTH_PX = 240;
export const MAX_AGENT_WIDTH_PX = 760;
const MIN_CENTER_PANE_WIDTH_PX = 340;
const AUTO_UPDATE_CHECK_KEY = "satz.app.autoCheckUpdates";
const AUTO_UPDATE_DOWNLOAD_KEY = "satz.app.autoDownloadUpdates";

export function getAutoUpdateCheckPref(): boolean {
  try {
    return window.localStorage.getItem(AUTO_UPDATE_CHECK_KEY) !== "0";
  } catch {
    return true;
  }
}

export function setAutoUpdateCheckPref(enabled: boolean): void {
  try {
    window.localStorage.setItem(AUTO_UPDATE_CHECK_KEY, enabled ? "1" : "0");
  } catch {
    // Ignore storage access errors
  }
}

export function getAutoUpdateDownloadPref(): boolean {
  try {
    return window.localStorage.getItem(AUTO_UPDATE_DOWNLOAD_KEY) !== "0";
  } catch {
    return true;
  }
}

export function setAutoUpdateDownloadPref(enabled: boolean): void {
  try {
    window.localStorage.setItem(AUTO_UPDATE_DOWNLOAD_KEY, enabled ? "1" : "0");
  } catch {
    // Ignore storage access errors
  }
}

export type OnboardingStep = "welcome" | "models" | "flow" | null;

/** v0.42 registry flow position (flag `onboarding.v2`). `mode` "full" = first run, "sheet" = second profile, "whatsnew" = New to set up. */
export interface OnboardingFlowState {
  mode: "full" | "sheet" | "whatsnew";
  stepIds: string[];
  index: number;
  profileId: string | null;
  completed: string[];
  skipped: string[];
  stepShownAt: number;
}
export type OnboardingMode = "create" | "upload" | "demo";
export type OnboardingModelTab = "cloud" | "local";

export function getOnboardingTourDonePref(): boolean {
  try {
    return window.localStorage.getItem(ONBOARDING_TOUR_DONE_KEY) === "1";
  } catch {
    return false;
  }
}

export function setOnboardingTourDonePref(done: boolean): void {
  try {
    if (done) {
      window.localStorage.setItem(ONBOARDING_TOUR_DONE_KEY, "1");
    } else {
      window.localStorage.removeItem(ONBOARDING_TOUR_DONE_KEY);
    }
  } catch {
    // Ignore storage access errors
  }
}

const DEFAULT_RAIL_ACCORDION: Record<RailAccordionKey, boolean> = {
  pinned: true,
  conversations: true,
  sources: true,
  archived: false,
};

export function getRailAccordionPref(): Record<RailAccordionKey, boolean> {
  try {
    const raw = window.localStorage.getItem(RAIL_ACCORDION_KEY);
    if (raw) {
      const parsed = JSON.parse(raw) as Partial<Record<RailAccordionKey, boolean>>;
      return {
        pinned: parsed.pinned ?? DEFAULT_RAIL_ACCORDION.pinned,
        conversations: parsed.conversations ?? DEFAULT_RAIL_ACCORDION.conversations,
        sources: parsed.sources ?? DEFAULT_RAIL_ACCORDION.sources,
        archived: parsed.archived ?? DEFAULT_RAIL_ACCORDION.archived,
      };
    }
  } catch {
    // Ignore storage access errors
  }
  return { ...DEFAULT_RAIL_ACCORDION };
}

export function setRailAccordionPref(acc: Record<RailAccordionKey, boolean>): void {
  try {
    window.localStorage.setItem(RAIL_ACCORDION_KEY, JSON.stringify(acc));
  } catch {
    // Ignore storage access errors
  }
}

export function getUiAgentFoldedPref(): boolean {
  try {
    return window.localStorage.getItem(AGENT_FOLDED_KEY) === "1";
  } catch {
    return false;
  }
}

export function setUiAgentFoldedPref(folded: boolean): void {
  try {
    window.localStorage.setItem(AGENT_FOLDED_KEY, folded ? "1" : "0");
  } catch {
    // Ignore storage access errors
  }
}

export function getUiTabAgentFoldedPref(): boolean {
  try {
    const raw = window.localStorage.getItem(TAB_AGENT_FOLDED_KEY);
    if (raw === "0" || raw === "1") return raw === "1";
  } catch {
    // Ignore storage access errors
  }
  return true;
}

export function setUiTabAgentFoldedPref(folded: boolean): void {
  try {
    window.localStorage.setItem(TAB_AGENT_FOLDED_KEY, folded ? "1" : "0");
  } catch {
    // Ignore storage access errors
  }
}

export type SidebarPanelKind = "rail" | "agent";

export function clampSidebarWidth(
  kind: SidebarPanelKind,
  requestedPx: number,
  viewportWidth?: number,
  otherSidebarPx?: number
): number {
  const minW = kind === "rail" ? MIN_RAIL_WIDTH_PX : MIN_AGENT_WIDTH_PX;
  const hardMaxW = kind === "rail" ? MAX_RAIL_WIDTH_PX : MAX_AGENT_WIDTH_PX;
  const fallbackW = kind === "rail" ? DEFAULT_RAIL_WIDTH_PX : DEFAULT_AGENT_WIDTH_PX;
  const base = Number.isFinite(requestedPx) ? Math.round(requestedPx) : fallbackW;
  let maxW = hardMaxW;
  if (typeof viewportWidth === "number" && Number.isFinite(viewportWidth) && viewportWidth > 0) {
    const reserveOther =
      typeof otherSidebarPx === "number" && Number.isFinite(otherSidebarPx)
        ? Math.max(0, otherSidebarPx)
        : kind === "rail"
          ? DEFAULT_AGENT_WIDTH_PX
          : DEFAULT_RAIL_WIDTH_PX;
    maxW = Math.min(hardMaxW, Math.max(minW, Math.floor(viewportWidth - reserveOther - MIN_CENTER_PANE_WIDTH_PX)));
  }
  return Math.max(minW, Math.min(maxW, base));
}

function readStoredSidebarWidth(kind: SidebarPanelKind): number {
  const key = kind === "rail" ? RAIL_WIDTH_KEY : AGENT_WIDTH_KEY;
  const fallback = kind === "rail" ? DEFAULT_RAIL_WIDTH_PX : DEFAULT_AGENT_WIDTH_PX;
  try {
    const raw = window.localStorage.getItem(key);
    if (!raw) return fallback;
    const parsed = Number(raw);
    return Number.isFinite(parsed) && parsed > 0 ? parsed : fallback;
  } catch {
    return fallback;
  }
}

export function getUiSidebarWidthPref(kind: SidebarPanelKind): number {
  const vw = typeof window !== "undefined" ? window.innerWidth : undefined;
  const folded = getUiAgentFoldedPref();
  const otherRaw =
    kind === "rail"
      ? folded
        ? 0
        : readStoredSidebarWidth("agent")
      : readStoredSidebarWidth("rail");
  return clampSidebarWidth(kind, readStoredSidebarWidth(kind), vw, otherRaw);
}

export function applyUiSidebarWidths(agentFolded?: boolean): { railW: number; agentW: number } {
  const folded = agentFolded ?? getUiAgentFoldedPref();
  const vw = typeof window !== "undefined" ? window.innerWidth : undefined;
  const rawRail = readStoredSidebarWidth("rail");
  const rawAgent = readStoredSidebarWidth("agent");
  const railW = clampSidebarWidth("rail", rawRail, vw, folded ? 0 : rawAgent);
  const agentW = clampSidebarWidth("agent", rawAgent, vw, railW);
  if (typeof document !== "undefined") {
    const rootStyle = document.documentElement.style;
    rootStyle.setProperty("--rail-w", `${railW}px`);
    rootStyle.setProperty("--agent-w", `${agentW}px`);
  }
  return { railW, agentW };
}

export function setUiSidebarWidthPref(kind: SidebarPanelKind, widthPx: number): number {
  const folded = getUiAgentFoldedPref();
  const vw = typeof window !== "undefined" ? window.innerWidth : undefined;
  const otherW =
    kind === "rail"
      ? folded
        ? 0
        : getUiSidebarWidthPref("agent")
      : getUiSidebarWidthPref("rail");
  const clamped = clampSidebarWidth(kind, widthPx, vw, otherW);
  try {
    window.localStorage.setItem(kind === "rail" ? RAIL_WIDTH_KEY : AGENT_WIDTH_KEY, String(clamped));
  } catch {
    // Ignore storage access errors
  }
  applyUiSidebarWidths();
  return clamped;
}

export function getResolvedTheme(): "light" | "dark" {
  const pref = getUiThemePref();
  if (pref === "light" || pref === "dark") return pref;
  if (
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    window.matchMedia("(prefers-color-scheme: dark)").matches
  ) {
    return "dark";
  }
  return "light";
}

export function applyUiPreferences(): void {
  if (typeof document === "undefined") return;
  const root = document.documentElement;
  const theme = getUiThemePref();
  const layout = getUiLayoutPref();
  if (theme === "light" || theme === "dark") {
    root.setAttribute("data-theme", theme);
  } else {
    root.removeAttribute("data-theme");
  }
  root.setAttribute("data-layout", layout);
  applyUiLocalePreferences();
  applyUiSidebarWidths();
}

const FAVICONS_STORAGE_KEY = "satz.siteFavicons";

function loadStoredSiteFavicons(): Record<string, string> {
  try {
    if (typeof window === "undefined") return {};
    const raw = window.localStorage.getItem(FAVICONS_STORAGE_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw) as Record<string, unknown>;
    if (!parsed || typeof parsed !== "object") return {};
    const clean: Record<string, string> = {};
    for (const [k, v] of Object.entries(parsed)) {
      if (
        typeof v === "string" &&
        (v.startsWith("data:image/") ||
          v.startsWith("https://") ||
          v.startsWith("http://"))
      ) {
        clean[k] = v;
      }
    }
    return clean;
  } catch {
    return {};
  }
}

function persistStoredSiteFavicons(map: Record<string, string>): void {
  try {
    if (typeof window === "undefined") return;
    const entries = Object.entries(map);
    const trimmed =
      entries.length > 200 ? entries.slice(entries.length - 200) : entries;
    window.localStorage.setItem(
      FAVICONS_STORAGE_KEY,
      JSON.stringify(Object.fromEntries(trimmed))
    );
  } catch {
    // Ignore storage quota or access errors
  }
}

export const IS_MAC =
  typeof navigator !== "undefined" &&
  (/Mac|iPod|iPhone|iPad/i.test(navigator.platform) ||
    /Macintosh|Mac OS/i.test(navigator.userAgent));

export const MOD_LABEL = IS_MAC ? "cmd" : "ctrl";

export interface AppState {
  conversations: Conversation[];
  bookmarks: BookmarkItem[];
  activeDetail: ConversationDetail | null;
  activeTabId: string; // "chat" or tab.id
  openingTabUntil: Record<string, { startedAt: number; expiresAt: number }>;
  compareTabIds: string[];
  compareMode: boolean;
  agentRailOpen: boolean;
  showArchived: boolean;
  railAccordion: Record<RailAccordionKey, boolean>;
  telemetryOpen: boolean;
  profileMenuOpen: boolean;
  composerModelMenuOpen: boolean;
  commandModelMenuOpen: "start" | "overlay" | null;
  composerContextExpanded: boolean;
  showKnowledgeView: boolean;
  showBrainView: boolean;
  commandBarOpen: boolean;
  commandBarInput: string;
  commandBarSelectedIdx: number;
  /** v0.41 M5: address dropdown open; hides the native tab webview (D4). */
  addressSuggestOpen: boolean;
  /** v0.41 M6: History view layer open; hides the native tab webview. */
  historyViewOpen: boolean;
  /** v0.41: per-profile history settings from `GET /history/settings` (null until loaded or while locked). */
  historySettings: HistorySettings | null;
  brainSearchQuery: string;
  brainSearchResults: BrainSearchResponse | null;
  highlightedBrainSlug: string | null;
  railFilter: string;
  railConvFilter: "all" | "alerts" | "pinned";
  openMenuConvId: string | null;
  openMenuBookmarkId: string | null;
  renamingConvId: string | null;
  renamingBookmarkId: string | null;
  selectedModel: LocalModelId;
  userOverrodeModelInSession: boolean;
  webSearchEnabled: boolean;
  mailContextEnabled: boolean;
  drivesContextEnabled: boolean;
  streamsByConv: Record<string, ConvStreamState>;
  lastPromptByConv: Record<string, string>;
  lastEffortByConv: Record<string, EffortLevel>;
  lastImagesByConv: Record<string, ChatImageAttachment[]>;
  pendingChatImagesByConv: Record<string, ChatImageAttachment[]>;
  pendingStagedFilesByConv: Record<string, StagedSettingsFile[]>;
  messageUiCards: Record<string, SettingsUiCard[]>;
  messageArtifacts: Record<string, import("./chat_artifacts/types").ChatArtifact[]>;
  pendingSettingsCardIds: Record<string, boolean>;
  settingsActiveLane: SettingsLane;
  chatImagePreview: ChatImageAttachment | null;
  chatImageNotice: string;
  sidecar: SidecarHealth;
  doctorRoles: DoctorRoleEntry[];
  digestItems: DigestEntry[];
  digestSections: FeedV2Sections | null;
  digestNextCursor: number | null;
  digestLoadingMore: boolean;
  digestHiddenIds: Record<string, boolean>;
  digestDoneIds: Record<string, boolean>;
  feedLearning: boolean;
  feedBriefCollapsed: boolean;
  feedMenuOpenId: string | null;
  feedWhyOpenId: string | null;
  digestRevision: string | null;
  digestUpdatedAt: number;
  digestRefreshing: boolean;
  knowledge: KnowledgeSummary;
  bookmarkTooltipNotice: string;
  profileStatusMessage: string;
  tabHasPasswordField: Record<string, boolean>;
  tabCanFillLogin: Record<string, boolean>;
  tabLoginMatches: Record<string, PasswordMatchResult>;
  loginChooserOpen: boolean;
  loginChooserTabId: string | null;
  pendingPasswords: PendingLoginItem[];
  pendingPasswordChoiceById: Record<string, string>;
  passwordsList: LoginEntryMetadata[];
  passwordsNeverSave: string[];
  passwordsQuery: string;
  passwordsSort: "recent" | "alpha" | "most_used";
  passwordsSelectedId: string | null;
  passwordsMode: "view" | "edit" | "add" | "import" | "export" | "never_save";
  passwordsReauthUntilMs: number;
  passwordsReauthPromptFor: null | {
    action: "reveal" | "copy" | "export";
    loginId?: string;
    pinError?: string;
  };
  passwordsRevealedById: Record<
    string,
    { password: string; history: Array<{ password: string; changed_at: number }> }
  >;
  passwordsCopyCountdown: {
    loginId: string;
    field: "username" | "password";
    remainingSecs: number;
  } | null;
  passwordsImportPreview: PasswordImportPreview | null;
  passwordsImportConflictPolicy: "skip" | "overwrite" | "keep_both";
  passwordsImportShred: boolean;
  passwordsGenDraft: {
    password: string;
    mode: "random" | "passphrase";
    length: number;
    wordCount: number;
    digits: boolean;
    symbols: boolean;
    avoidAmbiguous: boolean;
    score: number;
    label: string;
    entropyBits: number;
  } | null;
  passwordsStatusMsg: string;
  passwordsDeleteConfirmId: string | null;
  siteFavicons: Record<string, string>;
  failedFaviconSrcs: Record<string, true>;
  messageProposals: Record<string, BrainProposalItem[]>;
  messageFindings: Record<string, FindingItem[]>;
  messageBrainSources: Record<string, BrainCitationItem[]>;
  messageCitedSources: Record<string, CitedSourcePreview[]>;
  urlPreviews: Record<string, CitedSourcePreview>;
  chatLastRenderedConvId: string | null;
  chatPinToBottom: boolean;
  expandedDebugMessages: Record<string, boolean>;
  revealedPasswords: Record<string, string>;
  sourceStats: Record<string, SourceStatEntry>;
  showErrorLog: boolean;
  uiErrors: SidecarErrorEntry[];
  mailAccounts: MailAccountItem[];
  mailPresets: MailPreset[];
  mailActiveAccountId: string | null;
  mailCounts: MailLaneCounts;
  mailInboxRows: Array<Record<string, unknown>>;
  mailActiveLane: "inbox" | "pings" | "orders" | "promos";
  mailLaneRows: Array<Record<string, unknown>>;
  mailLaneGroups: Array<Record<string, unknown>>;
  mailSelectedRowIdx: number;
  mailStatusMessage: string;
  mailSyncing: boolean;
  mailSyncingAccountId: string | null;
  mailSearchQuery: string;
  mailSearchRows: Array<Record<string, unknown>> | null;
  mailMessageDetails: Record<string, Record<string, unknown>>;
  mailMessageHtml: Record<
    string,
    {
      html: string;
      csp: string;
      translated_html?: string;
      translation_source_lang?: string;
      translation_target_lang?: string;
    }
  >;
  mailMessageShowOriginal: Record<string, boolean>;
  mailTriageOverview: string;
  mailTriageSources: Array<{
    id: string;
    url: string;
    title: string;
    domain: string;
    is_open_tab: boolean;
  }>;
  siteTabPromoCodes: Record<string, Array<Record<string, unknown>>>;
  openCodesPopoverTabId: string | null;
  openMsgMoreId: string | null;
  mailEvalOpen: boolean;
  mailEvalItems: Array<Record<string, unknown>>;
  mailEvalIdx: number;
  mailEvalReport: Record<string, unknown> | null;
  mailClassifierInfo: {
    model_version: string;
    training_labels: number;
    target_labels: number;
    corrections_count: number;
    status_text: string;
  };
  mailOnboardingCandidates: Array<Record<string, unknown>>;
  mailOnboardingOpen: boolean;
  mailContactsOpen: boolean;
  mailContactsTab: "active" | "pinned" | "suggested" | "cleanup";
  mailContactsQuery: string;
  mailContactsItems: MailContact[];
  mailContactsCounts: {
    active: number;
    pinned: number;
    suggested: number;
    hidden: number;
  };
  mailContactsCleanup: ContactsCleanupReport | null;
  mailContactsSelectedId: string | null;
  mailContactsAddingNew: boolean;
  mailContactsByEmail: Record<string, MailContact>;
  mailContactsNotice: string;
  mailComposeDrafts: Record<string, MailComposeDraft>;
  mailComposeModalOpen: boolean;
  mailComposeModalDraft: MailComposeDraft | null;
  inlineChatDrafts: Record<string, MailComposeDraft>;
  conversationTasks: Record<string, AgentTaskCard[]>;
  pendingTaskIds: Record<string, boolean>;
  watches: WatchItem[];
  watchBadgeConvIds: string[];
  audibleTabIds: string[];
  audibleConvIds: string[];
  watchStatusNotice: string;
  messageEmailCards: Record<string, ChatEmailCard[]>;
  messageResultShape: Record<string, ChatResultShape>;
  expandedChatEmails: Record<string, boolean>;
  expandedRefEmailLists: Record<string, boolean>;
  expandedMailSummaryCards: Record<string, boolean>;
  expandedNewsStoryLists: Record<string, boolean>;
  expandedReadSourcesByMsg: Record<string, boolean>;
  privateOriginWebEnabled: Record<string, boolean>;
  expandedMailQuotes: Record<string, boolean>;
  expandedSummaryHiddenPromos: Record<string, boolean>;
  expandedSummaryWhy: Record<string, boolean>;
  previewedAttachments: Record<
    string,
    {
      filename: string;
      mime: string;
      data_url: string;
      text_preview?: string;
      preview_allowed?: boolean;
      size: number;
    }
  >;
  mediaPermissionRequestsByTab: Record<
    string,
    {
      request_id: string;
      tab_id: string;
      origin: string;
      kind: "camera" | "microphone" | "camera_microphone" | "clipboard_read";
    }
  >;
  settingsAccordionOpen: Record<string, boolean>;
  googleOAuthStatus: GoogleOAuthStatus | null;
  googleOAuthSessionId: string | null;
  googleOAuthMessage: string;
  modelConfig: ModelManagementConfig | null;
  modelConfigStatusMsg: string;
  hfSearchQuery: string;
  hfSearchResults: HfRepoSearchEntry[];
  hfInspectResult: {
    repo_id: string;
    gated?: boolean;
    total_bytes?: number;
    file_count?: number;
    error?: string;
  } | null;
  hfDownloads: HfDownloadJob[];
  hfRepoDraft: string;
  localModelSlotDraft: string;
  localModelPathDraft: string;
  appUpdateStatus: {
    currentVersion: string;
    checking: boolean;
    downloading: boolean;
    installing: boolean;
    availableVersion: string | null;
    downloadedVersion: string | null;
    notes: string;
    progressPct: number;
    lastCheckedAt: number | null;
    message: string;
    error: string;
  };
  providerRegistry: ProviderRegistryState | null;
  providerStatusMsg: string;
  providerFilterGroup: "all" | "search" | "maps" | "commerce" | "custom";
  providerExpandedCategoryId: string;
  providerCredOpenId: string;
  providerInferredDraft: Record<
    string,
    {
      display_name: string;
      domains: string[];
      url_template: string;
      mode: "search_api" | "web_account";
      api_driver: string;
      vault_service: string;
      auth_status: string;
      masked_auth_label: string;
      auth_ready: boolean;
    }
  >;
  profilePromptOpen: boolean;
  profilePromptDismissed: boolean;
  lock: LockState;
  lockSettings: ProfileAutolockConfig;
  personalizationSettings: import("./types").ProfilePersonalizationSettings;
  personalizationResetConfirmOpen: boolean;
  personalizationBusy: boolean;
  settingsScrollTarget: string | null;
  onboardingStep: OnboardingStep;
  onboardingMode: OnboardingMode;
  onboardingModelTab: OnboardingModelTab;
  onboardingCloudProviderId: string;
  onboardingLocalRepoId: string;
  onboardingValidationMsg: string;
  onboardingTourStep: number | null;
  onboardingFlow: OnboardingFlowState | null;
  profileOnboarding: import("./types").ProfileOnboardingRecord | null;
  profileUnlocking: boolean;
  profileUnlockLabel: string;
  profileImportDraft: {
    filename: string;
    bundleB64: string;
    sizeBytes: number;
    needLocalPin?: boolean;
  } | null;
  profileExportBusyId: string | null;
  postUnlockLoading: boolean;
  postUnlockLabel: string;
  postUnlockTitle: string;
  unlockSteps: UnlockProgressStep[];
  /** v0.45: bumped when a lock starts; a running unlock run (or its shell chip tail) with an older value is dead. */
  unlockRunGen: number;
  newsActiveLane: NewsLane;
  newsStories: NewsStoryCluster[];
  newsFollowedStories: NewsFollowedStory[];
  newsPerspectivesStories: NewsStoryCluster[];
  newsPerspectivesDetail: ConversationDetail | null;
  newsPerspectivesStream: ConvStreamState | null;
  newsSettingsManualAcc: { topics: boolean; sources: boolean };
  newsSelectedClusterId: string | null;
  newsPerspectiveMatrix: NewsPerspectiveMatrix | null;
  newsSources: NewsSourceEntry[];
  newsCategories: NewsCategoryEntry[];
  newsSourcesAsOf: string;
  newsSourcesFilterQuery: string;
  newsSourcesFilterCategory: string;
  newsSourcesFilterBand: string;
  newsSourcesConflictedOnly: boolean;
  newsSourcesRssOnly: boolean;
  newsSourcesEligibleOnly: boolean;
  newsTopics: NewsTopicItem[];
  newsPendingTopicKeys: Record<string, boolean>;
  newsPendingFeedKeys: Record<string, boolean>;
  newsPendingTrustDomains: Record<string, boolean>;
  newsExploreMode: boolean;
  newsLoading: boolean;
  newsStatusMessage: string;
  newsExpandedClusterIds: Set<string>;
  newsExpandedStoryIds: Set<string>;
  newsClusterArticles: Record<
    string,
    {
      loading: boolean;
      error?: string;
      article?: import("./news_article").ArticleDoc;
      cached?: boolean;
      stale?: boolean;
    }
  >;
  newsFollowedArticles: Record<
    string,
    {
      loading: boolean;
      error?: string;
      article?: import("./news_article").ArticleDoc;
      cached?: boolean;
      stale?: boolean;
    }
  >;
  newsClusterShowArticle: Record<string, boolean>;
  newsArticleViewMode: Record<string, "article" | "timeline">;
  newsSourcesExpanded: Record<string, boolean>;
  newsExpandedSourceIds: Record<string, Set<string>>;
  newsPerspectivesOpenKey: string | null;
  newsPerspectivesCache: Record<
    string,
    {
      loading?: boolean;
      status?: string;
      error?: string;
      data?: import("./types").StoryPerspectivesV2;
    }
  >;
  newsStoryShowOriginal: Record<string, boolean>;
  newsStoryMenuId: string | null;
  newsStoriesFilterQuery: string;
  contentTranslationConfig: ContentTranslationConfig | null;
  contentTranslationStatusMsg: string;
  tabTranslationState: Record<string, TabTranslationState>;
  messageAnswerMeta: Record<string, AnswerMeta>;
  messageCloudDisclosures: Record<string, import("./types").CloudPrivateDisclosure>;
  messageSearchRewrites: Record<string, import("./types").SearchRewriteEntry[]>;
  messageSearchBackends: Record<string, string[]>;
  messageRoutingSuggestions: Record<string, RoutingSuggestionItem[]>;
  expandedExplainMessages: Record<string, boolean>;
  expandedInDepthMessages: Record<string, boolean>;
  routingPolicy: RoutingPolicySummary | null;
  routingNotice: string;
  savedEvalByMsgId: Record<string, string>;
  evalSuiteRun: EvalSuiteRunSummary | null;
  evalRunning: boolean;
  evalStatusMsg: string;
  redteamAuditSummary: string;
  telemetrySummary: TelemetrySummaryResponse | null;
  evalLogsSummary: EvalLogsSummaryResponse | null;
  telemetryStatusMsg: string;
  telemetryBusy: boolean;
  telemetryEndpointDraft: string;
  telemetryEnabledDraft: boolean | null;
  feedbackModalOpen: boolean;
  feedbackDraft: FeedbackDraftState;
  i18nStatus: I18nStatusResponse | null;
  i18nTranslating: boolean;
  i18nTranslatingLang: string;
  i18nTranslateCompleted: number;
  i18nTranslateTotal: number;
  i18nStatusMsg: string;
  i18nCustomEditorOpen: boolean;
  i18nOverrideFilter: string;
  drivesStatus: DrivesStatusResponse | null;
  drivesFolderKey: string;
  drivesParentKey: string | null;
  drivesBreadcrumbs: DriveBreadcrumb[];
  drivesItems: DriveItem[];
  drivesProviderFilter: DriveProviderFilter;
  drivesFileTypeFilter: DriveFileTypeFilter;
  drivesOwnerFilter: string;
  drivesSearchQuery: string;
  drivesScope: "folder" | "search" | "filtered" | "locked";
  drivesFacets: {
    providers: Array<{ id: string; count: number }>;
    file_types: Record<string, number>;
    owners: DriveOwnerFacet[];
  };
  drivesCreateTargets: DriveCreateTarget[];
  drivesCreateMenuOpen: boolean;
  drivesAccountsOpen: boolean;
  drivesNavStack: DriveNavSnapshot[];
  drivesLoading: boolean;
  drivesSyncing: boolean;
  drivesStatusMessage: string;
  recPopoverOpen: boolean;
  audioRecording: AudioRecordingSession | null;
  audioMicRms: number;
  audioSystemRms: number;
  audioVoiceTarget: {
    target: "chat" | "command_start" | "command_overlay";
    sessionId: string;
    partialText: string;
  } | null;
  whisperPromptModalOpen: boolean;
  whisperStatus: AudioStatusResponse | null;
  notesTotalCount: number;
  notesFilterMode: NoteFilterMode;
  notesSearchQuery: string;
  notesList: NoteSummary[];
  notesCounts: {
    all: number;
    meeting: number;
    thought: number;
    manual: number;
    pinned: number;
  };
  notesSelectedId: string | null;
  notesActiveDetail: NoteDetail | null;
  notesLoading: boolean;
  notesSaving: boolean;
  notesSummarizing: boolean;
  notesSaveStatus: string;
  notesDeleteConfirmId: string | null;
  notesKindFilter: "all" | NoteKind | "pinned";
  notesTagFilter: string;
  notesTypeFilter: "all" | "note" | "link" | "capture" | "asset" | "transcript" | "tag" | "brain";
  notesSearchHits: NoteSearchHit[];
  notesSearchTypeCounts: Record<string, number>;
  notesAvailableTags: Array<{ tag: string; count: number }>;
  notesBulkSelectedIds: string[];
  notesBulkMode: boolean;
  notesUndoDeleteIds: string[];
  notesUndoExpiresAt: number;
  notesInsertBarOpen: boolean;
  notesInsertMode: "" | "link" | "assist" | "table" | "tag";
  notesRecMenuOpen: boolean;
  notesShareMenuOpen: boolean;
  notesExportConfirm: {
    action: "save-md" | "save-zip" | "copy-md" | "native-share";
    noteId: string;
    privateFlag: boolean;
    reasons: string;
    anchor?: { x: number; y: number; w: number; h: number };
  } | null;
  notesCmdSelectedIdx: number;
  notesAskResult: NoteAssistResult | null;
  notesCloudPreview: (NoteAssistPreview & {
    pending_payload?: {
      action: string;
      note_id?: string;
      prompt?: string;
      model_id?: string;
      style?: string;
      target_lang?: string;
      insert_block?: boolean;
      is_ask?: boolean;
    };
  }) | null;
  notesVersions: NoteVersionItem[];
  notesHistoryOpen: boolean;
  notesTranscriptOpen: boolean;
  notesBrainOpen: boolean;
  notesExternalEditBanner: string;
  notesPhonePane: "library" | "editor";
  notesBrainConnections: {
    backlinks: Array<{ note_id: string; slug: string; title: string; anchor: string; kind: string }>;
    related: Array<{ note_id: string; slug: string; title: string; kind: string; score: number }>;
    suppressed?: string;
  } | null;
  notifUnreadCount: number;
  notifBanners: Array<{
    item: NotificationItem;
    remainingMs: number;
    paused: boolean;
    lastTickMs: number;
    closedNotice?: boolean;
  }>;
  notifFeedOpen: boolean;
  notifFeedItems: NotificationItem[];
  notifFeedCursor: string | null;
  notifFeedHasMore: boolean;
  notifFeedLoading: boolean;
  notifFeedFilter: "all" | "unread";
  notifFeedMenuOpen: boolean;
  notifUndoRemove: {
    item: NotificationItem;
    expiresAtMs: number;
  } | null;
  notifSettings: NotificationSettings | null;
  notifSitePermissions: SitePermissionItem[];
  notifBadgeConvIds: string[];
  notifPermQueue: PendingNotificationPermRequest[];
  notifSessionDismissedOrigins: Record<string, boolean>;
  notifQuietBlockedByTab: Record<string, string>;
  tabNotifPermByTab: Record<string, { origin: string; state: SitePermissionState }>;
  siteNotifMenuOpenTabId: string | null;
  notifOsHintReason: string | null;
}

export const state: AppState = {
  conversations: [],
  bookmarks: [],
  activeDetail: null,
  activeTabId: "chat",
  openingTabUntil: {},
  compareTabIds: [],
  compareMode: false,
  agentRailOpen: !getUiAgentFoldedPref(),
  showArchived: getRailAccordionPref().archived,
  railAccordion: getRailAccordionPref(),
  telemetryOpen: false,
  profileMenuOpen: false,
  composerModelMenuOpen: false,
  commandModelMenuOpen: null,
  composerContextExpanded: false,
  showKnowledgeView: false,
  showBrainView: false,
  commandBarOpen: false,
  commandBarInput: "",
  commandBarSelectedIdx: 0,
  addressSuggestOpen: false,
  historyViewOpen: false,
  historySettings: null,
  brainSearchQuery: "",
  brainSearchResults: null,
  highlightedBrainSlug: null,
  railFilter: "",
  railConvFilter: "all",
  openMenuConvId: null,
  openMenuBookmarkId: null,
  renamingConvId: null,
  renamingBookmarkId: null,
  selectedModel: "planck3 (web)",
  userOverrodeModelInSession: false,
  webSearchEnabled: true,
  mailContextEnabled: false,
  drivesContextEnabled: false,
  streamsByConv: {},
  lastPromptByConv: {},
  lastEffortByConv: {},
  lastImagesByConv: {},
  pendingChatImagesByConv: {},
  pendingStagedFilesByConv: {},
  messageUiCards: {},
  messageArtifacts: {},
  pendingSettingsCardIds: {},
  settingsActiveLane: "profiles",
  chatImagePreview: null,
  chatImageNotice: "",
  siteFavicons: loadStoredSiteFavicons(),
  failedFaviconSrcs: {},
  sidecar: {
    online: false,
    models: [
      { id: "gemma-4-e4b", state: "not_loaded" },
      { id: "planck3 (web)", state: "not_loaded" },
      { id: "hertz (reader)", state: "not_loaded" },
      { id: "planck (reader)", state: "not_loaded" },
    ],
    ingest_queue_len: 0,
    pause_learning: false,
    errors: [],
  },
  doctorRoles: [],
  digestItems: [],
  digestSections: null,
  digestNextCursor: null,
  digestLoadingMore: false,
  digestHiddenIds: {},
  digestDoneIds: {},
  feedLearning: false,
  feedBriefCollapsed: false,
  feedMenuOpenId: null,
  feedWhyOpenId: null,
  digestRevision: null,
  digestUpdatedAt: 0,
  digestRefreshing: false,
  knowledge: {
    pause_learning: false,
    queue_len: 0,
    top_domains: [],
    top_topics: [],
    passages: [],
  },
  bookmarkTooltipNotice: "",
  profileStatusMessage: "",
  profilePromptOpen: false,
  profilePromptDismissed: false,
  lock: createInitialLockState(),
  lockSettings: {
    autolock_minutes: 30,
    lock_on_sleep: true,
    keep_unlocked_media: true,
  },
  personalizationSettings: {
    learn_from_activity: true,
    pause_learning: false,
    share_interest_summary_cloud: true,
    search_personalization: true,
    mail_notes_summary_mode: "selected_model",
    interest_count: 0,
    profile_age_days: 0,
  },
  personalizationResetConfirmOpen: false,
  personalizationBusy: false,
  settingsScrollTarget: null,
  onboardingStep: null,
  onboardingMode: "create",
  onboardingModelTab: "cloud",
  onboardingCloudProviderId: "gemini",
  onboardingLocalRepoId: "google/gemma-4-E4B-it",
  onboardingValidationMsg: "",
  onboardingTourStep: null,
  onboardingFlow: null,
  profileOnboarding: null,
  profileUnlocking: false,
  profileUnlockLabel: "",
  profileImportDraft: null,
  profileExportBusyId: null,
  postUnlockLoading: false,
  postUnlockLabel: "",
  postUnlockTitle: "",
  unlockSteps: [],
  unlockRunGen: 0,
  tabHasPasswordField: {},
  tabCanFillLogin: {},
  tabLoginMatches: {},
  loginChooserOpen: false,
  loginChooserTabId: null,
  pendingPasswords: [],
  pendingPasswordChoiceById: {},
  passwordsList: [],
  passwordsNeverSave: [],
  passwordsQuery: "",
  passwordsSort: "recent",
  passwordsSelectedId: null,
  passwordsMode: "view",
  passwordsReauthUntilMs: 0,
  passwordsReauthPromptFor: null,
  passwordsRevealedById: {},
  passwordsCopyCountdown: null,
  passwordsImportPreview: null,
  passwordsImportConflictPolicy: "skip",
  passwordsImportShred: false,
  passwordsGenDraft: null,
  passwordsStatusMsg: "",
  passwordsDeleteConfirmId: null,
  messageProposals: {},
  messageFindings: {},
  messageBrainSources: {},
  messageCitedSources: {},
  urlPreviews: {},
  chatLastRenderedConvId: null,
  chatPinToBottom: true,
  expandedDebugMessages: {},
  revealedPasswords: {},
  sourceStats: {},
  showErrorLog: false,
  uiErrors: [],
  mailAccounts: [],
  mailPresets: [],
  mailActiveAccountId: null,
  mailCounts: { inbox_unread: 0, pings: 0, orders: 0, promos: 0 },
  mailInboxRows: [],
  mailActiveLane: "inbox",
  mailLaneRows: [],
  mailLaneGroups: [],
  mailSelectedRowIdx: 0,
  mailStatusMessage: "",
  mailSyncing: false,
  mailSyncingAccountId: null,
  mailSearchQuery: "",
  mailSearchRows: null,
  mailMessageDetails: {},
  mailMessageHtml: {},
  mailMessageShowOriginal: {},
  mailTriageOverview: "",
  mailTriageSources: [],
  siteTabPromoCodes: {},
  openCodesPopoverTabId: null,
  openMsgMoreId: null,
  mailEvalOpen: false,
  mailEvalItems: [],
  mailEvalIdx: 0,
  mailEvalReport: null,
  mailClassifierInfo: {
    model_version: "cold",
    training_labels: 0,
    target_labels: 50,
    corrections_count: 0,
    status_text: "classifier: learning · 0 / 50 labels",
  },
  mailOnboardingCandidates: [],
  mailOnboardingOpen: false,
  mailContactsOpen: false,
  mailContactsTab: "active",
  mailContactsQuery: "",
  mailContactsItems: [],
  mailContactsCounts: { active: 0, pinned: 0, suggested: 0, hidden: 0 },
  mailContactsCleanup: null,
  mailContactsSelectedId: null,
  mailContactsAddingNew: false,
  mailContactsByEmail: {},
  mailContactsNotice: "",
  mailComposeDrafts: {},
  mailComposeModalOpen: false,
  mailComposeModalDraft: null,
  inlineChatDrafts: {},
  conversationTasks: {},
  pendingTaskIds: {},
  watches: [],
  watchBadgeConvIds: [],
  audibleTabIds: [],
  audibleConvIds: [],
  watchStatusNotice: "",
  messageEmailCards: {},
  messageResultShape: {},
  expandedChatEmails: {},
  expandedRefEmailLists: {},
  expandedMailSummaryCards: {},
  expandedNewsStoryLists: {},
  expandedReadSourcesByMsg: {},
  privateOriginWebEnabled: {},
  expandedMailQuotes: {},
  expandedSummaryHiddenPromos: {},
  expandedSummaryWhy: {},
  previewedAttachments: {},
  mediaPermissionRequestsByTab: {},
  settingsAccordionOpen: {
    models: true,
    profiles: false,
    vault: false,
    providers: false,
    mail: false,
    drives: false,
    indexing: false,
    translation: false,
    notifications: false,
    telemetry: false,
    history: false,
  },
  contentTranslationConfig: null,
  contentTranslationStatusMsg: "",
  tabTranslationState: {},
  modelConfig: null,
  modelConfigStatusMsg: "",
  hfSearchQuery: "",
  hfSearchResults: [],
  hfInspectResult: null,
  hfDownloads: [],
  hfRepoDraft: "",
  localModelSlotDraft: "chat_llm",
  localModelPathDraft: "",
  appUpdateStatus: {
    currentVersion: "0.5.3",
    checking: false,
    downloading: false,
    installing: false,
    availableVersion: null,
    downloadedVersion: null,
    notes: "",
    progressPct: 0,
    lastCheckedAt: null,
    message: "",
    error: "",
  },
  providerRegistry: null,
  providerStatusMsg: "",
  providerFilterGroup: "all",
  providerExpandedCategoryId: "",
  providerCredOpenId: "",
  providerInferredDraft: {},
  routingPolicy: null,
  routingNotice: "",
  newsActiveLane: "stories",
  newsStories: [],
  newsFollowedStories: [],
  newsPerspectivesStories: [],
  newsPerspectivesDetail: null,
  newsPerspectivesStream: null,
  newsSettingsManualAcc: { topics: true, sources: true },
  newsSelectedClusterId: null,
  newsPerspectiveMatrix: null,
  newsSources: [],
  newsCategories: [],
  newsSourcesAsOf: "",
  newsSourcesFilterQuery: "",
  newsSourcesFilterCategory: "",
  newsSourcesFilterBand: "",
  newsSourcesConflictedOnly: false,
  newsSourcesRssOnly: false,
  newsSourcesEligibleOnly: false,
  newsTopics: [],
  newsPendingTopicKeys: {},
  newsPendingFeedKeys: {},
  newsPendingTrustDomains: {},
  newsExploreMode: false,
  newsLoading: false,
  newsStatusMessage: "",
  newsExpandedClusterIds: new Set<string>(),
  newsExpandedStoryIds: new Set<string>(),
  newsClusterArticles: {},
  newsFollowedArticles: {},
  newsClusterShowArticle: {},
  newsArticleViewMode: {},
  newsSourcesExpanded: {},
  newsExpandedSourceIds: {},
  newsPerspectivesOpenKey: null,
  newsPerspectivesCache: {},
  newsStoryShowOriginal: {},
  newsStoryMenuId: null,
  newsStoriesFilterQuery: "",
  googleOAuthStatus: null,
  googleOAuthSessionId: null,
  googleOAuthMessage: "",
  messageAnswerMeta: {},
  messageCloudDisclosures: {},
  messageSearchRewrites: {},
  messageSearchBackends: {},
  messageRoutingSuggestions: {},
  expandedExplainMessages: {},
  expandedInDepthMessages: {},
  savedEvalByMsgId: {},
  evalSuiteRun: null,
  evalRunning: false,
  evalStatusMsg: "",
  redteamAuditSummary: "",
  telemetrySummary: null,
  evalLogsSummary: null,
  telemetryStatusMsg: "",
  telemetryBusy: false,
  telemetryEndpointDraft: "",
  telemetryEnabledDraft: null,
  feedbackModalOpen: false,
  feedbackDraft: {
    kind: "bug",
    subject: "",
    description: "",
    includeTelemetry: true,
    includeCurrentDomain: false,
    selectedAccountId: "",
    telemetryContext: null,
    telemetryLoading: false,
    evalStartDate: "",
    evalEndDate: "",
    evalIncludePreunlock: false,
    evalScrubPii: true,
    evalIncludeContext: false,
    evalSummary: null,
    evalExport: null,
    evalLoading: false,
    externalPanelOpen: false,
    sending: false,
    statusMsg: "",
    statusTone: "info",
  },
  i18nStatus: null,
  i18nTranslating: false,
  i18nTranslatingLang: "",
  i18nTranslateCompleted: 0,
  i18nTranslateTotal: 0,
  i18nStatusMsg: "",
  i18nCustomEditorOpen: false,
  i18nOverrideFilter: "",
  drivesStatus: null,
  drivesFolderKey: "",
  drivesParentKey: null,
  drivesBreadcrumbs: [{ key: "", name: "Drives" }],
  drivesItems: [],
  drivesProviderFilter: "all",
  drivesFileTypeFilter: "all",
  drivesOwnerFilter: "all",
  drivesSearchQuery: "",
  drivesScope: "folder",
  drivesFacets: { providers: [], file_types: {}, owners: [] },
  drivesCreateTargets: [],
  drivesCreateMenuOpen: false,
  drivesAccountsOpen: false,
  drivesNavStack: [],
  drivesLoading: false,
  drivesSyncing: false,
  drivesStatusMessage: "",
  recPopoverOpen: false,
  audioRecording: null,
  audioMicRms: 0,
  audioSystemRms: 0,
  audioVoiceTarget: null,
  whisperPromptModalOpen: false,
  whisperStatus: null,
  notesTotalCount: 0,
  notesFilterMode: "all",
  notesSearchQuery: "",
  notesList: [],
  notesCounts: { all: 0, meeting: 0, thought: 0, manual: 0, pinned: 0 },
  notesSelectedId: null,
  notesActiveDetail: null,
  notesLoading: false,
  notesSaving: false,
  notesSummarizing: false,
  notesSaveStatus: "",
  notesDeleteConfirmId: null,
  notesKindFilter: "all",
  notesTagFilter: "",
  notesTypeFilter: "all",
  notesSearchHits: [],
  notesSearchTypeCounts: {},
  notesAvailableTags: [],
  notesBulkSelectedIds: [],
  notesBulkMode: false,
  notesUndoDeleteIds: [],
  notesUndoExpiresAt: 0,
  notesInsertBarOpen: false,
  notesInsertMode: "",
  notesRecMenuOpen: false,
  notesShareMenuOpen: false,
  notesExportConfirm: null,
  notesCmdSelectedIdx: 0,
  notesAskResult: null,
  notesCloudPreview: null,
  notesVersions: [],
  notesHistoryOpen: false,
  notesTranscriptOpen: false,
  notesBrainOpen: true,
  notesExternalEditBanner: "",
  notesPhonePane: "editor",
  notesBrainConnections: null,
  notifUnreadCount: 0,
  notifBanners: [],
  notifFeedOpen: false,
  notifFeedItems: [],
  notifFeedCursor: null,
  notifFeedHasMore: false,
  notifFeedLoading: false,
  notifFeedFilter: "all",
  notifFeedMenuOpen: false,
  notifUndoRemove: null,
  notifSettings: null,
  notifSitePermissions: [],
  notifBadgeConvIds: [],
  notifPermQueue: [],
  notifSessionDismissedOrigins: {},
  notifQuietBlockedByTab: {},
  tabNotifPermByTab: {},
  siteNotifMenuOpenTabId: null,
  notifOsHintReason: null,
};

export function escapeHtml(str: string): string {
  return str
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

export function extractDomain(rawUrl: string): string {
  try {
    const u = new URL(normalizeUrl(rawUrl));
    return u.hostname.replace(/^www\./, "");
  } catch {
    return rawUrl;
  }
}

const MEETING_URL_HOSTS = [
  "meet.google.com",
  "zoom.us",
  "us02web.zoom.us",
  "us04web.zoom.us",
  "us05web.zoom.us",
  "us06web.zoom.us",
  "teams.microsoft.com",
  "teams.live.com",
  "webex.com",
  "whereby.com",
  "meet.jit.si",
  "around.co",
  "gather.town",
];

export function isMeetingUrl(rawUrl: string): boolean {
  const dom = extractDomain(rawUrl).toLowerCase();
  if (!dom) return false;
  return MEETING_URL_HOSTS.some((h) => dom === h || dom.endsWith(`.${h}`));
}

export function formatClockSecs(secs: number): string {
  const total = Math.max(0, Math.floor(Number.isFinite(secs) ? secs : 0));
  const hrs = Math.floor(total / 3600);
  const mins = Math.floor((total % 3600) / 60);
  const rem = total % 60;
  const pad2 = (n: number) => String(n).padStart(2, "0");
  if (hrs > 0) return `${hrs}:${pad2(mins)}:${pad2(rem)}`;
  return `${pad2(mins)}:${pad2(rem)}`;
}

const NON_URL_FILE_EXTS = new Set([
  "ts",
  "tsx",
  "js",
  "jsx",
  "mjs",
  "cjs",
  "py",
  "rs",
  "json",
  "yaml",
  "yml",
  "toml",
  "md",
  "txt",
  "css",
  "scss",
  "sqlite",
  "db",
  "lock",
  "env",
  "log",
  "csv",
  "png",
  "jpg",
  "jpeg",
  "svg",
  "webp",
  "gif",
  "pdf",
  "zip",
  "gz",
  "exe",
  "dmg",
  "msi",
]);

function trimUrlTrailingPunctuation(raw: string): string {
  let out = raw.trim();
  while (out.length > 0 && /[.,;:!?'"\]}>]/.test(out[out.length - 1])) {
    out = out.slice(0, -1);
  }
  while (out.endsWith(")")) {
    const opens = (out.match(/\(/g) ?? []).length;
    const closes = (out.match(/\)/g) ?? []).length;
    if (closes > opens) {
      out = out.slice(0, -1);
    } else {
      break;
    }
  }
  return out;
}

export function isLikelyUrlToken(token: string): boolean {
  const t = token.trim();
  if (!t || t.includes(" ") || t.includes("@") || t.startsWith("?")) return false;
  if (
    t.startsWith("http://") ||
    t.startsWith("https://") ||
    t.startsWith("about:")
  ) {
    if (t.startsWith("about:")) return true;
    try {
      const parsed = new URL(t);
      const host = parsed.hostname.toLowerCase();
      return Boolean(host && (host === "localhost" || host.includes(".")));
    } catch {
      return false;
    }
  }
  if (/^(localhost|127\.0\.0\.1)(:\d+)?(\/.*)?$/i.test(t)) {
    return true;
  }
  const m = t.match(/^([a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+)(:\d+)?(\/.*)?$/);
  if (!m) return false;
  const host = m[1].toLowerCase();
  const hasPort = Boolean(m[2]);
  const hasPath = Boolean(m[3]);
  const labels = host.split(".");
  const tld = labels[labels.length - 1] ?? "";
  if (/^\d+$/.test(tld)) {
    return labels.length === 4 && labels.every((seg) => /^\d+$/.test(seg) && Number(seg) <= 255);
  }
  if (tld.length < 2) return false;
  if (!hasPort && !hasPath && !host.startsWith("www.") && NON_URL_FILE_EXTS.has(tld)) {
    return false;
  }
  return true;
}

export interface ExtractedPromptUrl {
  url: string;
  domain: string;
  remainingPrompt: string;
}

export function extractExplicitUrlFromPrompt(
  raw: string
): ExtractedPromptUrl | null {
  const trimmed = raw.trim();
  if (!trimmed) return null;
  if (
    trimmed.startsWith("/") ||
    /^[A-Z0-9_]+=/m.test(trimmed) ||
    trimmed.startsWith("{")
  ) {
    return null;
  }

  let matchedRaw = "";
  let matchStart = -1;
  let matchEnd = -1;

  // 1. Explicit http:// or https:// URL anywhere in message
  const httpRe = /(?:^|[\s(<'"])(https?:\/\/[^\s<>"{}|\\^`[\]]+)/i;
  const httpMatch = trimmed.match(httpRe);
  if (httpMatch && httpMatch.index !== undefined) {
    const candidate = trimUrlTrailingPunctuation(httpMatch[1]);
    if (isLikelyUrlToken(candidate)) {
      matchedRaw = candidate;
      matchStart = trimmed.indexOf(httpMatch[1], httpMatch.index);
      matchEnd = matchStart + candidate.length;
    }
  }

  // 2. Explicit www.domain.tld anywhere in message (not preceded by @ or /)
  if (!matchedRaw) {
    const wwwRe = /(?:^|[\s(<'"])(www\.[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+(?::\d+)?(?:\/[^\s<>"{}|\\^`[\]]*)?)/i;
    const wwwMatch = trimmed.match(wwwRe);
    if (wwwMatch && wwwMatch.index !== undefined) {
      const candidate = trimUrlTrailingPunctuation(wwwMatch[1]);
      if (isLikelyUrlToken(candidate)) {
        matchedRaw = candidate;
        matchStart = trimmed.indexOf(wwwMatch[1], wwwMatch.index);
        matchEnd = matchStart + candidate.length;
      }
    }
  }

  // 3. Leading bare domain / localhost token ("corridordigital.com" or "corridordigital.com summarize")
  if (!matchedRaw) {
    const firstTokenMatch = trimmed.match(/^([^\s]+)/);
    if (firstTokenMatch) {
      const candidate = trimUrlTrailingPunctuation(firstTokenMatch[1]);
      if (isLikelyUrlToken(candidate)) {
        matchedRaw = candidate;
        matchStart = 0;
        matchEnd = candidate.length;
      }
    }
  }

  // 4. Explicit navigation verb + bare domain ("open corridordigital.com", "go to corridor.digital and check")
  if (!matchedRaw) {
    const navMatch = trimmed.match(
      /^(?:please\s+|can\s+you\s+|could\s+you\s+)?(?:open|go\s+to|visit|navigate\s+to|load|browse(?:\s+to)?|pull\s+up|check(?:\s+out)?|show(?:\s+me)?)\s+(?:the\s+(?:site|website|page|url|link)\s+)?([^\s]+)/i
    );
    if (navMatch && navMatch.index !== undefined) {
      const candidate = trimUrlTrailingPunctuation(navMatch[1]);
      if (isLikelyUrlToken(candidate)) {
        matchedRaw = candidate;
        matchStart = trimmed.indexOf(navMatch[1], navMatch.index);
        matchEnd = matchStart + candidate.length;
      }
    }
  }

  if (!matchedRaw || matchStart < 0) return null;

  const url = normalizeUrl(matchedRaw);
  const domain = extractDomain(url);
  const before = trimmed.slice(0, matchStart).trim();
  const after = trimmed.slice(matchEnd).trim();
  let remaining = `${before} ${after}`.replace(/\s+/g, " ").trim();

  // Strip orphan navigation wrapper words if that was the entire request
  remaining = remaining
    .replace(
      /^(?:please\s+|can\s+you\s+|could\s+you\s+)?(?:open|go\s+to|visit|navigate\s+to|load|browse(?:\s+to)?|pull\s+up|check(?:\s+out)?|show(?:\s+me)?)(?:\s+(?:the\s+)?(?:site|website|page|url|link))?\s*[.,;:!?]*$/i,
      ""
    )
    .replace(/^(?:and|then)\s+/i, "")
    .trim();

  return {
    url,
    domain,
    remainingPrompt: remaining,
  };
}

export function normalizeUrl(raw: string): string {
  const trimmed = raw.trim();
  if (!trimmed) return "about:blank";
  if (
    trimmed.startsWith("http://") ||
    trimmed.startsWith("https://") ||
    trimmed.startsWith("about:")
  ) {
    return trimmed;
  }
  if (/^(localhost|127\.0\.0\.1)(:\d+)?(\/.*)?$/i.test(trimmed)) {
    return `http://${trimmed}`;
  }
  if (isLikelyUrlToken(trimmed)) {
    return `https://${trimmed}`;
  }
  return buildEngineSearchUrl(trimmed);
}

/** v0.41: true when `normalizeUrl(raw)` turns the input into an engine search (recorded as a web_search query). */
export function isSearchLikeAddressInput(raw: string): boolean {
  const trimmed = raw.trim();
  if (!trimmed) return false;
  if (/^(?:https?:\/\/|about:)/i.test(trimmed)) return false;
  if (/^(localhost|127\.0\.0\.1)(:\d+)?(\/.*)?$/i.test(trimmed)) return false;
  return !isLikelyUrlToken(trimmed);
}

export interface ParsedStartInput {
  kind: "url_only" | "text_only" | "url_and_text";
  url: string | null;
  question: string | null;
}

export function classifyStartInput(raw: string): ParsedStartInput {
  const trimmed = raw.trim();
  if (!trimmed) {
    return { kind: "text_only", url: null, question: "" };
  }
  const parts = trimmed.split(/\s+/);
  if (parts.length === 1 && isLikelyUrlToken(parts[0])) {
    return {
      kind: "url_only",
      url: normalizeUrl(parts[0]),
      question: null,
    };
  }
  if (parts.length > 1 && isLikelyUrlToken(parts[0])) {
    return {
      kind: "url_and_text",
      url: normalizeUrl(parts[0]),
      question: parts.slice(1).join(" ").trim(),
    };
  }
  return {
    kind: "text_only",
    url: null,
    question: trimmed,
  };
}

const COMMAND_ALIASES: Record<string, CommandBarActionId> = {
  home: "home",
  start: "home",
  "start screen": "home",
  "for you": "home",
  "new conversation": "new_conversation",
  "new chat": "new_conversation",
  new: "new_conversation",
  bookmark: "bookmark",
  "bookmark page": "bookmark",
  "bookmark current": "bookmark",
  compare: "compare",
  "compare tabs": "compare",
  "compare view": "compare",
  lock: "lock",
  "lock profile": "lock",
  "lock vault": "lock",
  brain: "brain",
  "open brain": "brain",
  settings: "settings",
  "open settings": "settings",
};

/** v0.41: `history` alias opens the History view, only while `history.v1` is on. */
const HISTORY_COMMAND_ALIASES: Record<string, CommandBarActionId> = {
  history: "history",
  "open history": "history",
  "browsing history": "history",
};

const QUESTION_LEAD_RE =
  /^(?:what|who|where|when|why|how|which|can|could|should|would|does|do|did|is|are|was|were|will|explain|summarize|tell|describe|list|write|draft|compare|give|show)\b/i;

export function classifyQueryTypeClient(
  prompt: string,
  sourceCount = 0,
  webEnabled = false,
  mailEnabled = false
): string {
  const low = (prompt || "").trim().toLowerCase();
  if (/^(?:https?:\/\/)?[a-z0-9.-]+\.[a-z]{2,}(?:\/|\s|$)/i.test(low)) {
    return "url_or_navigation";
  }
  if (
    /\b(email|emails|mail|mails|inbox|unread|outbox|reply\s+to|sender|newsletter|unsubscribe|order|tracking|paket|bestellung|voucher)\b/.test(
      low
    ) ||
    (mailEnabled && !webEnabled && sourceCount === 0)
  ) {
    return "mail_query";
  }
  if (
    /\b(compare|comparison|versus|vs\.?|pros\s+and\s+cons|trade-?off|research|deep\s+dive|synthesize|difference\s+between|across\s+all|multi-?source)\b/.test(
      low
    ) ||
    sourceCount >= 4
  ) {
    return "comparison_research";
  }
  if (
    /\b(code|bug|debug|traceback|stack\s*trace|typescript|python|rust|sql|regex|function|compile|refactor|api|json|error|exception|syntax)\b/.test(
      low
    )
  ) {
    return "coding_technical";
  }
  if (
    webEnabled ||
    /\b(today|latest|current|recent|news|price|cost|weather|stock|exchange\s+rate|score|schedule|release\s+date|202\d|online|web\s+search)\b/.test(
      low
    )
  ) {
    return "factual_web";
  }
  if (
    sourceCount > 0 ||
    /\b(this\s+page|this\s+tab|this\s+article|this\s+site|summarize|summary|tldr)\b/.test(
      low
    )
  ) {
    return "tab_qa";
  }
  return "general_chat";
}

export function resolveLearnedRouteForPrompt(
  prompt: string,
  selectedModel: LocalModelId,
  webEnabled: boolean,
  mailEnabled: boolean,
  sourceCount = 0,
  userOverrodeModel = false
): RoutingDecisionInfo {
  const queryType = classifyQueryTypeClient(
    prompt,
    sourceCount,
    webEnabled,
    mailEnabled
  );
  const rule = state.routingPolicy?.by_query_type?.[queryType];
  let effModel: LocalModelId = selectedModel || "planck3 (web)";
  let effWeb = Boolean(webEnabled);
  let effMail = Boolean(mailEnabled);
  let escalated = false;
  let reason = "";

  const suggestions: RoutingSuggestionItem[] = [];
  const isLocal =
    effModel === "gemma-4-e4b" ||
    effModel === "hertz (reader)" ||
    effModel === "planck (reader)";
  const isCloudCandidate = (cand: string): boolean =>
    cand.startsWith("gemini:") ||
    cand.startsWith("anthropic:") ||
    cand.startsWith("openai:") ||
    cand.startsWith("mistral:");

  if (rule) {
    if (!userOverrodeModel && isLocal && rule.escalated && rule.recommended_model) {
      const available = getAvailableModelsForPicker();
      const cand = rule.recommended_model as LocalModelId;
      // Never auto-switch web or cloud on; only allow purely local model adjustment
      if (
        cand !== effModel &&
        cand !== "planck3 (web)" &&
        !isCloudCandidate(cand) &&
        available.some((m) => m.id === cand)
      ) {
        effModel = cand;
        escalated = true;
      }
    }
    if (rule.suggest_web && !effWeb) {
      suggestions.push({
        kind: "enable_web",
        query_type: queryType,
        reason: rule.reason || t("cmd.learned_policy", { queryType }),
      });
    }
    if (rule.suggest_mail && !effMail) {
      suggestions.push({
        kind: "enable_mail",
        query_type: queryType,
        reason: rule.reason || t("cmd.learned_policy", { queryType }),
      });
    }
    const sugMod = String(rule.suggest_model || "");
    if (!userOverrodeModel && sugMod && sugMod !== effModel) {
      const available = getAvailableModelsForPicker();
      if (sugMod === "planck3 (web)") {
        suggestions.push({
          kind: "switch_model",
          model: sugMod,
          scope: "web",
          query_type: queryType,
          reason: rule.reason || t("cmd.learned_policy", { queryType }),
        });
      } else if (isCloudCandidate(sugMod) && available.some((m) => m.id === sugMod)) {
        suggestions.push({
          kind: "switch_model",
          model: sugMod,
          scope: "cloud",
          query_type: queryType,
          reason: rule.reason || t("cmd.learned_policy", { queryType }),
        });
      }
    }
    if (escalated) {
      reason = rule.reason || t("cmd.learned_policy", { queryType });
    }
  }

  return {
    query_type: queryType,
    model: effModel,
    web_enabled: effWeb,
    mail_enabled: effMail,
    escalated,
    reason,
    ...(suggestions.length > 0 ? { suggestions } : {}),
  };
}

export function rankCommandBarRoutes(
  raw: string,
  opts?: {
    webSearchEnabled?: boolean;
    selectedModel?: LocalModelId;
    brainTerms?: string[];
    mailTerms?: string[];
  }
): CommandBarRoute[] {
  const trimmed = raw.trim();
  const baseWeb = Boolean(opts?.webSearchEnabled ?? state.webSearchEnabled);
  const baseModel = opts?.selectedModel ?? state.selectedModel;
  const activeTabCount = getActiveTabSources(state.activeDetail).length;
  const learned = trimmed
    ? resolveLearnedRouteForPrompt(
        trimmed,
        baseModel,
        baseWeb,
        state.mailContextEnabled,
        activeTabCount,
        state.userOverrodeModelInSession
      )
    : null;
  const model = learned?.model ?? baseModel;
  const webEnabled = learned?.web_enabled ?? baseWeb;
  const mailAutoEnabled = Boolean(learned?.mail_enabled ?? false);
  const isEscalated = Boolean(learned?.escalated);
  const escReason = learned?.reason ?? "";
  const isCloud =
    model.startsWith("gemini:") ||
    model.startsWith("anthropic:") ||
    model.startsWith("openai:") ||
    model.startsWith("mistral:");
  const usesWeb = webEnabled || model === "planck3 (web)";
  const leavesMachine = isCloud || usesWeb;
  const modelPrivacy = isCloud
    ? usesWeb
      ? t("privacy.cloud_web")
      : t("privacy.cloud_provider", { provider: model.split(":")[0] })
    : usesWeb
      ? t("privacy.web_ddg")
      : t("privacy.local_only");

  if (!trimmed) {
    return [
      {
        kind: "run_command",
        label: t("cmd.run_new_conv"),
        destination: t("cmd.dest_cmd", { id: "new_conversation" }),
        privacy: t("privacy.local_only"),
        leaves_machine: false,
        command_id: "new_conversation",
      },
      {
        kind: "search_brain",
        label: t("cmd.open_brain"),
        destination: t("cmd.dest_brain"),
        privacy: t("privacy.local_only"),
        leaves_machine: false,
        query: "",
      },
      {
        kind: "search_mail",
        label: t("cmd.open_mail"),
        destination: t("cmd.dest_mail"),
        privacy: t("privacy.local_only"),
        leaves_machine: false,
        query: "",
      },
      {
        kind: "run_command",
        label: t("cmd.run_lock"),
        destination: t("cmd.dest_cmd", { id: "lock" }),
        privacy: t("privacy.local_only"),
        leaves_machine: false,
        command_id: "lock",
      },
    ];
  }

  const makeAskRoute = (q: string): CommandBarRoute => {
    const label =
      isEscalated && escReason
        ? t("cmd.ask_model_auto", { model, query: q, reason: escReason })
        : t("cmd.ask_model", { model, query: q });
    const route: CommandBarRoute = {
      kind: "ask_model",
      label,
      destination: t("cmd.dest_chat", { model }),
      privacy: modelPrivacy,
      leaves_machine: leavesMachine,
      question: q,
    };
    if (
      isEscalated ||
      model !== baseModel ||
      webEnabled !== baseWeb ||
      mailAutoEnabled
    ) {
      route.model = model;
      route.auto_web = webEnabled;
      route.auto_mail = mailAutoEnabled;
      route.escalated = isEscalated;
      route.escalation_reason = escReason;
    }
    if (learned?.suggestions && learned.suggestions.length > 0) {
      route.suggestions = learned.suggestions;
    }
    return route;
  };

  const makeBrainRoute = (q: string): CommandBarRoute => ({
    kind: "search_brain",
    label: t("cmd.search_brain", { query: q }),
    destination: t("cmd.dest_brain_full"),
    privacy: t("privacy.local_only"),
    leaves_machine: false,
    query: q,
  });

  const makeMailRoute = (q: string): CommandBarRoute => ({
    kind: "search_mail",
    label: t("cmd.search_mail", { query: q }),
    destination: t("cmd.dest_mail_fts"),
    privacy: t("privacy.local_only"),
    leaves_machine: false,
    query: q,
  });

  const makeNewsRoute = (q: string): CommandBarRoute => ({
    kind: "search_news",
    label: t("cmd.news_intel", { query: q }),
    destination: "satz news (read -> weigh -> write)",
    privacy: usesWeb ? t("privacy.news_web") : t("privacy.news_local"),
    leaves_machine: usesWeb,
    query: q,
  });

  const makeDrivesRoute = (q: string): CommandBarRoute => ({
    kind: "search_drives",
    label: q ? t("cmd.search_drives", { query: q }) : t("cmd.open_drives"),
    destination: t("cmd.dest_drives"),
    privacy: t("privacy.local_only"),
    leaves_machine: false,
    query: q,
  });

  // 1. Exact command match
  const cmdNorm = trimmed.toLowerCase().replace(/^\//, "").trim();
  const matchedCmd =
    COMMAND_ALIASES[cmdNorm] ?? (isHistoryV1Enabled() ? HISTORY_COMMAND_ALIASES[cmdNorm] : undefined);
  if (matchedCmd) {
    return [
      {
        kind: "run_command",
        label: t("cmd.run_cmd_name", { cmd: cmdNorm }),
        destination: t("cmd.dest_cmd", { id: matchedCmd }),
        privacy: t("privacy.local_only"),
        leaves_machine: false,
        command_id: matchedCmd,
      },
      makeAskRoute(trimmed),
      makeBrainRoute(trimmed),
      makeMailRoute(trimmed),
    ];
  }

  // 2. Reuse classifyStartInput for URL and URL + question
  const parsed = classifyStartInput(trimmed);
  if (parsed.kind === "url_only" && parsed.url) {
    const dom = extractDomain(parsed.url);
    return [
      {
        kind: "open_url",
        label: t("cmd.open_url", { url: parsed.url }),
        destination: dom,
        privacy: t("privacy.loads_domain", { domain: dom }),
        leaves_machine: true,
        url: parsed.url,
      },
      makeAskRoute(trimmed),
      makeBrainRoute(dom),
      makeMailRoute(dom),
    ];
  }

  if (parsed.kind === "url_and_text" && parsed.url && parsed.question) {
    const dom = extractDomain(parsed.url);
    const priv = usesWeb
      ? t("privacy.loads_domain_web", { domain: dom })
      : t("privacy.loads_domain_local", { domain: dom });
    return [
      {
        kind: "url_and_question",
        label: t("cmd.open_and_ask", {
          domain: dom,
          model,
          question: parsed.question,
        }),
        destination: `${dom} + ${model}`,
        privacy: priv,
        leaves_machine: true,
        url: parsed.url,
        question: parsed.question,
      },
      {
        kind: "open_url",
        label: t("cmd.open_url", { url: parsed.url }),
        destination: dom,
        privacy: t("privacy.loads_domain", { domain: dom }),
        leaves_machine: true,
        url: parsed.url,
      },
      makeAskRoute(trimmed),
      makeBrainRoute(parsed.question),
    ];
  }

  // 3. Explicit news prefix (`news: ...`, `breaking: ...`, `perspectives: ...`, `perspectives on ...`)
  const newsPrefixMatch = trimmed.match(
    /^(?:(?:(?:compare|show|open|see|view)\s+)?perspectives\s*(?::|\s+(?:on|about)\b)\s*|(?:news|breaking|headlines)\s*:\s*|search\s+news\s+(?:for\s+)?)(.+)$/i
  );
  if (newsPrefixMatch) {
    const q = newsPrefixMatch[1].trim();
    return [makeNewsRoute(q), makeAskRoute(trimmed), makeBrainRoute(q)];
  }

  // 3b. Explicit drives prefix (`drive: ...`, `drives: ...`, `files: ...`, `search drives ...`)
  const drivesPrefixMatch = trimmed.match(
    /^(?:(?:drive|drives|files)\s*:\s*|search\s+(?:drives?|files)\s+(?:for\s+)?|in\s+(?:drives?|files)\s+)(.+)$/i
  );
  if (drivesPrefixMatch) {
    const q = drivesPrefixMatch[1].trim();
    return [makeDrivesRoute(q), makeBrainRoute(q), makeAskRoute(trimmed)];
  }
  if (/^(?:open\s+)?(?:drives?|my\s+files|google\s+drive|onedrive)$/i.test(trimmed)) {
    return [makeDrivesRoute(""), makeBrainRoute(trimmed), makeAskRoute(trimmed)];
  }

  // 4. Explicit mail prefix (`mail: ...`, `from: ...`, `inbox: ...`, `search mail ...`)
  const mailPrefixMatch = trimmed.match(
    /^(?:(?:mail|inbox|from|to|subject)\s*:\s*|search\s+mail\s+(?:for\s+)?|in\s+mail\s+)(.+)$/i
  );
  if (mailPrefixMatch) {
    const q = mailPrefixMatch[1].trim();
    return [makeMailRoute(q), makeBrainRoute(q), makeAskRoute(trimmed)];
  }

  // 4. Explicit brain prefix (`brain: ...`, `memory: ...`, `entity: ...`, `search brain ...`)
  const brainPrefixMatch = trimmed.match(
    /^(?:(?:brain|memory|entity)\s*:\s*|search\s+brain\s+(?:for\s+)?|in\s+brain\s+)(.+)$/i
  );
  if (brainPrefixMatch) {
    const q = brainPrefixMatch[1].trim();
    return [makeBrainRoute(q), makeMailRoute(q), makeAskRoute(trimmed)];
  }

  const isQuestion =
    trimmed.endsWith("?") || QUESTION_LEAD_RE.test(trimmed);

  // 5. Non-question mail or brain terms
  if (!isQuestion) {
    const low = trimmed.toLowerCase();
    const hasEmailAddr = /\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b/.test(
      trimmed
    );
    const dynamicMailTerms = (opts?.mailTerms ?? []).map((t) => t.toLowerCase());
    for (const r of state.mailInboxRows) {
      if (r.from_name) dynamicMailTerms.push(String(r.from_name).toLowerCase());
      if (r.from_addr) dynamicMailTerms.push(String(r.from_addr).toLowerCase());
      if (r.subject) dynamicMailTerms.push(String(r.subject).toLowerCase());
    }
    const staticMailHints = [
      "jordan reyes",
      "anna weber",
      "lukas meier",
      "q4 launch",
      "lisbon workshop",
      "unread mail",
      "inbox",
    ];
    const isMailTerm =
      hasEmailAddr ||
      staticMailHints.some((h) => low.includes(h)) ||
      dynamicMailTerms.some((t) => t.length >= 3 && low.includes(t));

    const dynamicBrainTerms = (opts?.brainTerms ?? []).map((t) =>
      t.toLowerCase()
    );
    for (const ent of state.knowledge.brain?.entities ?? []) {
      dynamicBrainTerms.push(ent.name.toLowerCase());
      dynamicBrainTerms.push(ent.slug.toLowerCase());
    }
    const staticBrainHints = [
      "zalando",
      "zalando25autumn",
      "104099887712",
      "w1294810293",
      "hellofresh",
    ];
    const isBrainTerm =
      staticBrainHints.some((h) => low.includes(h)) ||
      dynamicBrainTerms.some((t) => t.length >= 3 && low.includes(t));

    if (state.activeDetail?.conversation.origin === "drives") {
      return [
        makeDrivesRoute(trimmed),
        makeAskRoute(trimmed),
        makeBrainRoute(trimmed),
        makeMailRoute(trimmed),
      ];
    }
    if (isBrainTerm && !hasEmailAddr) {
      return [makeBrainRoute(trimmed), makeMailRoute(trimmed), makeAskRoute(trimmed)];
    }
    if (isMailTerm) {
      return [makeMailRoute(trimmed), makeBrainRoute(trimmed), makeAskRoute(trimmed)];
    }
  }

  // 6. Default: Question / prompt to model (I9: boost local profile/mail/brain routes on active affinity match)
  const qLow = trimmed.toLowerCase();
  const baseRoutes = [
    makeAskRoute(trimmed),
    makeBrainRoute(trimmed),
    makeMailRoute(trimmed),
  ];
  const hasFeedInterestMatch = (state.digestSections?.for_you ?? [])
    .slice(0, 12)
    .some((it) => {
      const hay = `${it.title} ${it.because || ""} ${it.entity || ""}`.toLowerCase();
      return qLow.length >= 3 && hay.includes(qLow);
    });
  if (hasFeedInterestMatch && !isQuestion && trimmed.split(/\s+/).length <= 3) {
    return [makeBrainRoute(trimmed), makeAskRoute(trimmed), makeMailRoute(trimmed)];
  }
  return baseRoutes;
}

export function formatRelativeTime(isoOrEpoch: string): string {
  return formatLocaleRelativeTime(isoOrEpoch);
}

export interface ActiveTabSource {
  index: number;
  citeIndex: number | null;
  tab: BrowserTab;
  sourceId: string;
  domain: string;
  title: string;
  url: string;
  textChars: number;
  captureMode: "dom" | "fetch" | "timeout";
}

export function getActiveTabSources(
  detail: ConversationDetail | null = state.activeDetail
): ActiveTabSource[] {
  if (!detail) return [];
  const openTabs = detail.tabs.filter(
    (t) => t.is_open && t.kind !== "compose" && t.url !== "about:blank"
  );
  let nextCite = 1;
  return openTabs.map((tab, idx) => {
    const matchedSource =
      detail.sources.find((s) => s.tab_id === tab.id && s.in_context) ??
      detail.sources.find((s) => s.tab_id === tab.id && s.url === tab.url) ??
      detail.sources.find((s) => s.tab_id === tab.id);
    const sourceId = matchedSource?.id ?? tab.id;
    const domain = matchedSource?.domain || extractDomain(tab.url);
    const title = tab.title || matchedSource?.title || domain;
    const stat = state.sourceStats[sourceId];
    const isMailTab =
      tab.kind === "mail" || tab.url.startsWith("satzmail://message/");
    const textChars =
      stat?.chars_captured ??
      matchedSource?.text_chars ??
      (isMailTab ? 1 : 0);
    const captureMode: "dom" | "fetch" | "timeout" =
      stat?.capture_mode ?? (textChars === 0 && matchedSource?.captured_at ? "timeout" : "dom");
    const citeIndex = textChars > 0 ? nextCite++ : null;
    return {
      index: idx + 1,
      citeIndex,
      tab,
      sourceId,
      domain,
      title,
      url: tab.url,
      textChars,
      captureMode,
    };
  });
}

export function stripFilesystemPaths(raw: string): string {
  return raw
    .replace(/[A-Za-z]:\\[^\s"'`)\]]+/g, "<path>")
    .replace(/\/(?:Users|home|var|private|tmp|opt)\/[^\s"'`)\]]+/g, "<path>");
}

export function formatPlainErrorMessage(raw: string): {
  summary: string;
  rawDetail: string;
} {
  const trimmedRaw = raw.trim();
  const hadErrorPrefix = /^\[error:\s*/i.test(trimmedRaw);
  let cleanRaw = trimmedRaw
    .replace(/^\[err\]\s*/i, "")
    .replace(/^\[error:\s*/i, "")
    .trim();
  if (hadErrorPrefix && cleanRaw.endsWith("]")) {
    const openCnt = (cleanRaw.match(/\[/g) ?? []).length;
    const closeCnt = (cleanRaw.match(/\]/g) ?? []).length;
    if (closeCnt > openCnt) {
      cleanRaw = cleanRaw.slice(0, -1).trim();
    }
  }
  const lower = cleanRaw.toLowerCase();
  if (lower.includes("stopped responding after 30 s")) {
    return {
      summary: t("err.gemma_timeout"),
      rawDetail: cleanRaw,
    };
  }
  if (
    lower.includes("503") ||
    lower.includes("high demand") ||
    lower.includes("unavailable") ||
    lower.includes("overloaded")
  ) {
    return {
      summary: t("err.cloud_overloaded"),
      rawDetail: cleanRaw,
    };
  }
  if (lower.includes("timed out")) {
    return {
      summary: t("err.cloud_timeout"),
      rawDetail: cleanRaw,
    };
  }
  if (
    lower.includes("not found") &&
    (lower.includes("gemma") || lower.includes("checkpoint") || lower.includes("model"))
  ) {
    return {
      summary: t("err.gemma_missing"),
      rawDetail: cleanRaw,
    };
  }
  if (lower.includes("401") || lower.includes("403") || lower.includes("forbidden")) {
    return {
      summary: t("err.fetch_forbidden"),
      rawDetail: cleanRaw,
    };
  }
  if (
    lower.includes("load failed") ||
    lower.includes("failed to fetch") ||
    lower.includes("networkerror") ||
    lower.includes("offline")
  ) {
    return {
      summary: t("err.sidecar_unreachable"),
      rawDetail: cleanRaw,
    };
  }
  const stripped = stripFilesystemPaths(cleanRaw);
  return {
    summary: stripped.length > 140 ? `${stripped.slice(0, 140)}...` : stripped,
    rawDetail: cleanRaw,
  };
}

export interface LiveNavigationTarget {
  targetUrl: string;
  existingTabId: string | null;
  label: string;
}

export function getOriginFromUrl(rawUrl: string): string {
  try {
    const u = new URL(normalizeUrl(rawUrl));
    if (u.protocol !== "http:" && u.protocol !== "https:") return "";
    return u.origin;
  } catch {
    return "";
  }
}

export function isSafeFaviconSrc(src: string | null | undefined): src is string {
  if (!src) return false;
  const s = src.trim();
  return (
    s.startsWith("data:image/") ||
    s.startsWith("https://") ||
    s.startsWith("http://")
  );
}

export function cacheSiteFavicon(rawUrl: string, faviconUrl: string): boolean {
  if (!isSafeFaviconSrc(faviconUrl)) return false;
  const cleanUrl = (rawUrl || "").trim();
  const origin = getOriginFromUrl(cleanUrl);
  let changed = false;
  if (cleanUrl && state.siteFavicons[cleanUrl] !== faviconUrl) {
    state.siteFavicons[cleanUrl] = faviconUrl;
    changed = true;
  }
  if (origin) {
    const existingOrigin = state.siteFavicons[origin] ?? "";
    if (
      !existingOrigin ||
      faviconUrl.startsWith("data:image/") ||
      !existingOrigin.startsWith("data:image/")
    ) {
      if (existingOrigin !== faviconUrl) {
        state.siteFavicons[origin] = faviconUrl;
        changed = true;
      }
    }
  }
  if (changed) {
    persistStoredSiteFavicons(state.siteFavicons);
  }
  return changed;
}

export function getFaviconDisplaySrc(
  rawUrl: string,
  explicitFaviconUrl?: string | null,
  opts?: { cacheOnly?: boolean }
): string | null {
  const low = (rawUrl || "").trim().toLowerCase();
  if (
    !low ||
    low === "about:blank" ||
    low.startsWith("satzmail:") ||
    low.startsWith("javascript:") ||
    low.startsWith("file:")
  ) {
    return null;
  }
  const origin = getOriginFromUrl(rawUrl);
  if (opts?.cacheOnly) {
    const cachedOnly = [
      state.siteFavicons[rawUrl],
      origin ? state.siteFavicons[origin] : null,
    ];
    for (const cand of cachedOnly) {
      if (
        cand &&
        cand.trim().startsWith("data:image/") &&
        isSafeFaviconSrc(cand) &&
        !state.failedFaviconSrcs[cand.trim()]
      ) {
        return cand.trim();
      }
    }
    return null;
  }
  const candidates = [
    explicitFaviconUrl,
    state.siteFavicons[rawUrl],
    origin ? state.siteFavicons[origin] : null,
    origin ? `${origin}/favicon.ico` : null,
  ];
  for (const cand of candidates) {
    if (isSafeFaviconSrc(cand) && !state.failedFaviconSrcs[cand.trim()]) {
      return cand.trim();
    }
  }
  return null;
}

export function normalizePreviewUrlKey(rawUrl: string): string {
  const clean = (rawUrl || "").trim();
  if (!/^https?:\/\//i.test(clean)) return clean;
  try {
    const u = new URL(clean);
    u.hash = "";
    const out = u.toString();
    return out.length > 8 && out.endsWith("/") && u.pathname !== "/" ? out.slice(0, -1) : out;
  } catch {
    return clean;
  }
}

export function getCachedUrlPreview(rawUrl: string): CitedSourcePreview | undefined {
  const clean = (rawUrl || "").trim();
  if (!clean) return undefined;
  return state.urlPreviews[clean] ?? state.urlPreviews[normalizePreviewUrlKey(clean)];
}

export function cacheUrlPreviews(items: Array<Partial<CitedSourcePreview> & { url?: string }>): void {
  for (const it of items) {
    const u = String(it?.url ?? "").trim();
    if (!u) continue;
    const norm = normalizePreviewUrlKey(u);
    const prev = state.urlPreviews[u] ?? state.urlPreviews[norm];
    const merged: CitedSourcePreview = {
      url: u,
      title: (it.title && it.title !== u ? it.title : prev?.title) || it.title || u,
      domain: it.domain || prev?.domain,
      snippet: it.snippet || prev?.snippet,
      image_url: it.image_url || prev?.image_url,
      favicon_url: it.favicon_url || prev?.favicon_url,
      trust: typeof it.trust === "number" ? it.trust : prev?.trust ?? null,
    };
    state.urlPreviews[u] = merged;
    if (norm) state.urlPreviews[norm] = merged;
  }
}

function buildSiteSearchUrl(
  siteKey: string,
  query: string,
  matchedOrigin: string
): string {
  const q = encodeURIComponent(query.trim());
  const key = siteKey.toLowerCase().replace(/^www\./, "");
  if (key.includes("zalando")) {
    const base = matchedOrigin.includes("zalando")
      ? matchedOrigin
      : "https://en.zalando.de";
    return `${base}/catalogue/?q=${q}`;
  }
  if (key.includes("amazon")) {
    const base = matchedOrigin.includes("amazon")
      ? matchedOrigin
      : "https://www.amazon.com";
    return `${base}/s?k=${q}`;
  }
  if (key.includes("ebay")) {
    const base = matchedOrigin.includes("ebay")
      ? matchedOrigin
      : "https://www.ebay.com";
    return `${base}/sch/i.html?_nkw=${q}`;
  }
  if (key.includes("github")) {
    return `https://github.com/search?q=${q}`;
  }
  if (key.includes("youtube")) {
    return `https://www.youtube.com/results?search_query=${q}`;
  }
  if (key.includes("wikipedia")) {
    return `https://en.wikipedia.org/w/index.php?search=${q}`;
  }
  if (key.includes("reddit")) {
    return `https://www.reddit.com/search/?q=${q}`;
  }
  if (key.includes("asos")) {
    const base = matchedOrigin.includes("asos")
      ? matchedOrigin
      : "https://www.asos.com";
    return `${base}/search/?q=${q}`;
  }
  if (key.includes("otto")) {
    return `https://www.otto.de/suche/${q}/`;
  }
  if (key.includes("ikea")) {
    const base = matchedOrigin.includes("ikea")
      ? matchedOrigin
      : "https://www.ikea.com/de/de";
    return `${base}/search/?q=${q}`;
  }
  if (key.includes("mediamarkt")) {
    return `https://www.mediamarkt.de/de/search.html?query=${q}`;
  }
  if (key.includes("booking")) {
    return `https://www.booking.com/searchresults.html?ss=${q}`;
  }
  if (key.includes("hackernews") || key.includes("ycombinator")) {
    return `https://hn.algolia.com/?q=${q}`;
  }
  if (key.includes("google")) {
    return `https://www.google.com/search?q=${q}`;
  }
  if (key.includes("bing")) {
    return `https://www.bing.com/search?q=${q}`;
  }
  if (key.includes("duckduckgo")) {
    return `https://duckduckgo.com/?q=${q}`;
  }
  if (matchedOrigin) {
    return `${matchedOrigin}/search?q=${q}`;
  }
  if (key.includes(".")) {
    return `https://${key}/search?q=${q}`;
  }
  return buildEngineSearchUrl(`${siteKey} ${query}`.trim());
}

export function resolveLiveNavigationTarget(
  prompt: string,
  openTabs: BrowserTab[],
  activeTabId: string,
  webSearchEnabled = false
): LiveNavigationTarget | null {
  const trimmed = prompt.trim();
  if (!trimmed) return null;

  // Never navigate away when asking about mail, inbox, brain, summarizing the current page,
  // or requesting an open web search handled by the sidecar Web Search Harness.
  if (
    /\b(my\s+(?:latest\s+)?(?:email|emails|inbox|mail|account|calendar|messages|address|order|package)|(?:summarize|summary\s+of|explain|translate)\s+(?:this|the)\s+(?:page|tab|article|email|site)|what\s+do\s+i\s+need\s+to\s+deal\s+with|draft\s+a\s+reply|store\s+(?:this|the)|save\s+(?:this|the)|in\s+my\s+brain)\b/i.test(
      trimmed
    ) ||
    /\b(?:do\s+(?:a\s+)?(?:quick\s+)?web\s+search|web\s+search|search\s+(?:on\s+)?the\s+web|search\s+online|look\s+(?:that|it|this)?\s*up\s+online|google\s+(?:that|it|this))\b/i.test(
      trimmed
    )
  ) {
    return null;
  }

  const siteTabs = openTabs.filter(
    (t) =>
      t.is_open &&
      t.kind !== "mail" &&
      t.kind !== "compose" &&
      !t.url.startsWith("satzmail://") &&
      !t.url.startsWith("about:")
  );
  const activeSiteTab =
    siteTabs.find((t) => t.id === activeTabId) ?? siteTabs[0] ?? null;

  // 1. Pattern: "find/search/look for/show me <query> on/at/in/from <site>"
  const onSiteMatch = trimmed.match(
    /^(?:can\s+you\s+|please\s+)?(?:find(?:\s+me)?(?:\s+some)?|search(?:\s+for)?|look\s+(?:up|for)|show(?:\s+me)?(?:\s+some)?|get(?:\s+me)?(?:\s+some)?|browse(?:\s+for)?)\s+(.+?)\s+(?:on|at|in|from)\s+([a-zA-Z0-9.-]+)\s*[?.!]*$/i
  );
  if (onSiteMatch) {
    const rawQuery = onSiteMatch[1]
      .replace(/^(?:some|any|a\s+few|good|best|new)\s+/i, "")
      .trim();
    const rawSite = onSiteMatch[2].trim().toLowerCase();
    const matchingTab =
      siteTabs.find((t) => extractDomain(t.url).toLowerCase().includes(rawSite)) ??
      activeSiteTab;
    const matchedOrigin = matchingTab ? getOriginFromUrl(matchingTab.url) : "";
    const targetUrl = buildSiteSearchUrl(rawSite, rawQuery || trimmed, matchedOrigin);
    return {
      targetUrl,
      existingTabId: matchingTab ? matchingTab.id : null,
      label: `${rawSite}: ${rawQuery}`,
    };
  }

  // 2. Pattern: "search <site> for <query>" or "go to <site> and find <query>"
  const siteFirstMatch = trimmed.match(
    /^(?:can\s+you\s+|please\s+)?(?:search|check|go\s+to|open|visit)\s+([a-zA-Z0-9.-]+)\s+(?:for|and\s+(?:find|search\s+for|look\s+for|show\s+me))\s+(.+?)\s*[?.!]*$/i
  );
  if (siteFirstMatch) {
    const rawSite = siteFirstMatch[1].trim().toLowerCase();
    const rawQuery = siteFirstMatch[2]
      .replace(/^(?:some|any|a\s+few)\s+/i, "")
      .trim();
    const matchingTab =
      siteTabs.find((t) => extractDomain(t.url).toLowerCase().includes(rawSite)) ??
      activeSiteTab;
    const matchedOrigin = matchingTab ? getOriginFromUrl(matchingTab.url) : "";
    const targetUrl = buildSiteSearchUrl(rawSite, rawQuery || trimmed, matchedOrigin);
    return {
      targetUrl,
      existingTabId: matchingTab ? matchingTab.id : null,
      label: `${rawSite}: ${rawQuery}`,
    };
  }

  // 3. Pattern: User has an open site tab (or mentions a known site) and asks "find me some hats", "search for winter jackets", "show me ..."
  const discoveryMatch = trimmed.match(
    /^(?:can\s+you\s+|please\s+)?(?:find(?:\s+me)?(?:\s+some)?|search(?:\s+for)?|look\s+(?:up|for)|show(?:\s+me)?(?:\s+some)?|browse(?:\s+for)?)\s+(.+?)\s*[?.!]*$/i
  );
  if (discoveryMatch) {
    let rawQuery = discoveryMatch[1]
      .replace(/^(?:some|any|a\s+few)\s+/i, "")
      .replace(/\s+(?:then|please)[?.!]*$/i, "")
      .trim();

    if (
      !rawQuery ||
      /^(?:that|this|it|them|those|these|the\s+same)(?:\s+(?:then|now|please))?$/i.test(
        rawQuery
      )
    ) {
      return null;
    }

    // Check if a known brand/site is mentioned anywhere inside rawQuery
    const knownSites = [
      "zalando",
      "amazon",
      "ebay",
      "github",
      "youtube",
      "wikipedia",
      "reddit",
      "asos",
      "otto",
      "ikea",
      "mediamarkt",
      "booking",
    ];
    const mentionedSite = knownSites.find((ks) =>
      new RegExp(`\\b${ks}\\b`, "i").test(rawQuery)
    );
    if (mentionedSite) {
      rawQuery = rawQuery
        .replace(new RegExp(`\\b(?:on|at|in|from)?\\s*${mentionedSite}\\b`, "gi"), "")
        .trim();
      const matchingTab =
        siteTabs.find((t) =>
          extractDomain(t.url).toLowerCase().includes(mentionedSite)
        ) ?? activeSiteTab;
      const matchedOrigin = matchingTab ? getOriginFromUrl(matchingTab.url) : "";
      const targetUrl = buildSiteSearchUrl(
        mentionedSite,
        rawQuery || discoveryMatch[1],
        matchedOrigin
      );
      return {
        targetUrl,
        existingTabId: matchingTab ? matchingTab.id : null,
        label: `${mentionedSite}: ${rawQuery || discoveryMatch[1]}`,
      };
    }

    if (activeSiteTab) {
      const dom = extractDomain(activeSiteTab.url);
      if (!/^(?:duckduckgo\.com|google\.[a-z.]+|bing\.com)$/i.test(dom)) {
        const origin = getOriginFromUrl(activeSiteTab.url);
        const targetUrl = buildSiteSearchUrl(dom, rawQuery, origin);
        return {
          targetUrl,
          existingTabId: activeSiteTab.id,
          label: `${dom}: ${rawQuery}`,
        };
      }
    }

    // For general open-web queries with no named site, let the sidecar Web Search Harness
    // fetch sources and render clickable page previews without hijacking a DuckDuckGo SERP tab.
    void webSearchEnabled;
    return null;
  }

  return null;
}

export function getAvailableModelsForPicker(): Array<{
  id: LocalModelId;
  label: string;
}> {
  const cfg = state.modelConfig ?? state.sidecar.model_config ?? null;
  const lm = cfg?.local_models ?? null;
  const gemmaReady = lm
    ? Boolean(lm.gemma_ready)
    : state.sidecar.models.find((m) => m.id === "gemma-4-e4b")?.state !== "missing";
  const hertzReady = lm
    ? Boolean(lm.hertz_ready)
    : state.sidecar.models.find((m) => m.id === "hertz (reader)")?.state !== "missing";

  const base: Array<{ id: LocalModelId; label: string }> = [];
  const seen = new Set<string>();
  const pushItem = (id: LocalModelId, label: string) => {
    if (!id || seen.has(id)) return;
    seen.add(id);
    base.push({ id, label });
  };

  if (gemmaReady) {
    pushItem("gemma-4-e4b", "gemma-4-e4b (local)");
  }
  for (const item of lm?.custom_llms ?? []) {
    pushItem(
      item.id,
      item.ready ? `${item.label} (local)` : `${item.label} (local · invalid)`
    );
  }

  pushItem(
    "planck3 (web)",
    lm?.planck_reader_source === "shipped"
      ? "planck3 (web · local shipped)"
      : "planck3 (web · local)"
  );
  pushItem(
    "hertz (reader)",
    hertzReady ? "hertz (reader · local)" : "hertz (reader · not installed)"
  );
  pushItem(
    "planck (reader)",
    lm?.planck_reader_source === "shipped"
      ? "planck (reader · local shipped)"
      : "planck (reader · local)"
  );
  if (!gemmaReady) {
    pushItem("gemma-4-e4b", "gemma-4-e4b (local · not installed)");
  }

  for (const prov of cfg?.cloud_providers ?? []) {
    if (!prov.configured && (!prov.models || prov.models.length === 0)) continue;
    for (const m of prov.models ?? []) {
      if (m.id && !seen.has(m.id)) {
        seen.add(m.id);
        base.push({
          id: m.id,
          label: m.id,
        });
      }
    }
  }
  if (state.selectedModel && !seen.has(state.selectedModel)) {
    base.push({ id: state.selectedModel, label: state.selectedModel });
  }
  return base;
}

const NON_GENERATIVE_COMPOSE_MODELS = new Set<string>([
  "planck3 (web)",
  "hertz (reader)",
  "planck (reader)",
]);

export function getComposeModelsForPicker(): Array<{
  id: LocalModelId;
  label: string;
}> {
  const models = getAvailableModelsForPicker().filter(
    (m) => !NON_GENERATIVE_COMPOSE_MODELS.has(m.id)
  );
  if (models.length === 0) {
    return [{ id: "gemma-4-e4b", label: "gemma-4-e4b (local)" }];
  }
  return models;
}

export function getDefaultComposeModelId(): LocalModelId {
  const allowed = getComposeModelsForPicker();
  if (allowed.some((m) => m.id === state.selectedModel)) {
    return state.selectedModel;
  }
  return allowed[0]?.id ?? "gemma-4-e4b";
}

export function hasAnyGenerativeModelConfigured(
  cfg?: ModelManagementConfig | null
): boolean {
  const effectiveCfg = cfg ?? state.modelConfig ?? state.sidecar.model_config ?? null;
  const lm = effectiveCfg?.local_models ?? null;
  const gemmaReady = lm
    ? Boolean(lm.gemma_ready)
    : state.sidecar.models.some((m) => m.id === "gemma-4-e4b" && m.state !== "missing");
  if (gemmaReady) return true;
  if ((lm?.custom_llms ?? []).some((m) => Boolean(m.ready))) return true;
  if (
    (effectiveCfg?.cloud_providers ?? []).some(
      (p) => Boolean(p.configured) || (p.models?.length ?? 0) > 0
    )
  ) {
    return true;
  }
  return false;
}

/**
 * Syncs `state.selectedModel` to Settings' configured `roles.chat` (or backend
 * `effective_chat` when Gemma is not installed locally), falling back cleanly
 * to `planck3 (web)` when no local LLM or cloud API key is configured yet.
 */
export function syncConfiguredChatModel(
  cfg?: ModelManagementConfig | null,
  force = false
): boolean {
  const effectiveCfg = cfg ?? state.modelConfig ?? state.sidecar.model_config ?? null;
  if (effectiveCfg) {
    state.modelConfig = effectiveCfg;
    if (effectiveCfg.local_models?.downloads) {
      state.hfDownloads = effectiveCfg.local_models.downloads;
    }
    if (state.sidecar) {
      state.sidecar.model_config = effectiveCfg;
    }
  }
  if (force) {
    state.userOverrodeModelInSession = false;
  }
  const configuredChat =
    effectiveCfg?.roles?.effective_chat?.trim() ||
    effectiveCfg?.roles?.chat?.trim();
  const desiredChat: LocalModelId | "" =
    configuredChat === "gemma-4-e4b" && !hasAnyGenerativeModelConfigured(effectiveCfg)
      ? "planck3 (web)"
      : ((configuredChat || "") as LocalModelId | "");
  if (!desiredChat) return false;
  if (!state.userOverrodeModelInSession && state.selectedModel !== desiredChat) {
    state.selectedModel = desiredChat;
    return true;
  }
  return false;
}

export function getActiveStream(convId?: string | null): ConvStreamState | null {
  const cid = convId ?? state.activeDetail?.conversation.id ?? "";
  if (!cid) return null;
  return state.streamsByConv[cid] ?? null;
}

export function isConvStreaming(convId?: string | null): boolean {
  return Boolean(getActiveStream(convId));
}

export function hasAnyActiveStream(): boolean {
  return Object.keys(state.streamsByConv).length > 0;
}

export function getModelPrivacySummary(modelId: string): string {
  const m = (modelId || "").toLowerCase();
  if (m.startsWith("gemini:") || m.startsWith("gemini-")) {
    return t("privacy.badge.cloud_gemini");
  }
  if (m.startsWith("anthropic:") || m.startsWith("claude-")) {
    return t("privacy.badge.cloud_anthropic");
  }
  if (m.startsWith("openai:") || m.startsWith("gpt-") || m.startsWith("o1") || m.startsWith("o3") || m.startsWith("o4")) {
    return t("privacy.badge.cloud_openai");
  }
  if (m.startsWith("mistral:")) {
    return t("privacy.badge.cloud_mistral");
  }
  if (m.includes("cloud")) {
    return t("privacy.badge.cloud_generic");
  }
  return t("privacy.badge.local_only");
}

export function isContentLanguageAllowed(langCode: string | null | undefined): boolean {
  const norm = normalizeLangTag((langCode || "").trim());
  if (!norm) return true;
  const known = state.contentTranslationConfig?.known_languages;
  if (!known || !known.length) {
    return norm === "en";
  }
  const base = norm.split("-")[0];
  return known.some((k) => {
    const kn = normalizeLangTag(k);
    return kn === norm || kn.split("-")[0] === base;
  });
}

const openingTabTimers = new Map<string, number>();

export function markTabOpening(tabId: string, durationMs = 1150): void {
  const cleanId = (tabId || "").trim();
  if (!cleanId) return;
  const now = Date.now();
  state.openingTabUntil[cleanId] = {
    startedAt: now,
    expiresAt: now + durationMs,
  };
  const existingTimer = openingTabTimers.get(cleanId);
  if (existingTimer !== undefined) {
    window.clearTimeout(existingTimer);
  }
  const timerId = window.setTimeout(() => {
    openingTabTimers.delete(cleanId);
    delete state.openingTabUntil[cleanId];
    const el = document.querySelector(
      `#region-tab-strip [data-site-tab-id="${CSS.escape(cleanId)}"]`
    );
    el?.classList.remove("tab-opening");
  }, durationMs + 30);
  openingTabTimers.set(cleanId, timerId);
}

export function getTabOpeningElapsedMs(tabId: string): number | null {
  const entry = state.openingTabUntil[tabId];
  if (!entry) return null;
  const now = Date.now();
  if (now >= entry.expiresAt) {
    delete state.openingTabUntil[tabId];
    return null;
  }
  return Math.max(0, now - entry.startedAt);
}

/**
 * Returns true for dedicated private workspace chat origins where Start's
 * global default Web search toggle should remain opt-in per conversation.
 */
export function isPrivateChatOrigin(origin?: string | null): boolean {
  return origin === "mail" || origin === "drives" || origin === "notes";
}

/**
 * Resolves the effective Web search toggle state for a conversation composer
 * and send path without letting Start's Web default leak into Mail/Drives/Notes.
 */
export function isEffectiveWebEnabledForConv(
  convId?: string | null,
  origin?: string | null
): boolean {
  if (origin === "settings" || origin === "news_settings") return false;
  if (isPrivateChatOrigin(origin)) {
    return Boolean(convId && state.privateOriginWebEnabled[convId]);
  }
  return state.webSearchEnabled;
}
