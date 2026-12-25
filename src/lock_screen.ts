import { drawWordmark, fontsReady } from "./design-system/brand";
import {
  deviceAuthAvailable,
  deviceUnlockLabel,
  deviceUnlockReady,
} from "./device_unlock";
import { t, tCount } from "./i18n";
import {
  escapeHtml,
  getResolvedTheme,
  IS_MAC,
  isAppLocked,
  state,
} from "./state";
import type { LockReason, UserProfileItem } from "./types";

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

let globalListenersBound = false;
let lockoutTickTimer: number | null = null;
let soonTickTimer: number | null = null;
let shakeSeqShown = 0;
let currentShakeSeq = 0;
let activeCallbacks: LockScreenCallbacks | null = null;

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
  currentShakeSeq += 1;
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

function formatMmSs(totalSecs: number): string {
  const clamped = Math.max(0, Math.ceil(totalSecs));
  const m = Math.floor(clamped / 60);
  const s = clamped % 60;
  return `${m}:${String(s).padStart(2, "0")}`;
}

function parseLockoutSecondsFromError(err: string): number {
  const m = err.match(/(?:retry|try\s+again)\s+in\s+(\d+)\s*s?/i);
  if (!m) return 0;
  const n = Number(m[1]);
  return Number.isFinite(n) && n > 0 ? Math.ceil(n) : 0;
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

function stopLockoutCountdown(): void {
  if (lockoutTickTimer !== null) {
    window.clearInterval(lockoutTickTimer);
    lockoutTickTimer = null;
  }
}

function ensureLockoutCountdown(): void {
  const profiles = state.knowledge.profile?.profiles ?? [];
  const activeProf = getSelectedProfile(profiles);
  if (!isAppLocked() || getActiveLockoutRemainingSecs(activeProf) <= 0) {
    stopLockoutCountdown();
    return;
  }
  if (lockoutTickTimer !== null) return;
  lockoutTickTimer = window.setInterval(() => {
    const curProfiles = state.knowledge.profile?.profiles ?? [];
    const curProf = getSelectedProfile(curProfiles);
    const rem = getActiveLockoutRemainingSecs(curProf);
    const fbEl = document.getElementById("lock-feedback");
    if (!isAppLocked() || rem <= 0) {
      stopLockoutCountdown();
      if (isAppLocked()) {
        state.lock.lockoutUntil = null;
        if (state.lock.error.toLowerCase().includes("retry in")) {
          state.lock.error = "";
        }
        renderLockScreen();
      }
      return;
    }
    if (fbEl) {
      fbEl.className = "lock-feedback is-lockout";
      fbEl.textContent = t("lock.lockout_countdown", { time: formatMmSs(rem) });
    }
  }, 500);
}

function stopSoonTick(): void {
  if (soonTickTimer !== null) {
    window.clearInterval(soonTickTimer);
    soonTickTimer = null;
  }
}

export function resetLockScreenRuntime(): void {
  stopLockoutCountdown();
  stopSoonTick();
  shakeSeqShown = 0;
  currentShakeSeq = 0;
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
    state.lock.unlocking = false;
    if (res.cancelled) {
      state.lock.error = "";
    } else {
      const retrySecs =
        res.retryAfterSeconds ?? parseLockoutSecondsFromError(res.error);
      if (res.lockoutUntil && res.lockoutUntil > Date.now()) {
        state.lock.lockoutUntil = res.lockoutUntil;
      } else if (retrySecs > 0) {
        state.lock.lockoutUntil = Date.now() + retrySecs * 1000;
      }
      state.lock.error = res.error;
    }
    renderLockScreen();
    (document.getElementById("lock-pin-input") as HTMLInputElement | null)?.focus();
  }
}

export function maybeAutoPromptBiometric(trigger: "focus" | "interaction"): void {
  if (!isAppLocked()) return;
  if (state.lock.biometricOfferedThisLock) return;
  if (state.lock.unlocking || state.lock.guestSession) return;
  if (typeof document !== "undefined" && document.visibilityState !== "visible") return;
  if (typeof document !== "undefined" && typeof document.hasFocus === "function" && !document.hasFocus()) {
    return;
  }
  if (state.lock.reason === "startup" && trigger !== "interaction") {
    return;
  }
  if (!deviceAuthAvailable()) return;
  const profiles = state.knowledge.profile?.profiles ?? [];
  const activeProf = getSelectedProfile(profiles);
  if (!activeProf?.id || !deviceUnlockReady(activeProf.id)) return;
  if (getActiveLockoutRemainingSecs(activeProf) > 0) return;

  state.lock.biometricOfferedThisLock = true;
  void runBiometricUnlock(activeProf.id);
}

