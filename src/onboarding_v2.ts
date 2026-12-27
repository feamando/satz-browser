/**
 * v0.42 Onboarding Refresh: the registry-driven flow (flag `onboarding.v2`, v1.md §2). Steps come from
 * src/onboarding_steps.ts; this module renders them, keeps the flow position and writes the per-profile record.
 *
 * PIN rule: the PIN typed in `ob.profile.create` lives only in `pendingPin` (module memory) until `ob.unlock`
 * finishes or is skipped, a lock happens, or the flow closes. It is never written to state, localStorage,
 * satz_meta, telemetry or logs.
 */
import {
  apiAddBookmark,
  apiGetNotificationSettings,
  apiListBookmarks,
  apiPickPasswordImportCsvFile,
  apiSetNotificationSettings,
  sidecarBookmarkImportParse,
  sidecarBookmarkImportSources,
  sidecarCommitPasswordCsvImport,
  sidecarGetPersonalizationSettings,
  sidecarGetProfileOnboarding,
  sidecarHistoryImportSources,
  sidecarHistorySetSettings,
  sidecarOnboardingEvent,
  sidecarOnboardingInterests,
  sidecarOnboardingTopics,
  sidecarPasswordImportGuides,
  sidecarPostProfileOnboarding,
  sidecarPreviewPasswordCsvImport,
} from "./api";
import { icon } from "./design-system/icons";
import { armCreatePhoto, bindCreatePhotoField, renderCreatePhotoFieldHtml } from "./profile_photo_ui";
import {
  deviceAuthAvailable,
  deviceAuthEnroll,
  deviceUnlockEnrolled,
  deviceUnlockLabel,
  refreshDeviceAuth,
  refreshPlatformDeviceAuth,
} from "./device_unlock";
import { agentSearchLine, importHistoryFromSource, loadHistorySettings } from "./history_view";
import { t, tCount, tDynamic, type UiKey } from "./i18n";
import {
  bindOnboardingLanguageSelect,
  bindOnboardingModelControls,
  bindOnboardingTablistKeys,
  clearOnboardingModelDrafts,
  onboardingModelStatus,
  refreshGuestChatCount,
  rememberOnboardingReturnFocus,
  renderOnboardingCloudBodyHtml,
  renderOnboardingKeepChatsHtml,
  renderOnboardingLanguageSelectHtml,
  renderOnboardingLocalBodyHtml,
  renderOnboardingModelStatusBanner,
  restoreOnboardingReturnFocus,
  trapOnboardingFocus,
  type OnboardingActions,
} from "./onboarding";
import {
  getOnboardingStep,
  perProfileSetupSteps,
  registerOnboardingStepRenderers,
  whatsNewSteps,
  type OnboardingAvailabilityContext,
  type OnboardingStepContext,
} from "./onboarding_steps";
import { bindProfileUploadSectionEvents, renderProfileUploadSectionHtml } from "./profile_prompt";
import {
  escapeHtml,
  getAutoUpdateCheckPref,
  getAutoUpdateDownloadPref,
  getOnboardingTourDonePref,
  IS_MAC,
  isAppLocked,
  isGuestSession,
  isHistoryV1Enabled,
  isOnboardingV2Enabled,
  ONBOARDING_CHECKLIST_EVENT,
  ONBOARDING_SCHEMA_VERSION,
  setAutoUpdateCheckPref,
  setAutoUpdateDownloadPref,
  getSearchEngineLabel,
  SEARCH_ENGINE_IDS,
  type SearchEngineId,
  state,
} from "./state";
import type { ProfileOnboardingRecord, ProfilePersonalizationSettings } from "./types";

export interface OnboardingV2Host extends OnboardingActions {
  onStartGuest: () => void;
  /** Escape / close of Welcome when profiles exist and none is unlocked: back to the startup lock. */
  onCancelToLock: () => void;
  onOpenLockSettings: () => void;
  onOpenMailSetup: () => void;
  onFlowClosed: () => void;
  onStartTour: () => void;
  onBookmarksImported: () => void | Promise<void>;
  onUpdatePersonalization: (
    patch: Partial<
      Pick<
        ProfilePersonalizationSettings,
        "learn_from_activity" | "share_interest_summary_cloud" | "search_personalization" | "mail_notes_summary_mode"
      >
    >
  ) => Promise<void>;
  onToggleAutoUpdateCheck?: (enabled: boolean) => void | Promise<void>;
}

const CHECKLIST_IDS = ["finish_setup", "mail", "notes", "voice", "command_bar", "notifications", "history", "tour"] as const;
type ChecklistId = (typeof CHECKLIST_IDS)[number];

let host: OnboardingV2Host | null = null;
let pendingPin = "";
let createNameDraft = "";
let createError = "";
let unlockStatus: "" | "enrolled" | "error" = "";
let unlockError = "";
let unlockBusy = false;
let modelChoice: "local" | "cloud" | "later" | null = null;
let lastRenderedStep = "";
let lastStepShownAt = 0;
let whatsNewHiddenThisSession = false;
const pendingChecklist = new Set<ChecklistId>();
let checklistListenerBound = false;

const importUi = {
  loaded: false,
  loading: false,
  bmSources: [] as import("./types").BookmarkImportSource[],
  histSources: [] as import("./types").HistoryImportSource[],
  guides: [] as import("./types").PasswordImportGuide[],
  openGuide: "",
  results: {} as Record<string, string>,
  busy: "",
  bmPath: "",
};

const interestsUi = {
  loaded: false,
  loading: false,
  topics: [] as import("./types").OnboardingTopic[],
  selected: new Set<string>(),
  custom: [] as string[],
  busy: false,
  error: "",
};

let privacyLoaded = false;

let platformAuthChecked = false;

export function registerOnboardingV2Host(h: OnboardingV2Host): void {
  host = h;
  if (!platformAuthChecked) {
    // Local host query (no network): lets "Step N of M" count ob.unlock before the profile exists.
    // Platform availability only: this must never drop other profiles' cached enrollment (lock screen button).
    platformAuthChecked = true;
    void refreshPlatformDeviceAuth().then((changed) => {
      if (changed && state.onboardingStep !== null) renderOnboardingV2Overlay();
    });
  }
  if (!checklistListenerBound && typeof window !== "undefined") {
    checklistListenerBound = true;
    window.addEventListener(ONBOARDING_CHECKLIST_EVENT, (e) => {
      const item = String((e as CustomEvent<{ item?: string }>).detail?.item || "");
      if ((CHECKLIST_IDS as readonly string[]).includes(item)) recordOnboardingChecklistEvent(item as ChecklistId);
    });
  }
}

/** Drop the in-memory PIN and per-profile UI caches (lock, profile switch, flow end). */
export function clearOnboardingPendingSecrets(): void {
  pendingPin = "";
  unlockStatus = "";
  unlockError = "";
}

export function resetOnboardingV2ForLock(): void {
  clearOnboardingPendingSecrets();
  state.profileOnboarding = null;
  importUi.loaded = false;
  importUi.bmSources = [];
  importUi.histSources = [];
  importUi.results = {};
  importUi.openGuide = "";
  importUi.bmPath = "";
  interestsUi.selected.clear();
  interestsUi.custom = [];
  interestsUi.error = "";
  privacyLoaded = false;
  pendingChecklist.clear();
  whatsNewHiddenThisSession = false;
}

function isUnlocked(): boolean {
  return Boolean(state.knowledge.profile?.unlocked && state.knowledge.profile?.active_profile) && !isAppLocked();
}

function activeProfileId(): string {
  return state.knowledge.profile?.active_profile?.id ?? state.knowledge.profile?.active_profile_id ?? "";
}

function activeProfileName(): string {
  return state.knowledge.profile?.active_profile?.name || t("onboard.profile_fallback");
}

function availCtx(): OnboardingAvailabilityContext {
  const pid = activeProfileId();
  return {
    deviceAuthAvailable: deviceAuthAvailable() && !(pid && deviceUnlockEnrolled(pid)),
    hasCloudModel: onboardingModelStatus().hasCloudChat,
    historyEnabled: isHistoryV1Enabled(),
    guest: isGuestSession(),
    unlocked: isUnlocked(),
  };
}

function perProfileIds(opts?: { excludeUnlock?: boolean }): string[] {
  return perProfileSetupSteps(availCtx())
    .map((s) => s.id as string)
    .filter((id) => !(opts?.excludeUnlock && id === "ob.unlock"));
}

function sendEvent(ev: Parameters<typeof sidecarOnboardingEvent>[0]): void {
  void sidecarOnboardingEvent(ev);
}

function stepMs(): number {
  return lastStepShownAt > 0 ? Math.max(0, Date.now() - lastStepShownAt) : 0;
}

// ---------- Flow control ----------

function openFlow(mode: "full" | "sheet" | "whatsnew", stepIds: string[], index = 0): void {
  if (stepIds.length === 0) return;
  rememberOnboardingReturnFocus();
  state.onboardingFlow = {
    mode,
    stepIds,
    index: Math.max(0, Math.min(index, stepIds.length - 1)),
    profileId: activeProfileId() || null,
    completed: [],
    skipped: [],
    stepShownAt: Date.now(),
  };
  state.onboardingStep = "flow";
  state.profilePromptOpen = true;
  state.profilePromptDismissed = false;
  renderOnboardingV2Overlay();
}

/** Welcome "Get started": profile creation plus the per-profile steps, with "Step N of M" over the shown steps. */
export function startOnboardingV2CreateFlow(): void {
  const ids = ["ob.profile.create", ...perProfileIds()];
  openFlow("full", ids, 0);
}

