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
let platformStatus: DeviceAuthStatus = { available: false, kind: "none", enrolled: false, reason: "unknown" };

function hasTauri(): boolean {
  return typeof window !== "undefined" && Boolean((window as unknown as { __TAURI_INTERNALS__?: unknown }).__TAURI_INTERNALS__);
}

async function fetchStatus(profileId: string): Promise<DeviceAuthStatus> {
  if (!hasTauri()) return { available: false, kind: "none", enrolled: false, reason: "no_tauri" };
  try {
    const res = await invoke<DeviceAuthStatus | null>("device_auth_status", { profileId: profileId || null });
    // A missing or malformed reply (older host, mocked shell) must read as "not available", never throw.
    if (!res || typeof res !== "object") return { available: false, kind: "none", enrolled: false, reason: "status_error" };
    return {
      available: Boolean(res.available),
      kind: res.kind ?? "none",
      enrolled: Boolean(res.enrolled),
      reason: String(res.reason ?? ""),
    };
  } catch {
    return { available: false, kind: "none", enrolled: false, reason: "status_error" };
  }
}

/** Refreshes availability + per-profile enrollment. Returns true when anything changed (caller re-renders). */
export async function refreshDeviceAuth(profileIds: string[]): Promise<boolean> {
  let changed = false;
  const ids = Array.from(new Set(profileIds.map((p) => p.trim()).filter(Boolean)));
  const base = await fetchStatus("");
  if (base.available !== platformStatus.available || base.kind !== platformStatus.kind) changed = true;
  platformStatus = base;
  const results = await Promise.all(ids.map((pid) => fetchStatus(pid)));
  ids.forEach((pid, idx) => {
    const prev = statusByProfile[pid];
    const next = results[idx];
    if (!prev || prev.enrolled !== next.enrolled || prev.available !== next.available || prev.kind !== next.kind) changed = true;
    statusByProfile[pid] = next;
  });
  for (const pid of Object.keys(statusByProfile)) {
    if (!ids.includes(pid)) {
      delete statusByProfile[pid];
      changed = true;
    }
  }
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
    statusByProfile[profileId] = st;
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
  if (statusByProfile[profileId]) statusByProfile[profileId] = { ...statusByProfile[profileId], enrolled: false };
}
