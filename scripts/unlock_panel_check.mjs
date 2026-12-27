#!/usr/bin/env node
// v0.7.10: unit checks for the shared unlock panel and the Touch ID / Windows Hello status cache.
//   1. Device status cache: platform-only and single-profile refreshes never drop other profiles' enrollment
//      (the v0.7.9 lock screen regression), pruning only with the full list, and a stale in-flight fetch never
//      overwrites a newer enrollment.
//   2. Biometric auto-prompt policy (manual lock grace, startup waits for input, inactivity prompts on movement).
//   3. Lock input classification (PIN digits and synthetic zero-distance moves never prompt).
//   4. Pure panel helpers (PIN cleanup, lockout text, feedback precedence) and the rendered markup contract.
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { pathToFileURL } from "node:url";
import * as esbuild from "esbuild";

const ROOT = path.resolve(import.meta.dirname, "..");
const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "satz-unlock-panel-check-"));

// Fake Tauri host for `@tauri-apps/api/core` invoke(): per-profile enrollment, optional slow replies.
const host = { enrolled: new Set(["prof-a", "prof-b"]), delays: {}, calls: [] };
globalThis.window = globalThis.window ?? globalThis;
globalThis.window.__TAURI_INTERNALS__ = {
  transformCallback: () => 1,
  async invoke(cmd, args) {
    host.calls.push({ cmd, args });
    if (cmd === "device_auth_status") {
      const pid = args?.profileId || "";
      const d = host.delays[pid] ?? 0;
      const enrolled = Boolean(pid) && host.enrolled.has(pid);
      if (d) await new Promise((r) => setTimeout(r, d));
      return { available: true, kind: "touch_id", enrolled, reason: "" };
    }
    if (cmd === "device_auth_enroll") {
      host.enrolled.add(args.profileId);
      return { available: true, kind: "touch_id", enrolled: true, reason: "" };
    }
    return null;
  },
};

