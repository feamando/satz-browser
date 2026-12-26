#!/usr/bin/env node
// v0.42 M5: every default-on data or cloud setting (DEFAULT_ON_DATA_SETTINGS in src/onboarding_steps.ts) must be
// reachable from `ob.privacy`: the privacy renderer in src/onboarding_v2.ts must emit a row for the key
// (`prow("<key>", ...)` becomes `data-ob-setting="<key>"`) and show the same Settings label key. Cloud-only keys
// must sit inside the `if (cloud)` block. The runtime side is asserted by `design_probe.mjs --check-onboarding`.
// Fails (exit 1) on a listed key with no row, so a future plan cannot add a default-on setting without disclosing it.
import fs from "node:fs";
import path from "node:path";

const ROOT = path.resolve(import.meta.dirname, "..");
const registry = fs.readFileSync(path.join(ROOT, "src", "onboarding_steps.ts"), "utf8");
const renderer = fs.readFileSync(path.join(ROOT, "src", "onboarding_v2.ts"), "utf8");

const block = registry.slice(registry.indexOf("export const DEFAULT_ON_DATA_SETTINGS"));
const entries = [...block.matchAll(/\{\s*key:\s*"([a-z0-9_.]+)",\s*cloudOnly:\s*(true|false),\s*kind:\s*"(control|stated)",\s*settingsLabelKey:\s*"([a-z0-9_.]+)"\s*\}/g)].map(
  (m) => ({ key: m[1], cloudOnly: m[2] === "true", kind: m[3], label: m[4] })
);

const start = renderer.indexOf("function renderPrivacyStep(");
const end = renderer.indexOf("function bindPrivacyStep(");
const body = start >= 0 && end > start ? renderer.slice(start, end) : "";
const cloudStart = body.indexOf("if (cloud) {");
const cloudEnd = cloudStart >= 0 ? body.indexOf("const groups", cloudStart) : -1;
const cloudBlock = cloudStart >= 0 && cloudEnd > cloudStart ? body.slice(cloudStart, cloudEnd) : "";

const errors = [];
if (entries.length === 0) errors.push("DEFAULT_ON_DATA_SETTINGS: no entries parsed");
if (!body) errors.push("src/onboarding_v2.ts: renderPrivacyStep not found");
for (const e of entries) {
  const rowRe = new RegExp(`prow\\(\\s*"${e.key.replace(/\./g, "\\.")}"`);
  if (!rowRe.test(body)) errors.push(`${e.key}: no ob.privacy row (expected prow("${e.key}", ...))`);
  if (!body.includes(`"${e.label}"`)) errors.push(`${e.key}: ob.privacy does not show the Settings label key ${e.label}`);
  if (e.cloudOnly && !rowRe.test(cloudBlock)) errors.push(`${e.key}: cloud-only row must be inside the "if (cloud)" block`);
  if (!e.cloudOnly && rowRe.test(cloudBlock)) errors.push(`${e.key}: not cloud-only but rendered only with a cloud model`);
}
if (!/data-ob-setting="\$\{escapeHtml\(key\)\}"/.test(renderer)) errors.push("prow() must emit data-ob-setting for each row");

if (errors.length) {
  for (const e of errors) console.log(`[onboarding-privacy] FAIL ${e}`);
  process.exit(1);
}
console.log(`[onboarding-privacy] OK (${entries.length} default-on settings reachable from ob.privacy)`);
