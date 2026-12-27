// v0.23 Device unlock: Touch ID (macOS) and Windows Hello (Windows) for Satz profiles.
//
// The Rust host (`src-tauri/src/device_auth.rs`) owns the stored secret and only releases it after a real OS
// user-verification prompt. This module caches per-profile status for rendering and wraps the Tauri commands.
// It deliberately has no dependency on `api.ts` so `api.ts` can import it.
import { invoke } from "@tauri-apps/api/core";
import { t } from "./i18n";

export type DeviceAuthKind = "touch_id" | "device_password" | "windows_hello" | "none";

export interface DeviceAuthStatus {
  available: boolean;
  kind: DeviceAuthKind;
  enrolled: boolean;
  reason: string;
}

const statusByProfile: Record<string, DeviceAuthStatus> = {};
// Monotonic write order per profile: a status fetch that started before a newer write (enroll, removal or a later
// fetch) never overwrites it. Concurrent refreshes from onboarding, the lock screen and Settings used to race.
const statusSeqByProfile: Record<string, number> = {};
let statusSeq = 0;
let platformStatus: DeviceAuthStatus = { available: false, kind: "none", enrolled: false, reason: "unknown" };

function hasTauri(): boolean {
  return typeof window !== "undefined" && Boolean((window as unknown as { __TAURI_INTERNALS__?: unknown }).__TAURI_INTERNALS__);
}

function normalizeStatus(res: Partial<DeviceAuthStatus> | null | undefined): DeviceAuthStatus {
  // A missing or malformed reply (older host, mocked shell) must read as "not available", never throw.
  if (!res || typeof res !== "object") return { available: false, kind: "none", enrolled: false, reason: "status_error" };
  return {
    available: Boolean(res.available),
    kind: res.kind ?? "none",
    enrolled: Boolean(res.enrolled),
    reason: String(res.reason ?? ""),
  };
}

async function fetchStatus(profileId: string): Promise<DeviceAuthStatus> {
  if (!hasTauri()) return { available: false, kind: "none", enrolled: false, reason: "no_tauri" };
  try {
    const res = await invoke<DeviceAuthStatus | null>("device_auth_status", { profileId: profileId || null });
    return normalizeStatus(res);
  } catch {
    return { available: false, kind: "none", enrolled: false, reason: "status_error" };
  }
}

function sameStatus(a: DeviceAuthStatus | undefined, b: DeviceAuthStatus | undefined): boolean {
  if (!a || !b) return a === b;
  return a.enrolled === b.enrolled && a.available === b.available && a.kind === b.kind;
}

/**
 * Pure merge used by `refreshDeviceAuth` (exported for `scripts/unlock_panel_check.mjs`). `updates` are fresh
 * per-profile results; `pruneTo` is the complete list of known profile ids, or null to keep every cached entry.
 * Pruning is only safe with the full profile list: a platform-only or single-profile check must never drop other
 * profiles' enrollment, or the lock screen hides Touch ID / Windows Hello for them.
 */
export function mergeDeviceAuthStatuses(
  cache: Readonly<Record<string, DeviceAuthStatus>>,
  updates: ReadonlyArray<readonly [string, DeviceAuthStatus]>,
  pruneTo: readonly string[] | null
): { next: Record<string, DeviceAuthStatus>; changed: boolean } {
  const next: Record<string, DeviceAuthStatus> = { ...cache };
  let changed = false;
  for (const [pid, st] of updates) {
    if (!sameStatus(next[pid], st)) changed = true;
    next[pid] = st;
  }
  if (pruneTo) {
    const keep = new Set(pruneTo);
    for (const pid of Object.keys(next)) {
      if (!keep.has(pid)) {
        delete next[pid];
        changed = true;
      }
    }
  }
  return { next, changed };
}

function writeStatuses(updates: Array<readonly [string, DeviceAuthStatus]>, pruneTo: string[] | null): boolean {
  const { next, changed } = mergeDeviceAuthStatuses(statusByProfile, updates, pruneTo);
  for (const pid of Object.keys(statusByProfile)) {
    if (!(pid in next)) {
      delete statusByProfile[pid];
      delete statusSeqByProfile[pid];
    }
  }
  Object.assign(statusByProfile, next);
  return changed;
}

/** Platform availability only (Touch ID / Windows Hello present). Never touches per-profile enrollment. */
export async function refreshPlatformDeviceAuth(): Promise<boolean> {
  const base = await fetchStatus("");
  const changed = base.available !== platformStatus.available || base.kind !== platformStatus.kind;
  platformStatus = base;
  return changed;
}