try {
  const entryCode = `
    export * from ${JSON.stringify(path.join(ROOT, "src/device_unlock.ts"))};
    export {
      MANUAL_LOCK_GRACE_MS,
      biometricPromptDecision,
      cleanPinInput,
      consumeUnlockShake,
      formatLockoutMmSs,
      isCompletePin,
      lockInteractionTrigger,
      parseLockoutSecondsFromError,
      renderUnlockPanelHtml,
      requestUnlockShake,
      unlockFeedback,
    } from ${JSON.stringify(path.join(ROOT, "src/unlock_panel.ts"))};
    export { profileInitial, renderProfileAvatar } from ${JSON.stringify(path.join(ROOT, "src/profile_avatar.ts"))};
  `;
  const bundleOut = path.join(tmpDir, "bundle.mjs");
  await esbuild.build({
    stdin: { contents: entryCode, resolveDir: ROOT, loader: "ts" },
    bundle: true,
    platform: "neutral",
    format: "esm",
    outfile: bundleOut,
    logLevel: "silent",
  });
  const m = await import(pathToFileURL(bundleOut).href);

  // ---------- 1. Device status cache ----------
  assert.equal(await m.refreshDeviceAuth(["prof-a", "prof-b"], { prune: true }), true);
  assert.ok(m.deviceUnlockReady("prof-a") && m.deviceUnlockReady("prof-b"), "both enrolled profiles ready");
  await m.refreshPlatformDeviceAuth(); // onboarding host registration (was refreshDeviceAuth([]))
  assert.ok(m.deviceUnlockReady("prof-a") && m.deviceUnlockReady("prof-b"), "platform-only refresh keeps enrollment");
  await m.refreshDeviceAuth([]); // default: no pruning
  assert.ok(m.deviceUnlockReady("prof-a"), "empty list without prune keeps enrollment");
  await m.refreshDeviceAuth(["prof-b"]); // onboarding record load for the unlocked profile
  assert.ok(m.deviceUnlockReady("prof-a"), "single-profile refresh keeps the other profile (v0.7.9 regression)");
  await m.refreshDeviceAuth(["prof-b"], { prune: true }); // full list after prof-a was deleted
  assert.equal(m.deviceUnlockReady("prof-a"), false, "explicit prune with the full list drops deleted profiles");

  // Stale in-flight fetch must not overwrite a newer enrollment.
  host.enrolled.delete("prof-c");
  host.delays["prof-c"] = 40;
  const slow = m.refreshDeviceAuth(["prof-c"]);
  await new Promise((r) => setTimeout(r, 5));
  assert.equal((await m.deviceAuthEnroll("prof-c", "123456")).ok, true);
  await slow;
  assert.ok(m.deviceUnlockReady("prof-c"), "enrollment written during a refresh survives the stale reply");
  delete host.delays["prof-c"];

  const merged = m.mergeDeviceAuthStatuses(
    { x: { available: true, kind: "touch_id", enrolled: true, reason: "" } },
    [["y", { available: true, kind: "touch_id", enrolled: false, reason: "" }]],
    null
  );
  assert.deepEqual(Object.keys(merged.next).sort(), ["x", "y"]);
  assert.equal(merged.changed, true);

  // ---------- 2. Auto-prompt policy ----------
  const now = 1_000_000;
  const base = {
    trigger: "move",
    locked: true,
    offeredThisLock: false,
    unlocking: false,
    guestSession: false,
    visible: true,
    focused: true,
    reason: "inactivity",
    lockedAtMs: now - 30 * 60 * 1000,
    nowMs: now,
    lockedOut: false,
    deviceReady: true,
    statusFresh: true,
  };
  const d = (over) => m.biometricPromptDecision({ ...base, ...over });
  assert.equal(d({}), "prompt", "inactivity lock: first mouse movement prompts");
  assert.equal(d({ trigger: "key" }), "prompt");
  assert.equal(d({ trigger: "focus", reason: "sleep" }), "prompt");
  assert.equal(d({ offeredThisLock: true }), "skip", "once per lock");
  assert.equal(d({ focused: false }), "skip", "never while unfocused");
  assert.equal(d({ visible: false }), "skip");
  assert.equal(d({ lockedOut: true }), "skip");
  assert.equal(d({ guestSession: true }), "skip");
  assert.equal(d({ unlocking: true }), "skip");
  assert.equal(d({ reason: "manual", lockedAtMs: now - 500, trigger: "key" }), "skip", "manual: grace window");
  assert.equal(d({ reason: "manual", lockedAtMs: now - 500, trigger: "focus" }), "skip");
  assert.equal(d({ reason: "manual", lockedAtMs: now - m.MANUAL_LOCK_GRACE_MS - 1, trigger: "move" }), "skip", "manual: drift never counts");
  assert.equal(d({ reason: "manual", lockedAtMs: now - m.MANUAL_LOCK_GRACE_MS - 1, trigger: "pointer" }), "prompt");
  assert.equal(d({ reason: "startup", trigger: "focus" }), "skip", "startup waits for input");
  assert.equal(d({ reason: "startup", trigger: "move" }), "prompt");
  assert.equal(d({ reason: "startup", trigger: "pointer" }), "prompt");
  assert.equal(d({ deviceReady: false, statusFresh: false }), "refresh", "stale status after sleep is re-read");
  assert.equal(d({ deviceReady: false, statusFresh: true }), "skip");

  // ---------- 3. Input classification ----------
  assert.equal(m.lockInteractionTrigger({ type: "keydown", key: "5" }), null, "PIN digits never prompt");
  assert.equal(m.lockInteractionTrigger({ type: "keydown", key: "Shift" }), null);
  assert.equal(m.lockInteractionTrigger({ type: "keydown", key: "Enter" }), "key");
  assert.equal(m.lockInteractionTrigger({ type: "pointerdown" }), "pointer");
  assert.equal(m.lockInteractionTrigger({ type: "pointerdown", onOwnControl: true }), null);
  assert.equal(m.lockInteractionTrigger({ type: "pointermove", movementX: 0, movementY: 0 }), null, "synthetic move ignored");
  assert.equal(m.lockInteractionTrigger({ type: "pointermove", movementX: 3, movementY: 0 }), "move");

  // ---------- 4. Panel helpers + markup ----------
  assert.equal(m.cleanPinInput("12a3-4567"), "123456");
  assert.equal(m.isCompletePin("123456"), true);
  assert.equal(m.isCompletePin("12345"), false);
  assert.equal(m.formatLockoutMmSs(75), "1:15");
  assert.equal(m.parseLockoutSecondsFromError("Too many incorrect PIN attempts. Try again in 2s."), 2);
  const fbBase = { lockoutSecs: 0, error: "", busy: false, busyLabel: "", bioReady: false, bioLabel: "Touch ID" };
  assert.equal(m.unlockFeedback({ ...fbBase, lockoutSecs: 5, error: "x" }).tone, "lockout");
  assert.equal(m.unlockFeedback({ ...fbBase, error: "Error: Incorrect PIN." }).tone, "error");
  assert.equal(m.unlockFeedback({ ...fbBase, busy: true }).tone, "busy");
  assert.match(m.unlockFeedback({ ...fbBase, bioReady: true }).text, /Touch ID/);
  assert.equal(m.profileInitial("  alex"), "A");
  assert.equal(m.profileInitial(""), "S");
  assert.match(m.renderProfileAvatar({ id: "p", name: "Zed" }, "l"), /class="profile-avatar profile-avatar--l"[^>]*>Z</);

  m.requestUnlockShake("t");
  assert.equal(m.consumeUnlockShake("t", true), true, "one shake per failed attempt");
  assert.equal(m.consumeUnlockShake("t", true), false);

  const html = m.renderUnlockPanelHtml({
    prefix: "lock",
    variant: "screen",
    profiles: [{ id: "a", name: "Alex <b>" }, { id: "b", name: "Work" }],
    selectedId: "a",
    fallbackName: "Satz locked",
    subtitle: "Locked after 30 minutes of inactivity",
    busy: false,
    busyLabel: "",
    error: "",
    shake: false,
    lockoutSecs: 0,
    bioReady: true,
    bioLabel: "Touch ID",
    pinValue: "",
    enter: true,
    showSwitch: true,
  });
  for (const id of ["lock-panel", "lock-avatar", "lock-title", "lock-reason", "lock-pin-form", "lock-pin-input", "lock-feedback", "lock-bio-btn", "lock-unlock-btn"]) {
    assert.ok(html.includes(`id="${id}"`), `panel renders #${id}`);
  }
  assert.ok(html.includes("unlock-panel--enter"));
  assert.ok(html.includes('data-unlock-select-profile="b"'));
  assert.ok(html.includes("Alex &lt;b&gt;") && !html.includes("Alex <b>"), "names are escaped");
  assert.ok(!/[–—]/.test(html), "no em/en dashes in panel copy");
  const lockedOut = m.renderUnlockPanelHtml({ prefix: "x", variant: "inline", profiles: [], selectedId: null, fallbackName: "P", subtitle: "", busy: false, busyLabel: "", error: "", shake: true, lockoutSecs: 9, bioReady: false, bioLabel: "", pinValue: "", enter: false, showSwitch: true });
  assert.ok(/id="x-pin-input"[^>]*disabled/s.test(lockedOut), "lockout disables the PIN");
  assert.ok(!lockedOut.includes(" shake"), "no shake during lockout");

  console.log("[unlock_panel_check] PASS: device status cache, auto-prompt policy, input triggers, panel helpers and markup.");
} finally {
  fs.rmSync(tmpDir, { recursive: true, force: true });
}
