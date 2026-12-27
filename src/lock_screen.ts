import { drawWordmark, fontsReady } from "./design-system/brand";
import {
  deviceAuthAvailable,
  deviceUnlockLabel,
  deviceUnlockReady,
  refreshDeviceAuth,
} from "./device_unlock";
import { t } from "./i18n";
import {
  escapeHtml,
  getResolvedTheme,
  IS_MAC,
  isAppLocked,
  state,
} from "./state";
import type { LockReason, UserProfileItem } from "./types";
import {
  biometricPromptDecision,
  bindUnlockPanel,
  consumeUnlockShake,
  createUnlockProgressSteps,
  lockInteractionTrigger,
  parseLockoutSecondsFromError,
  playUnlockSuccess,
  renderUnlockPanelHtml,
  toUnlockPanelProfile,
  requestUnlockShake,
  resetUnlockShake,
  stopUnlockLockoutTicker,
  syncUnlockLockoutTicker,
  syncUnlockProgress,
  type BiometricTrigger,
} from "./unlock_panel";

export interface LockScreenCallbacks {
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
  onAfterStateChange: () => void;
  onStayUnlocked?: () => void;
  onLockNow?: () => void;
  onWarningVisibilityChange?: () => void;
  onStartupGuest?: () => void;
  onStartupCreateProfile?: () => void;
  onStartupImportProfile?: () => void;
}

const LOCK_PANEL_PREFIX = "lock";
/** A device-status refresh younger than this counts as fresh for the auto-prompt decision. */
const BIO_STATUS_FRESH_MS = 2000;

let globalListenersBound = false;
let soonTickTimer: number | null = null;
let activeCallbacks: LockScreenCallbacks | null = null;
/** True while the success transition plays; re-renders would wipe it, so they wait. */
let successPlaying = false;
let panelEnterPending = false;
let lastBioStatusRefreshAt = 0;
let bioStatusRefresh: Promise<boolean> | null = null;

export function syncLockoutFromProfile(profile: UserProfileItem | null): void {
  const profileSecs = Number(profile?.retry_after_seconds ?? 0);
  if (profileSecs > 0) {
    const until = Date.now() + profileSecs * 1000;
    if (!state.lock.lockoutUntil || until > state.lock.lockoutUntil) {
      state.lock.lockoutUntil = until;
    }
  }
}

export function registerLockScreenCallbacks(cb: LockScreenCallbacks): void {
  activeCallbacks = cb;
  ensureGlobalListeners();
}

export function bumpLockPinShake(): void {
  requestUnlockShake(LOCK_PANEL_PREFIX);
}

export function paintLockScreenWordmark(): void {
  const cv = document.getElementById("lock-wordmark-canvas") as HTMLCanvasElement | null;
  if (!cv) return;
  const draw = () => {
    const live = document.getElementById("lock-wordmark-canvas") as HTMLCanvasElement | null;
    if (live) {
      drawWordmark(live, {
        height: 22,
        theme: getResolvedTheme(),
        variant: "backdrop",
      });
    }
  };
  if (typeof document !== "undefined" && document.fonts?.check("700 16px Besley")) {
    draw();
  } else {
    void fontsReady().then(draw);
  }
}

export function formatLockReasonLabel(
  reason: LockReason | null,
  autolockMinutes = 30
): string {
  switch (reason) {
    case "inactivity":
      return t("lock.reason_inactivity", { minutes: Math.max(1, autolockMinutes) });
    case "sleep":
      return t(IS_MAC ? "lock.reason_sleep_mac" : "lock.reason_sleep_pc");
    case "screen_lock":
      return t("lock.reason_screen_lock");
    case "startup":
      return t("lock.reason_startup");
    case "backstop":
      return t("lock.reason_backstop");
    case "profile_switch":
      return t("lock.reason_profile_switch");
    case "manual":
    default:
      return t("lock.reason_manual");
  }
}

function formatLockTime(tsMs: number | null): string {
  if (!tsMs) return "";
  const d = new Date(tsMs);
  const hh = String(d.getHours()).padStart(2, "0");
  const mm = String(d.getMinutes()).padStart(2, "0");
  return t("lock.locked_at", { time: `${hh}:${mm}` });
}

