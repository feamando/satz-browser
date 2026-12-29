// v0.7.10: the one unlock component. Avatar + name + subtitle + 6-digit PIN + biometric button + feedback line
// (+ optional profile switch list), with one class set (`.unlock-*`) and one motion model:
//   enter    `unlock-panel-in`   (--dur-2, --ease-out)  opacity + scale, only on first paint of a panel
//   error    `unlock-shake`      (--dur-2, --ease-emph) once per failed attempt
//   success  check pop (--dur-1) then fade + scale out (--dur-2); callers await `playUnlockSuccess`
// Reduced motion: the duration tokens are 0ms (tokens.css), so every step is instant and no keyframes run.
//
// v0.45 (Direction A, "dither disc"): after submit the PIN form cross-fades into the progress block: the brand disc
// with the S (`brand.ts startDitherProgress`), one streamed status line and the step list (screen variant), or a
// small disc beside the status line (inline variant). Dots light up by the settled share of real rows, the ripple
// runs only while a row runs, the hand-off rule (`unlockHandoffDue`) decides when the app opens, and rows still
// running after hand-off continue in one shell chip (`startUnlockTail`). Progress is never a timer.
//
// Used by the lock screen (`lock_screen.ts`, every lock reason incl. startup) and by every non-lock unlock prompt
// (Home card and first-run modal in `start.ts`, inline Mail/News/Drive/Notes gates in `profile_prompt.ts`).
// Element ids are `${prefix}-panel`, `${prefix}-avatar`, `${prefix}-title`, `${prefix}-reason`, `${prefix}-pin-form`,
// `${prefix}-pin-input`, `${prefix}-feedback`, `${prefix}-bio-btn`, `${prefix}-unlock-btn` (prefix "lock" keeps
// the v0.39 lock screen ids).
import { startDitherProgress, type DitherProgressController } from "./design-system/brand";
import { icon } from "./design-system/icons";
import { deviceUnlockLabel, deviceUnlockReady } from "./device_unlock";
import { t, tCount } from "./i18n";
import type { UiKey } from "./i18n/catalog";
import { renderProfileAvatar } from "./profile_avatar";
import {
  escapeHtml,
  getResolvedTheme,
  state,
  type UnlockProgressStep,
  type UnlockStepId,
  type UnlockStepStatus,
} from "./state";
import type { LockReason } from "./types";

export type UnlockPanelVariant = "screen" | "inline";

export interface UnlockPanelProfile {
  id: string;
  name: string;
  /** v0.43 photo fields, passed straight to `renderProfileAvatar`. */
  has_avatar?: boolean;
  avatar_version?: string | null;
  avatar_on_lock_screen?: boolean;
}

/** v0.43: the profile fields a panel needs, photo fields included. */
export function toUnlockPanelProfile(p: UnlockPanelProfile): UnlockPanelProfile {
  return {
    id: p.id,
    name: p.name,
    has_avatar: p.has_avatar,
    avatar_version: p.avatar_version,
    avatar_on_lock_screen: p.avatar_on_lock_screen,
  };
}

export interface UnlockPanelModel {
  prefix: string;
  variant: UnlockPanelVariant;
  profiles: UnlockPanelProfile[];
  selectedId: string | null;
  /** Name shown when no profile is known. */
  fallbackName: string;
  /** Lock reason or prompt hint under the name. */
  subtitle: string;
  busy: boolean;
  busyLabel: string;
  error: string;
  shake: boolean;
  lockoutSecs: number;
  bioReady: boolean;
  bioLabel: string;
  pinValue: string;
  /** First paint of this panel: run the enter animation. */
  enter: boolean;
  /** Render the switch list when there is more than one profile. */
  showSwitch: boolean;
  /**
   * v0.45: the unlock rows. When given, the panel renders the progress block (disc, status line, list on the
   * screen variant); while `busy` the form cross-fades into it. Omitted: the 0.7.10 panel without progress.
   */
  progress?: UnlockProgressStep[];
}

export type UnlockFeedbackTone = "hint" | "busy" | "error" | "lockout";

// ---------- Pure helpers (covered by scripts/unlock_panel_check.mjs) ----------

export function formatLockoutMmSs(totalSecs: number): string {
  const clamped = Math.max(0, Math.ceil(totalSecs));
  const m = Math.floor(clamped / 60);
  const s = clamped % 60;
  return `${m}:${String(s).padStart(2, "0")}`;
}

export function parseLockoutSecondsFromError(err: string): number {
  const m = String(err || "").match(/(?:retry|try\s+again)\s+in\s+(\d+)\s*s?/i);
  if (!m) return 0;
  const n = Number(m[1]);
  return Number.isFinite(n) && n > 0 ? Math.ceil(n) : 0;
}

/** Digits only, at most 6. */
export function cleanPinInput(raw: string): string {
  return String(raw || "").replace(/\D/g, "").slice(0, 6);
}

export function isCompletePin(pin: string): boolean {
  return /^\d{6}$/.test(String(pin || "").trim());
}

/** Feedback line: lockout beats error beats busy beats the hint. */
export function unlockFeedback(m: Pick<UnlockPanelModel, "lockoutSecs" | "error" | "busy" | "busyLabel" | "bioReady" | "bioLabel">): {
  tone: UnlockFeedbackTone;
  text: string;
} {
  if (m.lockoutSecs > 0) return { tone: "lockout", text: t("lock.lockout_countdown", { time: formatLockoutMmSs(m.lockoutSecs) }) };
  const err = m.error.trim();
  if (err) return { tone: "error", text: err };
  if (m.busy) return { tone: "busy", text: m.busyLabel || t("lock.unlocking") };
  return { tone: "hint", text: m.bioReady ? t("lock.hint_bio", { method: m.bioLabel }) : t("lock.hint_pin") };
}

function feedbackClass(tone: UnlockFeedbackTone): string {
  return tone === "hint" ? "unlock-feedback" : `unlock-feedback is-${tone}`;
}

// ---------- v0.45 unlock progress model (pure, covered by scripts/unlock_panel_check.mjs) ----------

/** Optional rows get this long after the last required row finished, then the app opens anyway. */
export const UNLOCK_OPTIONAL_GRACE_MS = 1200;
/** A running row with no event for this long is "slow". */
export const UNLOCK_STEP_SLOW_MS = 1500;
/** A finished tail chip stays this long before it fades. */
export const UNLOCK_TAIL_LINGER_MS = 1200;
/** On-screen progress: the share of settled visible rows. Hidden rows weigh nothing. */
export const UNLOCK_STEP_WEIGHTS: Record<UnlockStepId, number> = {
  vault: 0.3,
  brain: 0.3,
  mail: 0.2,
  news: 0.2,
  drives: 0,
  digest: 0,
};
/** Status line and chip order: the first running row in this order speaks. */
export const UNLOCK_STEP_ORDER: UnlockStepId[] = ["vault", "brain", "mail", "news", "drives", "digest"];