function ensureGlobalListeners(): void {
  if (globalListenersBound || typeof window === "undefined") return;
  globalListenersBound = true;

  window.addEventListener("focus", () => {
    maybeAutoPromptBiometric("focus");
  });

  document.addEventListener("focusin", (e) => {
    if (!isAppLocked()) return;
    const host = document.getElementById("region-lock");
    if (!host || host.classList.contains("hidden")) return;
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

  host.classList.remove("hidden");
  host.classList.add("lock-screen");
  host.setAttribute("role", "dialog");
  host.setAttribute("aria-modal", "true");
  host.setAttribute("aria-labelledby", "lock-title");

  const profiles = state.knowledge.profile?.profiles ?? [];
  const activeProf = getSelectedProfile(profiles);
  const displayName = activeProf?.name || t("lock.dialog_label");
  const initial = displayName.trim().charAt(0).toUpperCase() || "S";
  const reasonText = formatLockReasonLabel(
    state.lock.reason,
    state.lockSettings.autolock_minutes
  );
  const timeText = formatLockTime(state.lock.lockedAt);
  const lockoutSecs = getActiveLockoutRemainingSecs(activeProf);
  const isLockedOut = lockoutSecs > 0;
  const bioReady = Boolean(
    deviceAuthAvailable() && activeProf?.id && deviceUnlockReady(activeProf.id)
  );
  const bioLabel = deviceUnlockLabel();
  const errText = state.lock.error.trim();
  const shouldShake = Boolean(
    !isLockedOut && errText && currentShakeSeq > shakeSeqShown
  );
  if (shouldShake) {
    shakeSeqShown = currentShakeSeq;
  }

  const disabledAttr = state.lock.unlocking || isLockedOut ? "disabled" : "";
  const feedbackClass = isLockedOut
    ? "lock-feedback is-lockout"
    : errText
      ? "lock-feedback is-error"
      : "lock-feedback";
  const feedbackText = isLockedOut
    ? t("lock.lockout_countdown", { time: formatMmSs(lockoutSecs) })
    : errText ||
      (bioReady
        ? t("lock.hint_bio", { method: bioLabel })
        : t("lock.hint_pin"));

  const switchListHtml =
    profiles.length > 1
      ? `<div class="lock-switch-section">
          <div class="lock-switch-head">
            <span>${escapeHtml(t("lock.switch_head"))}</span>
            <span>${escapeHtml(tCount("lock.profile_count", profiles.length))}</span>
          </div>
          <div class="lock-switch-list" role="list">
            ${profiles
              .map((p) => {
                const isSel = p.id === (activeProf?.id ?? "");
                const pInit = p.name.trim().charAt(0).toUpperCase() || "S";
                return `<button
                  class="lock-switch-item"
                  type="button"
                  data-lock-select-profile="${escapeHtml(p.id)}"
                  aria-current="${isSel ? "true" : "false"}"
                >
                  <span class="lock-switch-badge" aria-hidden="true">${escapeHtml(pInit)}</span>
                  <span>${escapeHtml(p.name)}</span>
                </button>`;
              })
              .join("")}
          </div>
        </div>`
      : "";

  const bioButtonHtml = bioReady
    ? `<button
        id="lock-bio-btn"
        class="btn btn--primary"
        type="button"
        ${disabledAttr}
      >${escapeHtml(t("lock.bio_unlock_btn", { method: bioLabel }))}</button>`
    : "";

  const activeBeforeId = (document.activeElement as HTMLElement | null)?.id || "";
  const prevPinVal =
    activeBeforeId === "lock-pin-input" && !errText && !state.lock.unlocking
      ? (document.getElementById("lock-pin-input") as HTMLInputElement | null)?.value ?? ""
      : "";

  host.innerHTML = `
    <section class="lock-screen-card" id="lock-card">
      <div class="lock-brand-row">
        <span class="lock-wordmark" aria-label="Satz">
          <canvas id="lock-wordmark-canvas" aria-hidden="true"></canvas>
        </span>
        ${timeText ? `<span class="lock-time" id="lock-time">${escapeHtml(timeText)}</span>` : ""}
      </div>
      <div class="lock-profile-row">
        <div class="lock-avatar" id="lock-avatar" aria-hidden="true">${escapeHtml(initial)}</div>
        <div class="lock-profile-meta">
          <div class="lock-profile-name" id="lock-title">${escapeHtml(displayName)}</div>
          <div class="lock-reason" id="lock-reason" aria-live="polite">${escapeHtml(reasonText)}</div>
        </div>
      </div>
      <form id="lock-pin-form" class="lock-pin-group" novalidate>
        <label class="lock-pin-label" for="lock-pin-input">${escapeHtml(t("lock.pin_label"))}</label>
        <input
          id="lock-pin-input"
          class="lock-pin${errText && !isLockedOut ? " is-error" : ""}${shouldShake ? " shake" : ""}"
          type="password"
          inputmode="numeric"
          maxlength="6"
          autocomplete="current-password"
          placeholder="${escapeHtml(t("lock.pin_placeholder"))}"
          aria-label="${escapeHtml(t("lock.pin_label"))}"
          value="${escapeHtml(prevPinVal)}"
          ${disabledAttr}
        />
        <div class="${feedbackClass}" id="lock-feedback" aria-live="polite">
          ${escapeHtml(feedbackText)}
        </div>
        <div class="lock-actions">
          ${bioButtonHtml}
          <button
            id="lock-unlock-btn"
            class="btn ${bioReady ? "btn--ghost" : "btn--primary"}"
            type="submit"
            ${disabledAttr}
          >
            ${escapeHtml(state.lock.unlocking ? t("lock.unlocking") : t("lock.unlock_btn"))}
          </button>
        </div>
      </form>
      ${switchListHtml}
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
  ensureLockoutCountdown();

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
      return;
    }
    if (
      !["Shift", "Control", "Alt", "Meta", "CapsLock"].includes(e.key) &&
      !/^\d$/.test(e.key)
    ) {
      maybeAutoPromptBiometric("interaction");
    }
  };

  host.onpointerdown = (e: PointerEvent) => {
    const tgt = e.target as HTMLElement | null;
    if (
      tgt?.closest("#lock-bio-btn") ||
      tgt?.closest("[data-lock-select-profile]") ||
      tgt?.closest(".lock-link")
    ) {
      return;
    }
    maybeAutoPromptBiometric("interaction");
  };

  host.querySelectorAll<HTMLButtonElement>("[data-lock-select-profile]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const pid = btn.dataset.lockSelectProfile || null;
      if (!pid || state.lock.unlocking) return;
      state.lock.selectedProfileId = pid;
      state.lock.error = "";
      state.lock.lockoutUntil = null;
      const nextProf = profiles.find((p) => p.id === pid) ?? null;
      const rem = Number(nextProf?.retry_after_seconds ?? 0);
      if (rem > 0) {
        state.lock.lockoutUntil = Date.now() + rem * 1000;
      }
      state.lock.biometricOfferedThisLock = false;
      activeCallbacks?.onAfterStateChange();
      (document.getElementById("lock-pin-input") as HTMLInputElement | null)?.focus();
    });
  });

  host.querySelector("#lock-bio-btn")?.addEventListener("click", () => {
    if (activeProf?.id) {
      void runBiometricUnlock(activeProf.id);
    }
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
  const submitUnlock = async () => {
    if (!activeCallbacks || state.lock.unlocking || !activeProf?.id) return;
    if (getActiveLockoutRemainingSecs(activeProf) > 0) return;
    const pinVal = (pinInput?.value ?? "").trim();
    if (!/^\d{6}$/.test(pinVal)) {
      bumpLockPinShake();
      state.lock.error = t("lock.pin_incomplete");
      renderLockScreen();
      (document.getElementById("lock-pin-input") as HTMLInputElement | null)?.focus();
      return;
    }
    state.lock.unlocking = true;
    state.lock.error = "";
    renderLockScreen();
    const res = await activeCallbacks.onUnlockSubmit({
      profileId: activeProf.id,
      pin: pinVal,
      mode: "unlock",
    });
    if (!res.ok) {
      state.lock.unlocking = false;
      const retrySecs =
        res.retryAfterSeconds ??
        parseLockoutSecondsFromError(res.error) ??
        0;
      if (res.lockoutUntil && res.lockoutUntil > Date.now()) {
        state.lock.lockoutUntil = res.lockoutUntil;
      } else if (retrySecs > 0) {
        state.lock.lockoutUntil = Date.now() + retrySecs * 1000;
      }
      if (state.lock.lockoutUntil === null) {
        bumpLockPinShake();
      }
      state.lock.error = res.error;
      renderLockScreen();
      (document.getElementById("lock-pin-input") as HTMLInputElement | null)?.focus();
    }
  };

  host.querySelector("#lock-pin-form")?.addEventListener("submit", (e) => {
    e.preventDefault();
    void submitUnlock();
  });

  pinInput?.addEventListener("input", () => {
    const cleaned = pinInput.value.replace(/\D/g, "").slice(0, 6);
    if (pinInput.value !== cleaned) {
      pinInput.value = cleaned;
    }
    if (cleaned.length === 6) {
      void submitUnlock();
    }
  });

  if (!state.lock.unlocking && !isLockedOut && pinInput) {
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