function getSelectedProfile(profiles: UserProfileItem[]): UserProfileItem | null {
  const selectedId =
    state.lock.selectedProfileId ||
    state.lock.profileId ||
    profiles[0]?.id ||
    null;
  return profiles.find((p) => p.id === selectedId) ?? profiles[0] ?? null;
}

export function getActiveLockoutRemainingSecs(_profile: UserProfileItem | null): number {
  const now = Date.now();
  const stateUntil = state.lock.lockoutUntil ?? 0;
  if (stateUntil <= 0) return 0;
  const remainingMs = stateUntil - now;
  if (remainingMs <= 0) {
    state.lock.lockoutUntil = null;
    return 0;
  }
  return Math.max(1, Math.ceil(remainingMs / 1000));
}

function stopSoonTick(): void {
  if (soonTickTimer !== null) {
    window.clearInterval(soonTickTimer);
    soonTickTimer = null;
  }
}

export function resetLockScreenRuntime(): void {
  stopUnlockLockoutTicker(LOCK_PANEL_PREFIX);
  stopSoonTick();
  resetUnlockShake(LOCK_PANEL_PREFIX);
  successPlaying = false;
  lastBioStatusRefreshAt = 0;
  const host = typeof document !== "undefined" ? document.getElementById("region-lock") : null;
  host?.classList.remove("is-leaving", "lock-screen--enter");
  host?.style.removeProperty("--unlock-leave-delay");
}

function applyUnlockFailure(res: {
  error: string;
  cancelled?: boolean;
  retryAfterSeconds?: number;
  lockoutUntil?: number;
}): void {
  state.lock.unlocking = false;
  if (res.cancelled) {
    state.lock.error = "";
    return;
  }
  const retrySecs = res.retryAfterSeconds ?? parseLockoutSecondsFromError(res.error);
  if (res.lockoutUntil && res.lockoutUntil > Date.now()) {
    state.lock.lockoutUntil = res.lockoutUntil;
  } else if (retrySecs > 0) {
    state.lock.lockoutUntil = Date.now() + retrySecs * 1000;
  }
  state.lock.error = res.error;
}

async function runBiometricUnlock(profileId: string): Promise<void> {
  if (!activeCallbacks || !isAppLocked() || state.lock.unlocking) return;
  const profiles = state.knowledge.profile?.profiles ?? [];
  const activeProf = getSelectedProfile(profiles);
  if (getActiveLockoutRemainingSecs(activeProf) > 0) return;

  state.lock.biometricOfferedThisLock = true;
  state.lock.unlocking = true;
  state.lock.error = "";
  renderLockScreen();

  const res = await activeCallbacks.onUnlockSubmit({
    profileId,
    mode: "keychain",
  });
  if (!res.ok) {
    applyUnlockFailure(res);
    renderLockScreen();
    (document.getElementById("lock-pin-input") as HTMLInputElement | null)?.focus();
  }
}

/**
 * Plays the shared unlock success transition on the lock screen (check, then the lock screen fades and scales
 * out). Called by the unlock flow right before `exitLockedState`; instant under reduced motion.
 */
export async function playLockScreenUnlockSuccess(pending = 0): Promise<void> {
  if (typeof document === "undefined") return;
  const host = document.getElementById("region-lock");
  if (!host || host.classList.contains("hidden") || !document.getElementById(`${LOCK_PANEL_PREFIX}-panel`)) return;
  successPlaying = true;
  try {
    // v0.45: check, disc dissolve (outer rings first), then the lock layer fades onto the app's dot grid.
    await playUnlockSuccess(LOCK_PANEL_PREFIX, host, { pending });
  } finally {
    successPlaying = false;
  }
}

function lockProfileIds(): string[] {
  return (state.knowledge.profile?.profiles ?? []).map((p) => p.id);
}

/**
 * Re-reads Touch ID / Windows Hello status for every profile on the lock screen. The cached status can be stale
 * after sleep or an OS screen lock (biometrics briefly unavailable, Hello "device busy"). Never prunes.
 */