const STEP_LABEL_KEYS: Record<UnlockStepId, UiKey> = {
  vault: "unlock.step_vault",
  brain: "unlock.step_brain",
  mail: "unlock.step_mail",
  news: "unlock.step_news",
  drives: "unlock.step_drives",
  digest: "unlock.step_digest",
};
const STEP_DONE_KEYS: Record<UnlockStepId, UiKey> = {
  vault: "unlock.done_vault",
  brain: "unlock.done_brain",
  mail: "unlock.done_mail",
  news: "unlock.done_news",
  drives: "unlock.done_drives",
  digest: "unlock.done_digest",
};
const STEP_FAIL_KEYS: Record<UnlockStepId, UiKey> = {
  vault: "unlock.fail_vault",
  brain: "unlock.fail_brain",
  mail: "unlock.fail_mail",
  news: "unlock.fail_news",
  drives: "unlock.fail_drives",
  digest: "unlock.fail_digest",
};
const STEP_BACKGROUND_KEYS: Record<UnlockStepId, UiKey> = {
  vault: "unlock.bg_mail",
  brain: "unlock.bg_mail",
  mail: "unlock.bg_mail",
  news: "unlock.bg_news",
  drives: "unlock.bg_drives",
  digest: "unlock.bg_digest",
};

export function isUnlockStepSettled(s: Pick<UnlockProgressStep, "status">): boolean {
  return s.status === "done" || s.status === "error";
}

/** The six rows of one unlock run: vault and brain required, mail and news optional, drives and digest hidden. */
export function createUnlockProgressSteps(opts: { vaultDone?: boolean; nowMs?: number } = {}): UnlockProgressStep[] {
  const now = opts.nowMs ?? Date.now();
  const row = (id: UnlockStepId, required: boolean, hidden = false): UnlockProgressStep => ({
    id,
    label: t(STEP_LABEL_KEYS[id]),
    status: "pending",
    detail: "",
    required,
    hidden,
    updatedAt: now,
  });
  const steps = [
    row("vault", true),
    row("brain", true),
    row("mail", false),
    row("news", false),
    row("drives", false, true),
    row("digest", false, true),
  ];
  if (opts.vaultDone) {
    steps[0] = { ...steps[0], status: "done", detail: t("profile.detail_ready") };
    steps[1] = { ...steps[1], status: "running", detail: t("profile.detail_hydrating_brain") };
  }
  return steps;
}

/** Settled share of the visible rows, weights 0.3/0.3/0.2/0.2. */
export function unlockSettledShare(steps: UnlockProgressStep[]): number {
  let total = 0;
  let settled = 0;
  for (const s of steps) {
    if (s.hidden) continue;
    const w = UNLOCK_STEP_WEIGHTS[s.id] ?? 0;
    total += w;
    if (isUnlockStepSettled(s)) settled += w;
  }
  if (total <= 0) return 0;
  return Math.min(1, settled / total);
}

/**
 * The hand-off rule: every required row is done, and either every optional row has settled or
 * `UNLOCK_OPTIONAL_GRACE_MS` passed since the last required row finished (`requiredDoneAtMs`).
 */
export function unlockHandoffDue(steps: UnlockProgressStep[], requiredDoneAtMs: number | null, nowMs: number): boolean {
  const required = steps.filter((s) => s.required);
  if (required.length === 0 || !required.every((s) => s.status === "done")) return false;
  const optional = steps.filter((s) => !s.required);
  if (optional.every(isUnlockStepSettled)) return true;
  return requiredDoneAtMs !== null && nowMs - requiredDoneAtMs >= UNLOCK_OPTIONAL_GRACE_MS;
}

/** Optional rows (hidden ones included) still pending or running: they continue in the shell chip. */
export function unlockPendingCount(steps: UnlockProgressStep[]): number {
  return steps.filter((s) => !s.required && !isUnlockStepSettled(s)).length;
}

export function unlockStepIsSlow(s: UnlockProgressStep, nowMs: number): boolean {
  return s.status === "running" && typeof s.updatedAt === "number" && nowMs - s.updatedAt >= UNLOCK_STEP_SLOW_MS;
}

/** Right-hand detail of a row: the streamed detail, "Still working" / "continues after unlock" when slow. */
export function unlockStepDetailText(s: UnlockProgressStep, nowMs: number): string {
  if (s.status === "error") return s.required ? t("unlock.step_failed") : t("unlock.step_will_retry");
  if (s.status === "done") return t("profile.detail_ready");
  if (s.status === "pending") return "";
  if (unlockStepIsSlow(s, nowMs)) {
    if (s.required) return t("unlock.step_still_working");
    return s.countDetail && s.detail ? t("unlock.step_continues_detail", { detail: s.detail }) : t("unlock.step_continues");
  }
  return s.detail ?? "";
}

/** Status line: the headline of the first running row (vault, brain, mail, news, then the hidden ones). */
export function unlockProgressHeadline(
  steps: UnlockProgressStep[],
  headlines: Partial<Record<UnlockStepId, string>> = {}
): string {
  for (const id of UNLOCK_STEP_ORDER) {
    const s = steps.find((x) => x.id === id && x.status === "running");
    if (s) return headlines[id] || s.detail || s.label;
  }
  return "";
}

/** What the live region says when a row settles ("Vault unlocked", "Mail could not update. ..."). */
export function unlockStepOutcomeText(s: Pick<UnlockProgressStep, "id" | "status">): string {
  if (s.status === "done") return t(STEP_DONE_KEYS[s.id]);
  if (s.status === "error") {
    return s.id === "vault" || s.id === "brain"
      ? t(STEP_FAIL_KEYS[s.id])
      : t("unlock.fail_retry_announce", { text: t(STEP_FAIL_KEYS[s.id]) });
  }
  return "";
}

/** What the live region says when an optional row moves to the shell chip. */
export function unlockStepBackgroundText(s: Pick<UnlockProgressStep, "id">): string {
  return t(STEP_BACKGROUND_KEYS[s.id]);
}

/** Short failure label (chip). */
export function unlockStepFailLabel(s: Pick<UnlockProgressStep, "id">): string {
  return t(STEP_FAIL_KEYS[s.id]);
}

/** Short done label (chip). */
export function unlockStepDoneLabel(s: Pick<UnlockProgressStep, "id">): string {
  return t(STEP_DONE_KEYS[s.id]);
}

export interface UnlockStepUpdate {
  id: UnlockStepId;
  status: UnlockStepStatus;
  detail?: string;
  headline?: string;
  /** `store done` arrived: the Brain row may finish once the client brain task resolves. */
  storeDone?: boolean;
}

const VAULT_DETAILS: Record<string, [UiKey, UiKey]> = {
  checking_keychain: ["profile.detail_checking_keychain", "profile.status_checking_keychain"],
  decrypting_bundle: ["profile.detail_decrypting_bundle", "profile.status_decrypting_bundle"],
  merging_profile: ["profile.detail_merging_profile", "profile.status_merging_profile"],
  creating_vault: ["profile.detail_creating_vault", "profile.status_creating_vault"],
  verifying_pin: ["profile.detail_verifying_pin", "profile.status_verifying_pin"],
};