export interface RefreshDeviceAuthOptions {
  /**
   * Drop cached entries for profiles not in `profileIds`. Pass true only with the complete, loaded profile list
   * (profile deleted). Default false: partial checks keep every other profile's status.
   */
  prune?: boolean;
}

/** Refreshes availability + enrollment for `profileIds`. Returns true when anything changed (caller re-renders). */
export async function refreshDeviceAuth(profileIds: string[], opts: RefreshDeviceAuthOptions = {}): Promise<boolean> {
  const ids = Array.from(new Set(profileIds.map((p) => p.trim()).filter(Boolean)));
  const startSeq: Record<string, number> = {};
  for (const pid of ids) startSeq[pid] = ++statusSeq;
  let changed = await refreshPlatformDeviceAuth();
  const results = await Promise.all(ids.map((pid) => fetchStatus(pid)));
  const updates: Array<readonly [string, DeviceAuthStatus]> = [];
  ids.forEach((pid, idx) => {
    if ((statusSeqByProfile[pid] ?? 0) > startSeq[pid]) return; // a newer write landed while this fetch ran
    statusSeqByProfile[pid] = startSeq[pid];
    updates.push([pid, results[idx]] as const);
  });
  if (writeStatuses(updates, opts.prune ? ids : null)) changed = true;
  return changed;
}

export function deviceAuthAvailable(): boolean {
  return platformStatus.available;
}

export function deviceAuthKind(): DeviceAuthKind {
  return platformStatus.kind;
}

/** True when the unlock button for this profile should be shown (hardware ready + this profile enrolled). */
export function deviceUnlockReady(profileId: string): boolean {
  const st = statusByProfile[(profileId || "").trim()];
  return Boolean(st && st.available && st.enrolled);
}

export function deviceUnlockEnrolled(profileId: string): boolean {
  return Boolean(statusByProfile[(profileId || "").trim()]?.enrolled);
}

/** Button label, e.g. "Touch ID" / "Windows Hello" / "Mac password". */
export function deviceUnlockLabel(): string {
  switch (platformStatus.kind) {
    case "touch_id":
      return t("device.method_touch_id");
    case "windows_hello":
      return t("device.method_windows_hello");
    case "device_password":
      return t("device.method_mac_password");
    default:
      return t("settings.quick_unlock");
  }
}

export function deviceAuthErrorMessage(code: string): string {
  const c = String(code || "");
  if (c.startsWith("device_auth_cancelled")) return t("device.err_cancelled");
  if (c.startsWith("device_auth_not_enrolled")) return t("device.err_not_enrolled");
  if (c.startsWith("device_auth_unavailable")) return t("device.err_unavailable");
  if (c.startsWith("device_auth_stale")) return t("device.err_stale_pin");
  if (c.startsWith("invalid_pin")) return t("device.err_invalid_pin");
  return t("device.err_failed");
}

/** OS prompt in the Rust host; resolves to the PIN only after successful verification. */
export async function devicePromptForPin(profileId: string): Promise<{ ok: true; pin: string } | { ok: false; code: string }> {
  if (!hasTauri()) return { ok: false, code: "device_auth_unavailable" };
  try {
    const pin = await invoke<string>("device_unlock", { profileId, reason: t("device.reason_unlock") });
    return { ok: true, pin };
  } catch (err) {
    return { ok: false, code: String(err ?? "") };
  }
}

/** Enrolls a profile (OS prompt first). Call only with a PIN that was just verified by a successful unlock. */
export async function deviceAuthEnroll(profileId: string, pin: string): Promise<{ ok: boolean; code?: string }> {
  if (!hasTauri()) return { ok: false, code: "device_auth_unavailable" };
  try {
    const st = await invoke<DeviceAuthStatus>("device_auth_enroll", { profileId, pin, reason: t("device.reason_enroll") });
    statusSeqByProfile[profileId] = ++statusSeq;
    statusByProfile[profileId] = { ...normalizeStatus(st), enrolled: true };
    return { ok: true };
  } catch (err) {
    return { ok: false, code: String(err ?? "") };
  }
}

export async function deviceAuthRemove(profileId: string): Promise<void> {
  if (!hasTauri() || !profileId) return;
  try {
    await invoke<boolean>("device_auth_remove", { profileId });
  } catch {
    /* removal is best-effort; status refresh reflects the truth */
  }
  statusSeqByProfile[profileId] = ++statusSeq;
  if (statusByProfile[profileId]) statusByProfile[profileId] = { ...statusByProfile[profileId], enrolled: false };
}