export function refreshLockScreenDeviceAuth(): Promise<boolean> {
  if (bioStatusRefresh) return bioStatusRefresh;
  lastBioStatusRefreshAt = Date.now();
  bioStatusRefresh = refreshDeviceAuth(lockProfileIds(), { prune: false })
    .catch(() => false)
    .then((changed) => {
      bioStatusRefresh = null;
      lastBioStatusRefreshAt = Date.now();
      if (changed && isAppLocked() && !successPlaying) renderLockScreen();
      return changed;
    });
  return bioStatusRefresh;
}

function selectedProfileBioReady(): boolean {
  const prof = getSelectedProfile(state.knowledge.profile?.profiles ?? []);
  return Boolean(prof?.id && deviceAuthAvailable() && deviceUnlockReady(prof.id));
}

/**
 * D5 (v0.39): offer Touch ID / Windows Hello once per lock when the user comes back: window focus, or the first
 * key, click or mouse movement on the lock screen (an inactivity lock keeps the window focused, so `focus` alone
 * never fires). Never right after a manual lock, never while unfocused, startup waits for a real input event.
 */
export function maybeAutoPromptBiometric(trigger: BiometricTrigger, allowRefresh = true): void {
  if (allowRefresh && bioStatusRefresh && isAppLocked() && !selectedProfileBioReady()) {
    // A status read for this lock is still running (lock just started): decide once it lands.
    void bioStatusRefresh.then(() => maybeAutoPromptBiometric(trigger, false));
    return;
  }
  const profiles = state.knowledge.profile?.profiles ?? [];
  const activeProf = getSelectedProfile(profiles);
  const decision = biometricPromptDecision({
    trigger,
    locked: isAppLocked(),
    offeredThisLock: state.lock.biometricOfferedThisLock,
    unlocking: state.lock.unlocking || successPlaying,
    guestSession: state.lock.guestSession,
    visible: typeof document === "undefined" || document.visibilityState === "visible",
    focused: typeof document === "undefined" || typeof document.hasFocus !== "function" || document.hasFocus(),
    reason: state.lock.reason,
    lockedAtMs: state.lock.lockedAt,
    nowMs: Date.now(),
    lockedOut: getActiveLockoutRemainingSecs(activeProf) > 0,
    deviceReady: selectedProfileBioReady(),
    statusFresh: !allowRefresh || Date.now() - lastBioStatusRefreshAt < BIO_STATUS_FRESH_MS,
  });
  if (decision === "refresh") {
    void refreshLockScreenDeviceAuth().then(() => maybeAutoPromptBiometric(trigger, false));
    return;
  }
  if (decision !== "prompt" || !activeProf?.id) return;
  state.lock.biometricOfferedThisLock = true;
  void runBiometricUnlock(activeProf.id);
}

function lockHostVisible(): HTMLElement | null {
  const host = document.getElementById("region-lock");
  return host && !host.classList.contains("hidden") ? host : null;
}

function ensureGlobalListeners(): void {
  if (globalListenersBound || typeof window === "undefined") return;
  globalListenersBound = true;

  window.addEventListener("focus", () => {
    maybeAutoPromptBiometric("focus");
  });
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") maybeAutoPromptBiometric("focus");
  });

  // "The user is back" on the lock screen: first key (not a PIN digit), click or real mouse movement.
  const onLockInput = (ev: Event) => {
    if (!isAppLocked() || state.lock.biometricOfferedThisLock || !lockHostVisible()) return;
    const tgt = ev.target as HTMLElement | null;
    const kev = ev as KeyboardEvent;
    const pev = ev as PointerEvent;
    const trigger = lockInteractionTrigger({
      type: ev.type,
      key: kev.key,
      movementX: pev.movementX,
      movementY: pev.movementY,
      onOwnControl: Boolean(
        tgt?.closest?.("#lock-bio-btn, [data-unlock-select-profile], .lock-link")
      ),
    });
    if (trigger) maybeAutoPromptBiometric(trigger);
  };
  document.addEventListener("keydown", onLockInput, { capture: true });
  document.addEventListener("pointerdown", onLockInput, { capture: true });
  document.addEventListener("pointermove", onLockInput, { capture: true, passive: true });

  document.addEventListener("focusin", (e) => {
    if (!isAppLocked()) return;
    const host = lockHostVisible();
    if (!host) return;
    const target = e.target as Node | null;
    if (target && !host.contains(target)) {
      const pin = document.getElementById("lock-pin-input") as HTMLElement | null;
      if (pin && !(pin as HTMLInputElement).disabled) {
        pin.focus();
      } else {
        const firstFocusable = host.querySelector<HTMLElement>(
          "button:not([disabled]), input:not([disabled])"
        );
        firstFocusable?.focus();
      }
    }
  });

  const dismissWarningOnInput = (ev: Event) => {
    if (isAppLocked() || state.lock.warningUntil === null) return;
    const tgt = ev.target as HTMLElement | null;
    if (
      tgt?.closest?.("#lock-soon-now-btn") ||
      tgt?.closest?.("#lock-soon-stay-btn")
    ) {
      return;
    }
    activeCallbacks?.onStayUnlocked?.();
  };
  document.addEventListener("keydown", dismissWarningOnInput, { capture: true });
  document.addEventListener("pointerdown", dismissWarningOnInput, { capture: true });
}