/** Maps one sidecar SSE event from `POST /profile/unlock` (and create/import) onto row updates. */
export function unlockStreamEventUpdates(ev: {
  step?: unknown;
  status?: unknown;
  detail?: unknown;
  count?: unknown;
  total?: unknown;
}): UnlockStepUpdate[] {
  const step = String(ev.step || "").toLowerCase();
  const status = String(ev.status || "running").toLowerCase();
  const detail = String(ev.detail || "").toLowerCase();
  const openingStore: UnlockStepUpdate = {
    id: "brain",
    status: "running",
    detail: t("profile.detail_opening_store"),
    headline: t("profile.status_opening_store"),
  };
  if (step === "vault") {
    if (status === "done") return [{ id: "vault", status: "done", detail: t("profile.detail_ready") }, openingStore];
    if (status === "running") {
      const [d, h] = VAULT_DETAILS[detail] ?? VAULT_DETAILS.verifying_pin;
      return [{ id: "vault", status: "running", detail: t(d), headline: t(h) }];
    }
    return [];
  }
  if (step === "store") {
    if (status === "running") return [openingStore];
    if (status === "done") {
      return [
        {
          id: "brain",
          status: "running",
          detail: t("profile.detail_hydrating_brain"),
          headline: t("profile.status_hydrating_brain"),
          storeDone: true,
        },
      ];
    }
    return [];
  }
  if (step === "brain_upgrade") {
    // v0.48 one-time Brain graph store migration, inside the required Brain row (plan v2 §2.4).
    const done = Math.max(0, Number(ev.count) || 0);
    const total = Math.max(done, Number(ev.total) || 0);
    return [
      {
        id: "brain",
        status: "running",
        detail: total > 0 ? t("unlock.brain_upgrade_count", { done: done.toLocaleString(), total: total.toLocaleString() }) : t("unlock.brain_upgrade_detail"),
        headline: t("unlock.brain_upgrade_headline"),
      },
    ];
  }
  if (step === "mail") {
    return detail === "repairing_calendar"
      ? [{ id: "mail", status: "running", detail: t("profile.detail_repairing_calendar"), headline: t("profile.status_repairing_calendar") }]
      : [{ id: "mail", status: "running", detail: t("profile.detail_opening_mail_db"), headline: t("profile.status_opening_mail") }];
  }
  if (step === "drives") {
    return [{ id: "drives", status: "running", detail: t("profile.detail_drives_sync"), headline: t("profile.status_loading_drives") }];
  }
  return [];
}

/**
 * Applies one update to the rows (pure). A settled row never goes back to running (late poll replies), and
 * `updatedAt` moves on every real event so the slow rule restarts.
 */
export function applyUnlockStepUpdate(
  steps: UnlockProgressStep[],
  u: Pick<UnlockStepUpdate, "id" | "status" | "detail"> & { countDetail?: boolean; reopen?: boolean },
  nowMs: number
): { steps: UnlockProgressStep[]; prevStatus: UnlockStepStatus | null } {
  const idx = steps.findIndex((s) => s.id === u.id);
  if (idx < 0) return { steps, prevStatus: null };
  const prev = steps[idx];
  // Only an explicit retry (Try again on a failed Brain row) reopens a settled row.
  if (isUnlockStepSettled(prev) && u.status === "running" && !u.reopen) return { steps, prevStatus: prev.status };
  const next = steps.slice();
  next[idx] = {
    ...prev,
    status: u.status,
    detail: u.detail !== undefined ? u.detail : prev.detail ?? "",
    countDetail: u.status === "running" ? Boolean(u.countDetail) : false,
    updatedAt: nowMs,
  };
  return { steps: next, prevStatus: prev.status };
}

// ---------- Biometric auto-prompt policy (lock screen) ----------

/** v0.39 rule: never pop Touch ID / Windows Hello right after the user locked on purpose. */
export const MANUAL_LOCK_GRACE_MS = 4000;

export type BiometricTrigger = "focus" | "key" | "pointer" | "move";

export interface BiometricPromptContext {
  trigger: BiometricTrigger;
  locked: boolean;
  offeredThisLock: boolean;
  unlocking: boolean;
  guestSession: boolean;
  visible: boolean;
  focused: boolean;
  reason: LockReason | null;
  lockedAtMs: number | null;
  nowMs: number;
  lockedOut: boolean;
  /** Cached status says: hardware available and the selected profile enrolled. */
  deviceReady: boolean;
  /** The cached status was refreshed for this lock very recently. */
  statusFresh: boolean;
}

/**
 * "prompt": offer the OS prompt now. "refresh": the cached status says not ready but may be stale (sleep, OS
 * screen lock, Windows Hello busy), refresh it and ask again. "skip": do nothing for this trigger.
 */
export function biometricPromptDecision(ctx: BiometricPromptContext): "prompt" | "refresh" | "skip" {
  if (!ctx.locked || ctx.offeredThisLock || ctx.unlocking || ctx.guestSession) return "skip";
  if (!ctx.visible || !ctx.focused || ctx.lockedOut) return "skip";
  if (ctx.reason === "manual") {
    // A manual lock means the user is leaving: mouse drift never counts, and nothing counts during the grace window.
    if (ctx.trigger === "move") return "skip";
    if (ctx.lockedAtMs !== null && ctx.nowMs - ctx.lockedAtMs < MANUAL_LOCK_GRACE_MS) return "skip";
  }
  // Startup: the window may have been focused by the launch itself; wait for a real input event.
  if (ctx.reason === "startup" && ctx.trigger === "focus") return "skip";
  if (ctx.deviceReady) return "prompt";
  return ctx.statusFresh ? "skip" : "refresh";
}

export interface LockInputEventLike {
  type: string;
  key?: string;
  movementX?: number;
  movementY?: number;
  /** The event targets a control with its own action (biometric button, switch item, startup link). */
  onOwnControl?: boolean;
}

/** Maps a raw input event on the lock screen to a trigger, or null when it does not mean "the user is back". */
export function lockInteractionTrigger(ev: LockInputEventLike): BiometricTrigger | null {
  if (ev.type === "keydown") {
    const key = ev.key ?? "";
    if (["Shift", "Control", "Alt", "Meta", "CapsLock", "Fn", "OS"].includes(key)) return null;
    if (/^\d$/.test(key)) return null; // typing the PIN must never be interrupted by an OS prompt
    return "key";
  }
  if (ev.type === "pointerdown" || ev.type === "mousedown") {
    return ev.onOwnControl ? null : "pointer";
  }
  if (ev.type === "pointermove" || ev.type === "mousemove") {
    // Layout changes can fire synthetic zero-distance moves; only real movement counts.
    const moved = Math.abs(ev.movementX ?? 0) + Math.abs(ev.movementY ?? 0);
    return moved > 0 ? "move" : null;
  }
  return null;
}

// ---------- Motion ----------

function parseCssDurationMs(raw: string): number {
  const v = String(raw || "").trim();
  if (!v) return 0;
  const n = parseFloat(v);
  if (!Number.isFinite(n) || n <= 0) return 0;
  return v.endsWith("ms") ? n : v.endsWith("s") ? n * 1000 : n;
}

/** Reads a duration token (`--dur-1`, `--dur-2`); 0 under reduced motion because tokens.css zeroes them. */
export function motionTokenMs(token: "--dur-1" | "--dur-2" | "--dur-3" | "--dur-pulse"): number {
  if (typeof document === "undefined" || typeof getComputedStyle !== "function") return 0;
  return parseCssDurationMs(getComputedStyle(document.documentElement).getPropertyValue(token));
}