function currentStepId(): string {
  const f = state.onboardingFlow;
  return f ? f.stepIds[f.index] ?? "" : "";
}

function leaveStep(kind: "completed" | "skipped" | "back"): void {
  const f = state.onboardingFlow;
  if (!f) return;
  const id = currentStepId();
  if (id === "ob.unlock") clearOnboardingPendingSecrets();
  sendEvent({ event: kind === "completed" ? "step_completed" : kind === "skipped" ? "step_skipped" : "step_back", step: id, ms: stepMs() });
  if (kind === "completed") {
    if (!f.completed.includes(id)) f.completed.push(id);
    f.skipped = f.skipped.filter((x) => x !== id);
  } else if (kind === "skipped") {
    if (!f.skipped.includes(id) && !f.completed.includes(id)) f.skipped.push(id);
  }
}

function goNext(kind: "completed" | "skipped" = "completed"): void {
  const f = state.onboardingFlow;
  if (!f) return;
  leaveStep(kind);
  if (f.index >= f.stepIds.length - 1) {
    void finishFlow(true);
    return;
  }
  f.index += 1;
  f.stepShownAt = Date.now();
  renderOnboardingV2Overlay();
}

function goBack(): void {
  const f = state.onboardingFlow;
  if (!f) return;
  if (f.index === 0 && currentStepId() === "ob.profile.create") {
    leaveStep("back");
    state.onboardingFlow = null;
    state.onboardingStep = "welcome";
    clearOnboardingPendingSecrets();
    renderOnboardingV2Overlay();
    return;
  }
  if (!canGoBack()) return;
  leaveStep("back");
  f.index -= 1;
  f.stepShownAt = Date.now();
  renderOnboardingV2Overlay();
}

function canGoBack(): boolean {
  const f = state.onboardingFlow;
  if (!f) return false;
  if (f.index === 0) return currentStepId() === "ob.profile.create";
  return f.stepIds[f.index - 1] !== "ob.profile.create";
}

async function persistFlow(finished: boolean): Promise<void> {
  const f = state.onboardingFlow;
  if (!f || !isUnlocked()) return;
  const completed = f.completed.filter((id) => id !== "ob.profile.create");
  const skipped = f.skipped.filter((id) => !completed.includes(id));
  const res = await sidecarPostProfileOnboarding({
    completed,
    skipped,
    version: ONBOARDING_SCHEMA_VERSION,
    ...(finished ? { finished: true } : {}),
  });
  if (res.ok && res.onboarding) state.profileOnboarding = res.onboarding;
}

/** Close the flow. `finished` = reached the end (Continue on the last step); otherwise progress is saved. */
async function finishFlow(finished: boolean): Promise<void> {
  const f = state.onboardingFlow;
  clearOnboardingPendingSecrets();
  clearOnboardingModelDrafts();
  state.onboardingFlow = null;
  state.onboardingStep = null;
  state.profilePromptOpen = false;
  state.profilePromptDismissed = false;
  lastRenderedStep = "";
  renderOnboardingV2Overlay();
  if (f) {
    state.onboardingFlow = f;
    await persistFlow(finished || f.mode !== "full");
    state.onboardingFlow = null;
  }
  host?.onFlowClosed();
}

/** Called by main after a successful create. Full flow: advance past `ob.profile.create`; else open the sheet. */
export function onboardingV2AfterProfileCreated(pin: string): void {
  if (!isOnboardingV2Enabled()) return;
  const f = state.onboardingFlow;
  const unlockAvailable = availCtx().deviceAuthAvailable;
  pendingPin = unlockAvailable ? pin : "";
  if (f && f.mode === "full" && currentStepId() === "ob.profile.create") {
    if (!f.completed.includes("ob.profile.create")) f.completed.push("ob.profile.create");
    sendEvent({ event: "step_completed", step: "ob.profile.create", ms: stepMs() });
    // Rebuild the remainder now that the profile exists (availability can depend on it).
    f.stepIds = ["ob.profile.create", ...perProfileIds()];
    f.profileId = activeProfileId() || null;
    f.index = Math.min(1, f.stepIds.length - 1);
    f.stepShownAt = Date.now();
    if (f.stepIds.length <= 1) {
      void finishFlow(true);
      return;
    }
    state.onboardingStep = "flow";
    state.profilePromptOpen = true;
    renderOnboardingV2Overlay();
    return;
  }
  // Second profile (Settings, rail, Home, lock screen): the same per-profile steps as a compact sheet (A11).
  openFlow("sheet", perProfileIds(), 0);
}

/** Called by main after a successful `.satzprofile` import: only the per-profile steps this bundle has not done. */
export async function onboardingV2AfterProfileImported(): Promise<void> {
  if (!isOnboardingV2Enabled()) return;
  clearOnboardingPendingSecrets();
  await loadProfileOnboardingState();
  const rec = state.profileOnboarding;
  const done = new Set([...(rec?.completed ?? []), ...(rec?.skipped ?? [])]);
  const remaining = perProfileIds({ excludeUnlock: true }).filter((id) => !done.has(id));
  if (remaining.length > 0) openFlow("full", remaining, 0);
}

export function isOnboardingV2FlowOpen(): boolean {
  return state.onboardingStep === "flow" && Boolean(state.onboardingFlow);
}

/** Escape: Welcome keeps its v0.39 meaning (handled by main); create goes back; a per-profile step is skipped. */
export function onboardingV2HandleEscape(): boolean {
  if (!isOnboardingV2FlowOpen()) return false;
  const id = currentStepId();
  if (id === "ob.profile.create") {
    goBack();
    return true;
  }
  goNext("skipped");
  return true;
}

// ---------- Per-profile record, checklist and whatsnew ----------

/** After unlock: read `/profile/onboarding`; the first read of an older profile migrates it (legacy tour flag once). */
export async function loadProfileOnboardingState(): Promise<void> {
  if (!isOnboardingV2Enabled() || !isUnlocked() || isGuestSession()) {
    state.profileOnboarding = null;
    return;
  }
  const res = await sidecarGetProfileOnboarding();
  if (!res.available || !res.onboarding) {
    state.profileOnboarding = null;
    return;
  }
  let rec: ProfileOnboardingRecord = res.onboarding;
  const pid = activeProfileId();
  // Refresh this profile only; other profiles keep their cached status (no pruning).
  if (pid) await refreshDeviceAuth([pid], { prune: false });
  const enrolled = Boolean(pid && deviceUnlockEnrolled(pid));
  if (!res.exists) {
    const mig = await sidecarPostProfileOnboarding({
      legacy_tour_done: getOnboardingTourDonePref(),
      ...(enrolled ? { completed: ["ob.unlock"] } : {}),
    });
    if (mig.ok && mig.onboarding) rec = mig.onboarding;
  } else if (enrolled && !rec.completed.includes("ob.unlock")) {
    const up = await sidecarPostProfileOnboarding({ completed: ["ob.unlock"] });
    if (up.ok && up.onboarding) rec = up.onboarding;
  }
  state.profileOnboarding = rec;
  if (pendingChecklist.size > 0) {
    const items = [...pendingChecklist];
    pendingChecklist.clear();
    for (const it of items) recordOnboardingChecklistEvent(it);
  }
}

/** A real-use event completes a checklist item (never a click on the card itself). */
export function recordOnboardingChecklistEvent(item: ChecklistId): void {
  if (!isOnboardingV2Enabled() || !isUnlocked() || isGuestSession()) return;
  const rec = state.profileOnboarding;
  if (!rec) {
    pendingChecklist.add(item);
    return;
  }
  if (rec.checklist[item] === "done") return;
  rec.checklist = { ...rec.checklist, [item]: "done" };
  sendEvent({ event: "checklist_item", item, state: "done" });
  void sidecarPostProfileOnboarding({ checklist: { [item]: "done" } }).then((res) => {
    if (res.ok && res.onboarding && state.profileOnboarding) state.profileOnboarding = res.onboarding;
  });
}

/** v0.42 D5: tour state goes to the profile record; finishing it also completes the checklist item. */
export function onboardingTourEnded(reachedEnd: boolean): void {
  if (!isOnboardingV2Enabled() || !isUnlocked() || isGuestSession() || !state.profileOnboarding) return;
  state.profileOnboarding.tour = reachedEnd ? "done" : "dismissed";
  void sidecarPostProfileOnboarding({ tour: reachedEnd ? "done" : "dismissed" });
  if (reachedEnd) recordOnboardingChecklistEvent("tour");
}

export function onboardingTourStopShown(stop: string): void {
  if (!stop) return;
  sendEvent({ event: "tour_stop_shown", stop });
}

function remainingSetupSteps(rec: ProfileOnboardingRecord): string[] {
  const done = new Set(rec.completed);
  return perProfileIds({ excludeUnlock: !availCtx().deviceAuthAvailable }).filter((id) => !done.has(id));
}

function derivedChecklistDone(id: ChecklistId): boolean {
  switch (id) {
    case "mail":
      return state.mailAccounts.length > 0;
    case "notes":
      return (state.notesTotalCount || 0) > 0;
    case "notifications":
      try {
        return typeof Notification !== "undefined" && Notification.permission === "granted";
      } catch {
        return false;
      }
    default:
      return false;
  }
}