function collectFocusables(root: HTMLElement): HTMLElement[] {
  return Array.from(
    root.querySelectorAll<HTMLElement>(
      'input:not([disabled]), button:not([disabled]), [tabindex]:not([tabindex="-1"]):not([disabled])'
    )
  ).filter((el) => el.offsetParent !== null || el === document.activeElement);
}

export function renderLockScreen(): void {
  ensureGlobalListeners();
  const host = document.getElementById("region-lock");
  if (!host) return;

  if (!isAppLocked()) {
    resetLockScreenRuntime();
    host.classList.add("hidden");
    host.classList.remove("lock-screen");
    host.removeAttribute("role");
    host.removeAttribute("aria-modal");
    host.removeAttribute("aria-labelledby");
    host.innerHTML = "";
    return;
  }
  // The success transition owns the DOM until `exitLockedState` hides the host.
  if (successPlaying) return;
  // v0.45: while the unlock streams, the progress block is patched in place (no re-render: focus, canvas and the
  // cross-fade stay).
  if (state.lock.unlocking && document.querySelector(`#${LOCK_PANEL_PREFIX}-panel.is-progress`)) {
    syncUnlockProgress(LOCK_PANEL_PREFIX, state.unlockSteps, state.postUnlockLabel);
    return;
  }

  const firstPaint = host.classList.contains("hidden") || !document.getElementById(`${LOCK_PANEL_PREFIX}-panel`);
  if (firstPaint) {
    // Synchronous re-renders in the same frame (lock entry renders every region) keep the enter animation.
    panelEnterPending = true;
    if (typeof window.requestAnimationFrame === "function") {
      window.requestAnimationFrame(() => {
        panelEnterPending = false;
      });
    } else {
      panelEnterPending = false;
    }
  }
  host.classList.remove("hidden", "is-leaving");
  host.classList.add("lock-screen");
  // The host persists across re-renders, so its fade-in keeps running; display:none on exit restarts it next time.
  if (firstPaint) host.classList.add("lock-screen--enter");
  host.setAttribute("role", "dialog");
  host.setAttribute("aria-modal", "true");
  host.setAttribute("aria-labelledby", "lock-title");

  const profiles = state.knowledge.profile?.profiles ?? [];
  const activeProf = getSelectedProfile(profiles);
  const reasonText = formatLockReasonLabel(
    state.lock.reason,
    state.lockSettings.autolock_minutes
  );
  const timeText = formatLockTime(state.lock.lockedAt);
  const lockoutSecs = getActiveLockoutRemainingSecs(activeProf);
  const errText = lockoutSecs > 0 ? "" : state.lock.error.trim();
  const bioReady = Boolean(
    deviceAuthAvailable() && activeProf?.id && deviceUnlockReady(activeProf.id)
  );

  const activeBeforeId = (document.activeElement as HTMLElement | null)?.id || "";
  const prevPinVal =
    activeBeforeId === "lock-pin-input" && !errText && !state.lock.unlocking
      ? (document.getElementById("lock-pin-input") as HTMLInputElement | null)?.value ?? ""
      : "";

  const panelHtml = renderUnlockPanelHtml({
    prefix: LOCK_PANEL_PREFIX,
    variant: "screen",
    profiles: profiles.map(toUnlockPanelProfile),
    selectedId: activeProf?.id ?? null,
    fallbackName: t("lock.dialog_label"),
    subtitle: reasonText,
    busy: state.lock.unlocking,
    busyLabel: state.profileUnlockLabel || t("lock.unlocking"),
    error: errText,
    shake: consumeUnlockShake(LOCK_PANEL_PREFIX, Boolean(errText)),
    lockoutSecs,
    bioReady,
    bioLabel: deviceUnlockLabel(),
    pinValue: prevPinVal,
    enter: firstPaint || panelEnterPending,
    showSwitch: true,
    progress: state.unlockSteps.length > 0 ? state.unlockSteps : createUnlockProgressSteps(),
  });

  host.innerHTML = `
    <section class="lock-screen-card" id="lock-card">
      <div class="lock-brand-row">
        <span class="lock-wordmark" aria-label="Satz">
          <canvas id="lock-wordmark-canvas" aria-hidden="true"></canvas>
        </span>
        ${timeText ? `<span class="lock-time" id="lock-time">${escapeHtml(timeText)}</span>` : ""}
      </div>
      ${panelHtml}
      ${
        state.lock.reason === "startup"
          ? `<div class="lock-startup-links" id="lock-startup-links">
              <button id="lock-guest-btn" type="button" class="lock-link" ${state.lock.unlocking ? "disabled" : ""}>${escapeHtml(t("lock.guest_btn"))}</button>
              <button id="lock-startup-create-btn" type="button" class="lock-link" ${state.lock.unlocking ? "disabled" : ""}>${escapeHtml(t("lock.create_profile_btn"))}</button>
              <button id="lock-startup-import-btn" type="button" class="lock-link" ${state.lock.unlocking ? "disabled" : ""}>${escapeHtml(t("lock.import_profile_btn"))}</button>
            </div>`
          : ""
      }
    </section>
  `;

  paintLockScreenWordmark();
  host.style.removeProperty("--unlock-leave-delay");
  syncUnlockProgress(LOCK_PANEL_PREFIX, state.unlockSteps, state.postUnlockLabel);
  syncUnlockLockoutTicker(
    LOCK_PANEL_PREFIX,
    lockoutSecs > 0 ? state.lock.lockoutUntil : null,
    () => {
      if (!isAppLocked()) return;
      state.lock.lockoutUntil = null;
      if (state.lock.error.toLowerCase().includes("retry in") || state.lock.error.toLowerCase().includes("try again")) {
        state.lock.error = "";
      }
      renderLockScreen();
    }
  );

  host.onkeydown = (e: KeyboardEvent) => {
    if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      return;
    }
    if (e.key === "Tab") {
      const focusables = collectFocusables(host);
      if (focusables.length === 0) {
        e.preventDefault();
        return;
      }
      const first = focusables[0];
      const last = focusables[focusables.length - 1];
      const active = document.activeElement as HTMLElement | null;
      if (e.shiftKey) {
        if (!active || active === first || !host.contains(active)) {
          e.preventDefault();
          last.focus();
        }
      } else if (!active || active === last || !host.contains(active)) {
        e.preventDefault();
        first.focus();
      }
    }
  };

  const submitPin = async (pinVal: string) => {
    if (!activeCallbacks || state.lock.unlocking || !activeProf?.id) return;
    if (getActiveLockoutRemainingSecs(activeProf) > 0) return;
    state.lock.unlocking = true;
    state.lock.error = "";
    renderLockScreen();
    const res = await activeCallbacks.onUnlockSubmit({
      profileId: activeProf.id,
      pin: pinVal,
      mode: "unlock",
    });
    if (!res.ok) {
      applyUnlockFailure(res);
      renderLockScreen();
      (document.getElementById("lock-pin-input") as HTMLInputElement | null)?.focus();
    }
  };

  bindUnlockPanel(host, LOCK_PANEL_PREFIX, {
    isBlocked: () => state.lock.unlocking || successPlaying || getActiveLockoutRemainingSecs(activeProf) > 0,
    onSubmitPin: (pin) => {
      void submitPin(pin);
    },
    onBiometric: () => {
      if (activeProf?.id) void runBiometricUnlock(activeProf.id);
    },
    onSelectProfile: (pid) => {
      state.lock.selectedProfileId = pid;
      state.lock.error = "";
      state.lock.lockoutUntil = null;
      const nextProf = profiles.find((p) => p.id === pid) ?? null;
      const rem = Number(nextProf?.retry_after_seconds ?? 0);
      if (rem > 0) {
        state.lock.lockoutUntil = Date.now() + rem * 1000;
      }
      state.lock.biometricOfferedThisLock = false;
      stopUnlockLockoutTicker(LOCK_PANEL_PREFIX);
      activeCallbacks?.onAfterStateChange();
      (document.getElementById("lock-pin-input") as HTMLInputElement | null)?.focus();
    },
  });

  host.querySelector("#lock-guest-btn")?.addEventListener("click", () => {
    if (state.lock.unlocking) return;
    activeCallbacks?.onStartupGuest?.();
  });

  host.querySelector("#lock-startup-create-btn")?.addEventListener("click", () => {
    if (state.lock.unlocking) return;
    activeCallbacks?.onStartupCreateProfile?.();
  });

  host.querySelector("#lock-startup-import-btn")?.addEventListener("click", () => {
    if (state.lock.unlocking) return;
    activeCallbacks?.onStartupImportProfile?.();
  });

  const pinInput = host.querySelector("#lock-pin-input") as HTMLInputElement | null;
  if (!state.lock.unlocking && lockoutSecs <= 0 && pinInput) {
    const active = document.activeElement as HTMLElement | null;
    if (!active || !host.contains(active) || active === document.body) {
      pinInput.focus();
    }
  }
}