/** Reduced motion (system setting or `data-motion="reduce"`): tokens.css zeroes the pulse token. */
export function unlockReducedMotion(): boolean {
  return motionTokenMs("--dur-pulse") <= 0;
}

/**
 * Total success transition. Without a disc: check pop (--dur-1) then fade/scale out (--dur-2). With the v0.45 disc:
 * check (--dur-1), dissolve (--dur-3) from --dur-1, and the layer fades over --dur-2 from --dur-1 + --dur-2.
 */
export function unlockSuccessMs(withDisc = false): number {
  const d1 = motionTokenMs("--dur-1");
  const d2 = motionTokenMs("--dur-2");
  const d3 = motionTokenMs("--dur-3");
  return withDisc ? d1 + d2 + Math.max(d2, d3) : d1 + d2;
}

const sleepMs = (ms: number) =>
  new Promise<void>((resolve) => {
    if (ms <= 0) resolve();
    else window.setTimeout(resolve, ms);
  });

/**
 * Success transition, the same everywhere: the avatar turns into a check and the panel says "Unlocked"; with the
 * v0.45 disc the disc fills, then dissolves outer rings first while `leaveEl` (the lock screen host, or the panel
 * itself) fades and scales out. `pending` is the count of optional rows that continue in the shell chip.
 */
export async function playUnlockSuccess(
  prefix: string,
  leaveEl?: HTMLElement | null,
  opts: { pending?: number } = {}
): Promise<void> {
  if (typeof document === "undefined") return;
  const panel = document.getElementById(`${prefix}-panel`);
  if (!panel) return;
  const surface = surfaces.get(prefix);
  const withDisc = Boolean(surface?.disc && panel.classList.contains("is-progress"));
  const pending = Math.max(0, opts.pending ?? 0);
  const text = pending > 0 ? tCount("unlock.success_pending", pending) : t("unlock.success");
  panel.classList.remove("unlock-panel--enter", "is-busy");
  panel.classList.add("is-success");
  panel.setAttribute("aria-busy", "false");
  const fb = document.getElementById(`${prefix}-feedback`);
  if (fb) {
    fb.className = "unlock-feedback is-success";
    fb.textContent = t("unlock.success");
  }
  if (surface) {
    surface.success = true;
    if (surface.slowTimer) window.clearTimeout(surface.slowTimer);
    surface.slowTimer = 0;
    setStatusLine(surface, text);
    surface.disc?.setActive(false);
    surface.disc?.setFill(1);
  }
  announceUnlock(text);
  const d1 = motionTokenMs("--dur-1");
  const d2 = motionTokenMs("--dur-2");
  const d3 = motionTokenMs("--dur-3");
  await sleepMs(d1);
  const leave = leaveEl ?? panel;
  if (withDisc) {
    surface?.disc?.dissolve();
    leave.style.setProperty("--unlock-leave-delay", `${d2}ms`);
  }
  leave.classList.add("is-leaving");
  await sleepMs(withDisc ? d2 + Math.max(d2, d3) : d2);
  if (surface) releaseSurface(prefix);
}

/**
 * The app lands after hand-off: the shell cards rise with a 60 ms stagger (`.unlock-landing`, --dur-2,
 * --ease-emph). No movement under reduced motion (the keyframes are off and the tokens are 0).
 */
export function playUnlockLanding(): void {
  if (typeof document === "undefined") return;
  const vp = document.getElementById("region-viewport");
  if (!vp || unlockReducedMotion()) return;
  vp.classList.remove("unlock-landing");
  void vp.offsetWidth;
  vp.classList.add("unlock-landing");
  window.setTimeout(() => vp.classList.remove("unlock-landing"), motionTokenMs("--dur-2") + 300);
}

// ---------- One live region for unlock outcomes ----------

/** Polite announcements of step outcomes ("Vault unlocked", "Unlocked"), never counts. One region per document. */
export function announceUnlock(text: string): void {
  if (typeof document === "undefined" || !text) return;
  let el = document.getElementById("unlock-announce");
  if (!el) {
    el = document.createElement("div");
    el.id = "unlock-announce";
    el.className = "unlock-announce";
    el.setAttribute("aria-live", "polite");
    el.setAttribute("role", "status");
    document.body.appendChild(el);
  }
  const region = el;
  region.textContent = "";
  window.setTimeout(() => {
    region.textContent = text;
  }, 30);
}

// ---------- Progress surfaces (disc, status line, rows) ----------

interface ProgressSurface {
  prefix: string;
  canvas: HTMLCanvasElement | null;
  disc: DitherProgressController | null;
  steps: UnlockProgressStep[];
  status: string;
  statusKey: string;
  slowTimer: number;
  success: boolean;
}

const surfaces = new Map<string, ProgressSurface>();
/** Prefixes whose panel showed progress; the next idle render plays the return (wrong PIN: disc back to unlit). */
const progressShown = new Set<string>();

function discOptions(size: number) {
  return {
    size,
    theme: getResolvedTheme(),
    reduced: unlockReducedMotion,
    tauMs: () => motionTokenMs("--dur-3") / 3,
    pulseMs: () => motionTokenMs("--dur-pulse"),
    dissolveMs: () => motionTokenMs("--dur-3"),
    unlit: () =>
      (typeof getComputedStyle === "function"
        ? getComputedStyle(document.documentElement).getPropertyValue("--dot").trim()
        : "") || "transparent",
  };
}

function discSizeFor(panel: HTMLElement): number {
  return panel.classList.contains("unlock-panel--inline") ? 30 : 76;
}

function releaseSurface(prefix: string): void {
  const s = surfaces.get(prefix);
  if (!s) return;
  if (s.slowTimer) window.clearTimeout(s.slowTimer);
  s.disc?.stop();
  surfaces.delete(prefix);
}

function setStatusLine(surface: ProgressSurface, text: string): void {
  const el = document.getElementById(`${surface.prefix}-status`);
  if (!el) return;
  const key = text;
  if (surface.statusKey === key && el.childElementCount > 0) return;
  surface.statusKey = key;
  el.textContent = "";
  const span = document.createElement("span");
  span.className = "unlock-status-text";
  span.textContent = text;
  el.appendChild(span);
}

function patchRows(panel: HTMLElement, steps: UnlockProgressStep[], nowMs: number): void {
  panel.querySelectorAll<HTMLElement>(".unlock-step[data-step]").forEach((li) => {
    const st = steps.find((x) => x.id === li.dataset.step);
    if (!st) return;
    if (li.dataset.status !== st.status) li.dataset.status = st.status;
    li.classList.toggle("is-slow", unlockStepIsSlow(st, nowMs));
    const det = li.querySelector(".unlock-step-detail");
    const text = unlockStepDetailText(st, nowMs);
    if (det && det.textContent !== text) det.textContent = text;
  });
}

/**
 * Patches the progress block of `${prefix}-panel` in place (rows, status line, disc target) without a re-render, so
 * focus stays and the enter animation never replays. Starts the disc on a new canvas, schedules the slow check.
 */
