#!/usr/bin/env node
// v0.7.10: unit checks for the shared unlock panel and the Touch ID / Windows Hello status cache.
//   1. Device status cache: platform-only and single-profile refreshes never drop other profiles' enrollment
//      (the v0.7.9 lock screen regression), pruning only with the full list, and a stale in-flight fetch never
//      overwrites a newer enrollment.
//   2. Biometric auto-prompt policy (manual lock grace, startup waits for input, inactivity prompts on movement).
//   3. Lock input classification (PIN digits and synthetic zero-distance moves never prompt).
//   4. Pure panel helpers (PIN cleanup, lockout text, feedback precedence) and the rendered markup contract.
//   5. v0.45 unlock progress: SSE event to row mapping, settled share (weights 0.3/0.3/0.2/0.2, hidden rows weigh
//      nothing), the hand-off rule (required done + optional settled or the 1.2 s grace), slow rows, late events never
//      reopen a settled row, and the progress markup (disc aria-hidden, four visible rows, Try again hidden).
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
      UNLOCK_OPTIONAL_GRACE_MS,
      UNLOCK_STEP_SLOW_MS,
      applyUnlockStepUpdate,
      createUnlockProgressSteps,
      unlockHandoffDue,
      unlockPendingCount,
      unlockProgressHeadline,
      unlockSettledShare,
      unlockStepDetailText,
      unlockStepIsSlow,
      unlockStepOutcomeText,
      unlockStreamEventUpdates,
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

  // ---------- 5. v0.45 unlock progress ----------
  assert.equal(m.UNLOCK_OPTIONAL_GRACE_MS, 1200);
  assert.equal(m.UNLOCK_STEP_SLOW_MS, 1500);
  const T = 5_000_000;
  let steps = m.createUnlockProgressSteps({ nowMs: T });
  assert.deepEqual(steps.map((x) => x.id), ["vault", "brain", "mail", "news", "drives", "digest"]);
  assert.deepEqual(steps.filter((x) => x.required).map((x) => x.id), ["vault", "brain"], "vault and brain are required");
  assert.deepEqual(steps.filter((x) => x.hidden).map((x) => x.id), ["drives", "digest"], "drives and digest are hidden");
  assert.equal(steps[1].label, "Loading your notes and Brain");
  assert.equal(m.unlockSettledShare(steps), 0);

  // Event mapping (sidecar SSE).
  const ev = (step, status, detail) => m.unlockStreamEventUpdates({ step, status, detail });
  assert.deepEqual(ev("vault", "running", "verifying_pin").map((u) => [u.id, u.status]), [["vault", "running"]]);
  assert.deepEqual(ev("vault", "running", "checking_keychain").map((u) => u.id), ["vault"]);
  assert.deepEqual(ev("vault", "done").map((u) => [u.id, u.status]), [["vault", "done"], ["brain", "running"]], "vault done opens the store");
  assert.deepEqual(ev("store", "running").map((u) => [u.id, u.status]), [["brain", "running"]]);
  const storeDone = ev("store", "done");
  assert.equal(storeDone.length, 1);
  assert.equal(storeDone[0].id, "brain");
  assert.equal(storeDone[0].status, "running", "store done alone never finishes the Brain row");
  assert.equal(storeDone[0].storeDone, true);
  assert.deepEqual(ev("mail", "running", "repairing_calendar").map((u) => u.id), ["mail"]);
  assert.deepEqual(ev("drives", "running").map((u) => u.id), ["drives"]);
  assert.deepEqual(ev("unknown", "running"), []);
  // v0.48: the one-time Brain upgrade streams counts into the required Brain row and never finishes it on its own.
  const upg = m.unlockStreamEventUpdates({ step: "brain_upgrade", status: "running", detail: "brain_upgrade", count: 1240, total: 1686 });
  assert.equal(upg.length, 1);
  assert.equal(upg[0].id, "brain");
  assert.equal(upg[0].status, "running");
  assert.match(upg[0].detail, /1.?240 of 1.?686/);
  assert.equal(upg[0].headline, "Upgrading your Brain (one time)");
  assert.equal(upg[0].storeDone, undefined);

  const up = (id, status, detail, at, extra = {}) => {
    steps = m.applyUnlockStepUpdate(steps, { id, status, detail, ...extra }, at).steps;
  };
  up("vault", "running", "verifying PIN...", T);
  assert.equal(m.unlockProgressHeadline(steps, { vault: "Verifying PIN" }), "Verifying PIN");
  assert.equal(m.unlockHandoffDue(steps, null, T), false);
  up("vault", "done", "ready", T + 300);
  assert.equal(m.unlockSettledShare(steps), 0.3, "vault weighs 0.3");
  up("brain", "running", "loading", T + 300);
  up("mail", "running", "checking", T + 320);
  up("news", "running", "stories", T + 330);
  up("drives", "running", "drives", T + 330);
  up("digest", "running", "digest", T + 330);
  assert.equal(m.unlockProgressHeadline(steps, {}), "loading", "brain speaks before mail and news");
  assert.equal(m.unlockStepIsSlow(steps[2], T + 320 + 1499), false);
  assert.equal(m.unlockStepIsSlow(steps[2], T + 320 + 1500), true, "no event for 1.5 s: slow");
  assert.equal(m.unlockStepDetailText(steps[1], T + 300 + 1600), "Still working", "required slow row");
  assert.equal(m.unlockStepDetailText(steps[3], T + 330 + 1600), "Continues after unlock", "optional slow row");
  up("mail", "running", "indexing 6/40", T + 400, { countDetail: true });
  assert.equal(m.unlockStepDetailText(steps[2], T + 2000), "indexing 6/40, continues after unlock", "slow mail keeps the real count");
  up("brain", "done", "ready", T + 600);
  const reqDoneAt = T + 600;
  assert.ok(Math.abs(m.unlockSettledShare(steps) - 0.6) < 1e-9, "vault + brain = 0.6");
  assert.equal(m.unlockHandoffDue(steps, reqDoneAt, T + 600), false, "optional rows still running, grace not over");
  assert.equal(m.unlockHandoffDue(steps, reqDoneAt, T + 600 + 1199), false);
  assert.equal(m.unlockHandoffDue(steps, reqDoneAt, T + 600 + 1200), true, "grace window passed: hand off");
  assert.equal(m.unlockPendingCount(steps), 4, "mail, news, drives, digest continue in the chip");
  up("news", "error", undefined, T + 700);
  assert.ok(Math.abs(m.unlockSettledShare(steps) - 0.8) < 1e-9, "a failed optional row counts as settled");
  assert.equal(m.unlockStepDetailText(steps[3], T + 700), "Will retry");
  assert.match(m.unlockStepOutcomeText(steps[3]), /News could not update\. It will retry/);
  up("mail", "done", "ready", T + 800);
  up("drives", "done", "ready", T + 800);
  up("digest", "done", "ready", T + 800);
  assert.equal(m.unlockSettledShare(steps), 1);
  assert.equal(m.unlockHandoffDue(steps, reqDoneAt, T + 800), true, "all optional settled: hand off before the grace");
  assert.equal(m.unlockPendingCount(steps), 0);
  // A late poll reply never reopens a settled row.
  const late = m.applyUnlockStepUpdate(steps, { id: "mail", status: "running", detail: "indexing 39/40" }, T + 900);
  assert.equal(late.steps.find((x) => x.id === "mail").status, "done");
  const reopened = m.applyUnlockStepUpdate(late.steps, { id: "mail", status: "running", reopen: true }, T + 950);
  assert.equal(reopened.steps.find((x) => x.id === "mail").status, "running", "Try again reopens explicitly");
  // Required rows gate everything; a failed Brain row never hands off.
  let failSteps = m.createUnlockProgressSteps({ vaultDone: true, nowMs: T });
  assert.equal(failSteps[0].status, "done");
  assert.equal(failSteps[1].status, "running");
  failSteps = m.applyUnlockStepUpdate(failSteps, { id: "brain", status: "error" }, T + 10).steps;
  for (const id of ["mail", "news", "drives", "digest"]) failSteps = m.applyUnlockStepUpdate(failSteps, { id, status: "done" }, T + 10).steps;
  assert.equal(m.unlockHandoffDue(failSteps, T, T + 60_000), false, "failed required row: panel stays");
  assert.equal(m.unlockStepOutcomeText(failSteps[1]), "Brain could not open");
  // Hidden rows weigh nothing on screen but still count as pending for the chip.
  let hid = m.createUnlockProgressSteps({ nowMs: T });
  for (const id of ["vault", "brain", "mail", "news", "drives"]) hid = m.applyUnlockStepUpdate(hid, { id, status: "done" }, T).steps;
  hid = m.applyUnlockStepUpdate(hid, { id: "digest", status: "running" }, T).steps;
  assert.equal(m.unlockSettledShare(hid), 1);
  assert.equal(m.unlockHandoffDue(hid, T, T + 100), false, "hidden digest still running inside the grace");
  assert.equal(m.unlockHandoffDue(hid, T, T + 1200), true);
  assert.equal(m.unlockPendingCount(hid), 1);

  // Progress markup.
  const progHtml = m.renderUnlockPanelHtml({
    prefix: "lock", variant: "screen", profiles: [{ id: "a", name: "Alex" }], selectedId: "a", fallbackName: "P",
    subtitle: "Locked", busy: true, busyLabel: "", error: "", shake: false, lockoutSecs: 0, bioReady: false, bioLabel: "",
    pinValue: "", enter: true, showSwitch: false, progress: steps,
  });
  assert.ok(progHtml.includes("is-progress"), "busy panel with rows is in progress mode");
  assert.ok(!progHtml.includes("unlock-panel--enter"), "no re-enter animation in progress mode");
  assert.ok(/id="lock-disc"[^>]*aria-hidden="true"/.test(progHtml), "disc canvas is aria-hidden");
  assert.equal((progHtml.match(/class="unlock-step[ "]/g) || []).length, 4, "four visible rows");
  assert.ok(!progHtml.includes('data-step="digest"') && !progHtml.includes('data-step="drives"'), "hidden rows never render");
  assert.ok(/id="lock-retry" hidden/.test(progHtml), "Try again hidden until the Brain row fails");
  assert.ok(/id="lock-panel"[^>]*tabindex="-1"/.test(progHtml), "panel takes focus on submit");
  assert.ok(!/aria-live/.test(progHtml.slice(progHtml.indexOf('id="lock-progress"'))), "no live region inside the progress block");
  assert.ok(!/[\u2013\u2014]/.test(progHtml), "no em/en dashes");
  const inlineHtml = m.renderUnlockPanelHtml({
    prefix: "start-unlock", variant: "inline", profiles: [{ id: "a", name: "Alex" }], selectedId: "a", fallbackName: "P",
    subtitle: "", busy: true, busyLabel: "", error: "", shake: false, lockoutSecs: 0, bioReady: false, bioLabel: "",
    pinValue: "", enter: false, showSwitch: false, progress: steps,
  });
  assert.ok(inlineHtml.includes('id="start-unlock-disc"') && !inlineHtml.includes("unlock-steps"), "inline: small disc and status line, no list");

  console.log("[unlock_panel_check] PASS: device status cache, auto-prompt policy, input triggers, panel helpers and markup, unlock progress (event mapping, settled share, hand-off rule, slow rows, markup).");
} finally {
  fs.rmSync(tmpDir, { recursive: true, force: true });
}