function checklistLabel(id: ChecklistId, rec: ProfileOnboardingRecord): string {
  switch (id) {
    case "finish_setup":
      return tCount("onboard.v2.check_finish", Math.max(1, remainingSetupSteps(rec).length));
    case "mail":
      return t("onboard.v2.check_mail");
    case "notes":
      return t("onboard.v2.check_notes");
    case "voice":
      return t("onboard.v2.check_voice");
    case "command_bar":
      return t("onboard.v2.check_command_bar", { shortcut: `${IS_MAC ? "Cmd" : "Ctrl"}+K` });
    case "notifications":
      return t("onboard.v2.check_notifications");
    case "history":
      return t("history.onboard_checklist_item", { shortcut: IS_MAC ? "Cmd+Y" : "Ctrl+H" });
    case "tour":
      return t("onboard.v2.check_tour");
  }
}

function visibleChecklistItems(rec: ProfileOnboardingRecord): Array<{ id: ChecklistId; done: boolean }> {
  const out: Array<{ id: ChecklistId; done: boolean }> = [];
  for (const id of CHECKLIST_IDS) {
    if (id === "history" && !isHistoryV1Enabled()) continue;
    const st = rec.checklist[id];
    if (st === "dismissed") continue;
    if (id === "finish_setup") {
      if (remainingSetupSteps(rec).length === 0) continue;
      out.push({ id, done: false });
      continue;
    }
    const done = st === "done" || derivedChecklistDone(id) || (id === "tour" && rec.tour === "done");
    if (done && st !== "done") recordOnboardingChecklistEvent(id);
    out.push({ id, done });
  }
  return out;
}

function homeCardsAllowed(): boolean {
  return (
    isOnboardingV2Enabled() && isUnlocked() && !isGuestSession() && Boolean(state.profileOnboarding) && !isOnboardingV2FlowOpen()
  );
}

/** Home: "Get started" (`ob.checklist`) for v2 profiles and "New to set up" (`ob.whatsnew`) for older ones. */
export function renderOnboardingHomeCardsHtml(): string {
  if (!homeCardsAllowed()) return "";
  const rec = state.profileOnboarding!;
  const parts: string[] = [];
  const newer = whatsNewSteps(rec.version, [...rec.completed, ...rec.skipped], availCtx());
  if (rec.version < ONBOARDING_SCHEMA_VERSION && newer.length > 0 && !whatsNewHiddenThisSession) {
    parts.push(`
      <section class="card ob-whatsnew-card" id="ob-whatsnew-card" aria-labelledby="ob-wn-title">
        <div class="card-h"><b id="ob-wn-title">${escapeHtml(t("onboard.v2.whatsnew_title"))}</b>
          <span class="end"><button type="button" class="ibtn ibtn--s" id="ob-whatsnew-close-btn" aria-label="${escapeHtml(t("onboard.v2.whatsnew_dismiss_aria"))}">${icon("x", "ico-sm")}</button></span>
        </div>
        <p class="ob-lede">${escapeHtml(t("onboard.v2.whatsnew_lede"))}</p>
        <ul class="ob-check">
          ${newer.map((s) => `<li data-ob-whatsnew-step="${escapeHtml(s.id)}"><span class="ob-tick" aria-hidden="true"></span><span>${escapeHtml(t(`onboard.v2.whatsnew_${s.id.replace(/^ob\./, "")}` as UiKey))}</span></li>`).join("")}
        </ul>
        <div class="form-row">
          <button type="button" class="btn btn--primary" id="ob-whatsnew-start-btn">${escapeHtml(tCount("onboard.v2.whatsnew_start", newer.length))}</button>
          <button type="button" class="btn btn--ghost" id="ob-whatsnew-dismiss-btn">${escapeHtml(t("onboard.v2.not_now"))}</button>
        </div>
      </section>
    `);
  }
  if (rec.version >= ONBOARDING_SCHEMA_VERSION) {
    const items = visibleChecklistItems(rec);
    const doneCount = items.filter((i) => i.done).length;
    if (items.length > 0 && doneCount < items.length) {
      const pct = Math.round((doneCount / items.length) * 100);
      parts.push(`
        <section class="card ob-checklist-card" id="ob-checklist-card" aria-labelledby="ob-cl-title">
          <div class="card-h"><b id="ob-cl-title">${escapeHtml(t("onboard.v2.checklist_title"))}</b>
            <span class="end"><span class="badge soft">${escapeHtml(t("onboard.v2.checklist_count", { done: doneCount, total: items.length }))}</span>
            <button type="button" class="ibtn ibtn--s" id="ob-checklist-close-btn" aria-label="${escapeHtml(t("onboard.v2.checklist_dismiss_aria"))}">${icon("x", "ico-sm")}</button></span>
          </div>
          <div class="ob-meter" aria-hidden="true"><i style="width: ${pct}%"></i></div>
          <ul class="ob-check">
            ${items
              .map((it) => {
                const action =
                  it.id === "finish_setup"
                    ? `<button type="button" class="btn btn--s" data-ob-check-action="finish_setup">${escapeHtml(t("onboard.v2.resume"))}</button>`
                    : it.id === "tour" && !it.done
                      ? `<button type="button" class="btn btn--primary btn--s" data-ob-check-action="tour">${escapeHtml(t("onboard.v2.start"))}</button>`
                      : it.id === "mail" && !it.done
                        ? `<button type="button" class="btn btn--s" data-ob-check-action="mail">${escapeHtml(t("onboard.v2.connect"))}</button>`
                        : "";
                const dismiss = it.done
                  ? ""
                  : `<button type="button" class="ibtn ibtn--s" data-ob-check-dismiss="${it.id}" aria-label="${escapeHtml(t("onboard.v2.dismiss_item_aria", { item: checklistLabel(it.id, rec) }))}">${icon("x", "ico-sm")}</button>`;
                return `<li class="${it.done ? "is-done" : ""}" data-ob-check="${it.id}"><span class="ob-tick" aria-hidden="true">${it.done ? icon("check", "ico-sm") : ""}</span><span>${escapeHtml(checklistLabel(it.id, rec))}</span>${action}${dismiss}</li>`;
              })
              .join("")}
          </ul>
        </section>
      `);
    }
  }
  return parts.length > 0 ? `<div class="ob-home-cards" id="ob-home-cards">${parts.join("")}</div>` : "";
}

export function bindOnboardingHomeCards(root: ParentNode, rerender: () => void): void {
  const rec = state.profileOnboarding;
  if (!rec || !homeCardsAllowed()) return;
  root.querySelector("#ob-whatsnew-start-btn")?.addEventListener("click", () => {
    const ids = whatsNewSteps(rec.version, [...rec.completed, ...rec.skipped], availCtx()).map((s) => s.id as string);
    openFlow("whatsnew", ids, 0);
  });
  const hideWhatsNew = () => {
    whatsNewHiddenThisSession = true;
    const ids = whatsNewSteps(rec.version, [...rec.completed, ...rec.skipped], availCtx()).map((s) => s.id as string);
    void sidecarPostProfileOnboarding({ skipped: ids, version: ONBOARDING_SCHEMA_VERSION }).then((res) => {
      if (res.ok && res.onboarding) state.profileOnboarding = res.onboarding;
      rerender();
    });
    rerender();
  };
  root.querySelector("#ob-whatsnew-dismiss-btn")?.addEventListener("click", hideWhatsNew);
  root.querySelector("#ob-whatsnew-close-btn")?.addEventListener("click", hideWhatsNew);
  root.querySelectorAll<HTMLElement>("[data-ob-check-dismiss]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const id = btn.getAttribute("data-ob-check-dismiss") || "";
      if (!(CHECKLIST_IDS as readonly string[]).includes(id)) return;
      rec.checklist = { ...rec.checklist, [id]: "dismissed" };
      sendEvent({ event: "checklist_item", item: id, state: "dismissed" });
      void sidecarPostProfileOnboarding({ checklist: { [id]: "dismissed" } });
      rerender();
    });
  });
  root.querySelector("#ob-checklist-close-btn")?.addEventListener("click", () => {
    const patch: Record<string, "dismissed"> = {};
    for (const it of visibleChecklistItems(rec)) if (!it.done) patch[it.id] = "dismissed";
    rec.checklist = { ...rec.checklist, ...patch };
    void sidecarPostProfileOnboarding({ checklist: patch });
    rerender();
  });
  root.querySelectorAll<HTMLElement>("[data-ob-check-action]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const a = btn.getAttribute("data-ob-check-action");
      if (a === "finish_setup") openFlow("sheet", remainingSetupSteps(rec), 0);
      else if (a === "tour") host?.onStartTour();
      else if (a === "mail") host?.onOpenMailSetup();
    });
  });
}

/** Settings "Set up again" (replaces "Replay guided tour"): resets the per-profile steps and runs them as a sheet. */
export async function openOnboardingSetupAgain(): Promise<void> {
  if (!isOnboardingV2Enabled() || !isUnlocked() || isGuestSession()) return;
  const res = await sidecarPostProfileOnboarding({ reset: true });
  if (res.ok && res.onboarding) state.profileOnboarding = res.onboarding;
  // ob.unlock asks for the PIN again here (none is held outside the create step).
  openFlow("sheet", perProfileIds(), 0);
}

// ---------- Step renderers (registered into src/onboarding_steps.ts) ----------

const STEP_COPY: Record<string, { title: UiKey; lede?: UiKey }> = {
  "ob.profile.create": { title: "onboard.v2.create_title", lede: "onboard.v2.create_lede" },
  "ob.unlock": { title: "onboard.v2.unlock_title", lede: "onboard.v2.unlock_lede" },
  "ob.models": { title: "onboard.v2.models_title", lede: "onboard.v2.models_lede" },
  "ob.privacy": { title: "onboard.v2.privacy_title", lede: "onboard.v2.privacy_lede" },
  "ob.import": { title: "onboard.v2.import_title", lede: "onboard.v2.import_lede" },
  "ob.interests": { title: "onboard.v2.interests_title", lede: "onboard.v2.interests_lede" },
};