export function syncUnlockProgress(prefix: string, steps: UnlockProgressStep[], status = ""): void {
  if (typeof document === "undefined") return;
  const panel = document.getElementById(`${prefix}-panel`);
  const canvas = document.getElementById(`${prefix}-disc`) as HTMLCanvasElement | null;
  if (!panel || !canvas) {
    releaseSurface(prefix);
    return;
  }
  const inProgress = panel.classList.contains("is-progress");
  let surface = surfaces.get(prefix);
  if (!inProgress) {
    if (surface) releaseSurface(prefix);
    // The return after a wrong PIN: one still, unlit frame while the block fades out.
    if (panel.classList.contains("unlock-panel--return")) {
      startDitherProgress(canvas, discOptions(discSizeFor(panel))).stop();
    }
    return;
  }
  if (!surface || surface.canvas !== canvas || !canvas.isConnected) {
    if (surface) releaseSurface(prefix);
    surface = {
      prefix,
      canvas,
      disc: startDitherProgress(canvas, discOptions(discSizeFor(panel))),
      steps,
      status: "",
      statusKey: "",
      slowTimer: 0,
      success: false,
    };
    surfaces.set(prefix, surface);
    progressShown.add(prefix);
    // Focus moves to the panel so it never drops to the body while the field is disabled.
    const active = document.activeElement as HTMLElement | null;
    if (!active || active === document.body || panel.contains(active)) panel.focus({ preventScroll: true });
  }
  if (surface.success) return;
  surface.steps = steps;
  surface.status = status;
  const now = Date.now();
  patchRows(panel, steps, now);
  const retryBox = document.getElementById(`${prefix}-retry`);
  const retryOpen = Boolean(retryBox && !retryBox.hidden);
  setStatusLine(surface, retryOpen ? t("unlock.brain_failed") : status || unlockProgressHeadline(steps) || t("lock.unlocking"));
  const progress = document.getElementById(`${prefix}-progress`);
  const share = unlockSettledShare(steps);
  if (progress) progress.dataset.share = share.toFixed(2);
  surface.disc?.setFill(share);
  surface.disc?.setActive(steps.some((x) => x.status === "running"));
  // Slow rule: re-sync when the next running row passes UNLOCK_STEP_SLOW_MS without an event.
  if (surface.slowTimer) window.clearTimeout(surface.slowTimer);
  surface.slowTimer = 0;
  let nextMs = Infinity;
  for (const st of steps) {
    if (st.status !== "running" || typeof st.updatedAt !== "number") continue;
    const due = st.updatedAt + UNLOCK_STEP_SLOW_MS - now;
    if (due > 0) nextMs = Math.min(nextMs, due);
  }
  if (Number.isFinite(nextMs)) {
    const sf = surface;
    sf.slowTimer = window.setTimeout(() => {
      sf.slowTimer = 0;
      if (surfaces.get(prefix) === sf) syncUnlockProgress(prefix, sf.steps, sf.status);
    }, nextMs + 20);
  }
}

/** Every panel currently showing progress (lock screen, Home card, modal, inline gates). */
export function syncAllUnlockProgress(steps: UnlockProgressStep[], status = ""): void {
  if (typeof document === "undefined") return;
  document.querySelectorAll<HTMLElement>("[data-unlock-panel].is-progress").forEach((panel) => {
    const prefix = panel.dataset.unlockPanel || "";
    if (prefix) syncUnlockProgress(prefix, steps, status);
  });
}

/** Prefixes of the panels that show progress right now. */
export function unlockProgressPrefixes(): string[] {
  if (typeof document === "undefined") return [];
  return Array.from(document.querySelectorAll<HTMLElement>("[data-unlock-panel].is-progress"))
    .map((el) => el.dataset.unlockPanel || "")
    .filter(Boolean);
}

/** Probe / test hook: the disc state of a panel. */
export function unlockDiscState(prefix: string): { fill: number; target: number; looping: boolean } | null {
  const s = surfaces.get(prefix);
  return s?.disc ? { fill: s.disc.fill, target: s.disc.target, looping: s.disc.looping } : null;
}

/**
 * Required Brain row failed: the panel stays (vault unlocked), shows the failure and Try again. No shake.
 * Resolves true when the user asks to retry, false when the run is aborted (lock).
 */
export function showUnlockRetry(): Promise<boolean> {
  return new Promise((resolve) => {
    let settled = false;
    const done = (v: boolean) => {
      if (settled) return;
      settled = true;
      abortListeners.delete(onAbort);
      for (const p of unlockProgressPrefixes()) {
        const box = document.getElementById(`${p}-retry`);
        if (box) box.hidden = true;
      }
      resolve(v);
    };
    const onAbort = () => done(false);
    abortListeners.add(onAbort);
    const prefixes = unlockProgressPrefixes();
    if (prefixes.length === 0) {
      // No panel (background hydration): nothing can offer Try again; the caller gives up.
      done(false);
      return;
    }
    announceUnlock(t("unlock.brain_failed"));
    for (const p of prefixes) {
      const s = surfaces.get(p);
      if (s) setStatusLine(s, t("unlock.brain_failed"));
      s?.disc?.setActive(false);
      const box = document.getElementById(`${p}-retry`);
      const btn = document.getElementById(`${p}-retry-btn`) as HTMLButtonElement | null;
      if (box) box.hidden = false;
      if (btn) {
        btn.onclick = () => done(true);
        btn.focus({ preventScroll: true });
      }
    }
  });
}

// ---------- Tail chip: rows still running after hand-off ----------

let tailIds: UnlockStepId[] = [];
let tailFadeTimer = 0;
const abortListeners = new Set<() => void>();

/** Called when a lock starts: the unlock run and its tail are dead (v0.39 rule). */
export function onUnlockAbort(cb: () => void): () => void {
  abortListeners.add(cb);
  return () => abortListeners.delete(cb);
}

function tailChipEl(): HTMLElement | null {
  return typeof document === "undefined" ? null : document.getElementById("unlock-tail-chip");
}

/** Removes the chip at once and tells the unlock run to stop (locking again aborts the tail). */
export function abortUnlockTail(): void {
  tailIds = [];
  if (tailFadeTimer) window.clearTimeout(tailFadeTimer);
  tailFadeTimer = 0;
  tailChipEl()?.remove();
  for (const prefix of Array.from(surfaces.keys())) releaseSurface(prefix);
  progressShown.clear();
  for (const cb of Array.from(abortListeners)) cb();
}

/**
 * Hand-off happened with optional rows still running: one small chip in the shell streams them and fades when they
 * settle. Returns false when nothing is pending (no chip).
 */
export function startUnlockTail(steps: UnlockProgressStep[]): boolean {
  if (typeof document === "undefined") return false;
  tailIds = steps.filter((s) => !s.required && !isUnlockStepSettled(s)).map((s) => s.id);
  tailChipEl()?.remove();
  if (tailFadeTimer) window.clearTimeout(tailFadeTimer);
  tailFadeTimer = 0;
  if (tailIds.length === 0) return false;
  const chip = document.createElement("div");
  chip.id = "unlock-tail-chip";
  chip.className = "unlock-tail-chip";
  chip.setAttribute("aria-hidden", "true");
  chip.innerHTML = `<span class="unlock-step-mark" aria-hidden="true"><span class="unlock-step-dot"></span><span class="unlock-step-ok">${icon("check", "ico-sm")}</span></span><span class="unlock-tail-label"></span><span class="unlock-tail-detail"></span>`;
  document.body.appendChild(chip);
  const firstVisible = steps.find((s) => tailIds.includes(s.id) && !s.hidden) ?? steps.find((s) => tailIds.includes(s.id));
  if (firstVisible) announceUnlock(unlockStepBackgroundText(firstVisible));
  syncUnlockTailChip(steps);
  return true;
}

