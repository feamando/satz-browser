// v0.7.10: the one unlock component. Avatar + name + subtitle + 6-digit PIN + biometric button + feedback line
// (+ optional profile switch list), with one class set (`.unlock-*`) and one motion model:
//   enter    `unlock-panel-in`   (--dur-2, --ease-out)  opacity + scale, only on first paint of a panel
//   error    `unlock-shake`      (--dur-2, --ease-emph) once per failed attempt
//   success  check pop (--dur-1) then fade + scale out (--dur-2); callers await `playUnlockSuccess`
// Reduced motion: the duration tokens are 0ms (tokens.css), so every step is instant and no keyframes run.
//
// Used by the lock screen (`lock_screen.ts`, every lock reason incl. startup) and by every non-lock unlock prompt
// (Home card and first-run modal in `start.ts`, inline Mail/News/Drive/Notes gates in `profile_prompt.ts`).
// Element ids are `${prefix}-panel`, `${prefix}-avatar`, `${prefix}-title`, `${prefix}-reason`, `${prefix}-pin-form`,
// `${prefix}-pin-input`, `${prefix}-feedback`, `${prefix}-bio-btn`, `${prefix}-unlock-btn` (prefix "lock" keeps
// the v0.39 lock screen ids).
import { icon } from "./design-system/icons";
import { deviceUnlockLabel, deviceUnlockReady } from "./device_unlock";
import { t, tCount } from "./i18n";
import { renderProfileAvatar } from "./profile_avatar";
import { escapeHtml, state } from "./state";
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
export function motionTokenMs(token: "--dur-1" | "--dur-2" | "--dur-3"): number {
  if (typeof document === "undefined" || typeof getComputedStyle !== "function") return 0;
  return parseCssDurationMs(getComputedStyle(document.documentElement).getPropertyValue(token));
}

/** Total success transition: check pop (--dur-1) then fade/scale out (--dur-2). */
export function unlockSuccessMs(): number {
  return motionTokenMs("--dur-1") + motionTokenMs("--dur-2");
}

const sleepMs = (ms: number) =>
  new Promise<void>((resolve) => {
    if (ms <= 0) resolve();
    else window.setTimeout(resolve, ms);
  });

/**
 * Success transition, the same everywhere: the avatar turns into a check, the feedback says "Unlocked", then
 * `leaveEl` (the lock screen host, or the panel itself) fades and scales out. Resolves when it is done.
 */
export async function playUnlockSuccess(prefix: string, leaveEl?: HTMLElement | null): Promise<void> {
  if (typeof document === "undefined") return;
  const panel = document.getElementById(`${prefix}-panel`);
  if (!panel) return;
  panel.classList.remove("unlock-panel--enter", "is-busy");
  panel.classList.add("is-success");
  panel.setAttribute("aria-busy", "false");
  const fb = document.getElementById(`${prefix}-feedback`);
  if (fb) {
    fb.className = "unlock-feedback is-success";
    fb.textContent = t("unlock.success");
  }
  await sleepMs(motionTokenMs("--dur-1"));
  (leaveEl ?? panel).classList.add("is-leaving");
  await sleepMs(motionTokenMs("--dur-2"));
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

export function renderUnlockPanelHtml(m: UnlockPanelModel): string {
  const p = escapeHtml(m.prefix);
  const selected = m.profiles.find((x) => x.id === m.selectedId) ?? m.profiles[0] ?? null;
  const name = selected?.name || m.fallbackName;
  const lockedOut = m.lockoutSecs > 0;
  const fb = unlockFeedback(m);
  const dis = m.busy || lockedOut ? "disabled" : "";
  const isScreen = m.variant === "screen";
  const panelCls = [
    "unlock-panel",
    `unlock-panel--${m.variant}`,
    m.enter ? "unlock-panel--enter" : "",
    m.busy ? "is-busy" : "",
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
    <div class="${panelCls}" id="${p}-panel" data-unlock-panel="${p}" aria-busy="${m.busy ? "true" : "false"}">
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
  const busy = Boolean(state.profileUnlocking);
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
  if (focus.autoFocus && pinInput && !pinInput.disabled) pinInput.focus();
}

/** Test hook: forget per-prompt selection and lockout memory. */
export function resetPromptUnlockStateForTest(): void {
  promptSelection.clear();
  promptLockoutUntil.clear();
  shakeRequests.clear();
  shakeShown.clear();
}