function lockLineHtml(): string {
  return `
    <div class="ob-lockline">
      ${icon("lock", "ico-sm")}
      <span>${escapeHtml(t("onboard.v2.lock_line", { shortcut: IS_MAC ? "Cmd+Option+L" : "Ctrl+Alt+L" }))}
        <button type="button" class="ob-link" id="ob-lock-change-btn">${escapeHtml(t("onboard.v2.change"))}</button></span>
    </div>
  `;
}

function bindLockLine(root: HTMLElement): void {
  root.querySelector("#ob-lock-change-btn")?.addEventListener("click", () => {
    void finishFlow(false).then(() => host?.onOpenLockSettings());
  });
}

function renderCreateStep(): string {
  const busy = Boolean(state.profileUnlocking);
  const dis = busy ? "disabled" : "";
  return `
    <div class="ob-form">
      ${createError ? `<div class="banner danger" role="alert">${escapeHtml(createError)}</div>` : ""}
      <div class="ob-field"><label class="ob-field-label" for="onboard-create-name">${escapeHtml(t("onboard.v2.name_label"))}</label>
        <input id="onboard-create-name" class="input" type="text" spellcheck="false" autocorrect="off" autocapitalize="off" autocomplete="off" value="${escapeHtml(createNameDraft)}" placeholder="${escapeHtml(t("profile.name_placeholder"))}" ${dis} /></div>
      ${renderCreatePhotoFieldHtml("onboard-create", { nameDraft: createNameDraft, disabled: busy })}
      <div class="ob-field"><label class="ob-field-label" for="onboard-create-pin">${escapeHtml(t("onboard.v2.pin_label"))}</label>
        <input id="onboard-create-pin" class="input pin" type="password" inputmode="numeric" maxlength="6" autocomplete="off" spellcheck="false" ${dis} /></div>
      <div class="ob-field"><label class="ob-field-label" for="onboard-create-pin2">${escapeHtml(t("onboard.v2.pin_repeat_label"))}</label>
        <input id="onboard-create-pin2" class="input pin" type="password" inputmode="numeric" maxlength="6" autocomplete="off" spellcheck="false" ${dis} /></div>
      ${renderOnboardingKeepChatsHtml()}
      <p class="ob-hint">${escapeHtml(t("onboard.v2.pin_hint"))}</p>
    </div>
  `;
}

function submitCreate(root: HTMLElement): void {
  if (state.profileUnlocking || !host) return;
  const name = ((root.querySelector("#onboard-create-name") as HTMLInputElement | null)?.value ?? createNameDraft).trim();
  const pinEl = root.querySelector("#onboard-create-pin") as HTMLInputElement | null;
  const pin2El = root.querySelector("#onboard-create-pin2") as HTMLInputElement | null;
  const pin = (pinEl?.value ?? "").trim();
  const pin2 = (pin2El?.value ?? "").trim();
  createNameDraft = name;
  if (!name) createError = t("onboard.err_name_required");
  else if (!/^\d{6}$/.test(pin)) createError = t("onboard.err_pin_6digits");
  else if (pin !== pin2) createError = t("onboard.v2.err_pin_mismatch");
  else createError = "";
  if (pinEl) pinEl.value = "";
  if (pin2El) pin2El.value = "";
  if (createError) {
    renderOnboardingV2Overlay();
    return;
  }
  const keep = Boolean((root.querySelector("#onboard-keep-chats") as HTMLInputElement | null)?.checked);
  createNameDraft = "";
  // v0.43: the optional photo is posted by main right after `/profile/create` succeeds; it never blocks creation.
  armCreatePhoto("onboard-create");
  void host.onCreateProfile(name, pin, keep);
}

function bindCreateStep(root: HTMLElement): void {
  const nameEl = root.querySelector("#onboard-create-name") as HTMLInputElement | null;
  nameEl?.addEventListener("input", () => {
    createNameDraft = nameEl.value;
  });
  refreshGuestChatCount(() => renderOnboardingV2Overlay());
  bindCreatePhotoField(root, "onboard-create", { nameInputId: "onboard-create-name" });
  root.querySelectorAll<HTMLInputElement>("#onboard-create-name, #onboard-create-pin, #onboard-create-pin2").forEach((el) => {
    el.addEventListener("keydown", (e) => {
      if (e.key !== "Enter") return;
      e.preventDefault();
      if (el.id === "onboard-create-name") (root.querySelector("#onboard-create-pin") as HTMLInputElement | null)?.focus();
      else if (el.id === "onboard-create-pin") (root.querySelector("#onboard-create-pin2") as HTMLInputElement | null)?.focus();
      else submitCreate(root);
    });
  });
}

function renderUnlockStep(): string {
  const needsPin = !pendingPin;
  const label = deviceUnlockLabel();
  return `
    <div class="ob-device">
      <span class="ob-device-ico" aria-hidden="true">${icon("lock")}</span>
      ${
        unlockStatus === "enrolled"
          ? `<div class="banner" role="status">${escapeHtml(t("onboard.v2.unlock_done", { method: label }))}</div>`
          : `
            ${needsPin ? `<div class="ob-field"><label class="ob-field-label" for="ob-unlock-pin">${escapeHtml(t("onboard.v2.pin_label"))}</label><input id="ob-unlock-pin" class="input pin" type="password" inputmode="numeric" maxlength="6" autocomplete="off" /></div>` : ""}
            <button type="button" class="btn btn--primary" id="ob-unlock-enroll-btn">${escapeHtml(t("onboard.v2.unlock_btn", { method: label }))}</button>
            <p class="ob-hint">${escapeHtml(t("onboard.v2.unlock_hint"))}</p>
          `
      }
      ${unlockStatus === "error" ? `<div class="banner danger" role="alert">${escapeHtml(unlockError || t("onboard.v2.unlock_failed"))}</div>` : ""}
    </div>
    ${lockLineHtml()}
  `;
}

function bindUnlockStep(root: HTMLElement): void {
  bindLockLine(root);
  root.querySelector("#ob-unlock-enroll-btn")?.addEventListener("click", async () => {
    const pid = activeProfileId();
    const pinInput = root.querySelector("#ob-unlock-pin") as HTMLInputElement | null;
    const pin = pendingPin || (pinInput?.value ?? "").trim();
    if (pinInput) pinInput.value = "";
    if (!pid || !/^\d{6}$/.test(pin)) {
      unlockStatus = "error";
      unlockError = t("onboard.err_pin_6digits");
      renderOnboardingV2Overlay();
      return;
    }
    unlockBusy = true;
    renderOnboardingV2Overlay();
    const res = await deviceAuthEnroll(pid, pin);
    unlockBusy = false;
    // The PIN is dropped right after the enrollment call, whatever the outcome.
    pendingPin = "";
    if (res.ok) {
      unlockStatus = "enrolled";
      unlockError = "";
      const f = state.onboardingFlow;
      if (f && !f.completed.includes("ob.unlock")) {
        f.completed.push("ob.unlock");
        f.skipped = f.skipped.filter((x) => x !== "ob.unlock");
      }
    } else {
      unlockStatus = "error";
      unlockError = t("onboard.v2.unlock_failed");
    }
    renderOnboardingV2Overlay();
  });
}

function renderModelsStep(): string {
  const st = onboardingModelStatus();
  const choice = modelChoice ?? (st.hasCloudChat ? "cloud" : st.hasActiveDownload || st.hasModelConfigured ? "local" : "later");
  const card = (id: "local" | "cloud" | "later", titleKey: UiKey, descKey: UiKey, badgeKey: UiKey | null, body: string) => `
    <div class="ob-card" data-checked="${choice === id ? "true" : "false"}">
      <button type="button" class="ob-card-h" role="radio" aria-checked="${choice === id ? "true" : "false"}" tabindex="${choice === id ? "0" : "-1"}" data-ob-model-choice="${id}">
        <span class="ob-radio" aria-hidden="true"></span><b>${escapeHtml(t(titleKey))}</b>${badgeKey ? `<span class="badge soft">${escapeHtml(t(badgeKey))}</span>` : ""}
      </button>
      <p>${escapeHtml(t(descKey))}</p>
      ${choice === id && body ? `<div class="ob-card-body">${body}</div>` : ""}
    </div>
  `;
  return `
    ${renderOnboardingModelStatusBanner()}
    <div class="ob-cards" role="radiogroup" aria-labelledby="ob-step-title">
      ${card("local", "onboard.v2.models_local", "onboard.v2.models_local_desc", "onboard.v2.models_private", choice === "local" ? renderOnboardingLocalBodyHtml() : "")}
      ${card("cloud", "onboard.v2.models_cloud", "onboard.v2.models_cloud_desc", null, choice === "cloud" ? renderOnboardingCloudBodyHtml() : "")}
      ${card("later", "onboard.v2.models_later", "onboard.v2.models_later_desc", null, "")}
    </div>
  `;
}

function bindModelsStep(root: HTMLElement): void {
  const radios = Array.from(root.querySelectorAll<HTMLElement>("[data-ob-model-choice]"));
  radios.forEach((btn, i) => {
    btn.addEventListener("click", () => {
      const v = btn.getAttribute("data-ob-model-choice");
      if (v === "local" || v === "cloud" || v === "later") {
        modelChoice = v;
        if (v === "cloud") state.onboardingModelTab = "cloud";
        if (v === "local") state.onboardingModelTab = "local";
        renderOnboardingV2Overlay();
        (document.querySelector(`[data-ob-model-choice="${v}"]`) as HTMLElement | null)?.focus();
      }
    });
    btn.addEventListener("keydown", (e) => {
      if (e.key !== "ArrowDown" && e.key !== "ArrowUp" && e.key !== "ArrowRight" && e.key !== "ArrowLeft") return;
      e.preventDefault();
      const dir = e.key === "ArrowDown" || e.key === "ArrowRight" ? 1 : -1;
      radios[(i + dir + radios.length) % radios.length]?.click();
    });
  });
  if (host) bindOnboardingModelControls(root, host, () => renderOnboardingV2Overlay());
}