/** Streams the tail rows into the chip. Returns true once every tail row has settled (the chip then fades). */
export function syncUnlockTailChip(steps: UnlockProgressStep[]): boolean {
  const chip = tailChipEl();
  if (!chip || tailIds.length === 0) return true;
  const rows = UNLOCK_STEP_ORDER.map((id) => steps.find((s) => s.id === id && tailIds.includes(id))).filter(
    (s): s is UnlockProgressStep => Boolean(s)
  );
  const running = rows.find((s) => !isUnlockStepSettled(s));
  const mark = chip.querySelector<HTMLElement>(".unlock-step-mark");
  const label = chip.querySelector(".unlock-tail-label");
  const detail = chip.querySelector(".unlock-tail-detail");
  const now = Date.now();
  if (running) {
    if (mark) mark.dataset.status = "running";
    const more = rows.filter((s) => !isUnlockStepSettled(s)).length - 1;
    if (label) label.textContent = running.label;
    if (detail) {
      const d = running.detail || "";
      detail.textContent = more > 0 ? tCount("unlock.tail_more", more, { detail: d }) : d;
    }
    chip.dataset.status = "running";
    return false;
  }
  const failed = rows.find((s) => s.status === "error");
  const last = failed ?? rows[rows.length - 1];
  if (mark) mark.dataset.status = failed ? "error" : "done";
  chip.dataset.status = failed ? "error" : "done";
  if (label && last) label.textContent = failed ? unlockStepFailLabel(failed) : unlockStepDoneLabel(last);
  if (detail) detail.textContent = failed ? unlockStepDetailText(failed, now) : "";
  if (!tailFadeTimer) {
    tailFadeTimer = window.setTimeout(() => {
      chip.classList.add("is-out");
      tailFadeTimer = window.setTimeout(() => {
        tailFadeTimer = 0;
        chip.remove();
        tailIds = [];
      }, motionTokenMs("--dur-1") + 30);
    }, UNLOCK_TAIL_LINGER_MS);
  }
  return true;
}

// ---------- Shake bookkeeping ----------

const shakeRequests = new Map<string, number>();
const shakeShown = new Map<string, number>();

/** A failed attempt for this panel: the next render that shows an error shakes once. */
export function requestUnlockShake(prefix: string): void {
  shakeRequests.set(prefix, (shakeRequests.get(prefix) ?? 0) + 1);
}

export function consumeUnlockShake(prefix: string, hasError: boolean): boolean {
  const req = shakeRequests.get(prefix) ?? 0;
  if (!hasError || req <= (shakeShown.get(prefix) ?? 0)) return false;
  shakeShown.set(prefix, req);
  return true;
}

export function resetUnlockShake(prefix: string): void {
  shakeRequests.delete(prefix);
  shakeShown.delete(prefix);
}

/** Inline error without a re-render (incomplete PIN): same classes and shake as a rendered error. */
export function flashUnlockPanelError(prefix: string, message: string): void {
  const input = document.getElementById(`${prefix}-pin-input`);
  const fb = document.getElementById(`${prefix}-feedback`);
  if (fb) {
    fb.className = "unlock-feedback is-error";
    fb.textContent = message;
  }
  if (input) {
    input.classList.add("is-error");
    input.classList.remove("shake");
    void (input as HTMLElement).offsetWidth; // restart the keyframes
    input.classList.add("shake");
  }
}

// ---------- Lockout countdown ----------

const lockoutTickers = new Map<string, number>();

export function stopUnlockLockoutTicker(prefix: string): void {
  const id = lockoutTickers.get(prefix);
  if (id !== undefined) {
    window.clearInterval(id);
    lockoutTickers.delete(prefix);
  }
}

/** Keeps `${prefix}-feedback` counting down until `untilMs`, then calls `onExpire` once. */
export function syncUnlockLockoutTicker(prefix: string, untilMs: number | null, onExpire: () => void): void {
  if (typeof window === "undefined") return;
  if (!untilMs || untilMs <= Date.now()) {
    stopUnlockLockoutTicker(prefix);
    return;
  }
  if (lockoutTickers.has(prefix)) return;
  const id = window.setInterval(() => {
    const fb = document.getElementById(`${prefix}-feedback`);
    const rem = Math.ceil((untilMs - Date.now()) / 1000);
    if (!fb || rem <= 0) {
      stopUnlockLockoutTicker(prefix);
      if (fb) onExpire();
      return;
    }
    fb.className = "unlock-feedback is-lockout";
    fb.textContent = t("lock.lockout_countdown", { time: formatLockoutMmSs(rem) });
  }, 500);
  lockoutTickers.set(prefix, id);
}

// ---------- Render + bind ----------

function renderUnlockStepRowHtml(st: UnlockProgressStep, nowMs: number): string {
  return `<li class="unlock-step${unlockStepIsSlow(st, nowMs) ? " is-slow" : ""}" data-step="${escapeHtml(st.id)}" data-status="${escapeHtml(st.status)}">
      <span class="unlock-step-mark" aria-hidden="true"><span class="unlock-step-dot"></span><span class="unlock-step-ok">${icon("check", "ico-sm")}</span></span>
      <span class="unlock-step-label">${escapeHtml(st.label)}</span>
      <span class="unlock-step-detail">${escapeHtml(unlockStepDetailText(st, nowMs))}</span>
    </li>`;
}

/** v0.45 progress block: disc with the S, one status line, the visible rows (screen variant), Try again. */
function renderUnlockProgressHtml(p: string, isScreen: boolean, steps: UnlockProgressStep[]): string {
  const now = Date.now();
  const rows = steps.filter((st) => !st.hidden);
  return `<div class="unlock-progress" id="${p}-progress" data-share="${unlockSettledShare(steps).toFixed(2)}">
      <canvas class="unlock-disc" id="${p}-disc" aria-hidden="true"></canvas>
      <div class="unlock-status" id="${p}-status"></div>
      ${
        isScreen && rows.length > 0
          ? `<ul class="unlock-steps" id="${p}-steps">${rows.map((st) => renderUnlockStepRowHtml(st, now)).join("")}</ul>`
          : ""
      }
      <div class="unlock-retry" id="${p}-retry" hidden>
        <button id="${p}-retry-btn" class="btn btn--primary unlock-retry-btn" type="button">${escapeHtml(t("unlock.try_again"))}</button>
      </div>
    </div>`;
}