export function renderLockSoonBar(): void {
  ensureGlobalListeners();
  const host = document.getElementById("region-lock-soon");
  if (!host) return;

  const until = state.lock.warningUntil;
  const shouldShow = !isAppLocked() && typeof until === "number";
  const wasHidden = host.classList.contains("hidden");

  if (!shouldShow) {
    stopSoonTick();
    if (!wasHidden || host.innerHTML !== "") {
      host.classList.add("hidden");
      host.innerHTML = "";
      if (!wasHidden) {
        activeCallbacks?.onWarningVisibilityChange?.();
      }
    }
    return;
  }

  const remainingSecs = Math.max(0, Math.ceil((until - Date.now()) / 1000));
  host.classList.remove("hidden");
  host.innerHTML = `
    <div class="lock-soon-msg">
      <span class="lock-soon-dot" aria-hidden="true"></span>
      <span id="lock-soon-text">${escapeHtml(t("lock.soon_msg", { seconds: remainingSecs }))}</span>
    </div>
    <div class="lock-soon-acts">
      <button id="lock-soon-stay-btn" class="btn btn--s btn--secondary" type="button">${escapeHtml(t("lock.stay_unlocked"))}</button>
      <button id="lock-soon-now-btn" class="btn btn--s btn--primary" type="button">${escapeHtml(t("lock.lock_now_btn"))}</button>
    </div>
  `;

  host.querySelector("#lock-soon-stay-btn")?.addEventListener("click", () => {
    activeCallbacks?.onStayUnlocked?.();
  });
  host.querySelector("#lock-soon-now-btn")?.addEventListener("click", () => {
    activeCallbacks?.onLockNow?.();
  });

  if (soonTickTimer === null) {
    soonTickTimer = window.setInterval(() => {
      if (isAppLocked() || typeof state.lock.warningUntil !== "number") {
        renderLockSoonBar();
        return;
      }
      const nextSecs = Math.max(0, Math.ceil((state.lock.warningUntil - Date.now()) / 1000));
      const textEl = document.getElementById("lock-soon-text");
      if (textEl) {
        textEl.textContent = t("lock.soon_msg", { seconds: nextSecs });
      }
    }, 500);
  }

  if (wasHidden) {
    activeCallbacks?.onWarningVisibilityChange?.();
  }
}