function retentionChoices(): Array<[number, UiKey]> {
  return [
    [30, "settings.history.retention_30"],
    [90, "settings.history.retention_90"],
    [365, "settings.history.retention_365"],
    [0, "settings.history.retention_forever"],
  ];
}

function prow(key: string, titleHtml: string, detailHtml: string, controlHtml: string): string {
  return `<div class="ob-prow" data-ob-setting="${escapeHtml(key)}"><div class="ob-prow-main">${titleHtml}${detailHtml}</div>${controlHtml}</div>`;
}

function warnHtml(text: string): string {
  return `<div class="ob-warn"><span class="dot warn" aria-hidden="true"></span><span>${escapeHtml(text)}</span></div>`;
}

function ensurePrivacyData(): void {
  if (privacyLoaded) return;
  privacyLoaded = true;
  void Promise.all([
    sidecarGetPersonalizationSettings().then((p) => {
      if (p) state.personalizationSettings = p;
    }),
    isHistoryV1Enabled() && !state.historySettings ? loadHistorySettings() : Promise.resolve(null),
    state.notifSettings ? Promise.resolve(null) : apiGetNotificationSettings().then((n) => {
      if (n) state.notifSettings = n;
    }),
  ]).then(() => {
    if (currentStepId() === "ob.privacy") renderOnboardingV2Overlay();
  });
}

function renderPrivacyStep(): string {
  ensurePrivacyData();
  const p = state.personalizationSettings;
  const cloud = onboardingModelStatus().hasCloudChat;
  const sw = (id: string, labelId: string, on: boolean, extra = "") =>
    `<input type="checkbox" class="switch" id="${id}" aria-labelledby="${labelId}" ${on ? "checked" : ""} ${extra} />`;
  const learning = [
    prow("personalization.learn_from_activity", `<b id="ob-l-learn">${escapeHtml(t("settings.pers_learn_label"))}</b>`, `<span>${escapeHtml(t("settings.pers_learn_note"))}</span>`, sw("ob-set-learn", "ob-l-learn", p.learn_from_activity)),
  ];
  if (cloud) {
    learning.push(
      prow("personalization.share_interest_summary_cloud", `<b id="ob-l-cloud">${escapeHtml(t("settings.pers_cloud_label"))}</b>`, warnHtml(t("settings.pers_cloud_warn")), sw("ob-set-cloud", "ob-l-cloud", p.share_interest_summary_cloud)),
      prow(
        "personalization.mail_notes_summary_mode",
        `<b id="ob-l-summary">${escapeHtml(t("settings.pers_summary_mode_label"))}</b>`,
        warnHtml(t("settings.pers_summary_mode_warn")),
        `<select class="select" id="ob-set-summary" aria-labelledby="ob-l-summary">
          <option value="selected_model" ${p.mail_notes_summary_mode === "selected_model" ? "selected" : ""}>${escapeHtml(t("settings.pers_summary_mode_selected"))}</option>
          <option value="local_only" ${p.mail_notes_summary_mode === "local_only" ? "selected" : ""}>${escapeHtml(t("settings.pers_summary_mode_local"))}</option>
        </select>`
      ),
      prow("personalization.search_personalization", `<b id="ob-l-search">${escapeHtml(t("settings.pers_search_label"))}</b>`, warnHtml(t("settings.pers_search_warn")), sw("ob-set-search", "ob-l-search", p.search_personalization))
    );
  }
  const groups: string[] = [
    `<div class="ob-group" role="group" aria-labelledby="ob-g-learn"><div class="label" id="ob-g-learn">${escapeHtml(t("onboard.v2.group_learning"))}</div>${learning.join("")}</div>`,
  ];
  const h = state.historySettings;
  if (isHistoryV1Enabled() && h) {
    const engine = h.search_engine || "duckduckgo";
    // v0.44: agent web search renders this engine in a private hidden tab (same line as Settings > History).
    const agentEngine: SearchEngineId = (SEARCH_ENGINE_IDS as readonly string[]).includes(engine) ? (engine as SearchEngineId) : "duckduckgo";
    groups.push(`
      <div class="ob-group" role="group" aria-labelledby="ob-g-hist"><div class="label" id="ob-g-hist">${escapeHtml(t("onboard.v2.group_history"))}</div>
        ${prow("history.enabled", `<b id="ob-l-hist">${escapeHtml(t("history.onboard_privacy_row"))}</b>`, `<span>${escapeHtml(t("history.onboard_privacy_detail", { days: h.retention_days || 90 }))}</span>`, sw("ob-set-history", "ob-l-hist", h.enabled))}
        ${prow(
          "history.retention_days",
          `<b id="ob-l-ret">${escapeHtml(t("settings.history.retention"))}</b>`,
          "",
          `<select class="select" id="ob-set-retention" aria-labelledby="ob-l-ret">${retentionChoices()
            .map(([d, k]) => `<option value="${d}" ${h.retention_days === d ? "selected" : ""}>${escapeHtml(t(k))}</option>`)
            .join("")}</select>`
        )}
        ${prow("search.remote_suggest", `<b>${escapeHtml(t("history.onboard_privacy_remote_off"))}</b>`, `<span>${escapeHtml(t("search.remote_warning", { engine }))}</span>`, `<span class="ob-stated">${escapeHtml(h.remote_suggest ? t("common.on") : t("common.off"))}</span>`)}
        ${prow("search.agent_browser_capture", `<b>${escapeHtml(t("settings.history.agent_search_label"))}</b>`, `<span>${escapeHtml(agentSearchLine(agentEngine, Boolean(h.agent_kagi_session)))}</span>`, `<span class="ob-stated">${escapeHtml(getSearchEngineLabel(agentEngine))}</span>`)}
      </div>
    `);
  }
  const n = state.notifSettings;
  const autoCheck = getAutoUpdateCheckPref();
  groups.push(`
    <div class="ob-group" role="group" aria-labelledby="ob-g-app"><div class="label" id="ob-g-app">${escapeHtml(t("onboard.v2.group_app"))}</div>
      ${prow("notifications.enabled", `<b id="ob-l-notif">${escapeHtml(t("notif.settings_master"))}</b>`, `<span>${escapeHtml(t("onboard.v2.notif_detail"))}</span>`, sw("ob-set-notif", "ob-l-notif", n ? n.master_enabled !== false : true))}
      ${prow("updates.auto_check", `<b id="ob-l-upd">${escapeHtml(t("settings.app_auto_check_label"))}</b>`, `<span>${escapeHtml(t("onboard.v2.updates_detail"))}</span>`, sw("ob-set-upd-check", "ob-l-upd", autoCheck))}
      ${prow("updates.auto_download", `<b id="ob-l-upd-dl">${escapeHtml(t("settings.app_auto_download_label"))}</b>`, "", sw("ob-set-upd-dl", "ob-l-upd-dl", getAutoUpdateDownloadPref(), autoCheck ? "" : "disabled"))}
      ${prow("telemetry.local", `<b>${escapeHtml(t("settings.telemetry_title"))}</b>`, `<span>${escapeHtml(t("onboard.v2.telemetry_detail"))}</span>`, `<span class="ob-stated">${escapeHtml(t("onboard.v2.stated_local"))}</span>`)}
    </div>
  `);
  if (!deviceAuthAvailable()) {
    groups.push(`<div class="ob-group" role="group" aria-labelledby="ob-g-lock"><div class="label" id="ob-g-lock">${escapeHtml(t("settings.lock_section_title"))}</div>${lockLineHtml()}</div>`);
  }
  return groups.join("");
}

function bindPrivacyStep(root: HTMLElement): void {
  bindLockLine(root);
  const onCheck = (id: string, cb: (v: boolean) => void) =>
    root.querySelector(id)?.addEventListener("change", (e) => cb((e.currentTarget as HTMLInputElement).checked));
  // Same writes as Settings: personalization through the Settings handler, history through /history/settings,
  // notifications through the Rust notification settings, updates through the updater prefs.
  onCheck("#ob-set-learn", (v) => void host?.onUpdatePersonalization({ learn_from_activity: v }));
  onCheck("#ob-set-cloud", (v) => void host?.onUpdatePersonalization({ share_interest_summary_cloud: v }));
  onCheck("#ob-set-search", (v) => void host?.onUpdatePersonalization({ search_personalization: v }));
  root.querySelector("#ob-set-summary")?.addEventListener("change", (e) => {
    const v = (e.currentTarget as HTMLSelectElement).value === "local_only" ? "local_only" : "selected_model";
    void host?.onUpdatePersonalization({ mail_notes_summary_mode: v });
  });
  const saveHistory = async (patch: Partial<import("./types").HistorySettings>) => {
    const next = await sidecarHistorySetSettings(patch);
    if (next) state.historySettings = next;
    renderOnboardingV2Overlay();
  };
  onCheck("#ob-set-history", (v) => void saveHistory({ enabled: v }));
  root.querySelector("#ob-set-retention")?.addEventListener("change", (e) => {
    void saveHistory({ retention_days: Number((e.currentTarget as HTMLSelectElement).value) });
  });
  onCheck("#ob-set-notif", (v) => {
    const cur = state.notifSettings;
    if (!cur) return;
    const next = { ...cur, master_enabled: v };
    state.notifSettings = next;
    void apiSetNotificationSettings(next).then((saved) => {
      if (saved) state.notifSettings = saved;
    });
  });
  onCheck("#ob-set-upd-check", (v) => {
    setAutoUpdateCheckPref(v);
    void host?.onToggleAutoUpdateCheck?.(v);
    renderOnboardingV2Overlay();
  });
  onCheck("#ob-set-upd-dl", (v) => setAutoUpdateDownloadPref(v));
}