export function renderUnlockPanelHtml(m: UnlockPanelModel): string {
  const p = escapeHtml(m.prefix);
  const selected = m.profiles.find((x) => x.id === m.selectedId) ?? m.profiles[0] ?? null;
  const name = selected?.name || m.fallbackName;
  const lockedOut = m.lockoutSecs > 0;
  const fb = unlockFeedback(m);
  const dis = m.busy || lockedOut ? "disabled" : "";
  const isScreen = m.variant === "screen";
  const steps = m.progress;
  const hasProgress = Array.isArray(steps);
  const inProgress = hasProgress && m.busy;
  // Wrong PIN after a progress run: the form fades back in and the disc fades out unlit (once).
  const returning = hasProgress && !m.busy && progressShown.has(m.prefix);
  if (returning) progressShown.delete(m.prefix);
  const panelCls = [
    "unlock-panel",
    `unlock-panel--${m.variant}`,
    m.enter && !inProgress ? "unlock-panel--enter" : "",
    m.busy ? "is-busy" : "",
    inProgress ? "is-progress" : "",
    returning ? "unlock-panel--return" : "",
  ]
    .filter(Boolean)
    .join(" ");
  const pinCls = ["unlock-pin", fb.tone === "error" ? "is-error" : "", m.shake && fb.tone === "error" ? "shake" : ""]
    .filter(Boolean)
    .join(" ");

  const bioBtn = m.bioReady
    ? `<button id="${p}-bio-btn" class="btn btn--primary unlock-bio-btn" type="button" ${dis}>${escapeHtml(t("lock.bio_unlock_btn", { method: m.bioLabel }))}</button>`
    : "";
  const unlockBtn = `<button id="${p}-unlock-btn" class="btn ${m.bioReady ? "btn--ghost" : "btn--primary"} unlock-submit-btn" type="submit" ${dis}>${
    m.busy ? `<span class="satz-spinner" aria-hidden="true"></span>` : ""
  }<span>${escapeHtml(m.busy ? t("lock.unlocking") : t("lock.unlock_btn"))}</span></button>`;

  const switchHtml =
    m.showSwitch && m.profiles.length > 1
      ? `<div class="unlock-switch">
          <div class="unlock-switch-head">
            <span>${escapeHtml(t("lock.switch_head"))}</span>
            <span>${escapeHtml(tCount("lock.profile_count", m.profiles.length))}</span>
          </div>
          <div class="unlock-switch-list" role="list">
            ${m.profiles
              .map((prof) => {
                const isSel = prof.id === (selected?.id ?? "");
                return `<button class="unlock-switch-item" type="button" role="listitem" data-unlock-select-profile="${escapeHtml(prof.id)}" data-unlock-prefix="${p}" aria-current="${isSel ? "true" : "false"}" ${m.busy ? "disabled" : ""}>
                  ${renderProfileAvatar(prof, "s")}
                  <span class="unlock-switch-name">${escapeHtml(prof.name)}</span>
                </button>`;
              })
              .join("")}
          </div>
        </div>`
      : "";

  return `
    <div class="${panelCls}" id="${p}-panel" data-unlock-panel="${p}" tabindex="-1" aria-busy="${m.busy ? "true" : "false"}">
      <div class="unlock-head">
        <span class="unlock-avatar" id="${p}-avatar">
          ${renderProfileAvatar(selected, isScreen ? "l" : "m", { fallbackName: name })}
          <span class="unlock-avatar-check" aria-hidden="true">${icon("check", "ico-sm")}</span>
        </span>
        <div class="unlock-meta">
          <div class="unlock-name" id="${p}-title">${escapeHtml(name)}</div>
          <div class="unlock-subtitle" id="${p}-reason" aria-live="polite">${escapeHtml(m.subtitle)}</div>
        </div>
      </div>
      ${hasProgress ? `<div class="unlock-swap">` : ""}
      <form id="${p}-pin-form" class="unlock-form" novalidate>
        <label class="unlock-pin-label" for="${p}-pin-input">${escapeHtml(t("lock.pin_label"))}</label>
        <input
          id="${p}-pin-input"
          class="${pinCls}"
          type="password"
          inputmode="numeric"
          maxlength="6"
          autocomplete="current-password"
          spellcheck="false"
          placeholder="${escapeHtml(t("lock.pin_placeholder"))}"
          value="${escapeHtml(m.pinValue)}"
          ${dis}
        />
        <div class="${feedbackClass(fb.tone)}" id="${p}-feedback" aria-live="polite">${escapeHtml(fb.text)}</div>
        <div class="unlock-actions">
          ${bioBtn}
          ${unlockBtn}
        </div>
      </form>
      ${hasProgress ? `${renderUnlockProgressHtml(p, isScreen, steps ?? [])}</div>` : ""}
      ${switchHtml}
    </div>
  `;
}

export interface UnlockPanelHandlers {
  isBlocked: () => boolean;
  onSubmitPin: (pin: string) => void;
  onBiometric?: () => void;
  onSelectProfile?: (profileId: string) => void;
}

/** Wires PIN cleanup, auto-submit at 6 digits, Enter, the biometric button and the switch list. */
export function bindUnlockPanel(root: ParentNode, prefix: string, h: UnlockPanelHandlers): void {
  const panel = root.querySelector(`#${prefix}-panel`) as HTMLElement | null;
  if (!panel) return;
  const pinInput = panel.querySelector(`#${prefix}-pin-input`) as HTMLInputElement | null;
  const submit = () => {
    if (h.isBlocked()) return;
    const pin = cleanPinInput(pinInput?.value ?? "");
    if (!isCompletePin(pin)) {
      requestUnlockShake(prefix);
      flashUnlockPanelError(prefix, t("lock.pin_incomplete"));
      pinInput?.focus();
      return;
    }
    requestUnlockShake(prefix);
    h.onSubmitPin(pin);
  };
  panel.querySelector(`#${prefix}-pin-form`)?.addEventListener("submit", (e) => {
    e.preventDefault();
    submit();
  });
  pinInput?.addEventListener("input", () => {
    const cleaned = cleanPinInput(pinInput.value);
    if (pinInput.value !== cleaned) pinInput.value = cleaned;
    if (pinInput.classList.contains("is-error")) pinInput.classList.remove("is-error", "shake");
    if (cleaned.length === 6) submit();
  });
  panel.querySelector(`#${prefix}-bio-btn`)?.addEventListener("click", () => {
    if (h.isBlocked()) return;
    h.onBiometric?.();
  });
  panel.querySelectorAll<HTMLButtonElement>("[data-unlock-select-profile]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const pid = btn.dataset.unlockSelectProfile || "";
      if (!pid || h.isBlocked()) return;
      h.onSelectProfile?.(pid);
    });
  });
}

// ---------- Non-lock unlock prompts (Home card, first-run modal, inline gates) ----------

export interface PromptUnlockActions {
  onUnlockProfile?: (profileId: string, pin: string) => void | Promise<void>;
  onUnlockProfileKeychain?: (profileId: string) => void | Promise<void>;
  /** Used when an action is missing (opens Settings). */
  onFallback?: () => void | Promise<void>;
}

export interface PromptUnlockOptions {
  subtitle: string;
  defaultProfileId?: string;
}

const promptSelection = new Map<string, string>();
const promptLockoutUntil = new Map<string, number>();

function promptProfiles(): UnlockPanelProfile[] {
  return (state.knowledge.profile?.profiles ?? []).map(toUnlockPanelProfile);
}

/** Preferred profile: an enrolled one first (Touch ID / Windows Hello offered), then the active one, then the first. */
export function preferredPromptProfileId(profiles: Array<{ id: string }>): string {
  const active = state.knowledge.profile?.active_profile_id ?? "";
  const enrolled = profiles.find((p) => deviceUnlockReady(p.id));
  return enrolled?.id || (profiles.some((p) => p.id === active) ? active : profiles[0]?.id || "");
}

export function promptSelectedProfileId(prefix: string, defaultId?: string): string {
  const profiles = promptProfiles();
  const sel = promptSelection.get(prefix);
  if (sel && profiles.some((p) => p.id === sel)) return sel;
  if (defaultId && profiles.some((p) => p.id === defaultId)) return defaultId;
  return preferredPromptProfileId(profiles);
}

function promptLockoutSecs(profileId: string): number {
  const prof = state.knowledge.profile?.profiles.find((p) => p.id === profileId);
  const fromProfile = Number(prof?.retry_after_seconds ?? 0);
  if (fromProfile > 0) {
    const until = Date.now() + fromProfile * 1000;
    if (until > (promptLockoutUntil.get(profileId) ?? 0)) promptLockoutUntil.set(profileId, until);
  }
  const until = promptLockoutUntil.get(profileId) ?? 0;
  const rem = until - Date.now();
  if (rem <= 0) {
    promptLockoutUntil.delete(profileId);
    return 0;
  }
  return Math.max(1, Math.ceil(rem / 1000));
}

/** Errors from `performProfileUnlockOrCreate` arrive as "Error: ..." in `state.profileStatusMessage`. */
export function promptErrorText(): string {
  const msg = String(state.profileStatusMessage || "").trim();
  const prefix = t("common.error_prefix");
  return msg && msg.startsWith(prefix) ? msg : "";
}

export function buildPromptUnlockModel(prefix: string, variant: UnlockPanelVariant, opts: PromptUnlockOptions): UnlockPanelModel {
  const profiles = promptProfiles();
  const selectedId = promptSelectedProfileId(prefix, opts.defaultProfileId);
  // v0.45: the prompt stays busy (streaming the unlock rows) until the hand-off rule fires.
  const busy = Boolean(state.profileUnlocking || state.postUnlockLoading);
  const error = busy ? "" : promptErrorText();
  const existing = typeof document !== "undefined" ? document.getElementById(`${prefix}-pin-input`) as HTMLInputElement | null : null;
  const keepPin = Boolean(existing && document.activeElement === existing && !error && !busy);
  const lockoutSecs = selectedId ? promptLockoutSecs(selectedId) : 0;
  return {
    prefix,
    variant,
    profiles,
    selectedId,
    fallbackName: t("profile.locked_title"),
    subtitle: opts.subtitle,
    busy,
    busyLabel: state.profileUnlockLabel || t("profile.unlocking_long"),
    error,
    shake: consumeUnlockShake(prefix, Boolean(error)),
    lockoutSecs,
    bioReady: Boolean(selectedId && deviceUnlockReady(selectedId)),
    bioLabel: deviceUnlockLabel(),
    pinValue: keepPin ? cleanPinInput(existing?.value ?? "") : "",
    enter: typeof document !== "undefined" && !document.getElementById(`${prefix}-panel`),
    showSwitch: true,
    progress: state.unlockSteps,
  };
}

export function renderPromptUnlockPanelHtml(prefix: string, variant: UnlockPanelVariant, opts: PromptUnlockOptions): string {
  return renderUnlockPanelHtml(buildPromptUnlockModel(prefix, variant, opts));
}

/** Binds a prompt panel rendered by `renderPromptUnlockPanelHtml`; switching profile re-renders it in place. */
export function bindPromptUnlockPanel(
  container: ParentNode,
  prefix: string,
  variant: UnlockPanelVariant,
  opts: PromptUnlockOptions,
  actions: PromptUnlockActions,
  focus: { autoFocus?: boolean } = {}
): void {
  const remount = (focusPin: boolean) => {
    const el = container.querySelector(`#${prefix}-panel`) as HTMLElement | null;
    if (!el) return;
    el.outerHTML = renderPromptUnlockPanelHtml(prefix, variant, opts);
    bindPromptUnlockPanel(container, prefix, variant, opts, actions, { autoFocus: focusPin });
  };
  const selectedId = () => promptSelectedProfileId(prefix, opts.defaultProfileId);
  // v0.45: the host view re-renders while the unlock streams; keep the live progress panel (canvas, focus, row
  // state) instead of the fresh copy, so the cross-fade never replays.
  const fresh = container.querySelector(`#${prefix}-panel`) as HTMLElement | null;
  const live = livePromptPanels.get(prefix);
  if (fresh?.classList.contains("is-progress")) {
    if (live && live !== fresh && live.classList.contains("is-progress") && !live.classList.contains("is-leaving")) {
      fresh.replaceWith(live);
      syncUnlockProgress(prefix, state.unlockSteps, state.postUnlockLabel);
      return;
    }
    livePromptPanels.set(prefix, fresh);
  } else {
    livePromptPanels.delete(prefix);
  }
  bindUnlockPanel(container, prefix, {
    isBlocked: () => Boolean(state.profileUnlocking) || promptLockoutSecs(selectedId()) > 0,
    onSubmitPin: (pin) => {
      const pid = selectedId();
      if (!pid) return;
      if (actions.onUnlockProfile) void actions.onUnlockProfile(pid, pin);
      else void actions.onFallback?.();
    },
    onBiometric: () => {
      const pid = selectedId();
      if (!pid) return;
      if (actions.onUnlockProfileKeychain) void actions.onUnlockProfileKeychain(pid);
      else void actions.onFallback?.();
    },
    onSelectProfile: (pid) => {
      promptSelection.set(prefix, pid);
      if (state.profileStatusMessage && promptErrorText()) state.profileStatusMessage = "";
      remount(true);
    },
  });
  const until = promptLockoutUntil.get(selectedId()) ?? null;
  syncUnlockLockoutTicker(prefix, until, () => remount(false));
  const pinInput = container.querySelector(`#${prefix}-pin-input`) as HTMLInputElement | null;
  syncUnlockProgress(prefix, state.unlockSteps, state.postUnlockLabel);
  // Wrong PIN after a progress run: focus returns to the field.
  const returning = Boolean(fresh?.classList.contains("unlock-panel--return"));
  if ((focus.autoFocus || returning) && pinInput && !pinInput.disabled) pinInput.focus();
}

const livePromptPanels = new Map<string, HTMLElement>();

/** Success on every prompt panel that shows progress (Home card, modal, inline gates); resolves when done. */
export async function playPromptUnlockSuccess(pending = 0): Promise<void> {
  const prefixes = unlockProgressPrefixes();
  await Promise.all(prefixes.map((p) => playUnlockSuccess(p, null, { pending })));
  for (const p of prefixes) livePromptPanels.delete(p);
}

/** Test hook: forget per-prompt selection and lockout memory. */
export function resetPromptUnlockStateForTest(): void {
  livePromptPanels.clear();
  progressShown.clear();
  promptSelection.clear();
  promptLockoutUntil.clear();
  shakeRequests.clear();
  shakeShown.clear();
}