// Import: per detected browser, explicit per item (D7). Nothing runs until a button is clicked.
interface ImportBrowserRow {
  key: string;
  label: string;
  profile: string;
  bm?: import("./types").BookmarkImportSource;
  hist?: import("./types").HistoryImportSource;
  guideKey: string;
}

function ensureImportData(): void {
  if (importUi.loaded || importUi.loading) return;
  importUi.loading = true;
  void Promise.all([
    sidecarBookmarkImportSources(),
    isHistoryV1Enabled() ? sidecarHistoryImportSources() : Promise.resolve([]),
    sidecarPasswordImportGuides(),
  ]).then(([bm, hist, guides]) => {
    importUi.bmSources = bm;
    importUi.histSources = hist;
    importUi.guides = guides;
    importUi.loaded = true;
    importUi.loading = false;
    if (currentStepId() === "ob.import") renderOnboardingV2Overlay();
  });
}

function importRows(): ImportBrowserRow[] {
  const rows = new Map<string, ImportBrowserRow>();
  const guideFor = (key: string) => importUi.guides.find((g) => g.browser === key)?.i18n_key || "onboard.import.pw_guide.other";
  const keyOf = (b: string) => String(b || "").toLowerCase().replace(/[^a-z]/g, "") || "other";
  for (const s of importUi.bmSources) {
    const key = keyOf(s.browser);
    const r = rows.get(key) ?? { key, label: s.label || s.browser, profile: s.profile, guideKey: guideFor(key) };
    if (!r.bm) r.bm = s;
    rows.set(key, r);
  }
  for (const s of importUi.histSources) {
    const key = keyOf(s.browser);
    const r = rows.get(key) ?? { key, label: s.browser, profile: s.profile, guideKey: guideFor(key) };
    if (!r.hist) r.hist = s;
    rows.set(key, r);
  }
  return [...rows.values()];
}

function renderImportStep(): string {
  ensureImportData();
  if (!importUi.loaded) {
    return `<div class="unlock-loading-row" role="status"><span class="satz-spinner" aria-hidden="true"></span><span>${escapeHtml(t("onboard.v2.import_detecting"))}</span></div>`;
  }
  const rows = importRows();
  const busy = Boolean(importUi.busy);
  const res = (k: string) => (importUi.results[k] ? `<span class="badge good">${escapeHtml(importUi.results[k])}</span>` : "");
  const rowHtml = (r: ImportBrowserRow) => {
    const bmReady = r.bm && r.bm.readable && !r.bm.needs_picker;
    const histReady = r.hist && r.hist.readable && !r.hist.needs_picker;
    return `
      <div class="ob-src" data-ob-browser="${escapeHtml(r.key)}">
        <div class="ob-src-h"><span class="ob-src-ico" aria-hidden="true">${escapeHtml((r.label || "?").slice(0, 1).toUpperCase())}</span><b>${escapeHtml(r.profile ? `${r.label} · ${r.profile}` : r.label)}</b>${res(`bookmarks:${r.key}`)}${res(`history:${r.key}`)}${res(`passwords:${r.key}`)}</div>
        <div class="ob-src-items">
          <button type="button" class="btn btn--secondary btn--s" data-ob-import="passwords" data-ob-browser-key="${escapeHtml(r.key)}" aria-expanded="${importUi.openGuide === r.key ? "true" : "false"}" ${busy ? "disabled" : ""}>${escapeHtml(t("onboard.import.passwords_btn"))}</button>
          ${r.bm ? `<button type="button" class="btn btn--secondary btn--s" data-ob-import="bookmarks" data-ob-source="${escapeHtml(r.bm.id)}" data-ob-browser-key="${escapeHtml(r.key)}" ${busy || !bmReady || importUi.results[`bookmarks:${r.key}`] ? "disabled" : ""}>${escapeHtml(t("onboard.import.bookmarks_btn"))}</button>` : ""}
          ${r.hist ? `<button type="button" class="btn btn--secondary btn--s" data-ob-import="history" data-ob-source="${escapeHtml(r.hist.id)}" data-ob-browser-key="${escapeHtml(r.key)}" title="${escapeHtml(t("history.onboard_import_option", { browser: r.label }))}" ${busy || !histReady || importUi.results[`history:${r.key}`] ? "disabled" : ""}>${escapeHtml(t("onboard.import.history_btn"))}</button>` : ""}
        </div>
        ${r.bm && !bmReady ? `<p class="ob-src-help">${escapeHtml(t("onboard.import.needs_file"))}</p>` : ""}
        ${r.hist && histReady ? `<p class="ob-src-help">${escapeHtml(t("history.onboard_import_detail"))}</p>` : ""}
        ${
          importUi.openGuide === r.key
            ? `<p class="ob-src-help">${escapeHtml(tDynamic(r.guideKey, t("onboard.import.pw_guide.other")))}</p>
               <div class="ob-src-items"><button type="button" class="btn btn--s" data-ob-pw-pick="${escapeHtml(r.key)}" ${busy ? "disabled" : ""}>${escapeHtml(t("onboard.import.pw_choose_csv"))}</button></div>`
            : ""
        }
      </div>
    `;
  };
  const other: ImportBrowserRow = { key: "other", label: t("onboard.import.other_browser"), profile: "", guideKey: "onboard.import.pw_guide.other" };
  return `
    ${rows.length === 0 ? `<p class="ob-hint">${escapeHtml(t("onboard.import.none_found"))}</p>` : ""}
    ${rows.map(rowHtml).join("")}
    ${rowHtml(other)}
    <div class="ob-src" data-ob-browser="file">
      <div class="ob-src-h"><span class="ob-src-ico" aria-hidden="true">${icon("folder", "ico-sm")}</span><b>${escapeHtml(t("onboard.import.from_file_title"))}</b>${res("bookmarks:file")}</div>
      <p class="ob-src-help">${escapeHtml(t("onboard.import.from_file_help"))}</p>
      <div class="ob-add">
        <label class="ob-sr-only" for="ob-bm-path">${escapeHtml(t("onboard.import.from_file_title"))}</label>
        <input id="ob-bm-path" class="input" type="text" spellcheck="false" autocomplete="off" placeholder="${escapeHtml(t("settings.history.import_path_ph"))}" value="${escapeHtml(importUi.bmPath)}" />
        <button type="button" class="btn btn--secondary btn--s" id="ob-bm-path-btn" ${busy ? "disabled" : ""}>${escapeHtml(t("onboard.import.bookmarks_btn"))}</button>
      </div>
    </div>
  `;
}

async function writeParsedBookmarks(items: Array<{ title: string; url: string }>): Promise<number> {
  // Idempotent by URL (Satz bookmarks are flat; the Rust command also dedupes by normalized URL).
  const norm = (u: string) => u.trim().replace(/\/+$/, "").toLowerCase();
  const existing = new Set((await apiListBookmarks()).map((b) => norm(b.url)));
  let added = 0;
  for (const it of items) {
    const key = norm(it.url || "");
    if (!key || existing.has(key)) continue;
    try {
      await apiAddBookmark(it.title || it.url, it.url);
      existing.add(key);
      added += 1;
    } catch {
      // Skip a row the store refuses
    }
  }
  return added;
}

function bindImportStep(root: HTMLElement): void {
  const run = async (kind: "passwords" | "bookmarks" | "history", key: string, fn: () => Promise<{ ok: boolean; msg: string }>) => {
    if (importUi.busy) return;
    importUi.busy = `${kind}:${key}`;
    sendEvent({ event: "import_started", kind });
    renderOnboardingV2Overlay();
    let out = { ok: false, msg: t("onboard.import.failed") };
    try {
      out = await fn();
    } finally {
      importUi.busy = "";
    }
    importUi.results[`${kind}:${key}`] = out.msg;
    sendEvent({ event: "import_completed", kind, ok: out.ok });
    renderOnboardingV2Overlay();
  };
  root.querySelectorAll<HTMLElement>('[data-ob-import="passwords"]').forEach((btn) => {
    btn.addEventListener("click", () => {
      const key = btn.getAttribute("data-ob-browser-key") || "other";
      importUi.openGuide = importUi.openGuide === key ? "" : key;
      renderOnboardingV2Overlay();
    });
  });
  root.querySelectorAll<HTMLElement>("[data-ob-pw-pick]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const key = btn.getAttribute("data-ob-pw-pick") || "other";
      void run("passwords", key, async () => {
        const path = await apiPickPasswordImportCsvFile();
        if (!path) return { ok: false, msg: t("onboard.import.cancelled") };
        const prev = await sidecarPreviewPasswordCsvImport({ path });
        if (!prev.ok || !prev.preview_id) return { ok: false, msg: t("onboard.import.failed") };
        const res = await sidecarCommitPasswordCsvImport({ preview_id: prev.preview_id, conflict_policy: "skip", shred_source: false });
        return res.ok
          ? { ok: true, msg: tCount("onboard.import.pw_done", res.added ?? 0) }
          : { ok: false, msg: t("onboard.import.failed") };
      });
    });
  });
  root.querySelectorAll<HTMLElement>('[data-ob-import="bookmarks"]').forEach((btn) => {
    btn.addEventListener("click", () => {
      const key = btn.getAttribute("data-ob-browser-key") || "";
      const sourceId = btn.getAttribute("data-ob-source") || "";
      void run("bookmarks", key, async () => {
        const parsed = await sidecarBookmarkImportParse({ source_id: sourceId });
        if (!parsed.ok || !parsed.items) return { ok: false, msg: parsed.needs_picker ? t("onboard.import.needs_file") : t("onboard.import.failed") };
        const added = await writeParsedBookmarks(parsed.items);
        await host?.onBookmarksImported();
        return { ok: true, msg: tCount("onboard.import.bm_done", added) };
      });
    });
  });
  root.querySelectorAll<HTMLElement>('[data-ob-import="history"]').forEach((btn) => {
    btn.addEventListener("click", () => {
      const key = btn.getAttribute("data-ob-browser-key") || "";
      const sourceId = btn.getAttribute("data-ob-source") || "";
      void run("history", key, async () => {
        const res = await importHistoryFromSource(sourceId);
        return { ok: res.ok, msg: res.message };
      });
    });
  });
  const pathEl = root.querySelector("#ob-bm-path") as HTMLInputElement | null;
  pathEl?.addEventListener("input", () => {
    importUi.bmPath = pathEl.value;
  });
  root.querySelector("#ob-bm-path-btn")?.addEventListener("click", () => {
    const path = importUi.bmPath.trim();
    if (!path) return;
    void run("bookmarks", "file", async () => {
      const parsed = await sidecarBookmarkImportParse({ path });
      if (!parsed.ok || !parsed.items) return { ok: false, msg: t("onboard.import.failed") };
      const added = await writeParsedBookmarks(parsed.items);
      await host?.onBookmarksImported();
      return { ok: true, msg: tCount("onboard.import.bm_done", added) };
    });
  });
}

function ensureTopics(): void {
  if (interestsUi.loaded || interestsUi.loading) return;
  interestsUi.loading = true;
  void sidecarOnboardingTopics().then((topics) => {
    interestsUi.topics = topics;
    interestsUi.loaded = true;
    interestsUi.loading = false;
    if (currentStepId() === "ob.interests") renderOnboardingV2Overlay();
  });
}

function topicLabel(tp: import("./types").OnboardingTopic): string {
  return tDynamic(tp.i18n_key, tp.en);
}

function interestsCount(): number {
  return interestsUi.selected.size + interestsUi.custom.length;
}

function renderInterestsStep(): string {
  ensureTopics();
  if (!interestsUi.loaded) {
    return `<div class="unlock-loading-row" role="status"><span class="satz-spinner" aria-hidden="true"></span></div>`;
  }
  return `
    ${interestsUi.error ? `<div class="banner danger" role="alert">${escapeHtml(interestsUi.error)}</div>` : ""}
    <div class="ob-chips" role="group" aria-labelledby="ob-step-title">
      ${interestsUi.topics
        .map((tp) => `<button type="button" class="chip" data-ob-topic="${escapeHtml(tp.id)}" aria-pressed="${interestsUi.selected.has(tp.id) ? "true" : "false"}">${escapeHtml(topicLabel(tp))}</button>`)
        .join("")}
      ${interestsUi.custom
        .map((c, i) => `<button type="button" class="chip" data-ob-custom-topic="${i}" aria-pressed="true" aria-label="${escapeHtml(t("onboard.v2.remove_topic_aria", { topic: c }))}">${escapeHtml(c)}</button>`)
        .join("")}
    </div>
    <div class="ob-add">
      <label class="ob-sr-only" for="ob-interest-add">${escapeHtml(t("onboard.v2.add_topic_label"))}</label>
      <input id="ob-interest-add" class="input" type="text" maxlength="60" autocomplete="off" placeholder="${escapeHtml(t("onboard.v2.add_topic_label"))}" />
      <button type="button" class="btn btn--secondary" id="ob-interest-add-btn">${escapeHtml(t("onboard.v2.add"))}</button>
    </div>
  `;
}

function bindInterestsStep(root: HTMLElement): void {
  root.querySelectorAll<HTMLElement>("[data-ob-topic]").forEach((chip) => {
    chip.addEventListener("click", () => {
      const id = chip.getAttribute("data-ob-topic") || "";
      if (interestsUi.selected.has(id)) interestsUi.selected.delete(id);
      else interestsUi.selected.add(id);
      chip.setAttribute("aria-pressed", interestsUi.selected.has(id) ? "true" : "false");
      const primary = document.getElementById("ob-next-btn");
      if (primary) primary.textContent = primaryLabelFor("ob.interests");
    });
  });
  root.querySelectorAll<HTMLElement>("[data-ob-custom-topic]").forEach((chip) => {
    chip.addEventListener("click", () => {
      const i = Number(chip.getAttribute("data-ob-custom-topic"));
      interestsUi.custom.splice(i, 1);
      renderOnboardingV2Overlay();
    });
  });
  const input = root.querySelector("#ob-interest-add") as HTMLInputElement | null;
  const add = () => {
    const v = (input?.value ?? "").trim().slice(0, 60);
    if (!v || interestsUi.custom.length >= 10 || interestsUi.custom.includes(v)) return;
    interestsUi.custom.push(v);
    renderOnboardingV2Overlay();
    (document.getElementById("ob-interest-add") as HTMLInputElement | null)?.focus();
  };
  root.querySelector("#ob-interest-add-btn")?.addEventListener("click", add);
  input?.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      add();
    }
  });
}

async function submitInterests(): Promise<void> {
  if (interestsUi.busy) return;
  if (interestsCount() === 0) {
    goNext("skipped");
    return;
  }
  interestsUi.busy = true;
  interestsUi.error = "";
  const labels: Record<string, string> = {};
  for (const tp of interestsUi.topics) if (interestsUi.selected.has(tp.id)) labels[tp.id] = topicLabel(tp);
  const res = await sidecarOnboardingInterests({ topic_ids: [...interestsUi.selected], labels, custom: [...interestsUi.custom] });
  interestsUi.busy = false;
  if (!res.ok) {
    interestsUi.error = t("onboard.v2.interests_failed");
    renderOnboardingV2Overlay();
    return;
  }
  interestsUi.selected.clear();
  interestsUi.custom = [];
  goNext("completed");
}

function primaryLabelFor(id: string): string {
  switch (id) {
    case "ob.profile.create":
      // v0.45: stays "Creating..." through the post-create hydration (the glass overlay that covered it is retired).
      return state.profileUnlocking || state.postUnlockLoading ? t("profile.creating") : t("onboard.v2.create_btn");
    case "ob.privacy":
      return t("onboard.v2.keep_these");
    case "ob.interests":
      return interestsCount() > 0 ? tCount("onboard.v2.follow_n", interestsCount()) : t("onboard.v2.continue");
    case "ob.models": {
      const st = onboardingModelStatus();
      return !st.hasModelConfigured && st.hasActiveDownload ? t("onboard.models_continue_dl_btn") : t("onboard.v2.continue");
    }
    default:
      return t("onboard.v2.continue");
  }
}

registerOnboardingStepRenderers({
  "ob.profile.create": { render: () => renderCreateStep(), bind: (root) => bindCreateStep(root) },
  "ob.unlock": { render: () => renderUnlockStep(), bind: (root) => bindUnlockStep(root) },
  "ob.models": { render: () => renderModelsStep(), bind: (root) => bindModelsStep(root) },
  "ob.privacy": { render: () => renderPrivacyStep(), bind: (root) => bindPrivacyStep(root) },
  "ob.import": { render: () => renderImportStep(), bind: (root) => bindImportStep(root) },
  "ob.interests": { render: () => renderInterestsStep(), bind: (root) => bindInterestsStep(root) },
  "ob.checklist": { render: () => renderOnboardingHomeCardsHtml(), bind: (root, ctx) => bindOnboardingHomeCards(root, ctx.rerender) },
  "ob.whatsnew": { render: () => renderOnboardingHomeCardsHtml(), bind: (root, ctx) => bindOnboardingHomeCards(root, ctx.rerender) },
});

// ---------- Overlay ----------

function renderWelcomeV2(): string {
  const mode = state.onboardingMode;
  const busy = Boolean(state.profileUnlocking);
  const dis = busy ? "disabled" : "";
  const tab = (m: "create" | "upload" | "demo", label: string) =>
    `<button type="button" role="tab" id="onboard-tab-${m}" aria-controls="onboard-panel-${m}" data-onboard-mode="${m}" aria-selected="${mode === m ? "true" : "false"}" tabindex="${mode === m ? "0" : "-1"}" ${dis}>${escapeHtml(label)}</button>`;
  const status =
    !busy && state.profileStatusMessage
      ? `<div class="banner ${state.profileStatusMessage.toLowerCase().startsWith("error") ? "danger" : "warn"}">${escapeHtml(state.profileStatusMessage)}</div>`
      : "";
  let panel = "";
  let foot = "";
  if (mode === "create") {
    panel = `<p class="ob-hint">${escapeHtml(t("onboard.v2.create_hint"))}</p>`;
    foot = `<button type="button" class="btn btn--primary" id="ob-get-started-btn" ${dis}>${escapeHtml(t("onboard.v2.get_started"))}</button>`;
  } else if (mode === "upload") {
    panel = `<p class="ob-lede">${escapeHtml(t("onboard.upload_desc"))}</p>${renderProfileUploadSectionHtml("onboard")}<p class="ob-hint">${escapeHtml(t("onboard.v2.import_hint"))}</p>`;
  } else {
    panel = `<div class="banner">${icon("spark", "ico-sm")}<span>${escapeHtml(t("onboard.v2.try_banner"))}</span></div>`;
    foot = `<button type="button" class="btn btn--primary" id="onboard-demo-start-btn" ${dis}>${escapeHtml(t("onboard.v2.try_btn"))}</button>`;
  }
  const hiddenPanels = (["create", "upload", "demo"] as const)
    .filter((m) => m !== mode)
    .map((m) => `<div role="tabpanel" id="onboard-panel-${m}" aria-labelledby="onboard-tab-${m}" hidden></div>`)
    .join("");
  return `
    ${renderOnboardingLanguageSelectHtml(busy)}
    <div class="ob-head">
      <h2 class="ob-title" id="ob-step-title">${escapeHtml(t("onboard.v2.welcome_title"))}</h2>
      <p class="ob-lede">${escapeHtml(t("onboard.v2.welcome_lede"))}</p>
    </div>
    <div class="seg seg-sm ob-tabs" role="tablist" aria-label="${escapeHtml(t("onboard.v2.how_to_start"))}">
      ${tab("create", t("onboard.v2.tab_create"))}
      ${tab("upload", t("onboard.v2.tab_import"))}
      ${tab("demo", t("onboard.v2.tab_try"))}
    </div>
    ${status}
    <div class="ob-form" role="tabpanel" id="onboard-panel-${mode}" aria-labelledby="onboard-tab-${mode}">${panel}</div>
    ${hiddenPanels}
    ${foot ? `<div class="ob-foot"><div class="ob-foot-end">${foot}</div></div>` : ""}
  `;
}

function stepCtx(): OnboardingStepContext {
  return {
    rerender: () => renderOnboardingV2Overlay(),
    next: () => goNext("completed"),
    skip: () => goNext("skipped"),
    back: () => goBack(),
    mode: state.onboardingFlow?.mode ?? "full",
  };
}

function renderFlowStep(stepId: string): string {
  const f = state.onboardingFlow!;
  const def = getOnboardingStep(stepId);
  const copy = STEP_COPY[stepId];
  const total = f.stepIds.length;
  const n = f.index + 1;
  const pct = Math.round((n / Math.max(1, total)) * 100);
  const sheet = f.mode !== "full";
  const progress = sheet
    ? t("onboard.v2.sheet_progress", { name: activeProfileName(), step: n, total })
    : t("onboard.badge_step", { step: n, total });
  const title = copy ? t(copy.title, { name: activeProfileName() }) : "";
  const stepsList = sheet
    ? `<ol class="ob-sheet-steps" aria-label="${escapeHtml(t("onboard.v2.setup_steps"))}">${f.stepIds
        .map((id, i) => {
          const lbl = getOnboardingStep(id)?.labelKey;
          return `<li class="${f.completed.includes(id) ? "is-done" : ""}" ${i === f.index ? 'aria-current="step"' : ""}>${escapeHtml(lbl ? t(lbl as UiKey) : id)}</li>`;
        })
        .join("")}</ol>`
    : "";
  const isCreate = stepId === "ob.profile.create";
  const busy = Boolean(state.profileUnlocking || (isCreate && state.postUnlockLoading)) || interestsUi.busy || unlockBusy;
  const closeBtn = isCreate
    ? ""
    : `<button type="button" class="ibtn ibtn--s ob-close" id="ob-close-btn" aria-label="${escapeHtml(t("onboard.v2.close_aria"))}" title="${escapeHtml(t("onboard.v2.close_aria"))}">${icon("x", "ico-sm")}</button>`;
  const body = def ? def.render(stepCtx()) : "";
  return `
    <div class="ob-head">
      <div class="ob-progress"><span>${escapeHtml(progress)}</span><span class="ob-progress-bar" aria-hidden="true"><i style="width: ${pct}%"></i></span>${closeBtn}</div>
      <h2 class="ob-title" id="ob-step-title">${escapeHtml(title)}</h2>
      ${copy?.lede ? `<p class="ob-lede">${escapeHtml(t(copy.lede))}</p>` : ""}
    </div>
    ${stepsList}
    <div class="ob-body" data-ob-step-body="${escapeHtml(stepId)}">${body}</div>
    <div class="ob-foot">
      ${canGoBack() ? `<button type="button" class="btn btn--ghost" id="ob-back-btn" ${busy ? "disabled" : ""}>${escapeHtml(t("onboard.tour_back"))}</button>` : ""}
      <div class="ob-foot-end">
        ${def?.optional ? `<button type="button" class="btn btn--ghost" id="ob-skip-btn" ${busy ? "disabled" : ""}>${escapeHtml(t("onboard.v2.skip_step"))}</button>` : ""}
        <button type="button" class="btn btn--primary" id="ob-next-btn" ${busy ? "disabled" : ""}>${busy && isCreate ? `<span class="satz-spinner" aria-hidden="true"></span>` : ""}${escapeHtml(primaryLabelFor(stepId))}</button>
      </div>
    </div>
  `;
}

/** Render (or remove) the v2 onboarding dialog. Never renders while locked. */
export function renderOnboardingV2Overlay(): void {
  let overlay = document.getElementById("onboarding-overlay");
  if (isAppLocked()) clearOnboardingPendingSecrets();
  const unlocked = isUnlocked();
  const step = state.onboardingStep;
  const flow = state.onboardingFlow;
  const show =
    !isAppLocked() &&
    state.profilePromptOpen &&
    ((step === "welcome" && !unlocked) || (step === "flow" && Boolean(flow) && flow!.stepIds.length > 0));
  if (!show) {
    if (overlay) {
      overlay.remove();
      restoreOnboardingReturnFocus();
    }
    lastRenderedStep = "";
    return;
  }
  const isNew = !overlay;
  if (!overlay) {
    rememberOnboardingReturnFocus();
    overlay = document.createElement("div");
    overlay.id = "onboarding-overlay";
    overlay.className = "modal-backdrop";
    document.body.appendChild(overlay);
  }
  const prevFocusId = (document.activeElement as HTMLElement | null)?.id || "";
  const stepId = step === "welcome" ? "ob.welcome" : currentStepId();
  const sheet = flow && flow.mode !== "full" && step === "flow";
  overlay.innerHTML = `
    <div id="onboarding-modal" class="card profile-modal onboard-modal ob-step ${sheet ? "ob-sheet" : ""}" role="dialog" aria-modal="true" aria-labelledby="ob-step-title" data-ob-step="${escapeHtml(stepId)}" tabindex="-1">
      ${step === "welcome" ? renderWelcomeV2() : renderFlowStep(stepId)}
    </div>
  `;
  const modal = overlay.querySelector("#onboarding-modal") as HTMLElement;
  trapOnboardingFocus(modal);
  bindOnboardingTablistKeys(overlay);
  const stepChanged = stepId !== lastRenderedStep;
  if (stepChanged) {
    lastRenderedStep = stepId;
    lastStepShownAt = Date.now();
    sendEvent({ event: "step_shown", step: stepId });
  }

  if (step === "welcome") {
    bindOnboardingLanguageSelect(overlay, host?.onSelectLanguage);
    overlay.querySelectorAll<HTMLButtonElement>("[data-onboard-mode]").forEach((btn) => {
      btn.addEventListener("click", () => {
        if (state.profileUnlocking) return;
        const m = btn.getAttribute("data-onboard-mode");
        if ((m === "create" || m === "upload" || m === "demo") && m !== state.onboardingMode) {
          state.onboardingMode = m;
          state.profileStatusMessage = "";
          renderOnboardingV2Overlay();
          (document.getElementById(`onboard-tab-${m}`) as HTMLElement | null)?.focus();
        }
      });
    });
    overlay.querySelector("#ob-get-started-btn")?.addEventListener("click", () => {
      createError = "";
      startOnboardingV2CreateFlow();
      (document.getElementById("onboard-create-name") as HTMLElement | null)?.focus();
    });
    overlay.querySelector("#onboard-demo-start-btn")?.addEventListener("click", () => {
      if (state.profileUnlocking) return;
      host?.onStartGuest();
    });
    if (state.onboardingMode === "upload" && host) {
      bindProfileUploadSectionEvents(overlay, "onboard", host.onImportProfileFile);
    }
  } else {
    const body = overlay.querySelector("[data-ob-step-body]") as HTMLElement | null;
    const def = getOnboardingStep(stepId);
    if (body && def) def.bind(body, stepCtx());
    overlay.querySelector("#ob-back-btn")?.addEventListener("click", () => goBack());
    overlay.querySelector("#ob-skip-btn")?.addEventListener("click", () => goNext("skipped"));
    overlay.querySelector("#ob-close-btn")?.addEventListener("click", () => {
      leaveStep("skipped");
      void finishFlow(false);
    });
    overlay.querySelector("#ob-next-btn")?.addEventListener("click", () => {
      if (stepId === "ob.profile.create") submitCreate(modal);
      else if (stepId === "ob.interests") void submitInterests();
      else if (stepId === "ob.unlock") goNext(unlockStatus === "enrolled" ? "completed" : "skipped");
      else goNext("completed");
    });
  }

  if (stepChanged || isNew) {
    const first =
      (modal.querySelector("#onboard-create-name") as HTMLElement | null) ??
      (modal.querySelector("#ob-step-title") as HTMLElement | null);
    if (first && first.id === "ob-step-title") {
      first.setAttribute("tabindex", "-1");
    }
    (first ?? modal).focus();
  } else if (prevFocusId) {
    (overlay.querySelector(`#${CSS.escape(prevFocusId)}`) as HTMLElement | null)?.focus();
  }
}

