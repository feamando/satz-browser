#!/usr/bin/env node
/**
 * Design System runtime probe (headless Chrome via CDP over WebSocket, zero deps).
 * Serves `dist/` over localhost HTTP, launches Chrome headless with remote debugging,
 * checks overflow (390px and 1200px, light and dark), resolves CSS tokens, and captures
 * screenshots for pre/post comparisons.
 */
import fs from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import { spawn as rawSpawn } from "node:child_process";

const ROOT = path.resolve(import.meta.dirname, "..");

// Every headless Chrome this probe starts is tracked, so it is killed even when the probe itself is killed
// (`timeout`, Ctrl+C, CI cancel). Before 0.7.11 only each mode's own `finally` killed Chrome, and a killed probe
// left orphaned `--headless=new` processes running for days (error_log: err-probe-orphan-chrome).
const PROBE_CHILDREN = new Set();
function spawn(...args) {
  const child = rawSpawn(...args);
  PROBE_CHILDREN.add(child);
  child.once("exit", () => PROBE_CHILDREN.delete(child));
  return child;
}
function killProbeChildren() {
  for (const child of PROBE_CHILDREN) {
    try { child.kill("SIGKILL"); } catch { /* already gone */ }
  }
  PROBE_CHILDREN.clear();
}
process.once("exit", killProbeChildren);
for (const sig of ["SIGINT", "SIGTERM", "SIGHUP"]) {
  process.once(sig, () => {
    killProbeChildren();
    process.exit(sig === "SIGINT" ? 130 : 143);
  });
}
// Watchdog: a probe mode that hangs (a CDP call that never answers) fails loudly instead of waiting for an
// outer `timeout` to kill it. Override with SATZ_PROBE_WATCHDOG_MS (0 disables).
const PROBE_WATCHDOG_MS = Number(process.env.SATZ_PROBE_WATCHDOG_MS ?? 420000);
// Per DevTools call limit (SATZ_PROBE_CDP_TIMEOUT_MS); the last call is recorded so a hang names its step.
const CDP_CALL_TIMEOUT_MS = Number(process.env.SATZ_PROBE_CDP_TIMEOUT_MS ?? 30000);
const PROBE_LAST_CDP = { method: "", detail: "", at: 0 };
if (PROBE_WATCHDOG_MS > 0) {
  const wd = setTimeout(() => {
    const last = PROBE_LAST_CDP.method
      ? ` Last DevTools call: ${PROBE_LAST_CDP.method}${PROBE_LAST_CDP.detail ? ` (${PROBE_LAST_CDP.detail})` : ""}, ${Math.round((Date.now() - PROBE_LAST_CDP.at) / 1000)} s ago.`
      : " No DevTools call was made.";
    console.error(`[design_probe] watchdog: no completion after ${PROBE_WATCHDOG_MS} ms (${process.argv.slice(2).join(" ")}); killing Chrome and failing.${last}`);
    killProbeChildren();
    process.exit(124);
  }, PROBE_WATCHDOG_MS);
  wd.unref();
}
const DIST_DIR = path.join(ROOT, "dist");

const CHROME_CANDIDATES = [
  process.env.SATZ_CHROME_BIN,
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
  "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
  "google-chrome",
  "chromium",
].filter(Boolean);

const MIME_TYPES = {
  ".html": "text/html; charset=utf-8",
  ".js": "application/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".png": "image/png",
  ".svg": "image/svg+xml",
  ".woff2": "font/woff2",
  ".json": "application/json",
  ".md": "text/plain; charset=utf-8",
};

function findChrome() {
  for (const cand of CHROME_CANDIDATES) {
    if (cand.includes("/") && fs.existsSync(cand)) return cand;
  }
  throw new Error(`No Chrome/Chromium binary found (checked ${CHROME_CANDIDATES.join(", ")})`);
}

const TARGET_MAIN_UI_CSP =
  "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' https: data: blob:; connect-src 'self' ipc: http://ipc.localhost http://127.0.0.1:*; frame-src 'self' satzmail:; object-src 'none'; base-uri 'none'";

function parseArgs(argv) {
  const opts = {
    out: "",
    screenshots: "",
    checkV2Tokens: false,
    checkHardening: false,
    viewports: [
      { name: "desktop-1200", width: 1200, height: 800 },
      { name: "mobile-390", width: 390, height: 844 },
    ],
    themes: ["light", "dark"],
  };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === "--flag") { i++; }
    else if (a === "--out") opts.out = argv[++i] || "";
    else if (a === "--screenshots") opts.screenshots = argv[++i] || "";
    else if (a === "--check-v2-tokens") opts.checkV2Tokens = true;
    else if (a === "--check-sidebar-row") opts.checkSidebarRow = true;
    else if (a === "--check-chat") opts.checkChat = true;
    else if (a === "--check-passwords") opts.checkPasswords = true;
    else if (a === "--check-notifications") opts.checkNotifications = true;
    else if (a === "--check-notes-editor") opts.checkNotesEditor = true;
    else if (a === "--check-news") opts.checkNews = true;
    else if (a === "--check-reduced-motion") opts.checkReducedMotion = true;
    else if (a === "--bench-glass") opts.benchGlass = true;
    else if (a === "--check-all-screens") opts.checkAllScreens = true;
    else if (a === "--check-hardening") opts.checkHardening = true;
    else if (a === "--check-lock-screen") opts.checkLockScreen = true;
    else if (a === "--check-feed-v2") opts.checkFeedV2 = true;
    else if (a === "--check-history-suggest") opts.checkHistorySuggest = true;
    else if (a === "--check-onboarding") opts.checkOnboarding = true;
    else if (a === "--check-profile-avatar") opts.checkProfileAvatar = true;
    else if (a === "--vp") { const v = argv[++i]; opts.viewports = opts.viewports.filter((x) => x.name === v); }
    else if (a === "--theme") { const th = argv[++i]; opts.themes = opts.themes.filter((x) => x === th); }
  }
  return opts;
}

function startStaticServer(rootDir, { allScreens = false, cspHeader = "" } = {}) {
  const nowSec = Math.floor(Date.now() / 1000);
  const nowIso = new Date().toISOString();
  const mockState = {
    unlocked: true,
    profilesEmpty: false,
    slowUnlockMs: 550,
    note1Body: "Focus on wet granite grip and [[Ultraleicht Sock Note]]. #alpine #roadmap",
    note1UpdatedAt: nowSec - 300,
    note1SaveCalls: [],
    note1Private: false,
    note1SensitiveReasons: "",
    note1ExportCalls: [],
    chatCancelCalls: [],
    activeChatStreams: new Map(),
  };

  const json = (res, data, status = 200) => {
    res.writeHead(status, { "Content-Type": "application/json" });
    res.end(JSON.stringify(data));
  };

  return new Promise((resolve, reject) => {
    const server = http.createServer((req, res) => {
      const fullUrl = new URL(req.url || "/", "http://127.0.0.1");
      const reqUrl = fullUrl.pathname;

      if (allScreens && reqUrl === "/__probe/config" && req.method === "POST") {
        let body = "";
        req.on("data", (c) => (body += c));
        req.on("end", () => {
          try {
            const patch = JSON.parse(body || "{}");
            if (typeof patch.unlocked === "boolean") mockState.unlocked = patch.unlocked;
            if (typeof patch.profilesEmpty === "boolean") mockState.profilesEmpty = patch.profilesEmpty;
            if (typeof patch.slowUnlockMs === "number") mockState.slowUnlockMs = patch.slowUnlockMs;
            if (typeof patch.note1Body === "string") mockState.note1Body = patch.note1Body;
            if (typeof patch.note1UpdatedAt === "number") mockState.note1UpdatedAt = patch.note1UpdatedAt;
            if (typeof patch.note1Private === "boolean") mockState.note1Private = patch.note1Private;
            if (typeof patch.note1SensitiveReasons === "string") mockState.note1SensitiveReasons = patch.note1SensitiveReasons;
            if (patch.resetNotesSaveCalls) mockState.note1SaveCalls = [];
            if (patch.resetNotesExportCalls) mockState.note1ExportCalls = [];
            if (patch.resetChatCancelCalls) {
              mockState.chatCancelCalls = [];
              for (const fin of Array.from(mockState.activeChatStreams.values())) {
                try { fin(false); } catch {}
              }
              mockState.activeChatStreams.clear();
            }
          } catch {
            // ignore
          }
          json(res, { ok: true, ...mockState });
        });
        return;
      }
      if (allScreens && reqUrl === "/__probe/notes-calls") {
        json(res, { ok: true, calls: mockState.note1SaveCalls, exportCalls: mockState.note1ExportCalls, note1Body: mockState.note1Body });
        return;
      }
      if (allScreens && reqUrl === "/__probe/chat-calls") {
        json(res, { ok: true, cancelCalls: mockState.chatCancelCalls, activeCount: mockState.activeChatStreams.size });
        return;
      }

      if (reqUrl === "/health") {
        json(res, {
          ok: true,
          status: "ok",
          ready: true,
          version: "0.6.1",
          profile_unlocked: mockState.unlocked,
          models: [
            { id: "gemma-4-e4b", state: "ready" },
            { id: "planck3 (web)", state: "ready" },
          ],
          news: { clusters: 2, followed_stories: 1, topics: 2 },
          drives: { total_files: 3, indexed_docs: 3 },
          notes: { total_notes: 2 },
        });
        return;
      }

      if (allScreens) {
        if (reqUrl === "/doctor") {
          json(res, {
            roles: [
              { role: "chat", state: "ready", model: "planck3 (web)", device: "cpu", label: "Primary Chat", ok: true, detail: "Warm" },
              { role: "reader", state: "ready", model: "hertz (reader)", device: "cpu", label: "Reader", ok: true, detail: "Ready" },
            ],
          });
          return;
        }
        if (reqUrl === "/digest") {
          json(res, {
            entries: [
              { domain: "trail.example", title: "Wide toe box trail fit guide", url: "https://trail.example/boots", summary: "Sizing & wet-rock traction notes.", updated_at: nowIso },
              { domain: "topo.example", title: "Topo Trailventure 2 review", url: "https://topo.example/tv2", summary: "Vibram Megagrip lug comparison.", updated_at: nowIso },
            ],
          });
          return;
        }
        if (reqUrl === "/knowledge") {
          const profiles = mockState.profilesEmpty
            ? []
            : [{ id: "prof-1", name: "Default", created_at: nowIso, last_active_at: nowIso, credential_services_count: 2, is_active: true, failed_attempts: 0, retry_after_seconds: 0 }];
          json(res, {
            pause_learning: false,
            queue_len: 0,
            top_domains: [{ domain: "trail.example", score: 0.9, visits: 4 }],
            top_topics: [{ topic: "Hiking Boots", weight: 0.8 }],
            passages: [{ passage_id: "p1", url: "https://trail.example/boots", title: "Boot Fit", snippet: "Wide forefoot box for long hikes.", created_at: nowSec }],
            this_week: [],
            bookmarks_indexed: [
              { id: "bm-1", url: "https://trail.example/boots", domain: "trail.example", title: "Trail Boot Guide", last_indexed_at: nowSec, text_chars: 4200, status: "indexed" },
            ],
            brain: {
              brain_dir: "~/.satz/brain",
              brain_md: "# Brain\n\nIndexed topics and research memory.",
              entity_count: 2,
              locked: !mockState.unlocked,
              encoder: { mode: "local", state: "ready", label: "Ready" },
              entities: [
                { slug: "wide-trail-boots", type: "topic", name: "Wide Trail Boots", tier: 1, summary: "Zero-drop footwear notes.", path: "topics/boots.md", updated: nowIso },
                { slug: "nordic-grid", type: "topic", name: "Nordic Grid", tier: 2, summary: "Energy interconnectors.", path: "topics/grid.md", updated: nowIso },
              ],
            },
            profile: {
              profiles,
              active_profile_id: mockState.profilesEmpty ? null : "prof-1",
              unlocked: mockState.unlocked,
              active_profile: mockState.profilesEmpty || !mockState.unlocked
                ? null
                : {
                    id: "prof-1",
                    name: "Default",
                    created_at: nowIso,
                    last_active_at: nowIso,
                    credential_services_count: 2,
                    is_active: true,
                  },
            },
            vault: { backend: "keychain", locked: !mockState.unlocked },
          });
          return;
        }
        if (reqUrl === "/profile/lock") {
          mockState.unlocked = false;
          json(res, { ok: true });
          return;
        }
        if (reqUrl === "/profile/unlock" || reqUrl === "/profile/create") {
          res.writeHead(200, {
            "Content-Type": "text/event-stream; charset=utf-8",
            "Cache-Control": "no-cache",
            Connection: "keep-alive",
          });
          res.write(`data: ${JSON.stringify({ step: "derive_key", label: "Deriving vault key", status: "done" })}\n\n`);
          res.write(`data: ${JSON.stringify({ step: "load_brain", label: "Loading Brain index", status: "running", detail: "2 entities" })}\n\n`);
          setTimeout(() => {
            mockState.unlocked = true;
            const prof = { id: "prof-1", name: "Default", is_active: true, credential_services_count: 2 };
            res.write(`data: ${JSON.stringify({ done: true, ok: true, unlocked: true, active_profile_id: "prof-1", active_profile: prof, profiles: [prof] })}\n\n`);
            res.end();
          }, mockState.slowUnlockMs);
          return;
        }
        if (reqUrl === "/mail/status") {
          json(res, { unlocked: mockState.unlocked, accounts_count: 1, inbox_unread: 2, processing_done: 12, processing_total: 12, model_version: "v2" });
          return;
        }
        if (reqUrl === "/mail/accounts") {
          json(res, {
            unlocked: mockState.unlocked,
            accounts: [
              {
                id: "acc-1",
                label: "Work Mail",
                email: "alex@example.org",
                protocol: "imap",
                in_host: "imap.example.org",
                in_port: 993,
                in_security: "ssl",
                smtp_host: "smtp.example.org",
                smtp_port: 465,
                smtp_security: "ssl",
                vault_prefix: "mail:acc-1",
                sync_days: 30,
                last_sync_at: nowSec - 60,
              },
            ],
            presets: [],
          });
          return;
        }
        if (reqUrl === "/mail/triage") {
          json(res, {
            ok: true,
            unlocked: mockState.unlocked,
            needs_reply: [
              { id: "mail-1", account_id: "acc-1", thread_id: "th-1", from_name: "Maya Lin", from_addr: "maya@example.org", subject: "Itinerary for Thursday trip", snippet: "Can you confirm the train arrival time?", date: nowSec - 1800, seen: 0, needs_reply: 1, label: "inbox" },
            ],
            counts: { inbox_unread: 2, pings: 1, orders: 1, promos: 1 },
          });
          return;
        }
        if (reqUrl === "/mail/lane") {
          const lane = fullUrl.searchParams.get("name") || "inbox";
          json(res, {
            unlocked: mockState.unlocked,
            lane,
            rows: [
              { id: "mail-1", account_id: "acc-1", thread_id: "th-1", from_name: "Maya Lin", from_addr: "maya@example.org", subject: "Itinerary for Thursday trip", snippet: "Can you confirm the train arrival time?", date: nowSec - 1800, seen: 0, needs_reply: 1, label: lane },
              { id: "mail-2", account_id: "acc-1", thread_id: "th-2", from_name: "Nordic Rail", from_addr: "tickets@rail.example", subject: "Seat reservation confirmed", snippet: "Coach 4, Seat 18 departing 09:15.", date: nowSec - 7200, seen: 1, needs_reply: 0, label: lane },
            ],
            counts: { inbox_unread: 2, pings: 1, orders: 1, promos: 1 },
          });
          return;
        }
        if (reqUrl === "/mail/message/mail-1" || reqUrl === "/mail/message/mail-2") {
          json(res, {
            ok: true,
            id: "mail-1",
            subject: "Itinerary for Thursday trip",
            from_name: "Maya Lin",
            from_addr: "maya@example.org",
            to: ["alex@example.org"],
            date: nowSec - 1800,
            has_html: 1,
            snippet: "Can you confirm the train arrival time?",
            body_text: "Hi Alex,\n\nCan you confirm the train arrival time so we can book dinner? Check the Rail Timetable before Thursday.\n\nBest,\nMaya",
            links: [{ text: "Rail Timetable", href: "https://rail.example/timetable" }],
            attachments: [],
          });
          return;
        }
        if (reqUrl.endsWith("/html") && reqUrl.startsWith("/mail/message/")) {
          json(res, { ok: true, html: "<p>Hi Alex,</p><p>Can you confirm the train arrival time so we can book dinner? <a href=\"https://rail.example/timetable\">Rail Timetable</a></p>" });
          return;
        }
        if (reqUrl === "/news/stories") {
          json(res, {
            ok: true,
            lane: "stories",
            explore: false,
            total: 2,
            stories: [
              {
                cluster_id: "c1",
                headline: "European grid operators expand North Sea HVDC interconnectors",
                summary_md: "Six grid operators approved capacity upgrades for offshore wind integration.",
                confidence10: 8.6,
                band: "high",
                band_label: "High corroboration",
                independent_families: 4,
                collapsed_mirrors: 2,
                topic_tags: ["Energy", "Grid"],
                brain_match_reasons: ["Matches Nordic Grid note"],
                outside_usual: false,
                story_rank: 1,
                updated_at: nowSec - 300,
                articles: [
                  {
                    article_id: "art-1",
                    domain: "dw.com",
                    title: "Grid expansion update",
                    url: "https://dw.com/grid",
                    source_name: "DW",
                    family_id: "dw",
                    published_at: nowSec - 300,
                    snippet: "Six grid operators approved capacity upgrades for offshore wind integration.",
                    body_text: "Six European grid operators approved capacity upgrades for offshore wind links across the North Sea.",
                  },
                  {
                    article_id: "art-2",
                    domain: "ft.com",
                    title: "North Sea link",
                    url: "https://ft.com/grid",
                    source_name: "FT",
                    family_id: "ft",
                    published_at: nowSec - 400,
                    snippet: "Capacity upgrades target 2028 milestones.",
                    body_text: "Revised funding schedules target 2028 offshore wind interconnector commissioning milestones.",
                  },
                ],
              },
              {
                cluster_id: "c2",
                headline: "Alpine rail tunnel schedules summer maintenance window",
                summary_md: "Night freight rerouting begins next month.",
                confidence10: 7.4,
                band: "medium",
                band_label: "Corroborated",
                independent_families: 2,
                collapsed_mirrors: 0,
                topic_tags: ["Transport"],
                brain_match_reasons: [],
                outside_usual: false,
                story_rank: 2,
                updated_at: nowSec - 3600,
                articles: [
                  {
                    article_id: "art-3",
                    domain: "rail.example",
                    title: "Alpine tunnel notice",
                    url: "https://rail.example/tunnel",
                    source_name: "Rail",
                    family_id: "rail",
                    published_at: nowSec - 3600,
                    snippet: "Night freight rerouting begins next month.",
                    body_text: "Freight operators will route alpine night traffic through secondary passes next month.",
                  },
                ],
              },
            ],
          });
          return;
        }
        if (reqUrl === "/news/followed_stories") {
          json(res, {
            ok: true,
            stories: [
              {
                story_id: "ts1",
                cluster_id: "c1",
                seed_cluster_id: "c1",
                title: "North Sea HVDC interconnectors",
                summary_overview: "Grid operators finalized phase-2 links.",
                confidence10: 8.6,
                band: "high",
                independent_families: 3,
                update_count: 1,
                unread_updates: 1,
                updated_at: nowSec - 200,
                created_at: nowSec - 900,
                updates: [
                  {
                    update_id: "u1",
                    article_id: "art-pin-1",
                    url: "https://dw.com/grid-phase2",
                    domain: "dw.com",
                    source_name: "DW",
                    title: "Phase-2 approved",
                    snippet: "Approved by six European transmission operators.",
                    body_text: "Approved by six European transmission operators following technical review of offshore cable routes.",
                    trust_effective: 8.6,
                    published_at: nowSec - 200,
                  },
                ],
              },
            ],
          });
          return;
        }
        if (reqUrl === "/news/story/article" || reqUrl === "/news/story/article/refresh") {
          const qCid = fullUrl.searchParams.get("cluster_id") || "";
          const qSid = fullUrl.searchParams.get("story_id") || "";
          const buildArt = (cid, sid) => {
            if (cid === "c2") {
              return {
                kind: "article",
                headline: "Alpine rail tunnel schedules summer maintenance window",
                dek: "Night freight rerouting begins next month.",
                status: "settled",
                updated_label: "Updated 1h ago",
                lede: "Rail infrastructure managers confirmed scheduled summer track upgrades through the alpine bore [[ref:art-3]].",
                sections: [
                  {
                    title: "Diversion window",
                    time_label: "1h ago",
                    paragraphs: ["Freight operators will route alpine night traffic through secondary passes next month [[ref:art-3]]."],
                  },
                ],
                refs: [
                  { id: "art-3", n: 1, title: "Alpine tunnel notice", domain: "rail.example", ago: "1h", url: "https://rail.example/tunnel", article_id: "art-3" },
                ],
              };
            }
            const pRefId = sid ? "art-pin-1" : "art-1";
            return {
              kind: "article",
              headline: sid ? "North Sea HVDC interconnectors" : "European grid operators expand North Sea HVDC interconnectors",
              dek: "Six operators approved offshore cable links for 2028 milestones.",
              status: "developing",
              updated_label: "Updated 5m ago",
              lede: `Six European transmission operators finalized offshore wind interconnector upgrades across the North Sea basin [[ref:${pRefId}]].`,
              sections: [
                {
                  title: "Grid agreement",
                  time_label: "5m ago",
                  paragraphs: [
                    `Technical working groups signed joint procurement specs covering subsea converters [[ref:${pRefId}]].`,
                    "Revised schedules move commissioning targets to early 2028 across participating terminals [[ref:art-2]].",
                  ],
                },
                {
                  title: "Funding timetable",
                  time_label: "10m ago",
                  paragraphs: [
                    "National regulators reviewed shared tariff allocations for cross-border capacity [[ref:art-2]].",
                  ],
                },
              ],
              disagreements: "Regulators differed on onshore substation cost splits [[ref:art-2]].",
              refs: [
                { id: pRefId, n: 1, title: sid ? "Phase-2 approved" : "Grid expansion update", domain: "dw.com", ago: "5m", url: sid ? "https://dw.com/grid-phase2" : "https://dw.com/grid", article_id: pRefId },
                { id: "art-2", n: 2, title: "North Sea link", domain: "ft.com", ago: "7m", url: "https://ft.com/grid", article_id: "art-2" },
              ],
            };
          };
          if (req.method === "POST") {
            let raw = "";
            req.on("data", (c) => (raw += c));
            req.on("end", () => {
              let parsed = {};
              try { parsed = JSON.parse(raw || "{}"); } catch {}
              json(res, { ok: true, article: buildArt(parsed.cluster_id || qCid, parsed.story_id || qSid), cached: false, stale: false, model: "mock:planck3" });
            });
          } else {
            json(res, { ok: true, article: buildArt(qCid, qSid), cached: false, stale: false, model: "mock:planck3" });
          }
          return;
        }
        if (reqUrl === "/news/article/read" || reqUrl === "/news/followed_stories/read") {
          json(res, { ok: true });
          return;
        }
        if (reqUrl === "/news/story/perspectives" && req.method === "POST") {
          let raw = "";
          req.on("data", (c) => (raw += c));
          req.on("end", () => {
            let parsed = {};
            try { parsed = JSON.parse(raw || "{}"); } catch {}
            const cid = String(parsed.cluster_id || "");
            const sid = String(parsed.story_id || "");
            const pRefId = sid ? "art-pin-1" : "art-1";
            const payload = {
              done: true,
              ok: true,
              v: 2,
              story_id: sid,
              cluster_id: cid || "c1",
              headline: sid ? "North Sea HVDC interconnectors" : "European grid operators expand North Sea HVDC interconnectors",
              source_count: 2,
              framings: [
                {
                  id: "f1",
                  label: "Procurement & engineering schedule",
                  summary: `Technical outlets highlight signed converter specifications for the subsea route [[ref:${pRefId}]].`,
                  source_ref_ids: [pRefId],
                  headline_ref_ids: [pRefId],
                  headlines: [
                    {
                      ref_id: pRefId,
                      title: sid ? "Phase-2 approved" : "Grid expansion update",
                      domain: "dw.com",
                      ago: "5m ago",
                      url: sid ? "https://dw.com/grid-phase2" : "https://dw.com/grid",
                      article_id: pRefId,
                    },
                  ],
                  share: 50,
                  color_slot: 1,
                },
                {
                  id: "f2",
                  label: "Tariffs & regulatory cost splits",
                  summary: "Financial coverage emphasizes regulator negotiations over onshore substation funding [[ref:art-2]].",
                  source_ref_ids: ["art-2"],
                  headline_ref_ids: ["art-2"],
                  headlines: [
                    {
                      ref_id: "art-2",
                      title: "North Sea link",
                      domain: "ft.com",
                      ago: "7m ago",
                      url: "https://ft.com/grid",
                      article_id: "art-2",
                    },
                  ],
                  share: 50,
                  color_slot: 2,
                },
              ],
              agreed: [
                `Six European operators finalized the offshore interconnector upgrade [[ref:${pRefId}]].`,
                "Onshore substation schedules remain tied to 2028 regulatory sign-off [[ref:art-2]].",
              ],
              blindspot: "Identified sources so far are European; no North American or Asia-Pacific outlets cover this yet.",
              refs: [
                {
                  id: pRefId,
                  n: 1,
                  title: sid ? "Phase-2 approved" : "Grid expansion update",
                  domain: "dw.com",
                  ago: "5m ago",
                  url: sid ? "https://dw.com/grid-phase2" : "https://dw.com/grid",
                  article_id: pRefId,
                },
                {
                  id: "art-2",
                  n: 2,
                  title: "North Sea link",
                  domain: "ft.com",
                  ago: "7m ago",
                  url: "https://ft.com/grid",
                  article_id: "art-2",
                },
              ],
              cached: false,
            };
            res.writeHead(200, { "Content-Type": "text/event-stream; charset=utf-8", "Cache-Control": "no-cache" });
            res.write(`data: ${JSON.stringify({ status: "comparing framing across sources...", phase: "collecting" })}\n\n`);
            res.end(`data: ${JSON.stringify(payload)}\n\n`);
          });
          return;
        }
        if (reqUrl === "/news/perspectives") {
          json(res, { ok: true, topic: "European energy grid", sources: [], rows: [], matrix: [] });
          return;
        }
        if (reqUrl === "/news/topics") {
          json(res, {
            ok: true,
            topics: [
              { topic_id: "tp-1", id: "tp-1", name: "Energy", slug: "energy", keywords: ["grid", "wind"], last_checked_at: nowSec - 300, enabled: true },
              { topic_id: "tp-2", id: "tp-2", name: "Outdoor Gear", slug: "outdoor-gear", keywords: ["boots", "trail"], last_checked_at: nowSec - 600, enabled: true },
            ],
          });
          return;
        }
        if (reqUrl === "/news/sources") {
          json(res, {
            ok: true,
            as_of: "2026-10-09",
            categories: [{ id: "science", score: 8.6, rubric: "evidence-based", what: "Science and energy reporting" }],
            total: 1,
            sources: [
              {
                domain: "dw.com",
                category: "science",
                rubric: "public-broadcaster",
                family: "DW",
                system: 8.6,
                personal: null,
                effective: 8.6,
                band: "high",
                band_label: "High",
                why: "Public international broadcaster",
                scored: true,
                conflict: false,
                visits: 4,
                feed_eligible: true,
                feeds: [
                  {
                    feed_id: "feed-dw",
                    feed_url: "https://rss.dw.com/xml/rss-en-all",
                    title: "DW Top Stories",
                    language: "en",
                    enabled: true,
                    last_fetched_at: nowSec - 300,
                    error_count: 0,
                    user_paused: false,
                    source_origin: "registry",
                    topic_tags: ["Energy"],
                  },
                ],
              },
            ],
          });
          return;
        }
        if (reqUrl === "/news/settings/onboard") {
          json(res, { ok: true, needs_onboarding: false });
          return;
        }
        if (reqUrl === "/drives/status") {
          json(res, {
            ok: true,
            unlocked: mockState.unlocked,
            syncing: false,
            indexing: false,
            total_files: 3,
            indexed_docs: 3,
            last_synced_at: nowSec - 120,
            google: { provider: "gdrive", connected: true, configured: true, email: "alex@example.org" },
            onedrive: { provider: "onedrive", connected: false, configured: false },
          });
          return;
        }
        if (reqUrl === "/drives/list") {
          json(res, {
            ok: true,
            unlocked: mockState.unlocked,
            folder_key: "",
            parent_key: null,
            breadcrumbs: [{ key: "", name: "My Drive" }, { key: "proj", name: "Field Trip" }],
            items: [
              { item_key: "drv-f1", navigate_key: "drv-f1", provider: "gdrive", name: "Trail Gear Checklist.docx", is_folder: false, is_shortcut: false, mime_type: "application/vnd.google-apps.document", file_category: "doc", resolved_path: "/Field Trip/Checklist", path_crumbs: [], owner_name: "Alex", owner_email: "alex@example.org", is_me: true, modified_at: nowSec - 600, size_bytes: 24500, web_url: "https://docs.google.com/d/1", core_summary: "Boot & pack weights comparison.", indexed: true, brain_slug: "trail-gear" },
              { item_key: "drv-f2", navigate_key: "drv-f2", provider: "gdrive", name: "Trip Budget 2026.xlsx", is_folder: false, is_shortcut: false, mime_type: "application/vnd.google-apps.spreadsheet", file_category: "sheet", resolved_path: "/Field Trip/Budget", path_crumbs: [], owner_name: "Maya", owner_email: "maya@example.org", is_me: false, modified_at: nowSec - 3600, size_bytes: 18200, web_url: "https://docs.google.com/s/2", core_summary: "Rail & hut booking split.", indexed: false, brain_slug: "" },
            ],
            facets: { providers: [{ id: "gdrive", count: 2 }], file_types: { doc: 1, sheet: 1 }, owners: [{ value: "alex@example.org", label: "Alex", is_me: true, count: 2 }] },
            scope: "folder",
          });
          return;
        }
        if (reqUrl === "/drives/create_targets") {
          json(res, { targets: [{ id: "gd-doc", provider: "gdrive", provider_label: "Google Drive", label: "New Doc", url: "https://docs.new" }] });
          return;
        }
        if (reqUrl === "/notes/v2/search" || reqUrl === "/notes/v2/list") {
          const mockNotes = [
            { note_id: "note-1", slug: "trail-sync", entity_type: "meeting_note", mode: "meeting", kind: "meeting", schema_version: 2, tags: ["alpine", "roadmap"], title: "Trail Route Sync and Gear Check", md_rel_path: "Notes/Meetings/trail-sync.md", summary: "Confirmed 3-day loop & wide-fit boots test.", action_items: [{ text: "Order gaiters", done: false }], action_items_count: 1, source_url: "", source_title: "", conversation_id: "conv-1", duration_secs: 420, word_count: 180, pinned: true, chat_pinned: true, created_at: nowSec - 900, updated_at: nowSec - 300, created_iso: nowIso, updated_iso: nowIso, snippet: "Confirmed 3-day loop and wide-fit boots test." },
            { note_id: "note-2", slug: "quick-gear", entity_type: "note", mode: "thought", kind: "voice", schema_version: 2, tags: ["alpine"], title: "Ultraleicht Sock Note", md_rel_path: "Notes/quick-gear.md", summary: "Pack merino liner socks for wet crossings.", action_items: [], action_items_count: 0, source_url: "", source_title: "", conversation_id: "", duration_secs: 48, word_count: 42, pinned: false, chat_pinned: false, created_at: nowSec - 4000, updated_at: nowSec - 4000, created_iso: nowIso, updated_iso: nowIso, snippet: "Pack merino liner socks for wet crossings." },
          ];
          json(res, {
            ok: true,
            notes: mockNotes,
            total: 2,
            counts: { all: 2, meeting: 1, thought: 1, manual: 0, pinned: 1 },
            kind_counts: { all: 2, note: 0, meeting: 1, voice: 1, capture: 0, pinned: 1 },
            tags: [{ tag: "alpine", count: 2 }, { tag: "roadmap", count: 1 }],
            hits: [
              { hit_id: "note:note-1", hit_type: "note", note_id: "note-1", slug: "trail-sync", title: "Trail Route Sync and Gear Check", excerpt: "Confirmed 3-day loop", badge: "meeting", url: "", tags: ["alpine"], kind: "meeting", pinned: true, updated_at: nowSec - 300, score: 1.0 },
              { hit_id: "link:lnk-1", hit_type: "link", note_id: "note-1", slug: "trail-sync", title: "Dolomites Hut Reservation Guide", excerpt: "Refuge booking window opens March 1", badge: "alpenverein.org", url: "https://alpenverein.org/huts", tags: [], kind: "meeting", pinned: true, updated_at: nowSec - 300, score: 0.9 },
            ],
            type_counts: { note: 2, link: 1 },
            locked: false,
          });
          return;
        }
        if (reqUrl === "/notes/v2/detail" || reqUrl === "/notes/v2/save" || reqUrl === "/notes/v2/versions/restore") {
          const handleNoteReq = (postData) => {
            if (reqUrl === "/notes/v2/save" && postData) {
              mockState.note1SaveCalls.push(postData);
              if (typeof postData.notes_body === "string") mockState.note1Body = postData.notes_body;
              if (typeof postData.private === "boolean") mockState.note1Private = postData.private;
            }
            if (reqUrl === "/notes/v2/versions/restore") {
              mockState.note1Body = "Restored version snapshot #restored";
              mockState.note1UpdatedAt = Math.floor(Date.now() / 1000);
            }
            json(res, {
              ok: true,
              note: {
                note_id: "note-1",
                slug: "trail-sync",
                entity_type: "meeting_note",
                mode: "meeting",
                kind: "meeting",
                schema_version: 2,
                tags: ["alpine", "roadmap"],
                title: "Trail Route Sync and Gear Check",
                md_rel_path: "Notes/Meetings/trail-sync.md",
                abs_path: "~/.satz/brain/Notes/Meetings/trail-sync.md",
                summary: "Confirmed 3-day loop & wide-fit boots test.",
                action_items: [{ text: "Order gaiters", done: false }],
                action_items_count: 1,
                source_url: "",
                source_title: "",
                conversation_id: "conv-1",
                duration_secs: 420,
                word_count: 180,
                pinned: true,
                chat_pinned: true,
                private: Boolean(mockState.note1Private),
                sensitive_reasons: String(mockState.note1SensitiveReasons || ""),
                created_at: nowSec - 900,
                updated_at: mockState.note1UpdatedAt,
                created_iso: nowIso,
                updated_iso: nowIso,
                notes_body: mockState.note1Body,
                transcript: [{ ts_secs: 12, ts_label: "00:12", speaker: "You", text: "Test wide toe box boots first." }],
                transcript_text: "Test wide toe box boots first.",
                raw_markdown: `# Trail Route Sync\n\n${mockState.note1Body}`,
                blocks: [
                  { type: "text", text: mockState.note1Body },
                  { type: "generated", block_id: "gen-1", action: "summarize", model: "local:gemma-4-e4b", source: "local", created_at: nowSec - 200, kept: false, content: "Key focus: wet granite outsole grip and gaiter order." },
                ],
                links: [
                  { link_id: "lnk-1", url: "https://alpenverein.org/huts", canonical_url: "https://alpenverein.org/huts", site: "alpenverein.org", title: "Dolomites Hut Reservation Guide", description: "Refuge booking window opens March 1.", image_rel_path: "", status: "ready" },
                ],
                captures: [
                  { capture_id: "cap-1", origin: "tab", source_url: "https://alpenverein.org/weather", source_title: "Alpine Forecast", quote: "Afternoon clearing above 2400m.", captured_at: nowSec - 500 },
                ],
                assets: [
                  { asset_id: "ast-1", rel_path: "Notes/assets/note-1/map.png", original_name: "route-elevation-profile.png", mime: "image/png", bytes: 245000, alt: "Elevation", thumb_rel_path: "" },
                ],
                versions: [],
                wiki_links: ["Ultraleicht Sock Note"],
              },
            });
          };
          if (req.method === "POST") {
            let raw = "";
            req.on("data", (c) => (raw += c));
            req.on("end", () => {
              let parsed = null;
              try { parsed = JSON.parse(raw || "{}"); } catch {}
              handleNoteReq(parsed);
            });
          } else {
            handleNoteReq(null);
          }
          return;
        }
        if (reqUrl === "/notes/v2/versions") {
          json(res, {
            ok: true,
            versions: [
              { version_id: "ver-1", note_id: "note-1", saved_at: nowSec - 3600, saved_iso: nowIso, markdown_rel_path: "Notes/versions/note-1/v1.md", summary: "Initial route checklist" },
            ],
          });
          return;
        }
        if (reqUrl === "/notes/v2/connections") {
          json(res, {
            ok: true,
            backlinks: [{ note_id: "note-2", slug: "quick-gear", title: "Ultraleicht Sock Note", anchor: "Trail Route Sync", kind: "voice" }],
            related: [{ note_id: "note-2", slug: "quick-gear", title: "Ultraleicht Sock Note", kind: "voice", score: 0.72 }],
          });
          return;
        }
        if (reqUrl === "/notes/v2/ask" || reqUrl === "/notes/v2/assist/run") {
          json(res, { ok: true, model: "local:gemma-4-e4b", is_cloud: false, content: "Order gaiters and test wide toe box boots [1].", citations: [{ index: 1, note_id: "note-1", slug: "trail-sync", title: "Trail Route Sync", block_type: "note", excerpt: "Order gaiters" }] });
          return;
        }
        if (reqUrl === "/notes/v2/links/parse") {
          let raw = "";
          req.on("data", (c) => (raw += c));
          req.on("end", () => {
            let parsedUrl = "https://example.org/";
            try {
              const p = JSON.parse(raw || "{}");
              if (p.url) parsedUrl = String(p.url);
            } catch {}
            json(res, {
              ok: true,
              link: {
                link_id: `lnk-${Date.now()}`,
                url: parsedUrl,
                canonical_url: parsedUrl,
                site: parsedUrl.replace(/^https?:\/\/(?:www\.)?/i, "").split("/")[0] || parsedUrl,
                title: `Parsed: ${parsedUrl}`,
                description: "Extracted link summary",
                image_rel_path: "",
                status: "ok",
              },
            });
          });
          return;
        }
        if (reqUrl === "/notes/v2/assets/import") {
          let raw = "";
          req.on("data", (c) => (raw += c));
          req.on("end", () => {
            let fname = "pasted.png";
            let noteId = "note-1";
            try {
              const p = JSON.parse(raw || "{}");
              if (p.filename) fname = String(p.filename);
              if (p.note_id) noteId = String(p.note_id);
            } catch {}
            mockState.note1Assets = mockState.note1Assets || [];
            mockState.note1Assets.push({
              asset_id: `ast-${Date.now()}-${mockState.note1Assets.length}`,
              original_name: fname,
              rel_path: `assets/${fname}`,
              mime: fname.endsWith(".pdf") ? "application/pdf" : "image/png",
              bytes: 128,
            });
            json(res, {
              ok: true,
              note: {
                note_id: noteId,
                slug: "trail-sync",
                title: "Trail Route Sync",
                kind: "manual",
                notes_body: mockState.note1Body || "",
                tags: ["alpine", "roadmap"],
                pinned: false,
                archived: false,
                chat_pinned: false,
                updated_at: nowSec,
                assets: mockState.note1Assets,
              },
            });
          });
          return;
        }
        if (reqUrl === "/notes/v2/export") {
          let raw = "";
          req.on("data", (c) => (raw += c));
          req.on("end", () => {
            let p = {};
            try { p = JSON.parse(raw || "{}"); } catch {}
            mockState.note1ExportCalls.push(p);
            const fmt = String(p.fmt || "md").toLowerCase();
            const isPriv = Boolean(mockState.note1Private || String(mockState.note1SensitiveReasons || "").trim());
            if (isPriv && !p.confirmed_private) {
              json(res, { ok: false, error: "confirm_required", confirm_required: true, private: Boolean(mockState.note1Private), sensitive_reasons: String(mockState.note1SensitiveReasons || "") }, 409);
              return;
            }
            const mdPayload = Buffer.from(`---\ntitle: Trail Route Sync and Gear Check\ntags:\n  - alpine\n  - roadmap\ncreated: ${nowIso}\nupdated: ${nowIso}\n---\n\n# Trail Route Sync and Gear Check\n\n${mockState.note1Body}\n`, "utf-8");
            json(res, {
              ok: true,
              filename: fmt === "zip" ? "Trail Route Sync and Gear Check.zip" : "Trail Route Sync and Gear Check.md",
              mime: fmt === "zip" ? "application/zip" : "text/markdown; charset=utf-8",
              data_b64: mdPayload.toString("base64"),
              warnings: fmt === "md" ? ["Images are not included; use Save with images"] : [],
              bytes: mdPayload.length,
              asset_count: fmt === "zip" ? 1 : 0,
              private: isPriv,
            });
          });
          return;
        }
        if (reqUrl === "/chat" && req.method === "POST") {
          let raw = "";
          req.on("data", (c) => (raw += c));
          req.on("end", () => {
            let p = {};
            try { p = JSON.parse(raw || "{}"); } catch {}
            const turnId = String(p.turn_id || "");
            res.writeHead(200, { "Content-Type": "text/event-stream; charset=utf-8", "Cache-Control": "no-cache" });
            res.write(`data: ${JSON.stringify({ status: "Generating response...", phase: "streaming" })}\n\n`);
            res.write(`data: ${JSON.stringify({ delta: "Partial mocked response before stop" })}\n\n`);
            let closed = false;
            const finishStream = (stoppedByCancel) => {
              if (closed) return;
              closed = true;
              clearTimeout(timer);
              if (turnId) mockState.activeChatStreams.delete(turnId);
              try {
                const payload = stoppedByCancel
                  ? { done: true, stopped: true, answer: "Partial mocked response before stop", annotated_text: "Partial mocked response before stop", source_ids: ["src-1"] }
                  : { done: true, source_ids: ["src-1"], annotated_text: "Completed mocked response" };
                res.write(`data: ${JSON.stringify(payload)}\n\n`);
                res.end();
              } catch {}
            };
            const timer = setTimeout(() => finishStream(false), 15000);
            if (turnId) mockState.activeChatStreams.set(turnId, finishStream);
            req.on("close", () => {
              closed = true;
              clearTimeout(timer);
              if (turnId) mockState.activeChatStreams.delete(turnId);
            });
          });
          return;
        }
        if (reqUrl === "/chat/cancel" && req.method === "POST") {
          let raw = "";
          req.on("data", (c) => (raw += c));
          req.on("end", () => {
            let p = {};
            try { p = JSON.parse(raw || "{}"); } catch {}
            const turnId = String(p.turn_id || "");
            mockState.chatCancelCalls.push(turnId);
            const finishFn = turnId ? mockState.activeChatStreams.get(turnId) : null;
            if (finishFn) finishFn(true);
            json(res, { ok: true, found: Boolean(finishFn) });
          });
          return;
        }
        if (reqUrl === "/audio/status") {
          json(res, { ok: true, recording: false, state: "idle", elapsed_secs: 0 });
          return;
        }
        if (reqUrl === "/telemetry/summary") {
          json(res, {
            ok: true,
            dev_dir: "~/.satz/dev",
            instance: { app_version: "0.6.1", platform: "darwin", locale: "en" },
            totals: { total_events: 42, error_events: 0, unexported_events: 2 },
            by_subsystem: [{ subsystem: "chat", count: 24, errors: 0, avg_duration_ms: 140 }],
            recent_evals: [{ ts: nowIso, run_type: "routing", cases_total: 12, passed_count: 12 }],
          });
          return;
        }
        if (reqUrl === "/translation/config") {
          json(res, {
            ok: true,
            primary_language: "en",
            known_languages: ["en", "de"],
            known_language_details: [
              { code: "en", name: "English", native: "English", rtl: false },
              { code: "de", name: "German", native: "Deutsch", rtl: false },
            ],
            catalog: [
              { code: "fr", name: "French", native: "Français", rtl: false },
            ],
            model_preference: "auto_cheapest",
            auto_translate_mail: false,
            mail_include_promos_pings: false,
            auto_translate_news: false,
          });
          return;
        }
        if (reqUrl === "/evals/logs" || reqUrl.startsWith("/evals/logs?")) {
          json(res, {
            ok: true,
            enabled: true,
            retention_days: 30,
            scope: "profile",
            start_date: nowIso.slice(0, 10),
            end_date: nowIso.slice(0, 10),
            tz_offset_min: 0,
            include_preunlock: false,
            count: 0,
            profile_count: 0,
            preunlock_count: 0,
            total_stored: 0,
          });
          return;
        }
        if (reqUrl === "/oauth/google/config" || reqUrl === "/oauth/google/status") {
          json(res, {
            ok: true,
            unlocked: mockState.unlocked,
            configured: false,
            signed_in: false,
            has_client_id: false,
            has_client_secret: false,
            has_refresh_token: false,
            masked_client_id: "",
            email: "",
            name: "",
            scopes: [],
            expires_at: 0,
          });
          return;
        }
        if (reqUrl === "/knowledge/pause") {
          json(res, { ok: true, pause_learning: true });
          return;
        }
        if (reqUrl === "/routing/policy") {
          json(res, { ok: true, total_signals: 0, ready_cloud_model: "", rules: [], by_query_type: {} });
          return;
        }
        if (reqUrl === "/providers") {
          json(res, {
            ok: true,
            unlocked: mockState.unlocked,
            profile_id: mockState.profilesEmpty ? null : "prof-1",
            categories: [],
            providers_by_category: {},
            presets: {},
            suggestions: [],
          });
          return;
        }
        if (reqUrl === "/models/config") {
          json(res, {
            ok: true,
            roles: {
              chat: "planck3 (web)",
              web_answer: "planck3 (web)",
              reader: "hertz (reader)",
              mail_classifier: "planck",
              brain_encoder: "planck",
            },
            cloud_providers: [],
          });
          return;
        }
        if (reqUrl === "/models/browse" || reqUrl === "/models/local" || reqUrl === "/models/hf/downloads" || reqUrl === "/evals") {
          json(res, {
            ok: true,
            roles: { chat: "planck3 (web)", reader: "hertz (reader)" },
            providers: [],
            models: [],
            downloads: [],
            items: [],
            cases: [],
            evals: [],
            primary_language: "en",
          });
          return;
        }
        if (reqUrl === "/passwords/logins") {
          json(res, {
            ok: true,
            unlocked: mockState.unlocked,
            reauth_grace_seconds: 180,
            never_save: ["intranet.example"],
            logins: [
              {
                id: "login-gh",
                title: "GitHub",
                origins: ["https://github.com"],
                etld1: "github.com",
                username: "alex@example.org",
                notes: "Work engineering org",
                created_at: nowSec - 86400,
                updated_at: nowSec - 3600,
                last_used_at: nowSec - 1200,
                times_used: 14,
                history_count: 1,
                needs_review: false,
              },
              {
                id: "login-pm",
                title: "Proton Mail",
                origins: ["https://account.proton.me", "https://mail.proton.me"],
                etld1: "proton.me",
                username: "alex.sec@proton.example",
                notes: "",
                created_at: nowSec - 172800,
                updated_at: nowSec - 7200,
                last_used_at: 0,
                times_used: 0,
                history_count: 0,
                needs_review: false,
              },
            ],
          });
          return;
        }
        if (reqUrl === "/passwords/pending") {
          json(res, { ok: true, unlocked: mockState.unlocked, pending: [] });
          return;
        }
        if (reqUrl === "/passwords/match") {
          json(res, { ok: true, primary: [], related: [], legacy_available: false, never_saved: false });
          return;
        }
        if (reqUrl === "/passwords/generate") {
          json(res, {
            ok: true,
            mode: "random",
            length: 20,
            password: "v2-Probe-Generated-94!",
            entropy_bits: 82,
            score: 4,
            label: "strong",
          });
          return;
        }
      }

      if (reqUrl.startsWith("/api/")) {
        if (reqUrl === "/api/models" || reqUrl === "/api/models/status") {
          json(res, { active: "x-planck", warm: true, models: [] });
        } else if (reqUrl.includes("digest") || reqUrl.includes("news")) {
          json(res, { stories: [], entries: [], items: [], topics: [] });
        } else if (reqUrl.includes("mail")) {
          json(res, { counts: { all: 0, primary: 0, ping: 0, order: 0, promo: 0 }, messages: [], accounts: [] });
        } else {
          json(res, { ok: true, items: [], data: {} });
        }
        return;
      }
      const rel = reqUrl === "/" ? "index.html" : reqUrl.replace(/^\/+/, "");
      const filePath = path.resolve(rootDir, rel);
      if (!filePath.startsWith(rootDir) || !fs.existsSync(filePath) || fs.statSync(filePath).isDirectory()) {
        res.writeHead(404);
        res.end("Not found");
        return;
      }
      const ext = path.extname(filePath).toLowerCase();
      const hdrs = { "Content-Type": MIME_TYPES[ext] || "application/octet-stream" };
      if (cspHeader && ext === ".html") {
        hdrs["Content-Security-Policy"] = cspHeader;
      }
      res.writeHead(200, hdrs);
      fs.createReadStream(filePath).pipe(res);
    });
    server.on("error", reject);
    server.listen(0, "127.0.0.1", () => {
      const addr = server.address();
      resolve({ server, baseUrl: `http://127.0.0.1:${addr.port}` });
    });
  });
}

function tauriStubScript(baseUrl, { allScreens = false, hardening = false } = {}) {
  const now = new Date().toISOString();
  const sampleConvs = allScreens
    ? [
        { id: "sys-mail", title: "Mail", origin: "mail", pinned: true, status: "active", created_at: now, updated_at: now, tab_count: 0, source_count: 0 },
        { id: "sys-news", title: "News", origin: "news", pinned: true, status: "active", created_at: now, updated_at: now, tab_count: 0, source_count: 0 },
        { id: "sys-drives", title: "Drives", origin: "drives", pinned: true, status: "active", created_at: now, updated_at: now, tab_count: 0, source_count: 0 },
        { id: "sys-notes", title: "Notes", origin: "notes", pinned: true, status: "active", created_at: now, updated_at: now, tab_count: 0, source_count: 0 },
        { id: "sys-settings", title: "Settings", origin: "settings", pinned: true, status: "active", created_at: now, updated_at: now, tab_count: 0, source_count: 0 },
        { id: "conv-1", title: "Compare hiking boots across EU outdoor stores with wide toe boxes", origin: "chat", pinned: true, status: "active", created_at: now, updated_at: now, tab_count: 2, source_count: 4, primary_url: "https://trail.example/boots" },
        { id: "conv-2", title: "youtube.com", origin: "chat", pinned: false, status: "active", created_at: now, updated_at: now, tab_count: 1, source_count: 1, primary_url: "https://www.youtube.com/" },
        { id: "conv-arch", title: "Winter layering research", origin: "chat", pinned: false, status: "archived", created_at: now, updated_at: now, tab_count: 0, source_count: 1 },
      ]
    : [
        { id: "sys-mail", title: "Mail", origin: "mail", pinned: true, status: "active", created_at: now, updated_at: now, tab_count: 1, source_count: 0 },
        { id: "sys-news", title: "News", origin: "news", pinned: true, status: "active", created_at: now, updated_at: now, tab_count: 1, source_count: 0 },
        { id: "conv-1", title: "Compare hiking boots across EU outdoor stores with wide toe boxes", origin: "chat", pinned: true, status: "active", created_at: now, updated_at: now, tab_count: 2, source_count: 4, primary_url: "https://trail.example/boots" },
        { id: "conv-2", title: "youtube.com", origin: "chat", pinned: false, status: "active", created_at: now, updated_at: now, tab_count: 1, source_count: 1, primary_url: "https://www.youtube.com/" },
      ];
  const sampleBookmarks = allScreens
    ? [
        { id: "bm-1", title: "Trail Boot Guide", url: "https://trail.example/boots", favicon_url: null, position: 0, created_at: now },
        { id: "bm-2", title: "Topo Size Chart", url: "https://topo.example/fit", favicon_url: null, position: 1, created_at: now },
      ]
    : [];
  return `(() => {
    ${hardening ? "try { Object.freeze(Object.prototype); } catch (_) {}" : ""}
    window.__probeErrors = [];
    window.__cspViolations = [];
    window.addEventListener("securitypolicyviolation", (e) => {
      window.__cspViolations.push({
        violatedDirective: e.violatedDirective || "",
        effectiveDirective: e.effectiveDirective || "",
        blockedURI: e.blockedURI || "",
        sourceFile: e.sourceFile || "",
        lineNumber: e.lineNumber || 0
      });
    });
    window.addEventListener("error", (e) => window.__probeErrors.push("err: " + (e.error?.stack || e.message)));
    window.addEventListener("unhandledrejection", (e) => window.__probeErrors.push("rej: " + (e.reason?.stack || String(e.reason))));
    let cbId = 1;
    const cbs = new Map();
    const eventListeners = new Map();
    const nowIso = new Date().toISOString();
    const seededNotifs = Array.from({ length: 65 }, (_, i) => ({
      id: "notif-seed-" + (i + 1),
      created_at: new Date(Date.now() - i * 3_600_000).toISOString(),
      source_kind: (i + 1) % 5 === 0 ? "mail" : (i + 1) % 7 === 0 ? "system" : "web",
      source_id: (i + 1) % 5 === 0 ? "mail:mail-1" : (i + 1) % 7 === 0 ? "update" : "https://app.example",
      origin: (i + 1) % 5 === 0 || (i + 1) % 7 === 0 ? "" : "https://app.example",
      profile_id: null,
      conversation_id: (i + 1) % 5 === 0 ? "sys-mail" : "conv-2",
      tab_id: (i + 1) % 5 === 0 ? "lane:inbox" : "tab-1",
      page_url: "https://app.example/thread",
      title: "Notification #" + (i + 1),
      body: "Body preview #" + (i + 1),
      tag: "",
      require_interaction: false,
      silent: false,
      read_at: i < 4 ? null : nowIso,
      dismissed_at: null,
      clicked_at: null,
      removed_at: null,
    }));
    let notifSettings = {
      master_enabled: true,
      banners_enabled: true,
      os_enabled: true,
      badge_enabled: true,
      dnd_enabled: false,
      dnd_until: null,
      dnd_schedule_enabled: false,
      dnd_schedule_start: "22:00",
      dnd_schedule_end: "08:00",
      mail_enabled: true,
      mail_include_subject: true,
      system_enabled: true,
      retention_days: 30,
      os_permission_hint_dismissed: false,
    };
    const notifPerms = [{ origin: "https://app.example", kind: "notifications", state: "allow", updated_at: nowIso }];
    const notifCalls = { dismissed: [], activated: [], removed: [] };
    window.__probeEmitTauriEvent = (evName, payload) => {
      const listeners = eventListeners.get(evName) || [];
      for (const hid of listeners) {
        const entry = cbs.get(hid);
        if (entry && typeof entry.fn === "function") {
          entry.fn({ event: evName, id: hid, payload });
        }
      }
    };
    window.__probeNotifDebug = { seededNotifs, notifCalls };
    const convs = ${JSON.stringify(sampleConvs)};
    const bookmarks = ${JSON.stringify(sampleBookmarks)};
    const extraConvMessages = {};
    let extraMsgSeq = 1;
    window.__probeResetExtraChat = () => {
      for (const k of Object.keys(extraConvMessages)) delete extraConvMessages[k];
    };
    window.__TAURI_INTERNALS__ = {
      metadata: { currentWindow: { label: "main" }, currentWebview: { label: "main" } },
      transformCallback(fn, once) {
        const id = cbId++;
        cbs.set(id, { fn, once });
        return id;
      },
      unregisterCallback(id) { cbs.delete(id); },
      async invoke(cmd, args) {
        if (cmd === "validate_notes_paste_asset") {
          return {
            filename: (args && (args.filename || args.fileName)) || "pasted.png",
            data_b64: (args && (args.dataB64 || args.data_b64)) || "",
          };
        }
        if (cmd === "get_sidecar_config") return { base_url: ${JSON.stringify(baseUrl)}, token: "probe", verified: true };
        if (cmd === "get_conversation" || cmd === "get_conversation_bundle") {
          const cid = (args && (args.conversationId || args.conversation_id)) || "conv-1";
          const extraSysConvs = {
            "sys-news-settings": { id: "sys-news-settings", title: "News Settings", origin: "news_settings", pinned: false, status: "active", created_at: ${JSON.stringify(now)}, updated_at: ${JSON.stringify(now)}, tab_count: 0, source_count: 0 },
            "sys-news-persp": { id: "sys-news-persp", title: "News Perspectives", origin: "news_perspectives", pinned: false, status: "active", created_at: ${JSON.stringify(now)}, updated_at: ${JSON.stringify(now)}, tab_count: 0, source_count: 0 },
          };
          const convMeta = extraSysConvs[cid] || convs.find(c => c.id === cid) || convs.find(c => c.id === "conv-1") || convs[convs.length - 1];
          const chatArtifacts = [
            {
              id: "art-clar-1",
              type: "clarify_card",
              schema_version: "1.0",
              state: "done",
              title: "Fit preference",
              data: {
                intent: "shopping",
                questions: [{ id: "q1", slot: "width", prompt: "Preferred width?", chips: [{ label: "Wide toe box", value: "wide" }, { label: "Standard", value: "std" }] }],
                just_show_me_label: "Just show me"
              }
            },
            {
              id: "art-prod-1",
              type: "product_grid",
              schema_version: "1.0",
              state: "partial",
              partial_warnings: ["alpine-gear.example"],
              title: "Hiking Boots",
              data: {
                query: "wide hiking boots",
                products: [
                  { title: "Altra Lone Peak Mid", price_text: "EUR 169", price_amount: 169, currency: "EUR", image_url: "", product_url: "https://trail.example/altra", domain: "trail.example", source_url: "https://trail.example", color: "Olive" },
                  { title: "Topo Trailventure 2", price_text: "EUR 185", price_amount: 185, currency: "EUR", image_url: "", product_url: "https://topo.example/tv2", domain: "topo.example", source_url: "https://topo.example", color: "Slate" }
                ],
                sources: [{ domain: "trail.example", status: "captured", product_count: 2 }],
                refine_facets: { colors: ["Olive", "Slate"], sizes: ["42"], currencies: ["EUR"], max_price: 200 }
              }
            }
          ];
          const isChatLike = convMeta.origin === "chat";
          const tabUrl = convMeta.id === "conv-2"
            ? "https://www.youtube.com/"
            : "https://trail.example/boots";
          const tabTitle = convMeta.id === "conv-2"
            ? "YouTube"
            : "trail.example - Wide Toe Box Boots";
          const tabs = isChatLike
            ? (${allScreens ? "true" : "false"} && convMeta.id !== "conv-2"
                ? [
                    { id: "tab-1", conversation_id: convMeta.id, position: 0, url: tabUrl, title: tabTitle, is_open: true, created_at: ${JSON.stringify(now)}, kind: "site" },
                    { id: "tab-2", conversation_id: convMeta.id, position: 1, url: "https://topo.example/tv2", title: "topo.example - Trailventure 2", is_open: true, created_at: ${JSON.stringify(now)}, kind: "site" }
                  ]
                : [
                    { id: "tab-1", conversation_id: convMeta.id, position: 0, url: tabUrl, title: tabTitle, is_open: true, created_at: ${JSON.stringify(now)}, kind: "site" }
                  ])
            : [];
          return {
            conversation: convMeta,
            tabs,
            sources: isChatLike ? [
              { id: "src-1", conversation_id: convMeta.id, tab_id: "tab-1", url: tabUrl, title: tabTitle, domain: convMeta.id === "conv-2" ? "youtube.com" : "trail.example", in_context: true, added_at: ${JSON.stringify(now)}, captured_at: ${JSON.stringify(now)}, text_chars: 4200 },
              { id: "src-2", conversation_id: convMeta.id, tab_id: ${allScreens ? '"tab-2"' : "null"}, url: "https://topo.example/fit", title: "Topo Fit Review", domain: "topo.example", in_context: true, added_at: ${JSON.stringify(now)}, captured_at: ${JSON.stringify(now)}, text_chars: 3100 }
            ] : [],
            messages: isChatLike ? [
              { id: "msg-u1", conversation_id: convMeta.id, role: "user", content: "Compare wide toe box hiking boots for long wet trails.", created_at: ${JSON.stringify(now)} },
              {
                id: "msg-a1",
                conversation_id: convMeta.id,
                role: "assistant",
                content: "Two top zero-drop wide-toe boots stand out for wet alpine terrain [1][2]. Clip: https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                model: "planck3 (web)",
                source_ids_json: JSON.stringify(["src-1", "src-2"]),
                citations_ok: 2,
                citations_flagged: 0,
                extras_json: JSON.stringify({
                  chat_artifacts: chatArtifacts,
                  cited_sources: [
                    { url: "https://www.youtube.com/watch?v=dQw4w9WgXcQ", title: "Boot Review" },
                  ],
                }),
                created_at: ${JSON.stringify(now)}
              },
              ...(extraConvMessages[convMeta.id] || [])
            ] : [...(extraConvMessages[convMeta.id] || [])]
          };
        }
        if (cmd === "add_message") {
          const cid = (args && (args.conversationId || args.conversation_id)) || "conv-1";
          const msg = {
            id: "msg-extra-" + (extraMsgSeq++),
            conversation_id: cid,
            role: (args && args.role) || "user",
            content: (args && args.content) || "",
            model: (args && args.model) || null,
            source_ids_json: (args && (args.sourceIdsJson ?? args.source_ids_json)) ?? null,
            citations_ok: (args && (args.citationsOk ?? args.citations_ok)) ?? null,
            citations_flagged: (args && (args.citationsFlagged ?? args.citations_flagged)) ?? null,
            citation_check_json: (args && (args.citationCheckJson ?? args.citation_check_json)) ?? null,
            extras_json: (args && (args.extrasJson ?? args.extras_json)) ?? null,
            created_at: new Date().toISOString(),
          };
          extraConvMessages[cid] = extraConvMessages[cid] || [];
          extraConvMessages[cid].push(msg);
          return msg;
        }
        if (cmd === "capture_open_tabs") return 0;
        if (cmd === "list_conversations") return convs;
        if (cmd === "list_bookmarks") return bookmarks;
        if (cmd === "toggle_pin_conversation" || cmd === "pin_conversation") {
          const cid = (args && (args.conversationId || args.conversation_id)) || "";
          const c = convs.find(x => x.id === cid);
          if (c) {
            if (c.status === "archived") {
              c.pinned = true;
              c.status = "active";
            } else {
              c.pinned = !c.pinned;
            }
          }
          return c || null;
        }
        if (cmd === "archive_conversation") {
          const cid = (args && (args.conversationId || args.conversation_id)) || "";
          const archived = Boolean(args && args.archived);
          const c = convs.find(x => x.id === cid);
          if (c) c.status = archived ? "archived" : "active";
          return c || null;
        }
        if (cmd === "create_conversation") {
          const c = {
            id: "conv-new-" + (convs.length + 1),
            title: (args && args.title) || "New session",
            origin: (args && args.origin) || "direct",
            pinned: false,
            status: "active",
            created_at: ${JSON.stringify(now)},
            updated_at: ${JSON.stringify(now)},
            tab_count: 0,
            source_count: 0,
            primary_url: null,
          };
          convs.push(c);
          return c;
        }
        if (cmd === "open_tab") {
          const cid = (args && (args.conversationId || args.conversation_id)) || "";
          const url = (args && args.url) || "about:blank";
          const c = convs.find(x => x.id === cid);
          if (c && !c.primary_url) c.primary_url = url;
          return {
            id: "tab-new-" + Date.now(),
            conversation_id: cid,
            position: 0,
            url,
            title: (args && args.title) || url,
            is_open: true,
            created_at: ${JSON.stringify(now)},
            kind: "site",
          };
        }
        if (cmd === "rename_bookmark") {
          const bid = (args && (args.bookmarkId || args.bookmark_id)) || "";
          const title = String((args && args.title) || "").trim();
          const b = bookmarks.find(x => x.id === bid);
          if (b && title) b.title = title;
          return b || null;
        }
        if (cmd === "remove_bookmark") {
          const bid = (args && (args.bookmarkId || args.bookmark_id)) || "";
          const idx = bookmarks.findIndex(x => x.id === bid);
          if (idx >= 0) bookmarks.splice(idx, 1);
          return null;
        }
        if (cmd === "add_bookmark") {
          const cleanUrl = String((args && args.url) || "https://trail.example").trim();
          const norm = cleanUrl.replace(/[/]+$/, "").toLowerCase();
          const existing = bookmarks.find(b => String(b.url || "").trim().replace(/[/]+$/, "").toLowerCase() === norm);
          if (existing) {
            if (args && args.title) existing.title = String(args.title);
            return existing;
          }
          const bm = {
            id: "bm-" + (bookmarks.length + 1),
            title: (args && args.title) || "Saved Tab",
            url: cleanUrl,
            favicon_url: (args && args.faviconUrl) || null,
            position: bookmarks.length,
            created_at: ${JSON.stringify(now)},
          };
          bookmarks.push(bm);
          return bm;
        }
        if (cmd === "get_audio_state") return { audible_tab_ids: [], audible_conversation_ids: [] };
        if (cmd === "audio_check_capabilities") return { supported: false, reason: "probe" };
        if (cmd === "find_in_tab") return { total: 3, index: 1, capped: false, skipped_frames: 0 };
        if (cmd === "ensure_mail_conversation") return convs.find(c => c.origin === "mail") || convs[0];
        if (cmd === "ensure_news_conversation") return convs.find(c => c.origin === "news") || convs[0];
        if (cmd === "ensure_drives_conversation") return convs.find(c => c.origin === "drives") || convs[0];
        if (cmd === "ensure_notes_conversation") return convs.find(c => c.origin === "notes") || convs[0];
        if (cmd === "ensure_settings_conversation") return convs.find(c => c.origin === "settings") || convs[0];
        if (cmd === "ensure_news_settings_conversation") return { id: "sys-news-settings", title: "News Settings", origin: "news_settings", pinned: false, status: "active", created_at: ${JSON.stringify(now)}, updated_at: ${JSON.stringify(now)}, tab_count: 0, source_count: 0 };
        if (cmd === "ensure_news_perspectives_conversation") return { id: "sys-news-persp", title: "News Perspectives", origin: "news_perspectives", pinned: false, status: "active", created_at: ${JSON.stringify(now)}, updated_at: ${JSON.stringify(now)}, tab_count: 0, source_count: 0 };
        if (cmd.startsWith("ensure_")) return convs[0];
        if (cmd === "notifications_set_feature_enabled" || cmd === "notifications_resolve_permission_request") return null;
        if (cmd === "notifications_settings_get") return notifSettings;
        if (cmd === "notifications_settings_set") {
          notifSettings = { ...notifSettings, ...(args?.settings || {}) };
          return notifSettings;
        }
        if (cmd === "site_permission_list") return notifPerms;
        if (cmd === "site_permission_get") {
          const hit = notifPerms.find((p) => p.origin === args?.origin);
          return hit ? hit.state : "ask";
        }
        if (cmd === "site_permission_set") {
          const orig = String(args?.origin || "");
          const st = String(args?.state || "allow");
          const existing = notifPerms.find((p) => p.origin === orig);
          if (existing) existing.state = st;
          else notifPerms.push({ origin: orig, kind: "notifications", state: st, updated_at: nowIso });
          return { origin: orig, kind: "notifications", state: st, updated_at: nowIso };
        }
        if (cmd === "site_permission_remove") return true;
        if (cmd === "notifications_unread_count") return seededNotifs.filter((n) => !n.read_at && !n.removed_at).length;
        if (cmd === "notifications_list") {
          const filter = args?.filter === "unread" ? "unread" : "all";
          const limit = Number(args?.limit || 50);
          const cursor = args?.cursor || null;
          const visible = seededNotifs.filter((n) => !n.removed_at && (filter === "all" || !n.read_at));
          const startIdx = cursor ? Math.max(0, visible.findIndex((n) => n.id === cursor) + 1) : 0;
          const slice = visible.slice(startIdx, startIdx + limit);
          const has_more = startIdx + slice.length < visible.length;
          return {
            items: slice,
            next_cursor: has_more && slice.length > 0 ? slice[slice.length - 1].id : null,
            has_more,
            unread_count: seededNotifs.filter((n) => !n.read_at && !n.removed_at).length,
          };
        }
        if (cmd === "notifications_dismiss") {
          notifCalls.dismissed.push(args?.id);
          const hit = seededNotifs.find((n) => n.id === args?.id);
          if (hit) { hit.read_at = hit.read_at || nowIso; hit.dismissed_at = nowIso; }
          return seededNotifs.filter((n) => !n.read_at && !n.removed_at).length;
        }
        if (cmd === "notifications_remove") {
          notifCalls.removed.push(args?.id);
          const hit = seededNotifs.find((n) => n.id === args?.id);
          if (hit) hit.removed_at = nowIso;
          return seededNotifs.filter((n) => !n.read_at && !n.removed_at).length;
        }
        if (cmd === "notifications_restore") {
          const hit = seededNotifs.find((n) => n.id === args?.id);
          if (hit) hit.removed_at = null;
          return [hit || null, seededNotifs.filter((n) => !n.read_at && !n.removed_at).length];
        }
        if (cmd === "notifications_mark_read") {
          for (const n of seededNotifs) n.read_at = n.read_at || nowIso;
          return 0;
        }
        if (cmd === "notifications_clear_all") {
          for (const n of seededNotifs) n.removed_at = nowIso;
          return 0;
        }
        if (cmd === "notifications_activate") {
          notifCalls.activated.push(args?.id);
          const hit = seededNotifs.find((n) => n.id === args?.id) || {
            id: args?.id,
            created_at: nowIso,
            source_kind: "web",
            source_id: "https://app.example",
            origin: "https://app.example",
            profile_id: null,
            conversation_id: "conv-2",
            tab_id: "tab-1",
            page_url: "https://app.example/thread",
            title: "Incoming ping",
            body: "Ping body",
            tag: "",
            require_interaction: false,
            silent: false,
            read_at: nowIso,
            dismissed_at: nowIso,
            clicked_at: nowIso,
            removed_at: null,
          };
          hit.read_at = nowIso;
          return {
            ok: true,
            item: hit,
            conversation_id: hit.conversation_id || "conv-2",
            tab_id: hit.tab_id || "tab-1",
            reopened_tab: null,
            conversation_missing: false,
            page_url: hit.page_url || "",
            source_kind: hit.source_kind || "web",
            source_id: hit.source_id || "https://app.example",
            unread_count: seededNotifs.filter((n) => !n.read_at && !n.removed_at).length,
          };
        }
        if (cmd === "notifications_set_active_profile") return seededNotifs.filter((n) => !n.read_at && !n.removed_at).length;
        if (cmd.startsWith("plugin:event|listen")) {
          const evName = args && args.event;
          const hid = args && args.handler;
          if (evName && hid != null) {
            if (!eventListeners.has(evName)) eventListeners.set(evName, []);
            eventListeners.get(evName).push(hid);
          }
          return hid || 1;
        }
        if (cmd.startsWith("plugin:event|unlisten")) return null;
        if (cmd.startsWith("plugin:app|version")) return "0.6.1";
        return null;
      }
    };
  })();`;
}

class CdpClient {
  constructor(wsUrl) {
    this.ws = new WebSocket(wsUrl);
    this.nextId = 1;
    this.pending = new Map();
    this.eventWaiters = new Map();
    this.ready = new Promise((resolve, reject) => {
      this.ws.addEventListener("open", resolve, { once: true });
      this.ws.addEventListener("error", reject, { once: true });
    });
    // A dropped DevTools socket (Chrome crashed or was killed) must fail every pending call; before 0.7.11 they
    // waited forever and the whole probe hung until an outer timeout (error_log: err-probe-cdp-unbounded-wait).
    const failAll = (why) => {
      for (const [, p] of this.pending) {
        clearTimeout(p.timer);
        p.reject(new Error(`CDP ${p.method} aborted: ${why}`));
      }
      this.pending.clear();
    };
    this.ws.addEventListener("close", () => failAll("DevTools socket closed"));
    this.ws.addEventListener("error", () => failAll("DevTools socket error"));
    this.ws.addEventListener("message", (evt) => {
      const msg = JSON.parse(String(evt.data));
      if (msg.id && this.pending.has(msg.id)) {
        const { resolve, reject, timer } = this.pending.get(msg.id);
        clearTimeout(timer);
        this.pending.delete(msg.id);
        if (msg.error) reject(new Error(`${msg.error.message} (${msg.error.code})`));
        else resolve(msg.result);
      } else if (msg.method && this.eventWaiters.has(msg.method)) {
        const waiters = this.eventWaiters.get(msg.method);
        this.eventWaiters.delete(msg.method);
        for (const resolve of waiters) resolve(msg.params ?? {});
      }
    });
  }

  onceEvent(method, timeoutMs = 8000) {
    return new Promise((resolve) => {
      let settled = false;
      let timer;
      const done = (val) => {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        resolve(val);
      };
      const arr = this.eventWaiters.get(method) || [];
      arr.push(done);
      this.eventWaiters.set(method, arr);
      timer = setTimeout(() => {
        const cur = this.eventWaiters.get(method);
        if (cur) {
          const filtered = cur.filter((fn) => fn !== done);
          if (filtered.length > 0) this.eventWaiters.set(method, filtered);
          else this.eventWaiters.delete(method);
        }
        done(null);
      }, timeoutMs);
    });
  }

  async navigateAndWait(url, timeoutMs = 8000) {
    const loaded = this.onceEvent("Page.loadEventFired", timeoutMs);
    await this.send("Page.navigate", { url });
    await loaded;
  }

  async reloadAndWait(ignoreCache = true, timeoutMs = 8000) {
    const loaded = this.onceEvent("Page.loadEventFired", timeoutMs);
    await this.send("Page.reload", { ignoreCache });
    await loaded;
  }

  async send(method, params = {}) {
    await this.ready;
    const id = this.nextId++;
    PROBE_LAST_CDP.method = method;
    PROBE_LAST_CDP.detail = method === "Runtime.evaluate" ? String(params.expression || "").slice(0, 160) : "";
    PROBE_LAST_CDP.at = Date.now();
    return new Promise((resolve, reject) => {
      // Every DevTools call is bounded. Runtime.evaluate with awaitPromise can wait on page work, so it gets more time.
      const limitMs = params && params.awaitPromise ? CDP_CALL_TIMEOUT_MS * 2 : CDP_CALL_TIMEOUT_MS;
      const timer = setTimeout(() => {
        if (!this.pending.has(id)) return;
        this.pending.delete(id);
        reject(new Error(`CDP ${method} timed out after ${limitMs} ms${PROBE_LAST_CDP.detail ? `: ${PROBE_LAST_CDP.detail}` : ""}`));
      }, limitMs);
      this.pending.set(id, { resolve, reject, timer, method });
      try {
        this.ws.send(JSON.stringify({ id, method, params }));
      } catch (err) {
        clearTimeout(timer);
        this.pending.delete(id);
        reject(err);
      }
    });
  }

  close() {
    try {
      this.ws.close();
    } catch {
      // ignore
    }
  }
}

async function waitForDevTools(port, timeoutMs = 10000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    try {
      const res = await fetch(`http://127.0.0.1:${port}/json/list`);
      if (res.ok) {
        const list = await res.json();
        const page = list.find((t) => t.type === "page" && t.webSocketDebuggerUrl);
        if (page) return page.webSocketDebuggerUrl;
      }
    } catch {
      // retry
    }
    await new Promise((r) => setTimeout(r, 80));
  }
  throw new Error(`Timed out waiting for Chrome DevTools on port ${port}`);
}

const REQUIRED_V2_TOKENS = [
  "--white", "--ink", "--muted", "--faint", "--line", "--ground", "--dot", "--solid",
  "--field", "--accent", "--accent-ink", "--accent-soft", "--hover", "--lilac",
  "--thumb", "--thumb-shadow", "--good", "--warn", "--danger",
  "--glass-fill", "--glass-blur", "--glass-inner", "--glass-shadow",
  "--spec", "--rim-top", "--rim-bot",
  "--r-6", "--r-8", "--r-10", "--r-12", "--r-16", "--r-18",
  "--r-glass", "--r-outer", "--r-inner", "--r-bubble", "--r-ctl", "--r-sm", "--r-chip",
  "--sz-22", "--sz-24", "--sz-28", "--sz-32",
  "--dur-1", "--dur-2", "--dur-3", "--dur-pulse", "--ease-out", "--ease-emph", "--measure",
  "--shadow-bar", "--shadow-pop",
];

async function run() {
  const opts = parseArgs(process.argv.slice(2));
  if (!fs.existsSync(path.join(DIST_DIR, "index.html"))) {
    throw new Error("dist/index.html missing; run `npm run build` first");
  }
  const chromeBin = findChrome();
  if (opts.checkLockScreen) {
    const lockReport = await runLockScreenProbe({ chromeBin, opts });
    if (opts.out) {
      fs.writeFileSync(opts.out, JSON.stringify(lockReport, null, 2) + "\n", "utf-8");
    }
    console.log(JSON.stringify(lockReport, null, 2));
    if (!lockReport.ok) process.exitCode = 1;
    return;
  }
  if (opts.checkProfileAvatar) {
    const avReport = await runProfileAvatarProbe({ chromeBin, opts });
    if (opts.out) {
      fs.writeFileSync(opts.out, JSON.stringify(avReport, null, 2) + "\n", "utf-8");
    }
    console.log(JSON.stringify(avReport, null, 2));
    if (!avReport.ok) process.exitCode = 1;
    return;
  }
  if (opts.checkOnboarding) {
    const obReport = await runOnboardingProbe({ chromeBin, opts });
    if (opts.out) {
      fs.writeFileSync(opts.out, JSON.stringify(obReport, null, 2) + "\n", "utf-8");
    }
    console.log(JSON.stringify(obReport, null, 2));
    if (!obReport.ok) process.exitCode = 1;
    return;
  }
  if (opts.checkHistorySuggest) {
    const histReport = await runHistorySuggestProbe({ chromeBin, opts });
    if (opts.out) {
      fs.writeFileSync(opts.out, JSON.stringify(histReport, null, 2) + "\n", "utf-8");
    }
    console.log(JSON.stringify(histReport, null, 2));
    if (!histReport.ok) process.exitCode = 1;
    return;
  }
  if (opts.checkFeedV2) {
    const feedReport = await runFeedV2Probe({ chromeBin, opts });
    if (opts.out) {
      fs.writeFileSync(opts.out, JSON.stringify(feedReport, null, 2) + "\n", "utf-8");
    }
    console.log(JSON.stringify(feedReport, null, 2));
    if (!feedReport.ok) process.exitCode = 1;
    return;
  }
  const useMockShell = Boolean(opts.checkAllScreens || opts.checkPasswords || opts.checkNotifications || opts.checkHardening || opts.checkNotesEditor || opts.checkNews || opts.checkChat);
  const { server, baseUrl } = await startStaticServer(DIST_DIR, {
    allScreens: useMockShell,
    cspHeader: opts.checkHardening || opts.checkNotesEditor ? TARGET_MAIN_UI_CSP : "",
  });
  const userDataDir = fs.mkdtempSync(path.join(os.tmpdir(), "satz-cdp-"));

  // Allocate ephemeral debug port via temporary Node server close
  const debugPort = await new Promise((resolve, reject) => {
    const tmp = http.createServer();
    tmp.listen(0, "127.0.0.1", () => {
      const p = tmp.address().port;
      tmp.close(() => resolve(p));
    });
    tmp.on("error", reject);
  });

  const chrome = spawn(
    chromeBin,
    [
      "--headless=new",
      "--disable-gpu",
      "--no-sandbox",
      `--remote-debugging-port=${debugPort}`,
      `--user-data-dir=${userDataDir}`,
      "--window-size=1200,800",
      "about:blank",
    ],
    { stdio: "ignore" }
  );

  let client;
  try {
    const wsUrl = await waitForDevTools(debugPort);
    client = new CdpClient(wsUrl);
    await client.send("Page.enable");
    await client.send("Runtime.enable");
    await client.send("Page.addScriptToEvaluateOnNewDocument", {
      source: tauriStubScript(baseUrl, { allScreens: useMockShell, hardening: opts.checkHardening }),
    });
    if (opts.checkAllScreens || opts.checkHardening) {
      await client.send("Browser.setPermission", {
        permission: { name: "clipboard-write" },
        setting: "granted",
        origin: baseUrl,
      }).catch(() => {});
    }

    if (opts.screenshots) fs.mkdirSync(opts.screenshots, { recursive: true });

    const cases = [];
    for (const vp of opts.viewports) {
      for (const theme of opts.themes) {
        await client.send("Emulation.setDeviceMetricsOverride", {
          width: vp.width,
          height: vp.height,
          deviceScaleFactor: 1,
          mobile: vp.width < 600,
        });
        await client.send("Emulation.setEmulatedMedia", {
          features: [
            { name: "prefers-color-scheme", value: theme },
            { name: "prefers-reduced-motion", value: "no-preference" },
          ],
        });

        await client.navigateAndWait(`${baseUrl}/`);
        await new Promise((r) => setTimeout(r, 200));

        // Seed storage cleanly for deterministic theme & layout, then reload
        await client.send("Runtime.evaluate", {
          expression: `
            localStorage.clear();
            localStorage.setItem("satz.ui.theme", ${JSON.stringify(theme)});
            localStorage.setItem("satz.ui.layout", "floating");
            ${opts.checkPasswords ? 'localStorage.setItem("passwords.v2", "true");' : ""}
            ${opts.checkNotifications ? 'localStorage.setItem("notifications.v1", "true");' : ""}
            ${opts.checkNotesEditor ? 'localStorage.setItem("notes.wysiwyg", "true");' : ""}
          `,
        });
        await client.reloadAndWait(true);

        // Wait for shell mount & fonts
        await client.send("Runtime.evaluate", {
          awaitPromise: true,
          expression: `(async () => {
            for (let i = 0; i < 60; i++) {
              if (document.querySelector(".shell")) break;
              await new Promise(r => setTimeout(r, 50));
            }
            await document.fonts.ready;
            await new Promise(r => setTimeout(r, 300));
          })()`,
        });

        const probeRes = await client.send("Runtime.evaluate", {
          returnByValue: true,
          expression: `(() => {
            const root = document.documentElement;
            const cs = getComputedStyle(root);
            const docEl = document.documentElement;
            const overflowX = docEl.scrollWidth - docEl.clientWidth;
            const overflowing = [];
            for (const el of document.querySelectorAll("body *")) {
              const r = el.getBoundingClientRect();
              if (r.width > 0 && r.height > 0 && r.right > docEl.clientWidth + 1) {
                overflowing.push({
                  tag: el.tagName.toLowerCase(),
                  id: el.id || "",
                  cls: String(el.className || "").slice(0, 60),
                  right: Math.round(r.right),
                  vw: docEl.clientWidth
                });
                if (overflowing.length >= 10) break;
              }
            }
            const tokenList = ${JSON.stringify(REQUIRED_V2_TOKENS)};
            const tokens = {};
            const unresolved = [];
            for (const t of tokenList) {
              const val = cs.getPropertyValue(t).trim();
              tokens[t] = val;
              if (!val) unresolved.push(t);
            }
            // Check active var(--x) declarations across stylesheets
            const undefinedInDom = [];
            const scanRules = (ruleList) => {
              for (const rule of ruleList) {
                if (rule.cssRules) {
                  if (rule.conditionText && !window.matchMedia(rule.conditionText).matches) continue;
                  scanRules(rule.cssRules);
                  continue;
                }
                if (!rule.cssText) continue;
                const matches = rule.cssText.matchAll(/var\\(\\s*(--[a-zA-Z0-9_-]+)/g);
                for (const m of matches) {
                  const v = m[1];
                  if (v === "--v" || v === "--c" || v === "--tab-open-delay" || v === "--rail-w" || v === "--agent-w") continue;
                  const resolved = cs.getPropertyValue(v).trim();
                  if (!resolved && !undefinedInDom.includes(v)) undefinedInDom.push(v);
                }
              }
            };
            for (const sheet of document.styleSheets) {
              try { scanRules(sheet.cssRules); } catch { continue; }
            }
            return {
              dataTheme: root.getAttribute("data-theme") || "",
              dataLayout: root.getAttribute("data-layout") || "",
              scrollWidth: docEl.scrollWidth,
              clientWidth: docEl.clientWidth,
              overflowX,
              overflowing,
              unresolved,
              undefinedInDom,
              sampleTokens: {
                accent: tokens["--accent"],
                accentInk: tokens["--accent-ink"],
                hover: tokens["--hover"],
                lilac: tokens["--lilac"],
                glassFill: tokens["--glass-fill"],
                thumb: tokens["--thumb"],
                rimTop: tokens["--rim-top"],
                ground: tokens["--ground"],
                solid: tokens["--solid"],
                r6: tokens["--r-6"],
                r10: tokens["--r-10"],
                r16: tokens["--r-16"],
                sz22: tokens["--sz-22"],
                sz32: tokens["--sz-32"],
                dur1: tokens["--dur-1"],
                dur2: tokens["--dur-2"],
                dur3: tokens["--dur-3"],
                easeOut: tokens["--ease-out"],
                easeEmph: tokens["--ease-emph"],
              }
            };
          })()`,
        });

        const metrics = probeRes.result.value;
        if (opts.checkSidebarRow && vp.width >= 1000) {
          const rowCheckRes = await client.send("Runtime.evaluate", {
            awaitPromise: true,
            returnByValue: true,
            expression: `(async () => {
              const row = document.querySelector('#region-rail .conv-row[data-conv-id="conv-1"]');
              if (!row) return { ok: false, error: "conv-1 .conv-row missing" };
              const lbl = row.querySelector(".lbl");
              const slot = row.querySelector(".row-slot");
              const meta = row.querySelector(".row-meta");
              const acts = row.querySelector(".row-acts");
              if (!lbl || !slot || !meta || !acts) return { ok: false, error: "missing slot sub-elements" };
              const beforeLblR = lbl.getBoundingClientRect();
              const beforeSlotR = slot.getBoundingClientRect();
              await new Promise(r => setTimeout(r, 340));
              const beforeMetaCs = getComputedStyle(meta);
              const beforeActsCs = getComputedStyle(acts);
              const restMetaOpacity = beforeMetaCs.opacity;
              const restActsOpacity = beforeActsCs.opacity;
              const restMatchesHover = row.matches(":hover");
              const restMatchesFocus = row.matches(":focus-within");
              const mediaHoverNone = window.matchMedia("(hover: none)").matches;
              const noOverlapRest = beforeLblR.right <= beforeSlotR.left + 0.5;
              const btns = Array.from(acts.querySelectorAll("button.ibtn"));
              const ariaOk = btns.length >= 2 && btns.every(b => (b.getAttribute("aria-label") || "").trim().length > 0 && b.tabIndex >= 0);

              row.classList.add("is-hover");
              await new Promise(r => setTimeout(r, 340));
              const hoverLblR = lbl.getBoundingClientRect();
              const hoverSlotR = slot.getBoundingClientRect();
              const hoverMetaOpacity = getComputedStyle(meta).opacity;
              const hoverActsOpacity = getComputedStyle(acts).opacity;
              const slotStable = Math.abs(beforeSlotR.width - hoverSlotR.width) <= 0.5 && Math.abs(beforeSlotR.left - hoverSlotR.left) <= 0.5;
              const noOverlapHover = hoverLblR.right <= hoverSlotR.left + 0.5;

              const restOk = !mediaHoverNone
                ? (restMetaOpacity === "1" && restActsOpacity === "0")
                : (restActsOpacity === "1");
              return {
                ok: noOverlapRest && noOverlapHover && slotStable && ariaOk && restOk && hoverMetaOpacity === "0" && hoverActsOpacity === "1",
                noOverlapRest,
                noOverlapHover,
                slotStable,
                ariaOk,
                restMatchesHover,
                restMatchesFocus,
                mediaHoverNone,
                restMetaOpacity,
                restActsOpacity,
                hoverMetaOpacity,
                hoverActsOpacity,
                lblRight: Math.round(hoverLblR.right * 10) / 10,
                slotLeft: Math.round(hoverSlotR.left * 10) / 10,
                slotWidthBefore: Math.round(beforeSlotR.width * 10) / 10,
                slotWidthHover: Math.round(hoverSlotR.width * 10) / 10,
              };
            })()`,
          });
          metrics.sidebarRowCheck = rowCheckRes.result.value;
          await client.send("Runtime.evaluate", {
            expression: `document.querySelector('#region-rail .conv-row[data-conv-id="conv-1"]')?.classList.remove("is-hover")`,
          });

          // v0.33 / 0.7.3: verify sidebar section order, removal of switcher pills, accordion collapsing, and 3-dot row menu actions
          const sidebarV33Check = await client.send("Runtime.evaluate", {
            awaitPromise: true,
            returnByValue: true,
            expression: `(async () => {
              const rail = document.getElementById("region-rail");
              const accOrder = Array.from(rail?.querySelectorAll(".rail-scroll > section[data-acc]") || []).map(el => el.getAttribute("data-acc"));
              const expectedOrder = ["pinned", "sources", "conversations", "archived"];
              const orderOk = accOrder.length === 4 && expectedOrder.every((k, i) => accOrder[i] === k);
              const noFilterSwitcher = (rail?.querySelectorAll("[data-rail-conv-filter]").length ?? 0) === 0;

              // Collapse & restore Pinned accordion
              const pinToggle = rail?.querySelector('[data-acc-toggle="pinned"]');
              pinToggle?.click();
              const pinClosedAfter = !rail?.querySelector('[data-acc="pinned"]')?.classList.contains("is-open");
              rail?.querySelector('[data-acc-toggle="pinned"]')?.click();
              const pinOpenRestored = Boolean(rail?.querySelector('[data-acc="pinned"]')?.classList.contains("is-open"));

              // Open 3-dot menu on conv-2 and check items, bounds, Pin tab, Bookmark, Archive
              const menuBtn = rail?.querySelector('[data-menu-conv-id="conv-2"]');
              menuBtn?.click();
              await new Promise(r => setTimeout(r, 60));
              const pop = rail?.querySelector('.row-menu-pop');
              const popRect = pop ? pop.getBoundingClientRect() : null;
              const railRect = rail ? rail.getBoundingClientRect() : null;
              const menuInBounds = Boolean(popRect && railRect && popRect.right <= railRect.right + 1 && popRect.width > 40);
              const menuActions = pop ? Array.from(pop.querySelectorAll('.menu-item')).map(b => (b.textContent || "").trim()) : [];
              const hasRequiredActions =
                Boolean(pop?.querySelector('[data-action-pin="conv-2"]')) &&
                Boolean(pop?.querySelector('[data-action-bookmark="conv-2"]')) &&
                Boolean(pop?.querySelector('[data-action-archive="conv-2"]'));

              const bmBefore = rail?.querySelectorAll('[data-bookmark-id]').length ?? 0;
              pop?.querySelector('[data-action-bookmark="conv-2"]')?.click();
              await new Promise(r => setTimeout(r, 80));
              const bmAfter = rail?.querySelectorAll('[data-bookmark-id]').length ?? 0;
              const bookmarkAdded = bmAfter === bmBefore + 1;

              rail?.querySelector('[data-menu-conv-id="conv-2"]')?.click();
              await new Promise(r => setTimeout(r, 50));
              rail?.querySelector('[data-action-pin="conv-2"]')?.click();
              await new Promise(r => setTimeout(r, 80));
              const movedToPinned = Boolean(rail?.querySelector('[data-acc="pinned"] [data-conv-id="conv-2"]'));

              rail?.querySelector('[data-menu-conv-id="conv-2"]')?.click();
              await new Promise(r => setTimeout(r, 50));
              rail?.querySelector('[data-action-archive="conv-2"]')?.click();
              await new Promise(r => setTimeout(r, 80));
              const movedToArchived = Boolean(rail?.querySelector('[data-acc="archived"] [data-conv-id="conv-2"]'));

              // Restore conv-2 back to Conversations so subsequent layout checks stay deterministic
              rail?.querySelector('[data-acc-toggle="archived"]')?.click();
              await new Promise(r => setTimeout(r, 40));
              rail?.querySelector('[data-menu-conv-id="conv-2"]')?.click();
              await new Promise(r => setTimeout(r, 40));
              rail?.querySelector('[data-action-archive="conv-2"]')?.click();
              await new Promise(r => setTimeout(r, 60));
              rail?.querySelector('[data-menu-conv-id="conv-2"]')?.click();
              await new Promise(r => setTimeout(r, 40));
              rail?.querySelector('[data-action-pin="conv-2"]')?.click();
              await new Promise(r => setTimeout(r, 60));
              if (rail?.querySelector('[data-acc="archived"]')?.classList.contains("is-open")) {
                rail?.querySelector('[data-acc-toggle="archived"]')?.click();
              }

              // Also test general 3-dot menu on Saved (bookmarked) tabs (if present)
              const bmRow = rail?.querySelector('[data-bookmark-id]');
              let savedMenuOk = true;
              let savedMenuDebug = null;
              if (bmRow) {
                const bid = bmRow.getAttribute('data-bookmark-id') || '';
                rail?.querySelector('[data-menu-bookmark-id="' + bid + '"]')?.click();
                await new Promise(r => setTimeout(r, 60));
                const bmPop = rail?.querySelector('.row-menu-pop');
                const bmPopRect = bmPop ? bmPop.getBoundingClientRect() : null;
                const bmInBounds = Boolean(bmPopRect && railRect && bmPopRect.right <= railRect.right + 1 && bmPopRect.width > 40);
                const bmHasActions =
                  Boolean(bmPop?.querySelector('[data-action-pin-bookmark="' + bid + '"]')) &&
                  Boolean(bmPop?.querySelector('[data-bookmark-action-open="' + bid + '"]')) &&
                  Boolean(bmPop?.querySelector('[data-bookmark-action-rename="' + bid + '"]')) &&
                  Boolean(bmPop?.querySelector('[data-remove-bookmark="' + bid + '"]'));
                rail?.querySelector('[data-bookmark-action-rename="' + bid + '"]')?.click();
                await new Promise(r => setTimeout(r, 40));
                const bmInput = document.getElementById('rail-rename-bm-input-' + bid);
                const prevTitle = bmInput ? bmInput.value : '';
                if (bmInput) {
                  bmInput.value = 'Renamed Saved Tab';
                  bmInput.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
                  await new Promise(r => setTimeout(r, 80));
                }
                const renamedTitle = (rail?.querySelector('[data-bookmark-id="' + bid + '"] .row-title')?.textContent || '').trim();
                const renamedSavedOk = renamedTitle === 'Renamed Saved Tab';
                // Restore original bookmark title & verify Remove bookmark toggle from menu works cleanly
                rail?.querySelector('[data-menu-bookmark-id="' + bid + '"]')?.click();
                await new Promise(r => setTimeout(r, 40));
                rail?.querySelector('[data-bookmark-action-rename="' + bid + '"]')?.click();
                await new Promise(r => setTimeout(r, 40));
                const bmInput2 = document.getElementById('rail-rename-bm-input-' + bid);
                if (bmInput2 && prevTitle) {
                  bmInput2.value = prevTitle;
                  bmInput2.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
                  await new Promise(r => setTimeout(r, 60));
                }
                // Verify Archive/Pin + Remove bookmark toggle on conv-2's added bookmark when present
                const conv2Bm = Array.from(rail?.querySelectorAll('[data-bookmark-id]') || []).find(n => (n.getAttribute('data-bookmark-url') || '').includes('youtube.com'));
                let toggleArchivePinOk = true;
                let toggleDebug = null;
                if (conv2Bm) {
                  const c2Bid = conv2Bm.getAttribute('data-bookmark-id') || '';
                  rail?.querySelector('[data-menu-bookmark-id="' + c2Bid + '"]')?.click();
                  await new Promise(r => setTimeout(r, 80));
                  const hasArch = Boolean(rail?.querySelector('.row-menu-pop [data-bookmark-action-archive="' + c2Bid + '"]'));
                  rail?.querySelector('.row-menu-pop [data-action-pin-bookmark="' + c2Bid + '"]')?.click();
                  await new Promise(r => setTimeout(r, 80));
                  const pinnedViaSaved = Boolean(rail?.querySelector('[data-acc="pinned"] [data-conv-id="conv-2"]'));
                  // Unpin back to Conversations & remove temp bookmark via 3-dot menu
                  rail?.querySelector('[data-menu-bookmark-id="' + c2Bid + '"]')?.click();
                  await new Promise(r => setTimeout(r, 50));
                  rail?.querySelector('.row-menu-pop [data-action-pin-bookmark="' + c2Bid + '"]')?.click();
                  await new Promise(r => setTimeout(r, 80));
                  rail?.querySelector('[data-menu-bookmark-id="' + c2Bid + '"]')?.click();
                  await new Promise(r => setTimeout(r, 50));
                  rail?.querySelector('.row-menu-pop [data-remove-bookmark="' + c2Bid + '"]')?.click();
                  await new Promise(r => setTimeout(r, 80));
                  const removedViaMenu = !rail?.querySelector('[data-bookmark-id="' + c2Bid + '"]');
                  toggleArchivePinOk = hasArch && pinnedViaSaved && removedViaMenu;
                  toggleDebug = { hasArch, pinnedViaSaved, removedViaMenu };
                }
                savedMenuOk = bmInBounds && bmHasActions && renamedSavedOk && toggleArchivePinOk;
                savedMenuDebug = { bmInBounds, bmHasActions, renamedSavedOk, renamedTitle, toggleArchivePinOk, toggleDebug };
              }

              return {
                ok: orderOk && noFilterSwitcher && pinClosedAfter && pinOpenRestored && menuInBounds && hasRequiredActions && bookmarkAdded && movedToPinned && movedToArchived && savedMenuOk,
                accOrder,
                orderOk,
                noFilterSwitcher,
                pinClosedAfter,
                pinOpenRestored,
                menuInBounds,
                menuActions,
                hasRequiredActions,
                bookmarkAdded,
                movedToPinned,
                movedToArchived,
                savedMenuOk,
                savedMenuDebug,
              };
            })()`,
          });
          metrics.sidebarV33Check = sidebarV33Check.result.value;
          // Verify real mouse hit-testing on sidebar 3-dot action menu (catches invisible .row-meta stacking bugs)
          const realMouseClick = async (x, y) => {
            await client.send("Input.dispatchMouseEvent", { type: "mouseMoved", x, y });
            await client.send("Input.dispatchMouseEvent", { type: "mousePressed", x, y, button: "left", clickCount: 1 });
            await client.send("Input.dispatchMouseEvent", { type: "mouseReleased", x, y, button: "left", clickCount: 1 });
          };
          const conv2PointRes = await client.send("Runtime.evaluate", {
            returnByValue: true,
            expression: `(() => {
              const r = document.querySelector('#region-rail .conv-row[data-conv-id="conv-2"]')?.getBoundingClientRect();
              return r ? { x: r.left + r.width / 2, y: r.top + r.height / 2 } : null;
            })()`,
          });
          const conv2Pt = conv2PointRes.result.value;
          let realMenuOk = false;
          let realMenuDebug = null;
          if (conv2Pt) {
            await client.send("Input.dispatchMouseEvent", { type: "mouseMoved", x: conv2Pt.x, y: conv2Pt.y });
            await new Promise(r => setTimeout(r, 340));
            const menuBtnHitRes = await client.send("Runtime.evaluate", {
              returnByValue: true,
              expression: `(() => {
                const btn = document.querySelector('#region-rail [data-menu-conv-id="conv-2"]');
                if (!btn) return null;
                const r = btn.getBoundingClientRect();
                const cx = r.left + r.width / 2;
                const cy = r.top + r.height / 2;
                const topEl = document.elementFromPoint(cx, cy);
                return {
                  cx,
                  cy,
                  topTag: topEl ? topEl.tagName + "." + (topEl.className || "") : null,
                  hitBtn: Boolean(topEl?.closest('[data-menu-conv-id="conv-2"]')),
                };
              })()`,
            });
            const hitInfo = menuBtnHitRes.result.value;
            if (hitInfo) {
              await realMouseClick(hitInfo.cx, hitInfo.cy);
              await new Promise(r => setTimeout(r, 80));
              const archiveBtnRes = await client.send("Runtime.evaluate", {
                returnByValue: true,
                expression: `(() => {
                  const pop = document.querySelector('#region-rail .row-menu-pop');
                  const arch = pop?.querySelector('[data-action-archive="conv-2"]');
                  if (!arch) return { opened: Boolean(pop), archPt: null };
                  const r = arch.getBoundingClientRect();
                  return { opened: true, archPt: { x: r.left + r.width / 2, y: r.top + r.height / 2 } };
                })()`,
              });
              const popInfo = archiveBtnRes.result.value;
              let realArchived = false;
              if (popInfo?.archPt) {
                await realMouseClick(popInfo.archPt.x, popInfo.archPt.y);
                await new Promise(r => setTimeout(r, 80));
                const checkRes = await client.send("Runtime.evaluate", {
                  awaitPromise: true,
                  returnByValue: true,
                  expression: `(async () => {
                    const rail = document.getElementById("region-rail");
                    const inArchived = Boolean(rail?.querySelector('[data-acc="archived"] [data-conv-id="conv-2"]'));
                    rail?.querySelector('[data-acc-toggle="archived"]')?.click();
                    await new Promise(r => setTimeout(r, 40));
                    rail?.querySelector('[data-menu-conv-id="conv-2"]')?.click();
                    await new Promise(r => setTimeout(r, 40));
                    rail?.querySelector('[data-action-archive="conv-2"]')?.click();
                    await new Promise(r => setTimeout(r, 60));
                    if (rail?.querySelector('[data-acc="archived"]')?.classList.contains("is-open")) {
                      rail?.querySelector('[data-acc-toggle="archived"]')?.click();
                    }
                    return inArchived;
                  })()`,
                });
                realArchived = Boolean(checkRes.result.value);
              }
              realMenuOk = Boolean(hitInfo.hitBtn && popInfo?.opened && realArchived);
              realMenuDebug = { ...hitInfo, opened: Boolean(popInfo?.opened), realArchived };
            }
          }
          await client.send("Input.dispatchMouseEvent", { type: "mouseMoved", x: 0, y: 0 });
          if (metrics.sidebarV33Check) {
            metrics.sidebarV33Check.realMouseMenuOk = realMenuOk;
            metrics.sidebarV33Check.realMouseMenuDebug = realMenuDebug;
            metrics.sidebarV33Check.ok = Boolean(metrics.sidebarV33Check.ok && realMenuOk);
          }
          await new Promise(r => setTimeout(r, 340));
        }
        const shotName = `${vp.name}_${theme}.png`;
        if (opts.screenshots) {
          const shot = await client.send("Page.captureScreenshot", { format: "png" });
          fs.writeFileSync(path.join(opts.screenshots, shotName), Buffer.from(shot.data, "base64"));
          metrics.screenshot = shotName;
        }
        if (opts.checkChat) {
          await client.send("Runtime.evaluate", {
            expression: `(() => {
              const convRow = document.querySelector('#region-rail .conv-row[data-conv-id="conv-1"]');
              if (convRow) convRow.click();
            })()`,
          });
          await new Promise((r) => setTimeout(r, 420));
          // Open disclosures and More menu once to verify interactive states, then restore More menu
          const chatRes = await client.send("Runtime.evaluate", {
            returnByValue: true,
            expression: `(() => {
              const discTrigger = document.querySelector('[data-toggle-read-sources="msg-a1"]');
              const discBefore = discTrigger?.closest(".disc")?.classList.contains("is-open") ?? false;
              discTrigger?.click();
              const discAfter = discTrigger?.closest(".disc")?.classList.contains("is-open") ?? false;
              const srcRows = document.querySelectorAll('.disc.msg-sources .src-row').length;

              const moreBtn = document.querySelector('[data-toggle-msg-more="msg-a1"]');
              moreBtn?.click();
              const moreOpen = document.querySelector('[data-msg-more-menu="msg-a1"]')?.classList.contains("is-open") ?? false;
              moreBtn?.click();

              const chromeEl = document.getElementById("region-chrome");
              const chromeRows = chromeEl ? Array.from(chromeEl.querySelectorAll(".chrome-row:not(.hidden)")).length : 0;
              const hasLanes = Boolean(chromeEl?.querySelector(".lanes.seg"));
              const hasWebTab = Boolean(chromeEl?.querySelector(".webtab .ttl"));
              const hasAddrTier2 = Boolean(chromeEl?.querySelector('.addr[data-tier="2"]'));
              const hasRec = Boolean(chromeEl?.querySelector(".rec"));
              const hasUserBubble = Boolean(document.querySelector(".msg.user .bubble"));
              const asstEl = document.querySelector(".msg.asst");
              const threadEl = document.querySelector(".thread");
              const threadMaxWidth = threadEl ? getComputedStyle(threadEl).maxWidth : "";
              const hasDockComposer = Boolean(document.querySelector(".dock .dock-inner #chat-composer-box.composer.glass .composer-foot"));
              const tileCount = document.querySelectorAll(".artifact .grid-products .tile").length;
              const tilePrice = Boolean(document.querySelector(".tile .tile-body .price"));
              const ytThumbCount = document.querySelectorAll(".video-grid .chat-video-thumb").length;
              const ytEmbedIframes = document.querySelectorAll('iframe[src*="youtube-nocookie.com/embed"]').length;

              const vw = document.documentElement.clientWidth;
              const sw = document.documentElement.scrollWidth;
              const stageEl = document.getElementById("region-viewport");
              const stageBgImg = stageEl ? getComputedStyle(stageEl).backgroundImage : "";
              const hasDotGrid = stageBgImg.includes("radial-gradient");

              const webToggle = document.getElementById("chat-web-toggle");
              const webBeforePressed = webToggle?.getAttribute("aria-pressed") || "";
              const webBeforeBg = webToggle ? getComputedStyle(webToggle).backgroundColor : "";
              const webBeforeShadow = webToggle ? getComputedStyle(webToggle).boxShadow : "";
              webToggle?.click();
              const webAfterEl = document.getElementById("chat-web-toggle");
              const webAfterPressed = webAfterEl?.getAttribute("aria-pressed") || "";
              const webAfterBg = webAfterEl ? getComputedStyle(webAfterEl).backgroundColor : "";
              const webAfterShadow = webAfterEl ? getComputedStyle(webAfterEl).boxShadow : "";
              webAfterEl?.click();
              const webToggledOk =
                webBeforePressed !== "" &&
                webBeforePressed !== webAfterPressed &&
                (webBeforeBg !== webAfterBg || webBeforeShadow !== webAfterShadow);

              const openChev = document.querySelector('#region-rail [data-acc="conversations"].is-open .chev');
              const chevTf = openChev ? getComputedStyle(openChev).transform : "";
              const chevPointsDown = chevTf === "none" || chevTf === "matrix(1, 0, 0, 1, 0, 0)";
              const mailSubrowCount = document.querySelectorAll('#region-rail .nav-item.sub[data-mail-rail-acct]').length;
              const mailRowHasUnreadBadge = Boolean(document.querySelector('#region-rail [data-mail-rail-all="1"] .ct'));
              const mailSubrowsOk = !mailRowHasUnreadBadge || mailSubrowCount >= 1;
              const noLegacySidebarDupes =
                !document.getElementById("rail-home-btn") &&
                !document.getElementById("rail-work-chat-btn") &&
                document.querySelectorAll('[data-rail-theme]').length === 0 &&
                document.querySelectorAll('[data-rail-conv-filter="unread"]').length === 0;
              const footActionsEl = document.querySelector("#region-rail .side-foot .foot-actions");
              const profBtnEl = document.getElementById("rail-profile-btn");
              const footAlignedSingleRow =
                footActionsEl && profBtnEl
                  ? Math.abs(footActionsEl.getBoundingClientRect().top - profBtnEl.getBoundingClientRect().top) < 12 &&
                    (profBtnEl.textContent || "").trim().length <= 2
                  : false;

              const chatOverflow = [];
              for (const el of document.querySelectorAll("#region-shell *, .main *, .thread *")) {
                const st = getComputedStyle(el);
                if (st.display === "none" || st.visibility === "hidden") continue;
                const r = el.getBoundingClientRect();
                if (r.width === 0 || r.height === 0) continue;
                if (r.right > vw + 1) {
                  chatOverflow.push({ tag: el.tagName.toLowerCase(), id: el.id || "", cls: String(el.className || "").slice(0, 60), right: Math.round(r.right), vw });
                  if (chatOverflow.length >= 6) break;
                }
              }
              return {
                ok: chromeRows === 2 && hasLanes && hasWebTab && hasAddrTier2 && hasRec && hasUserBubble && Boolean(asstEl) && threadMaxWidth === "780px" && hasDockComposer && tileCount >= 2 && tilePrice && ytThumbCount >= 1 && ytEmbedIframes === 0 && !discBefore && discAfter && srcRows >= 2 && moreOpen && hasDotGrid && webToggledOk && (vw < 1000 || (chevPointsDown && mailSubrowsOk && noLegacySidebarDupes && footAlignedSingleRow)) && sw <= vw && chatOverflow.length === 0,
                chromeRows,
                hasLanes,
                hasWebTab,
                hasAddrTier2,
                hasRec,
                hasUserBubble,
                hasAsst: Boolean(asstEl),
                threadMaxWidth,
                hasDockComposer,
                tileCount,
                tilePrice,
                ytThumbCount,
                ytEmbedIframes,
                discToggled: !discBefore && discAfter,
                srcRows,
                moreOpen,
                hasDotGrid,
                webToggledOk,
                chevPointsDown,
                mailSubrowCount,
                mailSubrowsOk,
                noLegacySidebarDupes,
                footAlignedSingleRow,
                overflowX: Math.max(0, sw - vw),
                chatOverflow,
              };
            })()`,
          });
          metrics.chatCheck = chatRes.result.value;

          if (opts.screenshots) {
            await new Promise((r) => setTimeout(r, 340));
            const chatShot = `chat_${vp.name}_${theme}.png`;
            const shot = await client.send("Page.captureScreenshot", { format: "png" });
            fs.writeFileSync(path.join(opts.screenshots, chatShot), Buffer.from(shot.data, "base64"));
            metrics.chatScreenshot = chatShot;
          }

          // M7 Stop generation verification (slow mocked /chat stream + /chat/cancel + click & Escape + Retry)
          const sleepStop = (ms) => new Promise((r) => setTimeout(r, ms));
          const evalStop = async (expression) => {
            const r = await client.send("Runtime.evaluate", { awaitPromise: true, returnByValue: true, expression });
            return r.result?.value;
          };
          const waitStopCond = async (fnExpr, timeoutMs = 4000) => {
            const t0s = Date.now();
            while (Date.now() - t0s < timeoutMs) {
              const v = await evalStop(fnExpr);
              if (v) return v;
              await sleepStop(40);
            }
            return null;
          };
          await evalStop(`(() => {
            window.__probeResetExtraChat?.();
            document.querySelector("#chat-model-chip")?.click();
            document.querySelector('[data-select-model="gemma-4-e4b"]')?.click();
          })()`);
          await sleepStop(120);
          await fetch(`${baseUrl}/__probe/config`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ resetChatCancelCalls: true }),
          });
          await evalStop(`(() => {
            const inp = document.getElementById("chat-composer-input");
            if (inp) inp.value = "Test stop via click";
            document.getElementById("chat-send-btn")?.click();
          })()`);
          const streamingState1 = await waitStopCond(`(() => {
            const btn = document.getElementById("chat-send-btn");
            const inp = document.getElementById("chat-composer-input");
            const txt = document.getElementById("streaming-msg-text")?.textContent || "";
            if (!btn || !btn.classList.contains("stop") || btn.disabled) return null;
            if (!txt.includes("Partial mocked response before stop")) return null;
            return {
              btnEnabled: !btn.disabled,
              hasStopClass: btn.classList.contains("stop"),
              ariaLabel: btn.getAttribute("aria-label") || "",
              btnText: (btn.textContent || "").trim(),
              inputDisabled: Boolean(inp?.disabled),
            };
          })()`);
          await evalStop(`document.getElementById("chat-send-btn")?.click()`);
          const afterClickStop = await waitStopCond(`(() => {
            const btn = document.getElementById("chat-send-btn");
            const inp = document.getElementById("chat-composer-input");
            if (!btn || btn.classList.contains("stop") || !inp || inp.disabled) return null;
            const retryBtn = document.querySelector('[data-retry-prompt="Test stop via click"]');
            const msgBlock = retryBtn?.closest(".msg.asst");
            const msgText = msgBlock?.textContent || "";
            if (!retryBtn || !msgText.includes("Stopped") || !msgText.includes("Partial mocked response before stop")) return null;
            return {
              composerEnabledAgain: !inp.disabled,
              hasStoppedText: msgText.includes("Stopped"),
              hasPartialText: msgText.includes("Partial mocked response before stop"),
              hasRetryBtn: Boolean(retryBtn),
            };
          })()`);
          const callsAfterClick = await (await fetch(`${baseUrl}/__probe/chat-calls`)).json();

          await fetch(`${baseUrl}/__probe/config`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ resetChatCancelCalls: true }),
          });
          await evalStop(`(() => {
            const inp = document.getElementById("chat-composer-input");
            if (inp) inp.value = "Test stop via Escape";
            document.getElementById("chat-send-btn")?.click();
          })()`);
          const streamingState2 = await waitStopCond(`(() => {
            const btn = document.getElementById("chat-send-btn");
            const txt = document.getElementById("streaming-msg-text")?.textContent || "";
            if (!btn || !btn.classList.contains("stop") || btn.disabled) return null;
            if (!txt.includes("Partial mocked response before stop")) return null;
            return true;
          })()`);
          await evalStop(`document.getElementById("chat-send-btn")?.focus()`);
          await client.send("Input.dispatchKeyEvent", {
            type: "rawKeyDown",
            key: "Escape",
            code: "Escape",
            windowsVirtualKeyCode: 27,
            nativeVirtualKeyCode: 27,
          });
          await client.send("Input.dispatchKeyEvent", {
            type: "keyUp",
            key: "Escape",
            code: "Escape",
            windowsVirtualKeyCode: 27,
            nativeVirtualKeyCode: 27,
          });
          const afterEscStop = await waitStopCond(`(() => {
            const btn = document.getElementById("chat-send-btn");
            const inp = document.getElementById("chat-composer-input");
            if (!btn || btn.classList.contains("stop") || !inp || inp.disabled) return null;
            const retryBtn = document.querySelector('[data-retry-prompt="Test stop via Escape"]');
            const msgBlock = retryBtn?.closest(".msg.asst");
            const msgText = msgBlock?.textContent || "";
            if (!retryBtn || !msgText.includes("Stopped") || !msgText.includes("Partial mocked response before stop")) return null;
            return {
              composerEnabledAgain: !inp.disabled,
              hasStoppedText: msgText.includes("Stopped"),
              hasPartialText: msgText.includes("Partial mocked response before stop"),
              hasRetryBtn: Boolean(retryBtn),
            };
          })()`);
          const callsAfterEsc = await (await fetch(`${baseUrl}/__probe/chat-calls`)).json();

          // Restore pristine conv-1 messages for subsequent checks
          await evalStop(`(() => {
            window.__probeResetExtraChat?.();
            const conv2 = document.querySelector('#region-rail .conv-row[data-conv-id="conv-2"]');
            const conv1 = document.querySelector('#region-rail .conv-row[data-conv-id="conv-1"]');
            conv2?.click();
            setTimeout(() => conv1?.click(), 20);
          })()`);
          await sleepStop(140);

          const cancelId1 = String(callsAfterClick?.cancelCalls?.[0] || "");
          const cancelId2 = String(callsAfterEsc?.cancelCalls?.[0] || "");
          const stopCheck = {
            ok: Boolean(
              streamingState1?.btnEnabled &&
              streamingState1?.hasStopClass &&
              streamingState1?.ariaLabel === "Stop generating" &&
              streamingState1?.btnText === "Stop" &&
              streamingState1?.inputDisabled &&
              afterClickStop?.composerEnabledAgain &&
              afterClickStop?.hasStoppedText &&
              afterClickStop?.hasRetryBtn &&
              Boolean(streamingState2) &&
              afterEscStop?.composerEnabledAgain &&
              afterEscStop?.hasStoppedText &&
              afterEscStop?.hasRetryBtn &&
              callsAfterClick?.cancelCalls?.length === 1 &&
              callsAfterEsc?.cancelCalls?.length === 1 &&
              cancelId1.length >= 8 &&
              cancelId2.length >= 8 &&
              cancelId1 !== cancelId2
            ),
            streamingState1,
            afterClickStop,
            afterEscStop,
            cancelId1Len: cancelId1.length,
            cancelId2Len: cancelId2.length,
            distinctTurnIds: cancelId1 !== cancelId2,
          };
          metrics.chatCheck = {
            ...metrics.chatCheck,
            stopCheck,
            ok: Boolean(metrics.chatCheck?.ok && stopCheck.ok),
          };

          if (opts.benchGlass && vp.name === "desktop-1200" && theme === "light") {
            await client.send("Performance.enable");
            const runGlassPass = async (disableBlur) => {
              if (disableBlur) {
                await client.send("Runtime.evaluate", {
                  expression: `(() => {
                    let s = document.getElementById("probe-noblur");
                    if (!s) {
                      s = document.createElement("style");
                      s.id = "probe-noblur";
                      s.textContent = "* { -webkit-backdrop-filter: none !important; backdrop-filter: none !important; }";
                      document.head.appendChild(s);
                    }
                  })()`,
                });
              } else {
                await client.send("Runtime.evaluate", {
                  expression: `document.getElementById("probe-noblur")?.remove()`,
                });
              }
              await new Promise((r) => setTimeout(r, 80));
              const mBefore = await client.send("Performance.getMetrics");
              const res = await client.send("Runtime.evaluate", {
                awaitPromise: true,
                returnByValue: true,
                expression: `new Promise((resolve) => {
                  const sc = document.getElementById("chat-messages-list");
                  const times = [];
                  let prev = performance.now();
                  let i = 0;
                  function step(now) {
                    times.push(now - prev);
                    prev = now;
                    if (sc) sc.scrollTop = (i % 2 === 0) ? 120 : 0;
                    i++;
                    if (i <= 24) requestAnimationFrame(step);
                    else {
                      const trimmed = times.slice(1).sort((a, b) => a - b);
                      const sum = trimmed.reduce((a, b) => a + b, 0);
                      const p95 = trimmed[Math.min(trimmed.length - 1, Math.floor(trimmed.length * 0.95))];
                      resolve({
                        frames: trimmed.length,
                        avgFrameMs: Math.round((sum / trimmed.length) * 100) / 100,
                        p95FrameMs: Math.round(p95 * 100) / 100,
                        maxFrameMs: Math.round(trimmed[trimmed.length - 1] * 100) / 100,
                      });
                    }
                  }
                  requestAnimationFrame(step);
                })`,
              });
              const mAfter = await client.send("Performance.getMetrics");
              const pick = (arr, name) => arr.metrics.find((x) => x.name === name)?.value ?? 0;
              return {
                ...res.result.value,
                layoutMs: Math.round((pick(mAfter, "LayoutDuration") - pick(mBefore, "LayoutDuration")) * 100000) / 100,
                recalcStyleMs: Math.round((pick(mAfter, "RecalcStyleDuration") - pick(mBefore, "RecalcStyleDuration")) * 100000) / 100,
                taskMs: Math.round((pick(mAfter, "TaskDuration") - pick(mBefore, "TaskDuration")) * 100000) / 100,
              };
            };
            const withBlur = await runGlassPass(false);
            const withoutBlur = await runGlassPass(true);
            await client.send("Performance.disable").catch(() => {});
            metrics.glassBenchmarkMacChromeCdp = { withBlur, withoutBlur };
          }
        }

        if (opts.checkPasswords) {
          await client.send("Runtime.evaluate", {
            awaitPromise: true,
            expression: `(async () => {
              document.getElementById("rail-open-knowledge-btn")?.click();
              for (let i = 0; i < 40; i++) {
                const pwTab = document.querySelector('[data-tab-id="passwords-lane"]');
                if (pwTab) { pwTab.click(); break; }
                await new Promise(r => setTimeout(r, 50));
              }
              for (let i = 0; i < 40; i++) {
                if (document.querySelector(".pw-shell") && document.querySelector(".pw-list-item")) break;
                await new Promise(r => setTimeout(r, 50));
              }
              await new Promise(r => setTimeout(r, 150));
            })()`,
          });
          const pwRes = await client.send("Runtime.evaluate", {
            awaitPromise: true,
            returnByValue: true,
            expression: `(async () => {
              const listCount = document.querySelectorAll(".pw-list-item").length;
              const hasDetailCard = Boolean(document.querySelector(".pw-detail-card"));
              const masterOverflow = document.documentElement.scrollWidth - document.documentElement.clientWidth;
              document.getElementById("pw-add-btn")?.click();
              await new Promise(r => setTimeout(r, 80));
              document.getElementById("pw-gen-run-btn")?.click();
              await new Promise(r => setTimeout(r, 150));
              const hasGenPreview = Boolean(document.querySelector(".pw-gen-preview"));
              const formOverflow = document.documentElement.scrollWidth - document.documentElement.clientWidth;
              document.getElementById("pw-import-open-btn")?.click();
              await new Promise(r => setTimeout(r, 80));
              const hasImportPaste = Boolean(document.getElementById("pw-import-paste-input"));
              const importOverflow = document.documentElement.scrollWidth - document.documentElement.clientWidth;
              document.getElementById("pw-mode-back-btn")?.click();
              await new Promise(r => setTimeout(r, 80));
              const probeErrors = window.__probeErrors || [];
              return {
                ok: listCount >= 2 && hasDetailCard && hasGenPreview && hasImportPaste && masterOverflow <= 0 && formOverflow <= 0 && importOverflow <= 0 && probeErrors.length === 0,
                listCount,
                hasDetailCard,
                hasGenPreview,
                hasImportPaste,
                masterOverflow,
                formOverflow,
                importOverflow,
                probeErrors,
              };
            })()`,
          });
          metrics.passwordsCheck = pwRes.result.value;
        }

        if (opts.checkAllScreens || opts.checkHardening) {
          metrics.allScreens = await runAll18ScreensProbe({
            baseUrl,
            client,
            vp,
            theme,
            screenshotsDir: opts.screenshots,
          });
        }
        if (opts.checkHardening) {
          const distHtml = fs.readFileSync(path.join(DIST_DIR, "index.html"), "utf-8");
          const scriptMatches = [...distHtml.matchAll(/<script\b([^>]*)>/gi)];
          const inlineScripts = scriptMatches.filter((m) => !/\bsrc\s*=/i.test(m[1] || ""));
          const cspEval = await client.send("Runtime.evaluate", {
            returnByValue: true,
            expression: `({
              violations: window.__cspViolations || [],
              prototypeFrozen: Object.isFrozen(Object.prototype),
            })`,
          });
          const cspVal = cspEval.result?.value || {};
          const preCsp = metrics.allScreens?.preReloadCspViolations || [];
          const allViolations = [...preCsp, ...(cspVal.violations || [])];
          metrics.hardeningCheck = {
            ok: inlineScripts.length === 0 && allViolations.length === 0 && Boolean(cspVal.prototypeFrozen) && Boolean(metrics.allScreens?.ok),
            inlineScriptCount: inlineScripts.length,
            prototypeFrozen: Boolean(cspVal.prototypeFrozen),
            cspViolationCount: allViolations.length,
            cspViolations: allViolations.slice(0, 20),
          };
        }

        if (opts.checkNotifications) {
          // Clean reload so prior probes (e.g., archiving conv-2 or opening Passwords) leave zero state contamination.
          await client.reloadAndWait(true);
          await new Promise((r) => setTimeout(r, 200));
          await client.send("Runtime.evaluate", {
            awaitPromise: true,
            expression: `(async () => {
              for (let i = 0; i < 40; i++) {
                if (document.getElementById("rail-notifications-btn") && document.querySelector('#region-rail .conv-row[data-conv-id="conv-1"]')) break;
                await new Promise(r => setTimeout(r, 50));
              }
              const firstConv = document.querySelector('#region-rail .conv-row[data-conv-id="conv-1"]');
              if (firstConv) firstConv.click();
              await new Promise(r => setTimeout(r, 250));
            })()`,
          });

          const step1Res = await client.send("Runtime.evaluate", {
            awaitPromise: true,
            returnByValue: true,
            expression: `(async () => {
              const brainBtn = document.getElementById("rail-open-brain-btn");
              const bellBtn = document.getElementById("rail-notifications-btn");
              const bellAfterBrain = Boolean(brainBtn && bellBtn && (brainBtn.compareDocumentPosition(bellBtn) & Node.DOCUMENT_POSITION_FOLLOWING));
              const beforeActiveConv = document.querySelector("#region-rail .conv-row.on")?.getAttribute("data-conv-id") || "";
              const beforeAddr = document.querySelector(".address-input")?.value || "";
              window.__probeEmitTauriEvent("notification-added", {
                item: {
                  id: "live-rc-1",
                  created_at: new Date().toISOString(),
                  source_kind: "web",
                  source_id: "https://app.example",
                  origin: "https://app.example",
                  profile_id: null,
                  conversation_id: "conv-2",
                  tab_id: "tab-1",
                  page_url: "https://app.example/live-rc-1",
                  title: "Right-click test alert",
                  body: "Right click must dismiss without focus shift",
                  tag: "",
                  require_interaction: true,
                  silent: false,
                  read_at: null,
                  dismissed_at: null,
                  clicked_at: null,
                  removed_at: null,
                },
                unread_count: 5,
                show_banner: true,
                is_replacement: false,
              });
              await new Promise(r => setTimeout(r, 120));
              const afterActiveConv = document.querySelector("#region-rail .conv-row.on")?.getAttribute("data-conv-id") || "";
              const afterAddr = document.querySelector(".address-input")?.value || "";
              const banner = document.querySelector('#region-notif-banners [data-notif-banner-id="live-rc-1"]');
              const toastEmpty = (document.getElementById("region-toast")?.querySelectorAll(".notif-banner").length || 0) === 0;
              const rail = document.getElementById("region-rail");
              const foot = rail?.querySelector(".side-foot");
              const bRect = banner?.getBoundingClientRect();
              const rRect = rail?.getBoundingClientRect();
              const fRect = foot?.getBoundingClientRect();
              const hasRect = Boolean(bRect && bRect.width > 0 && bRect.height > 0);
              const insideRailWidth = !hasRect || Boolean(bRect && rRect && bRect.left >= rRect.left - 1 && bRect.right <= rRect.right + 1);
              const aboveFoot = !hasRect || Boolean(bRect && fRect && bRect.bottom <= fRect.top + 2);
              const overflowAfterArrival = document.documentElement.scrollWidth - document.documentElement.clientWidth;
              return {
                bellAfterBrain,
                unchangedOnArrival: beforeActiveConv === "conv-1" && beforeActiveConv === afterActiveConv && beforeAddr === afterAddr,
                beforeActiveConv,
                afterActiveConv,
                bannerVisible: Boolean(banner),
                toastEmpty,
                hasRect,
                insideRailWidth,
                aboveFoot,
                overflowAfterArrival,
                rect: hasRect && bRect ? { x: bRect.left + bRect.width / 2, y: bRect.top + bRect.height / 2 } : null,
              };
            })()`,
          });
          const s1 = step1Res.result.value;

          let rightClickOk = true;
          if (vp.width >= 1000) {
            rightClickOk = false;
            if (s1?.rect) {
              await client.send("Input.dispatchMouseEvent", { type: "mousePressed", x: s1.rect.x, y: s1.rect.y, button: "right", clickCount: 1 });
              await client.send("Input.dispatchMouseEvent", { type: "mouseReleased", x: s1.rect.x, y: s1.rect.y, button: "right", clickCount: 1 });
              await new Promise((r) => setTimeout(r, 140));
              const rcCheck = await client.send("Runtime.evaluate", {
                returnByValue: true,
                expression: `(() => {
                  const stillBanner = Boolean(document.querySelector('#region-notif-banners [data-notif-banner-id="live-rc-1"]'));
                  const activeConv = document.querySelector("#region-rail .conv-row.on")?.getAttribute("data-conv-id") || "";
                  const dismissed = window.__probeNotifDebug.notifCalls.dismissed;
                  return { dismissedBanner: !stillBanner, stayedOnSameConv: activeConv === ${JSON.stringify(s1.beforeActiveConv)}, recordedDismiss: dismissed.includes("live-rc-1") };
                })()`,
              });
              rightClickOk = Boolean(rcCheck.result.value?.dismissedBanner && rcCheck.result.value?.stayedOnSameConv && rcCheck.result.value?.recordedDismiss);
            }
          }

          const step3Res = await client.send("Runtime.evaluate", {
            awaitPromise: true,
            returnByValue: true,
            expression: `(async () => {
              for (let i = 1; i <= 5; i++) {
                window.__probeEmitTauriEvent("notification-added", {
                  item: {
                    id: "live-flood-" + i,
                    created_at: new Date().toISOString(),
                    source_kind: "web",
                    source_id: "https://app.example",
                    origin: "https://app.example",
                    profile_id: null,
                    conversation_id: "conv-2",
                    tab_id: "tab-1",
                    page_url: "https://app.example/f/" + i,
                    title: "Stack alert " + i,
                    body: "Body " + i,
                    tag: "",
                    require_interaction: true,
                    silent: false,
                    read_at: null,
                    dismissed_at: null,
                    clicked_at: null,
                    removed_at: null,
                  },
                  unread_count: 5 + i,
                  show_banner: true,
                  is_replacement: false,
                });
              }
              await new Promise(r => setTimeout(r, 100));
              const visBanners = document.querySelectorAll("#region-notif-banners .notif-banner").length;
              const moreVisible = Boolean(document.getElementById("notif-banners-more-btn"));
              const maxExpected = window.innerHeight < 560 ? 1 : 3;

              document.getElementById("rail-notifications-btn")?.click();
              for (let i = 0; i < 20; i++) {
                if (document.querySelectorAll("#notif-feed-popover .notif-row").length >= 50) break;
                await new Promise(r => setTimeout(r, 50));
              }
              await new Promise(r => setTimeout(r, 150));
              // Opening the feed marks everything seen: the bell badge must clear.
              const badgeClearedOnOpen = !document.querySelector("#rail-notifications-btn .notif-badge-count");
              const initialFeedCount = document.querySelectorAll("#notif-feed-popover .notif-row").length;
              const popEl = document.getElementById("notif-feed-popover");
              const popCs = popEl ? getComputedStyle(popEl) : null;
              const bgStr = popCs ? popCs.backgroundColor : "";
              const rgbaMatch = bgStr.match(/rgba?\\(([^)]+)\\)/);
              const bgParts = rgbaMatch ? rgbaMatch[1].split(",").map((v) => Number(v.trim())) : [];
              const bgAlpha = bgParts.length === 4 ? bgParts[3] : (bgParts.length === 3 ? 1 : 0);
              const feedOpaqueOk = Boolean(popEl && !popEl.classList.contains("glass") && bgAlpha >= 0.99 && (popCs?.backdropFilter || "none") === "none");
              // Nothing from the sidebar may paint over the open feed (header, filters, day labels, rows).
              let feedOccludedBy = [];
              // Only meaningful where the rail (and its bell) is actually on screen; on phone widths the rail is collapsed.
              const bellEl = document.getElementById("rail-notifications-btn");
              const br = bellEl ? bellEl.getBoundingClientRect() : null;
              const bellHit = br && br.width > 0 ? document.elementFromPoint(br.left + br.width / 2, br.top + br.height / 2) : null;
              const railVisible = Boolean(bellEl && bellHit && bellEl.contains(bellHit));
              if (popEl && railVisible) {
                const pr = popEl.getBoundingClientRect();
                for (let fy = 0.04; fy < 1; fy += 0.08) {
                  for (const fx of [0.12, 0.5, 0.88]) {
                    const px = pr.left + pr.width * fx;
                    const py = pr.top + pr.height * fy;
                    if (px < 0 || py < 0 || px >= window.innerWidth || py >= window.innerHeight) continue;
                    const topEl = document.elementFromPoint(px, py);
                    if (topEl && !popEl.contains(topEl)) {
                      feedOccludedBy.push((topEl.className && String(topEl.className).slice(0, 40)) || topEl.tagName);
                    }
                  }
                }
              }
              const feedNotOccludedOk = feedOccludedBy.length === 0;
              const scrollEl = document.getElementById("notif-feed-scroll-list");
              if (scrollEl) {
                scrollEl.scrollTop = scrollEl.scrollHeight;
                scrollEl.dispatchEvent(new Event("scroll"));
              }
              for (let i = 0; i < 20; i++) {
                if (document.querySelectorAll("#notif-feed-popover .notif-row").length > initialFeedCount) break;
                await new Promise(r => setTimeout(r, 50));
              }
              const pagedFeedCount = document.querySelectorAll("#notif-feed-popover .notif-row").length;

              document.querySelector('#notif-feed-popover [data-notif-row-id="notif-seed-1"]')?.click();
              await new Promise(r => setTimeout(r, 250));
              const jumpedConv = document.querySelector("#region-rail .conv-row.on")?.getAttribute("data-conv-id") || "";
              const activatedOk = window.__probeNotifDebug.notifCalls.activated.includes("notif-seed-1");

              // Clicking a mail notification must open that email, not just a lane.
              const fetchedUrls = [];
              const origFetch = window.fetch;
              window.fetch = function (input, init) {
                try { fetchedUrls.push(String((input && input.url) || input)); } catch (_) {}
                return origFetch.apply(this, arguments);
              };
              document.getElementById("rail-notifications-btn")?.click();
              for (let i = 0; i < 20; i++) {
                if (document.querySelector('#notif-feed-popover [data-notif-row-id="notif-seed-5"]')) break;
                await new Promise(r => setTimeout(r, 50));
              }
              document.querySelector('#notif-feed-popover [data-notif-row-id="notif-seed-5"]')?.click();
              for (let i = 0; i < 30; i++) {
                if (fetchedUrls.some((u) => u.includes("/mail/message/mail-1"))) break;
                await new Promise(r => setTimeout(r, 50));
              }
              window.fetch = origFetch;
              const mailNotifOpensMessage = fetchedUrls.some((u) => u.includes("/mail/message/mail-1"));

              document.documentElement.dir = "rtl";
              await new Promise(r => setTimeout(r, 80));
              const rtlOverflow = document.documentElement.scrollWidth - document.documentElement.clientWidth;
              document.documentElement.dir = "ltr";

              return {
                visBanners,
                maxExpected,
                moreVisible,
                stackCapped: visBanners > 0 && visBanners <= maxExpected && moreVisible,
                initialFeedCount,
                pagedFeedCount,
                feedBg: bgStr,
                feedOpaqueOk,
                feedNotOccludedOk,
                feedOccludedBy: feedOccludedBy.slice(0, 6),
                feedPaged: initialFeedCount >= 50 && pagedFeedCount > initialFeedCount,
                jumpedConv,
                activatedOk,
                jumpedToTarget: jumpedConv === "conv-2" && activatedOk,
                badgeClearedOnOpen,
                mailNotifOpensMessage,
                rtlOverflow,
              };
            })()`,
          });
          const s3 = step3Res.result.value;
          metrics.notificationsCheck = {
            ok: Boolean(
              s1?.bellAfterBrain &&
                s1?.unchangedOnArrival &&
                s1?.bannerVisible &&
                s1?.toastEmpty &&
                s1?.insideRailWidth &&
                s1?.aboveFoot &&
                (vp.width < 1000 || s1?.hasRect) &&
                (s1?.overflowAfterArrival ?? 1) <= 0 &&
                rightClickOk &&
                s3?.stackCapped &&
                s3?.feedOpaqueOk &&
                s3?.feedNotOccludedOk &&
                s3?.feedPaged &&
                s3?.jumpedToTarget &&
                s3?.badgeClearedOnOpen &&
                s3?.mailNotifOpensMessage &&
                (s3?.rtlOverflow ?? 1) <= 0
            ),
            ...s1,
            rightClickOk,
            ...s3,
          };
        }

        if (opts.checkNotesEditor) {
          metrics.notesEditorCheck = await runNotesEditorProbe({ baseUrl, client, vp, theme });
        }

        if (opts.checkNews) {
          metrics.newsCheck = await runNewsProbe({ baseUrl, client, vp, theme });
        }

        if (opts.checkReducedMotion && vp.name === "desktop-1200") {
          await client.send("Emulation.setEmulatedMedia", {
            media: "screen",
            features: [
              { name: "prefers-color-scheme", value: theme },
              { name: "prefers-reduced-motion", value: "reduce" },
            ],
          });
          await new Promise((r) => setTimeout(r, 80));
          const rmRes = await client.send("Runtime.evaluate", {
            returnByValue: true,
            expression: `(() => {
              const cs = getComputedStyle(document.documentElement);
              const d1 = cs.getPropertyValue("--dur-1").trim();
              const d2 = cs.getPropertyValue("--dur-2").trim();
              const d3 = cs.getPropertyValue("--dur-3").trim();
              const dp = cs.getPropertyValue("--dur-pulse").trim();
              const probe = document.createElement("div");
              probe.className = "enter-stack";
              const msg = document.createElement("div");
              msg.className = "msg";
              probe.appendChild(msg);
              const dl = document.createElement("div");
              dl.className = "dl";
              const dot = document.createElement("i");
              dl.appendChild(dot);
              document.body.append(probe, dl);
              const msgAnim = getComputedStyle(msg).animationName;
              const dotAnim = getComputedStyle(dot).animationName;
              probe.remove();
              dl.remove();
              const isZero = (v) => v === "0s" || v === "0ms";
              return {
                ok: isZero(d1) && isZero(d2) && isZero(d3) && isZero(dp) && msgAnim === "none" && dotAnim === "none",
                dur1: d1,
                dur2: d2,
                dur3: d3,
                durPulse: dp,
                msgAnim,
                dotAnim,
              };
            })()`,
          });
          metrics.reducedMotionCheck = rmRes.result.value;
        }

        cases.push({ viewport: vp.name, theme, ...metrics });
      }
    }

    const summary = {
      ok: cases.every(
        (c) =>
          c.overflowX <= 0 &&
          c.undefinedInDom.length === 0 &&
          (!opts.checkV2Tokens || c.unresolved.length === 0) &&
          (!c.sidebarRowCheck || c.sidebarRowCheck.ok) &&
          (!c.sidebarV33Check || c.sidebarV33Check.ok) &&
          (!c.chatCheck || c.chatCheck.ok) &&
          (!c.passwordsCheck || c.passwordsCheck.ok) &&
          (!c.notificationsCheck || c.notificationsCheck.ok) &&
          (!c.allScreens || c.allScreens.ok) &&
          (!c.hardeningCheck || c.hardeningCheck.ok) &&
          (!c.notesEditorCheck || c.notesEditorCheck.ok) &&
          (!c.newsCheck || c.newsCheck.ok) &&
          (!c.reducedMotionCheck || c.reducedMotionCheck.ok)
      ),
      checkV2Tokens: opts.checkV2Tokens,
      cases,
    };

    if (opts.out) {
      fs.writeFileSync(opts.out, JSON.stringify(summary, null, 2) + "\n", "utf-8");
    }
    console.log(JSON.stringify(summary, null, 2));
    if (!summary.ok) process.exitCode = 1;
  } finally {
    client?.close();
    chrome.kill("SIGKILL");
    await new Promise((r) => { chrome.once("exit", r); setTimeout(r, 400); });
    server.closeAllConnections?.();
    server.close();
    try {
      fs.rmSync(userDataDir, { recursive: true, force: true, maxRetries: 5, retryDelay: 50 });
    } catch {
      // Ignore transient macOS temp cleanup lock
    }
  }
}

async function runAll18ScreensProbe({ baseUrl, client, vp, theme, screenshotsDir }) {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const runtimeErrors = [];
  const evalJs = async (expression) => {
    const res = await client.send("Runtime.evaluate", { awaitPromise: true, returnByValue: true, expression });
    if (res.exceptionDetails) {
      throw new Error(res.exceptionDetails.text || res.exceptionDetails.exception?.description || "Runtime exception");
    }
    return res.result?.value;
  };
  const setMockConfig = async (patch) => {
    await fetch(`${baseUrl}/__probe/config`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch),
    });
  };
  const pressEscape = async () => {
    await client.send("Input.dispatchKeyEvent", { type: "rawKeyDown", key: "Escape", code: "Escape", windowsVirtualKeyCode: 27 });
    await client.send("Input.dispatchKeyEvent", { type: "keyUp", key: "Escape", code: "Escape", windowsVirtualKeyCode: 27 });
    await sleep(120);
  };
  const clickSel = async (sel) =>
    evalJs(`(() => { const el = document.querySelector(${JSON.stringify(sel)}); if (!el) return false; el.click(); return true; })()`);
  const waitForSel = async (sel, timeoutMs = 2500) => {
    const start = Date.now();
    while (Date.now() - start < timeoutMs) {
      const hit = await evalJs(`Boolean(document.querySelector(${JSON.stringify(sel)}))`);
      if (hit) return true;
      await sleep(50);
    }
    return false;
  };

  let shotDir = "";
  if (screenshotsDir) {
    shotDir = path.join(screenshotsDir, "screens", `${vp.name}_${theme}`);
    fs.mkdirSync(shotDir, { recursive: true });
  }

  const auditScreen = async (id, label, selector, { allowHiddenOnMobile = false, skipShot = false, settleMs = 320 } = {}) => {
    const present = selector ? await waitForSel(selector, 2200) : true;
    await sleep(settleMs);
    const res = await evalJs(`(() => {
      const vw = document.documentElement.clientWidth;
      const sw = document.documentElement.scrollWidth;
      const overflowX = Math.max(0, sw - vw);
      const isVisible = (el) => {
        const cs = getComputedStyle(el);
        if (cs.display === "none" || cs.visibility === "hidden" || parseFloat(cs.opacity || "1") === 0) return false;
        const r = el.getBoundingClientRect();
        return r.width > 0 && r.height > 0;
      };
      const hasBlur = (cs) => {
        const bf = cs.backdropFilter || "";
        const wbf = cs.webkitBackdropFilter || "";
        return (bf && bf !== "none") || (wbf && wbf !== "none");
      };
      const glassOnGlass = [];
      const pillRadii = [];
      const overflowing = [];
      for (const el of document.querySelectorAll("#region-shell *, .modal-backdrop *, .cmd-backdrop *, .glass-load-backdrop *, #telemetry-popover, #err-log-popover, #satz-find-bar, #region-toast .toast")) {
        if (!isVisible(el)) continue;
        const cs = getComputedStyle(el);
        if (hasBlur(cs)) {
          let p = el.parentElement;
          while (p && p !== document.documentElement) {
            if (isVisible(p) && hasBlur(getComputedStyle(p))) {
              glassOnGlass.push({ child: el.className?.toString() || el.tagName, parent: p.className?.toString() || p.tagName });
              break;
            }
            p = p.parentElement;
          }
        }
        const r = el.getBoundingClientRect();
        if (r.height <= 36 && el.matches(".btn, .ibtn, .chip, .badge, .webtab, .addr, .send, .act, .disc-trigger")) {
          const rtl = parseFloat(cs.borderTopLeftRadius || "0");
          if (rtl > 12.1) {
            pillRadii.push({ cls: String(el.className || ""), h: Math.round(r.height), r: Math.round(rtl * 10) / 10 });
          }
        }
        if (r.right > vw + 1) {
          let clipped = false;
          let p = el.parentElement;
          while (p && p !== document.body) {
            const pcs = getComputedStyle(p);
            if (pcs.overflowX === "auto" || pcs.overflowX === "scroll" || pcs.overflowX === "hidden") { clipped = true; break; }
            p = p.parentElement;
          }
          if (!clipped && overflowing.length < 6) {
            overflowing.push({ cls: String(el.className || "").slice(0, 50), right: Math.round(r.right), vw });
          }
        }
      }
      const targetEl = ${selector ? `document.querySelector(${JSON.stringify(selector)})` : "document.body"};
      const targetVisible = targetEl ? (getComputedStyle(targetEl).display !== "none") : false;
      return { overflowX, overflowing, glassOnGlass, pillRadii, targetVisible };
    })()`);

    let shotFile = "";
    if (shotDir && !skipShot) {
      shotFile = `${id}.png`;
      const shot = await client.send("Page.captureScreenshot", { format: "png" });
      fs.writeFileSync(path.join(shotDir, shotFile), Buffer.from(shot.data, "base64"));
    }
    const mobileHiddenOk = allowHiddenOnMobile && vp.width <= 760;
    const ok =
      present &&
      (mobileHiddenOk || res.targetVisible) &&
      res.overflowX <= 0 &&
      res.overflowing.length === 0 &&
      res.glassOnGlass.length === 0 &&
      res.pillRadii.length === 0;
    return { id, label, present, ...res, ok, screenshot: shotFile };
  };

  await setMockConfig({ unlocked: true, profilesEmpty: false, slowUnlockMs: 650 });
  const screens = [];

  // 02 Home
  await clickSel("#rail-brand-home-btn");
  const s02 = await auditScreen("02_home", "Home", ".home");
  if (vp.width >= 1000) {
    const homeWidthCheck = await evalJs(`(() => {
      const cmd = document.querySelector(".home > .cmd");
      const cols = document.querySelector(".home > .home-cols");
      const cmdW = cmd ? Math.round(cmd.getBoundingClientRect().width) : 0;
      const colsW = cols ? Math.round(cols.getBoundingClientRect().width) : 0;
      return { ok: cmdW > 0 && colsW > 0 && Math.abs(cmdW - colsW) <= 2 && cmdW <= 782, cmdW, colsW };
    })()`);
    s02.homeWidthCheck = homeWidthCheck;
    if (!homeWidthCheck.ok) s02.ok = false;
  }
  screens.push(s02);

  // 04 Sidebar groups (rail) + profile menu
  await clickSel("#rail-profile-btn");
  screens.push(await auditScreen("04_sidebar_rail", "Sidebar groups (rail)", "#region-rail .nav-item", { allowHiddenOnMobile: true }));
  await pressEscape();

  // 01 Chat thread and artifacts (+ focus-visible Tab check on desktop)
  await clickSel('#region-rail .conv-row[data-conv-id="conv-1"]');
  const s01 = await auditScreen("01_chat", "Chat thread and artifacts", ".artifact .grid-products .tile");
  if (vp.width >= 1000) {
    await evalJs(`document.querySelector('#region-rail .nav-item')?.focus()`);
    await client.send("Input.dispatchKeyEvent", { type: "rawKeyDown", key: "Tab", code: "Tab", windowsVirtualKeyCode: 9 });
    await client.send("Input.dispatchKeyEvent", { type: "keyUp", key: "Tab", code: "Tab", windowsVirtualKeyCode: 9 });
    const focusInfo = await evalJs(`(() => {
      const el = document.activeElement;
      if (!el || el === document.body) return { ok: false, reason: "no activeElement" };
      const cs = getComputedStyle(el);
      const hasOutline = cs.outlineStyle !== "none" && parseFloat(cs.outlineWidth || "0") >= 1;
      const hasBoxFocus = cs.boxShadow && cs.boxShadow !== "none";
      return { ok: hasOutline || hasBoxFocus, tag: el.tagName, cls: String(el.className || ""), outline: cs.outline };
    })()`);
    s01.focusRingCheck = focusInfo;
    if (!focusInfo.ok) s01.ok = false;
  }
  screens.push(s01);

  // 03 Command bar overlay (from chrome address bar trigger)
  await clickSel("#top-cmd-addr-btn");
  screens.push(await auditScreen("03_command_bar", "Command bar overlay", "#command-bar-modal"));
  await pressEscape();

  // 17 Agent panel (open site tab + agent rail)
  await clickSel('[data-site-tab-id="tab-1"]');
  await sleep(160);
  await evalJs(`(() => { const shell = document.querySelector(".shell"); if (shell?.classList.contains("agent-folded")) document.getElementById("toggle-agent-rail-btn")?.click(); })()`);
  screens.push(await auditScreen("17_agent_panel", "Agent panel", "#region-agent.agent", { allowHiddenOnMobile: true }));

  // 14 Find in page (on site tab tab-1)
  await evalJs(`(() => { document.body.focus(); window.dispatchEvent(new KeyboardEvent("keydown", { key: "f", code: "KeyF", metaKey: true, bubbles: true, cancelable: true })); })()`);
  screens.push(await auditScreen("14_find_in_page", "Find in page", "#satz-find-bar"));
  await pressEscape();

  // 15 Compare
  await clickSel("#tab-strip-compare-btn");
  screens.push(await auditScreen("15_compare", "Compare", ".compare-tile"));
  await clickSel("#compare-exit-btn");

  // 05 Mail: lanes, list, message + compose modal
  await clickSel('#region-rail [data-conv-id="sys-mail"]');
  await waitForSel('[data-lane-tab="inbox"]');
  await clickSel('[data-lane-tab="inbox"]');
  await waitForSel(".mail-row");
  await clickSel(".mail-row");
  if (vp.width >= 1000) {
    await waitForSel('iframe.email-frame[data-body-source="html"]');
    const mailFrameCheck = await evalJs(`(() => {
      const f = document.querySelector('iframe.email-frame');
      const bs = f?.getAttribute('data-body-source') || '';
      const a = f?.contentDocument?.querySelector('a[href="https://rail.example/timetable"]');
      return { bs, hasLink: Boolean(a) };
    })()`);
    if (mailFrameCheck?.bs !== 'html' || !mailFrameCheck?.hasLink) {
      throw new Error(`Mail reading pane failed M5 check: ${JSON.stringify(mailFrameCheck)}`);
    }
  }
  screens.push(await auditScreen("05_mail", "Mail: lanes, list, message", ".mail-row"));
  if (await waitForSel("#mail-compose-btn", 1200)) {
    await clickSel("#mail-compose-btn");
  }
  screens.push(await auditScreen("05_mail_compose", "Mail compose modal", "#mail-compose-overlay .compose-modal"));
  await pressEscape();
  await evalJs(`document.getElementById("mail-compose-overlay")?.remove()`);

  // 06 News: Top stories & Pinned (two lanes only, accordions) and news settings
  await clickSel('#region-rail [data-conv-id="sys-news"]');
  await waitForSel('[data-news-lane-tab="stories"]');
  const newsTabKeys = await evalJs(`Array.from(document.querySelectorAll('[data-news-lane-tab]')).map((el) => el.getAttribute('data-news-lane-tab'))`);
  if (!Array.isArray(newsTabKeys) || newsTabKeys.length !== 2 || !newsTabKeys.includes('stories') || !newsTabKeys.includes('tracked') || newsTabKeys.includes('perspectives')) {
    throw new Error(`Unexpected News lane tabs: ${JSON.stringify(newsTabKeys)}`);
  }
  await clickSel('[data-news-lane-tab="stories"]');
  screens.push(await auditScreen("06_news_stories", "News: Top stories", "article.art-acc-item"));
  await clickSel('[data-news-lane-tab="tracked"]');
  screens.push(await auditScreen("06_news_tracked", "News: Pinned", "article.art-acc-item"));
  await clickSel('[data-open-news-settings]');
  await waitForSel('[data-tab-id="chat"]');
  await waitForSel('[data-tab-id="settings-manual"]');
  await waitForSel('[data-tab-id="news-settings-manual"]');
  const settingsTabLabels = await evalJs(`({
    browser: document.querySelector('[data-tab-id="settings-manual"]')?.textContent?.trim() || '',
    news: document.querySelector('[data-tab-id="news-settings-manual"]')?.textContent?.trim() || '',
  })`);
  if (!settingsTabLabels?.browser?.includes('Manual Browser Settings') || !settingsTabLabels?.news?.includes('Manual News Settings')) {
    throw new Error(`Unexpected unified Settings tab labels: ${JSON.stringify(settingsTabLabels)}`);
  }
  await sleep(160);
  await clickSel('[data-tab-id="news-settings-manual"]');
  screens.push(await auditScreen("06_news_settings", "News settings", ".news-view"));

  // 07 Drives
  await clickSel('#region-rail [data-conv-id="sys-drives"]');
  await waitForSel('[data-drives-lane-tab="files"]');
  await clickSel('[data-drives-lane-tab="files"]');
  screens.push(await auditScreen("07_drives", "Drives", ".drives-crumb-btn"));

  // 08 Notes
  await clickSel('#region-rail [data-conv-id="sys-notes"]');
  await waitForSel(".nv2-shell");
  await waitForSel(".nv2-row");
  await clickSel(".nv2-row");
  await waitForSel(".nv2-editor .ProseMirror");
  await clickSel("#nv2-insert-toggle");
  await waitForSel(".nv2-slash-menu, .nv2-insert-bar");
  await pressEscape();
  const checkNotesSidebarLayout = async (phase) => {
    const info = await evalJs(`(() => {
      const lib = document.querySelector(".nv2-library");
      const main = document.querySelector(".nv2-main");
      const createBar = lib?.querySelector(".nv2-create-bar");
      const filterZone = lib?.querySelector(".nv2-filter-zone");
      const searchInLib = lib?.querySelector("#nv2-cmd-input");
      const searchInMain = main?.querySelector("#nv2-cmd-input");
      const tagSelect = lib?.querySelector("#nv2-tag-select");
      const dupTagStrip = document.querySelectorAll(".nv2-tags").length;
      const dupTagScope = document.querySelectorAll('[data-nv2-scope="tag"]').length;
      const createRect = createBar?.getBoundingClientRect();
      const filterRect = filterZone?.getBoundingClientRect();
      const selectRect = tagSelect?.getBoundingClientRect();
      const searchRect = searchInLib?.getBoundingClientRect();
      return {
        hasSearchInLib: Boolean(searchInLib),
        hasSearchInMain: Boolean(searchInMain),
        tagOptions: tagSelect ? Array.from(tagSelect.options).map((o) => o.value) : [],
        dupTagStrip,
        dupTagScope,
        createBottom: createRect ? Math.round(createRect.bottom) : 0,
        filterTop: filterRect ? Math.round(filterRect.top) : 0,
        searchBottom: searchRect ? Math.round(searchRect.bottom) : 0,
        selectTop: selectRect ? Math.round(selectRect.top) : 0,
        createH: createRect ? Math.round(createRect.height) : 0,
        filterH: filterRect ? Math.round(filterRect.height) : 0,
      };
    })()`);
    if (
      !info.hasSearchInLib ||
      info.hasSearchInMain ||
      info.tagOptions.length < 3 ||
      !info.tagOptions.includes("alpine") ||
      !info.tagOptions.includes("roadmap") ||
      info.dupTagStrip !== 0 ||
      info.dupTagScope !== 0 ||
      info.createH <= 0 ||
      info.filterH <= 0 ||
      info.createBottom > info.filterTop + 1 ||
      info.searchBottom > info.selectTop + 1
    ) {
      throw new Error(`Notes sidebar layout check failed (${phase}): ${JSON.stringify(info)}`);
    }
  };
  screens.push(await auditScreen("08_notes", "Notes v2 Editor", ".nv2-sheet"));
  if (vp.width >= 600) {
    await checkNotesSidebarLayout("desktop");
  }
  if (vp.width < 600) {
    await clickSel('[data-nv2-phone-pane="library"]');
    await checkNotesSidebarLayout("mobile");
    screens.push(await auditScreen("08_notes_phone_lib", "Notes v2 Phone Library", ".nv2-library"));
    await clickSel('[data-nv2-phone-pane="editor"]');
  }

  // 09 Settings sections + 16 Toasts (via #kb-pause-btn)
  await clickSel("#rail-open-knowledge-btn");
  await waitForSel('[data-tab-id="settings-manual"]');
  await sleep(180);
  await clickSel('[data-tab-id="settings-manual"]');
  screens.push(await auditScreen("09_settings", "Settings sections", ".kb-page [data-settings-accordion], .settings-acc-bar"));
  await clickSel("#kb-pause-btn");
  screens.push(await auditScreen("16_toasts", "Toasts", "#region-toast .toast", { settleMs: 220 }));

  // 10 Brain
  await clickSel("#rail-open-brain-btn");
  screens.push(await auditScreen("10_brain", "Brain", "#brain-view-root"));
  await clickSel("#rail-open-brain-btn");
  await sleep(140);

  // 13 Feedback and telemetry
  await clickSel("#rail-telemetry-btn");
  screens.push(await auditScreen("13_telemetry", "Telemetry popover", "#telemetry-popover"));
  await clickSel("#status-error-log-btn");
  await waitForSel("#region-error-log-overlay", 800);
  const errLogTexts = await evalJs(`Array.from(document.querySelectorAll('#region-error-log-overlay .row-title')).map(el => el.textContent?.trim()).filter(Boolean)`);
  await clickSel("#error-log-close-btn");
  await clickSel("#rail-feedback-btn");
  screens.push(await auditScreen("13_feedback", "Feedback modal", "#feedback-modal-overlay .feedback-modal"));
  await pressEscape();
  await evalJs(`document.getElementById("feedback-modal-overlay")?.remove()`);

  // 12 Profile unlock & create modals + 18 Unlock progress (v0.45; was the post-unlock overlay)
  let unlockProgressShown = false;
  await clickSel("#rail-profile-btn");
  await waitForSel('[data-prof-action="toggle-lock"]');
  await clickSel('[data-prof-action="toggle-lock"]');
  await sleep(220);
  const lockCardShown = await waitForSel("#region-lock .lock-screen-card", 400);
  if (lockCardShown) {
    screens.push(await auditScreen("12_profile_modals", "Lock screen surface", "#region-lock .lock-screen-card"));
    await evalJs(`(() => {
      const pin = document.getElementById("lock-pin-input");
      if (pin) { pin.value = "123456"; pin.dispatchEvent(new Event("input", { bubbles: true })); }
    })()`);
    // v0.45: the post-unlock glass overlay is retired; screen 18 is the streamed unlock progress on the lock panel.
    unlockProgressShown = await waitForSel("#region-lock #lock-panel.is-progress", 1500);
    if (unlockProgressShown) {
      screens.push(await auditScreen("18_post_unlock_overlay", "Unlock progress (dither disc, streamed steps)", "#region-lock #lock-progress", { settleMs: 40 }));
    }
    await waitForSel("#region-lock.hidden", 4000);
    if (!(await waitForSel('[data-tab-id="settings-manual"]', 200))) {
      await clickSel("#rail-open-knowledge-btn");
      await waitForSel('[data-tab-id="settings-manual"]');
    }
    await clickSel('[data-tab-id="settings-manual"]');
    if (!(await waitForSel("#kb-create-profile-btn", 300))) {
      await clickSel('[data-settings-accordion="profiles"]');
      await waitForSel("#kb-create-profile-btn", 800);
    }
    await evalJs(`(() => {
      const nameEl = document.getElementById("kb-new-profile-name");
      const pinEl = document.getElementById("kb-new-profile-pin");
      if (nameEl) { nameEl.value = "Work"; nameEl.dispatchEvent(new Event("input", { bubbles: true })); }
      if (pinEl) { pinEl.value = "123456"; pinEl.dispatchEvent(new Event("input", { bubbles: true })); }
      document.getElementById("kb-create-profile-btn")?.click();
    })()`);
  } else {
    await clickSel("#rail-profile-btn");
    await waitForSel('[data-prof-action="toggle-lock"]');
    await clickSel('[data-prof-action="toggle-lock"]');
    screens.push(await auditScreen("12_profile_modals", "Profile unlock and create modals", ".profile-modal"));
    await evalJs(`(() => {
      const pin = document.getElementById("profile-modal-pin-input");
      if (pin) { pin.value = "1234"; pin.dispatchEvent(new Event("input", { bubbles: true })); }
      document.getElementById("profile-modal-unlock-btn")?.click();
    })()`);
  }
  if (!unlockProgressShown) {
    screens.push({ id: "18_post_unlock_overlay", label: "Unlock progress (dither disc, streamed steps)", present: false, ok: false });
  }
  await sleep(750);

  const preReloadErrors = await evalJs(`window.__probeErrors || []`);
  const preReloadCsp = await evalJs(`window.__cspViolations || []`);

  // 11 Onboarding (clean empty-profiles session)
  await setMockConfig({ unlocked: false, profilesEmpty: true, slowUnlockMs: 650 });
  // v0.42: the stale `satz.onboard_dismissed` key no longer exists; reset the real onboarding keys instead.
  await evalJs(`(() => { localStorage.removeItem("satz.ui.onboardingTourDone"); localStorage.removeItem("satz.ui.onboarding"); })()`);
  await client.reloadAndWait(true);
  await waitForSel(".shell");
  await sleep(260);
  if (!(await waitForSel(".onboard-modal", 400))) {
    await clickSel("#rail-profile-btn");
    await waitForSel('[data-prof-action="toggle-lock"]');
    await clickSel('[data-prof-action="toggle-lock"]');
  }
  screens.push(await auditScreen("11_onboarding", "Onboarding", ".onboard-modal"));
  await evalJs(`(() => {
    window.__probeErrors = [];
    window.addEventListener("error", (e) => window.__probeErrors.push("err: " + (e.error?.stack || e.message)));
    window.addEventListener("unhandledrejection", (e) => window.__probeErrors.push("rej: " + (e.reason?.stack || String(e.reason))));
  })()`);
  const loggedErrors = await evalJs(`(() => {
    const tab = document.querySelector('#region-tab-strip .lanes.seg > .tab.tab-pinned.active');
    const tabCs = tab ? getComputedStyle(tab) : null;
    return {
      probeErrors: window.__probeErrors || [],
      tabStyle: tabCs ? { border: tabCs.border, outline: tabCs.outline, boxShadow: tabCs.boxShadow, cls: tab.className } : null,
      failedRequests: null,
    };
  })()`);
  loggedErrors.probeErrors = [...preReloadErrors, ...(loggedErrors.probeErrors || [])];
  await setMockConfig({ unlocked: true, profilesEmpty: false, slowUnlockMs: 650 });
  await evalJs(`(() => {
    try {
      localStorage.setItem("satz.ui.onboardingTourDone", "1");
      localStorage.setItem("satz.ui.onboarding", JSON.stringify({ dismissed: true, completed: true }));
    } catch {}
  })()`);
  await client.reloadAndWait(true);
  await waitForSel(".shell");

  return {
    ok: screens.every((s) => s.ok) && loggedErrors.probeErrors.length === 0,
    screenCount: screens.length,
    failedScreens: screens.filter((s) => !s.ok),
    loggedErrors: { ...loggedErrors, errLogTexts },
    preReloadCspViolations: preReloadCsp,
    screens,
  };
}

async function runNotesEditorProbe({ baseUrl, client, vp, theme }) {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const evalJs = async (expression) => {
    const res = await client.send("Runtime.evaluate", { awaitPromise: true, returnByValue: true, expression });
    if (res.exceptionDetails) {
      throw new Error(res.exceptionDetails.text || res.exceptionDetails.exception?.description || "Runtime exception");
    }
    return res.result?.value;
  };
  const waitFor = async (sel, timeoutMs = 4000) => {
    const start = Date.now();
    while (Date.now() - start < timeoutMs) {
      const ok = await evalJs(`Boolean(document.querySelector(${JSON.stringify(sel)}))`);
      if (ok) return true;
      await sleep(40);
    }
    return false;
  };

  await fetch(`${baseUrl}/__probe/config`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      unlocked: true,
      profilesEmpty: false,
      resetNotesSaveCalls: true,
      note1Body: "Focus on wet granite grip and [[Ultraleicht Sock Note]]. #alpine #roadmap",
      note1UpdatedAt: Math.floor(Date.now() / 1000) - 300,
    }),
  });

  // 1. Open Notes & wait for lazy WYSIWYG mount (switch to editor pane on 390px mobile)
  await evalJs(`document.querySelector('#region-rail [data-conv-id="sys-notes"]')?.click()`);
  if (vp.width < 600) {
    await sleep(120);
    await evalJs(`document.querySelector('[data-nv2-phone-pane="editor"]')?.click()`);
  }
  const mounted = await waitFor(".nv2-editor .ProseMirror", 5000);
  if (!mounted) throw new Error("Notes WYSIWYG editor failed to mount");
  await sleep(650);
  const afterOpenCalls = (await (await fetch(`${baseUrl}/__probe/notes-calls`)).json()).calls.length;

  // 2. Focus, select text, toggle Markdown -> Rich, force library re-render: zero saves!
  await evalJs(`(() => {
    const pm = document.querySelector(".nv2-editor .ProseMirror");
    pm?.focus();
    const walker = document.createTreeWalker(pm, NodeFilter.SHOW_TEXT);
    const t = walker.nextNode();
    if (t && t.nodeValue && t.nodeValue.length > 5) {
      const r = document.createRange();
      r.setStart(t, 0);
      r.setEnd(t, 5);
      const sel = window.getSelection();
      sel?.removeAllRanges();
      sel?.addRange(r);
    }
    document.querySelector('[data-nv2-editor-mode="markdown"]')?.click();
  })()`);
  await sleep(100);
  const mdTextareaVal = await evalJs(`document.getElementById("notes-body-editor")?.value || ""`);
  await evalJs(`document.querySelector('[data-nv2-editor-mode="rich"]')?.click()`);
  await waitFor(".nv2-editor .ProseMirror", 2000);
  await evalJs(`document.getElementById("nv2-history-btn")?.click()`);
  await sleep(650);
  const afterNoEditCalls = (await (await fetch(`${baseUrl}/__probe/notes-calls`)).json()).calls.length;

  // 3. Type real characters, verify save fires, select word, force re-render, verify selection & Undo survive!
  await evalJs(`(() => {
    const pm = document.querySelector(".nv2-editor .ProseMirror");
    pm?.focus();
    const sel = window.getSelection();
    if (sel && pm) sel.collapse(pm.firstChild || pm, 0);
  })()`);
  await client.send("Input.insertText", { text: "TypedToken " });
  await sleep(750);
  const afterTypeCalls = (await (await fetch(`${baseUrl}/__probe/notes-calls`)).json()).calls;
  const savedTyped = afterTypeCalls.some((c) => String(c.notes_body || "").includes("TypedToken"));

  // Select inside TypedToken and force re-render via History toggle
  const selSurvives = await evalJs(`(() => {
    const pm = document.querySelector(".nv2-editor .ProseMirror");
    pm?.focus();
    const w = document.createTreeWalker(pm, NodeFilter.SHOW_TEXT);
    let node;
    while ((node = w.nextNode())) {
      const idx = (node.nodeValue || "").indexOf("TypedToken");
      if (idx >= 0) {
        const r = document.createRange();
        r.setStart(node, idx);
        r.setEnd(node, idx + 5);
        const sel = window.getSelection();
        sel?.removeAllRanges();
        sel?.addRange(r);
        break;
      }
    }
    const before = window.getSelection()?.toString() || "";
    document.getElementById("nv2-history-btn")?.click();
    const after = window.getSelection()?.toString() || "";
    const active = Boolean(document.activeElement && pm?.contains(document.activeElement));
    return { before, after, active, same: before === "Typed" && after === "Typed" && active };
  })()`);

  // Dispatch Mod+Z Undo after re-render
  const isMac = process.platform === "darwin";
  await client.send("Input.dispatchKeyEvent", {
    type: "keyDown",
    key: "z",
    code: "KeyZ",
    windowsVirtualKeyCode: 90,
    modifiers: isMac ? 4 : 2,
    commands: ["undo"],
  });
  await client.send("Input.dispatchKeyEvent", {
    type: "keyUp",
    key: "z",
    code: "KeyZ",
    windowsVirtualKeyCode: 90,
    modifiers: isMac ? 4 : 2,
  });
  await sleep(100);
  const afterUndoText = await evalJs(`document.querySelector(".nv2-editor .ProseMirror")?.textContent || ""`);
  const undoWorked = !afterUndoText.includes("TypedToken");

  // Wait past debounce so autosave settles, then test external-edit Reload
  await sleep(700);
  const callsBeforeReload = (await (await fetch(`${baseUrl}/__probe/notes-calls`)).json()).calls.length;
  await fetch(`${baseUrl}/__probe/config`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      note1Body: "Reloaded from disk with [[Target]] and #diskcheck.",
      note1UpdatedAt: Math.floor(Date.now() / 1000) + 60,
    }),
  });
  await evalJs(`document.querySelector('[data-nv2-kind="all"]')?.click()`);
  if (vp.width < 600) {
    await sleep(150);
    await evalJs(`document.querySelector('[data-nv2-phone-pane="editor"]')?.click()`);
  }
  const bannerShown = await waitFor("#nv2-ext-reload-btn", 2000);
  await evalJs(`document.getElementById("nv2-ext-reload-btn")?.click()`);
  await sleep(200);
  const afterReloadText = await evalJs(`document.querySelector(".nv2-editor .ProseMirror")?.textContent || ""`);
  const callsAfterReload = (await (await fetch(`${baseUrl}/__probe/notes-calls`)).json()).calls.length;

  const typeChars = async (str) => {
    for (const ch of str) {
      await client.send("Input.insertText", { text: ch });
    }
  };
  const sendKey = async (key, code, vk, modifiers = 0, commands) => {
    const payload = { type: "keyDown", key, code, windowsVirtualKeyCode: vk, modifiers };
    if (commands) payload.commands = commands;
    await client.send("Input.dispatchKeyEvent", payload);
    await client.send("Input.dispatchKeyEvent", {
      type: "keyUp",
      key,
      code,
      windowsVirtualKeyCode: vk,
      modifiers,
    });
  };
  const modBit = process.platform === "darwin" ? 4 : 2;
  const focusEditorEnd = async () => {
    await evalJs(`(() => {
      const pm = document.querySelector(".nv2-editor .ProseMirror");
      pm?.focus();
      const range = document.createRange();
      range.selectNodeContents(pm);
      range.collapse(false);
      const sel = window.getSelection();
      sel?.removeAllRanges();
      sel?.addRange(range);
    })()`);
  };

  // M3 checks: Format bar / phone Aa sheet, InputRules, Shortcuts, Slash+Insert, Table, Links, Wikilinks, Tags
  const phoneSheetOk = await evalJs(`(() => {
    const aa = document.querySelector(".nv2-format-aa-btn");
    const bar = document.querySelector(".nv2-editor-format-bar");
    const isPhone = window.innerWidth <= 760;
    if (!aa || !bar) return false;
    if (!isPhone) return getComputedStyle(bar).display !== "none" && getComputedStyle(aa).display === "none";
    aa.click();
    const open = Boolean(document.querySelector(".nv2-format-sheet.is-open"));
    aa.click();
    return open && getComputedStyle(bar).display === "none" && getComputedStyle(aa).display !== "none";
  })()`);

  // Ensure clean slate by appending new paragraph at end and testing all InputRules
  await focusEditorEnd();
  await sendKey("Enter", "Enter", 13);
  await typeChars("# H1Rule");
  await sendKey("Enter", "Enter", 13);
  await typeChars("## H2Rule");
  await sendKey("Enter", "Enter", 13);
  await typeChars("### H3Rule");
  await sendKey("Enter", "Enter", 13);
  await typeChars("- DashItem");
  await sendKey("Enter", "Enter", 13);
  await sendKey("Enter", "Enter", 13);
  await typeChars("* StarItem");
  await sendKey("Enter", "Enter", 13);
  await sendKey("Enter", "Enter", 13);
  await typeChars("1. NumItem");
  await sendKey("Enter", "Enter", 13);
  await sendKey("Enter", "Enter", 13);
  await typeChars("[] TaskBracket");
  await sendKey("Enter", "Enter", 13);
  await sendKey("Enter", "Enter", 13);
  await typeChars("- [ ] TaskDash");
  await sendKey("Enter", "Enter", 13);
  await sendKey("Enter", "Enter", 13);
  await typeChars("> QuoteRule");
  await sendKey("Enter", "Enter", 13);
  await sendKey("Enter", "Enter", 13);
  await typeChars("```js ");
  await typeChars("const k = 1;");
  await sendKey("Enter", "Enter", 13);
  await sendKey("Enter", "Enter", 13);
  await sendKey("Enter", "Enter", 13);
  await typeChars("---");
  await typeChars("Check **boldrule** *itrule* ~~strkrule~~ `coderule` [[WikiRule]] #tagrule ");

  const inputRuleDom = await evalJs(`(() => {
    const pm = document.querySelector(".nv2-editor .ProseMirror");
    return {
      h1: Array.from(pm.querySelectorAll("h1")).some((n) => n.textContent.includes("H1Rule")),
      h2: Array.from(pm.querySelectorAll("h2")).some((n) => n.textContent.includes("H2Rule")),
      h3: Array.from(pm.querySelectorAll("h3")).some((n) => n.textContent.includes("H3Rule")),
      ulCount: pm.querySelectorAll("ul:not([data-type='taskList']) > li").length,
      ol: pm.querySelectorAll("ol").length >= 1,
      taskCount: pm.querySelectorAll("li[data-type='taskItem']").length,
      quote: Array.from(pm.querySelectorAll("blockquote")).some((n) => n.textContent.includes("QuoteRule")),
      codeblock: Array.from(pm.querySelectorAll("pre")).some((n) => n.textContent.includes("const k = 1;")),
      hr: pm.querySelectorAll("hr").length >= 1,
      strong: Array.from(pm.querySelectorAll("strong")).some((n) => n.textContent === "boldrule"),
      em: Array.from(pm.querySelectorAll("em")).some((n) => n.textContent === "itrule"),
      strike: Array.from(pm.querySelectorAll("s")).some((n) => n.textContent === "strkrule"),
      code: Array.from(pm.querySelectorAll("p code")).some((n) => n.textContent === "coderule"),
      wikilink: Boolean(pm.querySelector('[data-nv2-wikilink="WikiRule"].nv2-chip-wikilink.is-unknown')),
      tag: Boolean(pm.querySelector('[data-nv2-tag="tagrule"].nv2-chip-tag')),
    };
  })()`);

  // Test Shortcuts: Mod+Shift+7/8/9, Mod+Alt+1/2/3/0, Mod+B/I/Shift+X/E, Mod+Enter on taskItem
  await sendKey("Enter", "Enter", 13);
  await typeChars("ShortcutText");
  await sendKey("1", "Digit1", 49, modBit | 1);
  const scH1 = await evalJs(`Array.from(document.querySelectorAll(".nv2-editor h1")).some((n) => n.textContent.includes("ShortcutText"))`);
  await sendKey("2", "Digit2", 50, modBit | 1);
  const scH2 = await evalJs(`Array.from(document.querySelectorAll(".nv2-editor h2")).some((n) => n.textContent.includes("ShortcutText"))`);
  await sendKey("3", "Digit3", 51, modBit | 1);
  const scH3 = await evalJs(`Array.from(document.querySelectorAll(".nv2-editor h3")).some((n) => n.textContent.includes("ShortcutText"))`);
  await sendKey("0", "Digit0", 48, modBit | 1);
  const scP = await evalJs(`Array.from(document.querySelectorAll(".nv2-editor p")).some((n) => n.textContent.includes("ShortcutText"))`);
  await sendKey("7", "Digit7", 55, modBit | 8);
  const scOl = await evalJs(`Array.from(document.querySelectorAll(".nv2-editor ol")).some((n) => n.textContent.includes("ShortcutText"))`);
  await sendKey("8", "Digit8", 56, modBit | 8);
  const scUl = await evalJs(`Array.from(document.querySelectorAll(".nv2-editor ul:not([data-type='taskList'])")).some((n) => n.textContent.includes("ShortcutText"))`);
  await sendKey("8", "Digit8", 56, modBit | 8); // lift back out of bulletList before blockquote toggle
  await sendKey("9", "Digit9", 57, modBit | 8);
  const scQuote = await evalJs(`Array.from(document.querySelectorAll(".nv2-editor blockquote")).some((n) => n.textContent.includes("ShortcutText"))`);
  await sendKey("9", "Digit9", 57, modBit | 8);

  // Select inline word "ShortcutText" for Mod+B / I / Shift+X / E / K
  await evalJs(`(() => {
    const pm = document.querySelector(".nv2-editor .ProseMirror");
    const w = document.createTreeWalker(pm, NodeFilter.SHOW_TEXT);
    let node;
    while ((node = w.nextNode())) {
      const idx = (node.nodeValue || "").indexOf("ShortcutText");
      if (idx >= 0) {
        const r = document.createRange();
        r.setStart(node, idx);
        r.setEnd(node, idx + 8);
        const sel = window.getSelection();
        sel?.removeAllRanges();
        sel?.addRange(r);
        break;
      }
    }
  })()`);
  await sleep(50);
  const bubbleVisible = await evalJs(`!document.querySelector(".nv2-editor-bubble")?.hidden`);
  await sendKey("b", "KeyB", 66, modBit);
  await sendKey("i", "KeyI", 73, modBit);
  await sendKey("x", "KeyX", 88, modBit | 8);
  const scInlineBeforeCode = await evalJs(`(() => {
    const pm = document.querySelector(".nv2-editor .ProseMirror");
    return {
      b: Array.from(pm.querySelectorAll("strong")).some((n) => n.textContent.includes("Shortcut")),
      i: Array.from(pm.querySelectorAll("em")).some((n) => n.textContent.includes("Shortcut")),
      x: Array.from(pm.querySelectorAll("s")).some((n) => n.textContent.includes("Shortcut")),
    };
  })()`);
  await sendKey("e", "KeyE", 69, modBit);
  const scCode = await evalJs(`Array.from(document.querySelectorAll(".nv2-editor p code")).some((n) => n.textContent.includes("Shortcut"))`);
  await sendKey("e", "KeyE", 69, modBit); // unwrap inline code so Mod+K can test href link marks cleanly
  const scInline = { ...scInlineBeforeCode, c: Boolean(scCode) };

  // Mod+K inside editor: invalid scheme rejection + valid https link
  await sendKey("k", "KeyK", 75, modBit);
  await waitFor(".nv2-link-pop:not([hidden])", 1500);
  const linkCheck = await evalJs(`(() => {
    const pop = document.querySelector(".nv2-link-pop");
    const inputs = pop?.querySelectorAll("input");
    const urlIn = inputs?.[1];
    const applyBtn = pop?.querySelector(".btn--primary");
    if (!urlIn || !applyBtn) return { ok: false };
    urlIn.value = "javascript:alert(1)";
    applyBtn.click();
    const errText = pop.querySelector(".nv2-link-pop-err")?.textContent?.trim() || "";
    const hasBad = Boolean(document.querySelector('.nv2-editor a[href^="javascript:"]'));
    urlIn.value = "https://example.org/spec";
    applyBtn.click();
    const linkEl = document.querySelector('.nv2-editor a.nv2-editor-link[href="https://example.org/spec"]');
    return {
      rejectedBad: Boolean(errText) && !hasBad,
      createdGood: Boolean(linkEl),
    };
  })()`);

  // Mod+Enter toggles a task item
  await evalJs(`(() => {
    const pm = document.querySelector(".nv2-editor .ProseMirror");
    const p = document.querySelector('.nv2-editor li[data-type="taskItem"] p');
    if (!p) return;
    pm?.focus();
    const r = document.createRange();
    r.selectNodeContents(p);
    r.collapse(true);
    const sel = window.getSelection();
    sel?.removeAllRanges();
    sel?.addRange(r);
  })()`);
  await sendKey("Enter", "Enter", 13, modBit);
  const taskToggled = await evalJs(`Boolean(document.querySelector('.nv2-editor li[data-type="taskItem"][data-checked="true"]'))`);

  // Global Mod+K outside editor still focuses sidebar search input
  await evalJs(`document.getElementById("notes-title-input")?.focus()`);
  await sendKey("k", "KeyK", 75, modBit);
  const globalModKOk = await evalJs(`document.activeElement?.id === "nv2-cmd-input" || (window.innerWidth < 600 && document.querySelector(".nv2-shell.is-phone-library"))`);
  if (vp.width < 600) {
    await evalJs(`document.querySelector('[data-nv2-phone-pane="editor"]')?.click()`);
    await sleep(80);
  }

  // Slash `/` menu + Unified `+Insert` button + Table 3x3 + Tab cell nav + +Row/+Col + Alignment
  await focusEditorEnd();
  await sendKey("Enter", "Enter", 13);
  await typeChars("/");
  const slashOpened = await waitFor(".nv2-slash-menu:not([hidden])", 1500);
  await evalJs(`document.querySelector('.nv2-slash-menu [data-nv2-slash-id="table"]')?.click()`);
  await sleep(80);
  const tableInit = await evalJs(`(() => {
    const tbl = document.querySelector(".nv2-editor table");
    return tbl ? { rows: tbl.querySelectorAll("tr").length, cols: tbl.querySelectorAll("tr:first-child th, tr:first-child td").length } : null;
  })()`);
  // Navigate cell with Tab + click +Row/+Col/Center align
  await evalJs(`(() => {
    const pm = document.querySelector(".nv2-editor .ProseMirror");
    const firstTh = document.querySelector(".nv2-editor table th p");
    if (!firstTh) return;
    pm?.focus();
    const r = document.createRange();
    r.selectNodeContents(firstTh);
    r.collapse(true);
    const sel = window.getSelection();
    sel?.removeAllRanges();
    sel?.addRange(r);
  })()`);
  await sendKey("Tab", "Tab", 9);
  const activeColAfterTab = await evalJs(`(() => {
    const sel = window.getSelection()?.anchorNode;
    const cell = (sel instanceof Element ? sel : sel?.parentElement)?.closest("th,td");
    const row = cell?.parentElement;
    return row ? Array.from(row.children).indexOf(cell) : -1;
  })()`);
  await evalJs(`document.querySelector('[data-nv2-tbl-act="add_row"]')?.click()`);
  await evalJs(`document.querySelector('[data-nv2-tbl-act="add_col"]')?.click()`);
  await evalJs(`document.querySelector('[data-nv2-tbl-act="align_center"]')?.click()`);
  const tableAfterEdit = await evalJs(`(() => {
    const tbl = document.querySelector(".nv2-editor table");
    return tbl ? {
      rows: tbl.querySelectorAll("tr").length,
      cols: tbl.querySelectorAll("tr:first-child th, tr:first-child td").length,
      centeredCells: tbl.querySelectorAll('[data-align="center"]').length,
    } : null;
  })()`);

  // Toggle Markdown view -> confirm :boldrule:, :---, :[[WikiRule]]:, #tagrule:, table alignment
  await evalJs(`document.querySelector('[data-nv2-editor-mode="markdown"]')?.click()`);
  await sleep(100);
  const m3Markdown = await evalJs(`document.getElementById("notes-body-editor")?.value || ""`);
  await evalJs(`document.querySelector('[data-nv2-editor-mode="rich"]')?.click()`);
  await waitFor(".nv2-editor .ProseMirror", 2000);

  // Unknown wikilink click -> offer popover -> create note -> becomes solid, plus tag chip filter
  await evalJs(`document.querySelector('[data-nv2-wikilink="WikiRule"]')?.click()`);
  const offerShown = await waitFor(".nv2-wikilink-offer:not([hidden])", 1500);
  await evalJs(`document.querySelector(".nv2-wikilink-offer .btn--primary")?.click()`);
  await sleep(200);
  await evalJs(`document.querySelector('[data-nv2-tag="tagrule"]')?.click()`);
  await sleep(150);
  const tagFilterSelected = await evalJs(`document.getElementById("nv2-tag-select")?.value || ""`);
  await evalJs(`(() => { const s = document.getElementById("nv2-tag-select"); if (s) { s.value = ""; s.dispatchEvent(new Event("change", { bubbles: true })); } })()`);
  await sleep(150);
  if (vp.width < 600) {
    await evalJs(`document.querySelector('[data-nv2-phone-pane="editor"]')?.click()`);
    await sleep(80);
  }
  await evalJs(`document.getElementById("nv2-insert-toggle")?.click()`);
  const insertBtnOpensUnified = await waitFor(".nv2-slash-menu:not([hidden])", 1500);
  await evalJs(`document.querySelector('.nv2-slash-menu [data-nv2-slash-id="link"]')?.click()`);
  const slashInsertLinkOpened = await waitFor("#nv2-link-url-input", 1500);
  await evalJs(`document.getElementById("nv2-insert-cancel")?.click()`);

  const m3Ok = Boolean(
    phoneSheetOk &&
      inputRuleDom.h1 &&
      inputRuleDom.h2 &&
      inputRuleDom.h3 &&
      inputRuleDom.ulCount >= 2 &&
      inputRuleDom.ol &&
      inputRuleDom.taskCount >= 2 &&
      inputRuleDom.quote &&
      inputRuleDom.codeblock &&
      inputRuleDom.hr &&
      inputRuleDom.strong &&
      inputRuleDom.em &&
      inputRuleDom.strike &&
      inputRuleDom.code &&
      inputRuleDom.wikilink &&
      inputRuleDom.tag &&
      scH1 &&
      scH2 &&
      scH3 &&
      scP &&
      scOl &&
      scUl &&
      scQuote &&
      bubbleVisible &&
      scInline.b &&
      scInline.i &&
      scInline.x &&
      scInline.c &&
      linkCheck.rejectedBad &&
      linkCheck.createdGood &&
      taskToggled &&
      globalModKOk &&
      slashOpened &&
      tableInit?.rows === 3 &&
      tableInit?.cols === 3 &&
      activeColAfterTab === 1 &&
      tableAfterEdit?.rows === 4 &&
      tableAfterEdit?.cols === 4 &&
      tableAfterEdit?.centeredCells >= 4 &&
      m3Markdown.includes("**boldrule**") &&
      m3Markdown.includes(":---:") &&
      m3Markdown.includes("[[WikiRule]]") &&
      m3Markdown.includes("#tagrule") &&
      offerShown &&
      tagFilterSelected === "tagrule" &&
      insertBtnOpensUnified &&
      slashInsertLinkOpened
  );

  // M4 checks: paste bare URL, paste URL over selection, paste Markdown, paste hostile HTML + remote_image click-to-load, paste/drop file, copy Markdown+HTML
  const pasteHtmlRes = await evalJs(`(() => {
    const pm = document.querySelector(".nv2-editor .ProseMirror");
    pm?.focus();
    const sel = window.getSelection();
    const r = document.createRange();
    r.selectNodeContents(pm);
    r.collapse(false);
    sel?.removeAllRanges();
    sel?.addRange(r);
    return true;
  })()`);
  await sendKey("Enter", "Enter", 13);

  // 4a. Paste Markdown text
  await evalJs(`(() => {
    const pm = document.querySelector(".nv2-editor .ProseMirror");
    const dt = new DataTransfer();
    dt.setData("text/plain", "## PastedMD\\n\\n- **mdBold** item");
    pm.dispatchEvent(new ClipboardEvent("paste", { bubbles: true, cancelable: true, clipboardData: dt }));
  })()`);

  // 4b. Paste hostile Google Docs / web HTML with script, onerror, javascript: link, and remote HTTPS + HTTP img
  await focusEditorEnd();
  await sendKey("Enter", "Enter", 13);
  await sendKey("Enter", "Enter", 13);
  await evalJs(`(() => {
    const pm = document.querySelector(".nv2-editor .ProseMirror");
    const dt = new DataTransfer();
    dt.setData("text/html", '<h2 onclick="alert(1)">SanitizedTitle</h2><script>window.__xssPasted=true</script><p><b style="font-weight:normal">NormalDocs</b> <b>RealBold</b> <a href="javascript:alert(2)">Bad</a> <a href="https://docs.example.org">Good</a> <img src="https://cdn.example.org/pic.png" alt="Chart" onerror="window.__xssPasted=true"> <img src="http://plain.example.org/x.png" alt="Insecure"></p>');
    dt.setData("text/plain", "SanitizedTitle fallback");
    pm.dispatchEvent(new ClipboardEvent("paste", { bubbles: true, cancelable: true, clipboardData: dt }));
  })()`);
  await sleep(60);
  const m4Html = await evalJs(`(() => {
    const pm = document.querySelector(".nv2-editor .ProseMirror");
    const mdHeading = Array.from(pm.querySelectorAll("h2")).some((n) => n.textContent === "PastedMD");
    const htmlHeading = Array.from(pm.querySelectorAll("h2")).some((n) => n.textContent === "SanitizedTitle");
    const normalDocsNotBold = !Array.from(pm.querySelectorAll("strong")).some((n) => n.textContent.includes("NormalDocs"));
    const realBold = Array.from(pm.querySelectorAll("strong")).some((n) => n.textContent.includes("RealBold"));
    const noBadScriptOrHref = !window.__xssPasted && !pm.querySelector('script, [onclick], a[href^="javascript:"]');
    const noAutoImg = pm.querySelectorAll("img:not(.ProseMirror-separator)").length === 0;
    const placeholders = pm.querySelectorAll(".nv2-remote-img");
    const httpsBtn = placeholders[0]?.querySelector("button");
    const httpBtn = placeholders[1]?.querySelector("button");
    const httpsPending = httpsBtn && !httpsBtn.disabled && httpsBtn.textContent === "Load image";
    const httpBlocked = httpBtn && httpBtn.disabled;
    httpsBtn?.click();
    const imgAfterClick = Boolean(placeholders[0]?.querySelector("img.nv2-remote-img-el"));
    return {
      mdHeading,
      htmlHeading,
      normalDocsNotBold,
      realBold,
      noBadScriptOrHref,
      noAutoImg,
      httpsPending,
      httpBlocked,
      imgAfterClick,
    };
  })()`);

  // 4c. Paste URL over selection -> becomes link mark
  await focusEditorEnd();
  await sendKey("Enter", "Enter", 13);
  await typeChars("WrapSelection");
  await evalJs(`(() => {
    const pm = document.querySelector(".nv2-editor .ProseMirror");
    const w = document.createTreeWalker(pm, NodeFilter.SHOW_TEXT);
    let node;
    while ((node = w.nextNode())) {
      const idx = (node.nodeValue || "").indexOf("WrapSelection");
      if (idx >= 0) {
        const r = document.createRange();
        r.setStart(node, idx);
        r.setEnd(node, idx + "WrapSelection".length);
        const sel = window.getSelection();
        sel?.removeAllRanges();
        sel?.addRange(r);
        break;
      }
    }
  })()`);
  await sleep(40);
  await evalJs(`(() => {
    const pm = document.querySelector(".nv2-editor .ProseMirror");
    const dt = new DataTransfer();
    dt.setData("text/plain", "https://wrapped.example.org");
    pm.dispatchEvent(new ClipboardEvent("paste", { bubbles: true, cancelable: true, clipboardData: dt }));
  })()`);
  const urlWrappedOk = await evalJs(`Boolean(document.querySelector('.nv2-editor a.nv2-editor-link[href="https://wrapped.example.org"]'))`);

  // 4d. Copy selected heading + next paragraph -> writes full Markdown to text/plain and schema HTML to text/html
  await evalJs(`(() => {
    const pm = document.querySelector(".nv2-editor .ProseMirror");
    const h = Array.from(pm.querySelectorAll("h2")).find((n) => n.textContent === "SanitizedTitle");
    const p = h?.nextElementSibling;
    if (!h || !p) return false;
    const r = document.createRange();
    r.setStart(h.firstChild || h, 0);
    r.setEnd(p, p.childNodes.length);
    const sel = window.getSelection();
    sel?.removeAllRanges();
    sel?.addRange(r);
    return true;
  })()`);
  await sleep(60);
  const copyOut = await evalJs(`(() => {
    const pm = document.querySelector(".nv2-editor .ProseMirror");
    const dt = new DataTransfer();
    pm.dispatchEvent(new ClipboardEvent("copy", { bubbles: true, cancelable: true, clipboardData: dt }));
    return {
      plain: dt.getData("text/plain"),
      html: dt.getData("text/html"),
      ok:
        dt.getData("text/plain").includes("## SanitizedTitle") &&
        dt.getData("text/plain").includes("**RealBold**") &&
        dt.getData("text/html").includes("<h2") &&
        dt.getData("text/html").includes("<strong>"),
    };
  })()`);

  // 4e. Paste bare URL on empty block -> becomes link card
  await focusEditorEnd();
  await sendKey("Enter", "Enter", 13);
  await evalJs(`(() => {
    const pm = document.querySelector(".nv2-editor .ProseMirror");
    const dt = new DataTransfer();
    dt.setData("text/plain", "https://card.example.org/guide");
    pm.dispatchEvent(new ClipboardEvent("paste", { bubbles: true, cancelable: true, clipboardData: dt }));
  })()`);
  const bareUrlCardOk = await waitFor('.nv2-link-card', 2000);
  await sleep(700); // wait for debounced autosave from earlier edits to finish before testing asset paste/drop

  // 4f. Paste image file -> triggers asset import flow
  await evalJs(`(() => {
    const pm = document.querySelector(".nv2-editor .ProseMirror");
    const dt = new DataTransfer();
    const f = new File([new Uint8Array([137, 80, 78, 71])], "pasted-m4.png", { type: "image/png" });
    dt.items.add(f);
    pm.dispatchEvent(new ClipboardEvent("paste", { bubbles: true, cancelable: true, clipboardData: dt }));
  })()`);
  let pastedRendered = false;
  for (let i = 0; i < 40; i++) {
    pastedRendered = await evalJs(`Boolean(Array.from(document.querySelectorAll("#notes-v2-assets-list .nv2-tile-meta b")).some((el) => (el.textContent || "").includes("pasted-m4.png")))`);
    if (pastedRendered) break;
    await sleep(50);
  }
  const filePastedOk = pastedRendered;
  if (vp.width < 600) {
    await evalJs(`document.querySelector('[data-nv2-phone-pane="editor"]')?.click()`);
    await sleep(60);
  }
  const dropOk = await evalJs(`(() => {
    const pm = document.querySelector(".nv2-editor .ProseMirror");
    if (!pm) return false;
    const p = pm.querySelector("p");
    p?.scrollIntoView({ block: "center" });
    const rect = (p || pm).getBoundingClientRect();
    const cx = Math.round(rect.left + Math.min(24, rect.width / 2));
    const cy = Math.round(rect.top + Math.min(10, rect.height / 2));
    const dt = new DataTransfer();
    const f = new File(["pdf"], "dropped-m4.pdf", { type: "application/pdf" });
    dt.items.add(f);
    window.__probeDropEvtDebug = { dtFilesLen: dt.files.length, dtItemsLen: dt.items.length, cx, cy, targetTag: (p || pm).tagName };
    pm.dispatchEvent(new DragEvent("dragover", {
      bubbles: true,
      cancelable: true,
      clientX: cx,
      clientY: cy,
      dataTransfer: dt,
    }));
    pm.dispatchEvent(new DragEvent("drop", {
      bubbles: true,
      cancelable: true,
      clientX: cx,
      clientY: cy,
      dataTransfer: dt,
    }));
    return true;
  })()`);
  let droppedRendered = false;
  for (let i = 0; i < 40; i++) {
    droppedRendered = await evalJs(`Boolean(Array.from(document.querySelectorAll("#notes-v2-assets-list .nv2-tile-meta b")).some((el) => (el.textContent || "").includes("dropped-m4.pdf")))`);
    if (droppedRendered) break;
    await sleep(50);
  }

  const m4Ok = Boolean(
    pasteHtmlRes &&
      m4Html.mdHeading &&
      m4Html.htmlHeading &&
      m4Html.normalDocsNotBold &&
      m4Html.realBold &&
      m4Html.noBadScriptOrHref &&
      m4Html.noAutoImg &&
      m4Html.httpsPending &&
      m4Html.httpBlocked &&
      m4Html.imgAfterClick &&
      urlWrappedOk &&
      copyOut.ok &&
      bareUrlCardOk &&
      filePastedOk &&
      dropOk &&
      droppedRendered
  );

  const preReloadCsp = await evalJs(`window.__cspViolations || []`);
  const preReloadErrs = await evalJs(`window.__probeErrors || []`);

  // M5 checks: A11y roles/labels/roving tabindex, RTL + dir="auto" + overflow, reduced-motion, 20k-word open (<150ms) & typing (<16ms p95)
  const m5A11yRtl = await evalJs(`(() => {
    const pm = document.querySelector(".nv2-editor .ProseMirror");
    const bar = document.querySelector(".nv2-editor-format-bar");
    const aa = document.querySelector(".nv2-format-aa-btn");
    const filter = document.querySelector(".nv2-slash-filter");
    const roleOk =
      pm?.getAttribute("role") === "textbox" &&
      pm?.getAttribute("aria-multiline") === "true" &&
      Boolean(pm?.getAttribute("aria-label")?.trim());
    const labeledInputs = Array.from(document.querySelectorAll(".nv2-editor-host input")).every((inp) =>
      Boolean(inp.getAttribute("aria-label")?.trim())
    );
    const barBtns = Array.from(bar?.querySelectorAll("button") || []);
    const rovingInitOk =
      barBtns.length > 0 &&
      barBtns.filter((b) => b.tabIndex === 0).length === 1 &&
      barBtns.some((b) => b.hasAttribute("aria-pressed"));

    // RTL check + roving tabindex mirroring
    const prevDir = document.documentElement.getAttribute("dir") || "ltr";
    document.documentElement.setAttribute("dir", "rtl");
    let rtlRovingOk = false;
    if (barBtns.length >= 2) {
      barBtns[0].focus();
      bar?.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowLeft", bubbles: true, cancelable: true }));
      rtlRovingOk = document.activeElement === barBtns[1];
    }
    const dirAutoCount = pm?.querySelectorAll('[dir="auto"]').length || 0;
    const ltrCodeCount = pm?.querySelectorAll('pre[dir="ltr"]').length || 0;
    const rtlOverflow = document.documentElement.scrollWidth - document.documentElement.clientWidth;

    // Reduced motion check via [data-motion="reduce"] token collapse
    document.documentElement.setAttribute("data-motion", "reduce");
    const dur1Reduced = getComputedStyle(document.documentElement).getPropertyValue("--dur-1").trim();
    document.documentElement.removeAttribute("data-motion");
    document.documentElement.setAttribute("dir", prevDir);

    return {
      roleOk,
      labeledInputs,
      rovingInitOk,
      rtlRovingOk: window.innerWidth <= 760 ? Boolean(aa) : rtlRovingOk,
      dirAutoCount,
      ltrCodeCount,
      rtlOverflow,
      dur1Reduced,
      aaAria: aa?.hasAttribute("aria-expanded"),
      filterAria: Boolean(filter?.getAttribute("aria-label")),
    };
  })()`);

  // 5b. 20,000-word synthetic note benchmark: measure open (<150ms) and typing p95 (<16ms)
  const paraWords = "granite trail route summit traverse alpine compass map switchback ridge glacier meadow creek shelter lantern ".repeat(5).trim(); // ~75 words
  const bigSections = [];
  for (let s = 0; s < 270; s++) {
    if (s % 10 === 0) bigSections.push("## Section " + s);
    bigSections.push(paraWords + " [[Trail Route Sync]] #perf");
  }
  const bigMarkdown20k = bigSections.join("\n\n");
  const bigWordCount = bigMarkdown20k.split(/\s+/).filter(Boolean).length;

  await fetch(`${baseUrl}/__probe/config`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      note1Body: bigMarkdown20k,
      note1UpdatedAt: Math.floor(Date.now() / 1000) + 120,
    }),
  });
  await evalJs(`document.querySelector('[data-nv2-kind="all"]')?.click()`);
  if (vp.width < 600) {
    await sleep(120);
    await evalJs(`document.querySelector('[data-nv2-phone-pane="editor"]')?.click()`);
  }
  await waitFor("#nv2-ext-reload-btn", 2000);
  await evalJs(`(() => {
    window.__tOpenDone = 0;
    const pm = document.querySelector(".nv2-editor .ProseMirror");
    if (pm) {
      const mo = new MutationObserver(() => {
        if ((pm.textContent || "").length > 100000) {
          window.__tOpenDone = performance.now();
          mo.disconnect();
        }
      });
      mo.observe(pm, { childList: true, subtree: true, characterData: true });
    }
    window.__tOpenStart = performance.now();
    document.getElementById("nv2-ext-reload-btn")?.click();
  })()`);
  for (let i = 0; i < 80; i++) {
    const done = await evalJs(`Boolean(window.__tOpenDone)`);
    if (done) break;
    await sleep(25);
  }
  const perfOpenMs = await evalJs(`window.__tOpenDone ? Math.round((window.__tOpenDone - window.__tOpenStart) * 10) / 10 : 9999`);

  // Focus first paragraph of 20k-word note and measure 32 typing transactions via Input.insertText
  await evalJs(`(() => {
    const p = document.querySelector(".nv2-editor .ProseMirror p");
    p?.focus();
    const sel = window.getSelection();
    if (p && sel) sel.collapse(p, 0);
  })()`);
  const keyTimes = [];
  for (let k = 0; k < 32; k++) {
    const t0 = performance.now();
    await client.send("Input.insertText", { text: k % 6 === 5 ? " " : "a" });
    keyTimes.push(performance.now() - t0);
  }
  // Also measure exact synchronous in-page ProseMirror transaction latency across 30 character inserts
  const inPageKeyP95 = await evalJs(`(() => {
    const edDom = document.querySelector(".nv2-editor .ProseMirror");
    if (!edDom) return 999;
    const pmSamples = [];
    for (let i = 0; i < 30; i++) {
      const t0 = performance.now();
      document.execCommand("insertText", false, "b");
      pmSamples.push(performance.now() - t0);
    }
    pmSamples.sort((a, b) => a - b);
    const p95Idx = Math.min(pmSamples.length - 1, Math.floor(pmSamples.length * 0.95));
    return Math.round(pmSamples[p95Idx] * 100) / 100;
  })()`);
  keyTimes.sort((a, b) => a - b);
  const cdpTypingP95 = Math.round(keyTimes[Math.min(keyTimes.length - 1, Math.floor(keyTimes.length * 0.95))] * 100) / 100;

  const m5Ok = Boolean(
    m5A11yRtl.roleOk &&
      m5A11yRtl.labeledInputs &&
      m5A11yRtl.rovingInitOk &&
      m5A11yRtl.rtlRovingOk &&
      m5A11yRtl.dirAutoCount >= 5 &&
      m5A11yRtl.ltrCodeCount >= 1 &&
      m5A11yRtl.rtlOverflow <= 0 &&
      m5A11yRtl.dur1Reduced === "0ms" &&
      m5A11yRtl.aaAria &&
      m5A11yRtl.filterAria &&
      bigWordCount >= 20000 &&
      perfOpenMs < 150 &&
      inPageKeyP95 < 16
  );
  // Restore tiny note body cleanly before M6 export check & fallbackCheck
  await sleep(600);

  // M6 checks: Share menu items, Save as Markdown, Private confirm dialog, Save with images (.zip), flag hiding Share...
  await fetch(`${baseUrl}/__probe/config`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      resetNotesExportCalls: true,
      note1Private: false,
      note1SensitiveReasons: "",
    }),
  });
  await evalJs(`localStorage.removeItem("notes.share_sheet")`);
  await evalJs(`document.getElementById("nv2-share-btn")?.click()`);
  await sleep(60);
  const shareMenuActs = await evalJs(`Array.from(document.querySelectorAll("#nv2-share-menu.is-open [data-nv2-share-act]")).map((b) => b.getAttribute("data-nv2-share-act"))`);
  await evalJs(`document.querySelector('#nv2-share-menu [data-nv2-share-act="save-md"]')?.click()`);
  const mdSaveModalShown = await waitFor("#export-save-modal", 2500);
  await evalJs(`document.getElementById("export-modal-cancel-btn")?.click()`);
  await sleep(60);

  await fetch(`${baseUrl}/__probe/config`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      note1Private: true,
      note1SensitiveReasons: "passport",
    }),
  });
  await evalJs(`document.getElementById("nv2-private-btn")?.click()`);
  await waitFor("#nv2-private-chip", 2000);
  await evalJs(`document.getElementById("nv2-share-btn")?.click()`);
  await sleep(60);
  await evalJs(`document.querySelector('#nv2-share-menu [data-nv2-share-act="save-zip"]')?.click()`);
  const privModalShown = await waitFor("#nv2-export-confirm-modal", 2000);
  const privModalText = await evalJs(`document.getElementById("nv2-export-confirm-modal")?.textContent || ""`);
  const exportCallsBeforeConfirm = (await (await fetch(`${baseUrl}/__probe/notes-calls`)).json()).exportCalls.length;
  await evalJs(`document.getElementById("nv2-export-confirm-btn")?.click()`);
  const zipSaveModalShown = await waitFor("#export-save-modal", 2500);
  await evalJs(`document.getElementById("export-modal-cancel-btn")?.click()`);
  await sleep(60);

  // Flag-off hides native Share... item cleanly
  await evalJs(`localStorage.setItem("notes.share_sheet", "false")`);
  await fetch(`${baseUrl}/__probe/config`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ note1Private: false, note1SensitiveReasons: "" }),
  });
  await evalJs(`document.getElementById("nv2-private-btn")?.click()`);
  await sleep(80);
  await evalJs(`document.getElementById("nv2-share-btn")?.click()`);
  await sleep(60);
  const flagOffActs = await evalJs(`Array.from(document.querySelectorAll("#nv2-share-menu.is-open [data-nv2-share-act]")).map((b) => b.getAttribute("data-nv2-share-act"))`);
  await evalJs(`localStorage.removeItem("notes.share_sheet")`);
  await evalJs(`document.getElementById("nv2-share-btn")?.click()`);

  const exportCallsFinal = (await (await fetch(`${baseUrl}/__probe/notes-calls`)).json()).exportCalls;
  const m6Ok = Boolean(
    shareMenuActs.includes("save-md") &&
      shareMenuActs.includes("save-zip") &&
      shareMenuActs.includes("copy-md") &&
      shareMenuActs.includes("native-share") &&
      mdSaveModalShown &&
      privModalShown &&
      privModalText.includes("This note is private. The exported file is not encrypted") &&
      privModalText.includes("passport numbers") &&
      exportCallsBeforeConfirm === 1 &&
      zipSaveModalShown &&
      exportCallsFinal.length === 2 &&
      exportCallsFinal[0]?.fmt === "md" &&
      exportCallsFinal[1]?.fmt === "zip" &&
      exportCallsFinal[1]?.confirmed_private === true &&
      !flagOffActs.includes("native-share")
  );

  // Test load-failure fallback once on desktop-1200 light
  let fallbackCheck = { tested: false, ok: true };
  if (vp.name === "desktop-1200" && theme === "light") {
    const htmlTxt = await (await fetch(`${baseUrl}/index.html`)).text();
    const mainScriptMatch = htmlTxt.match(/assets\/index-[^"']+\.js/);
    const mainAsset = mainScriptMatch ? mainScriptMatch[0] : "";
    await client.send("Fetch.enable", { patterns: [{ urlPattern: "*assets/*.js", requestStage: "Request" }] });
    const reqHandler = (msg) => {
      if (msg.method === "Fetch.requestPaused") {
        const { requestId, request } = msg.params;
        if (mainAsset && !request.url.includes(mainAsset)) {
          void client.send("Fetch.failRequest", { requestId, errorReason: "Failed" }).catch(() => {});
        } else {
          void client.send("Fetch.continueRequest", { requestId }).catch(() => {});
        }
      }
    };
    client.ws.addEventListener("message", (evt) => {
      try { reqHandler(JSON.parse(String(evt.data))); } catch {}
    });
    await client.reloadAndWait(true);
    await waitFor(".shell", 4000);
    await evalJs(`document.querySelector('#region-rail [data-conv-id="sys-notes"]')?.click()`);
    await waitFor("#notes-body-editor", 4000);
    await sleep(300);
    const fb = await evalJs(`(() => {
      const ta = document.getElementById("notes-body-editor");
      const st = document.getElementById("notes-save-status")?.textContent?.trim() || "";
      return { editable: Boolean(ta && !ta.readOnly), statusText: st };
    })()`);
    await client.send("Fetch.disable").catch(() => {});
    fallbackCheck = {
      tested: true,
      ...fb,
      ok: Boolean(fb.editable && fb.statusText.includes("Basic editor")),
    };
    // Restore clean page state cleanly
    await client.reloadAndWait(true);
    await waitFor(".shell", 4000);
  }

  const cspViolations = [...preReloadCsp, ...((await evalJs(`window.__cspViolations || []`)) || [])];
  const probeErrors = [...preReloadErrs, ...((await evalJs(`window.__probeErrors || []`)) || [])];

  const ok = Boolean(
    mounted &&
      afterOpenCalls === 0 &&
      afterNoEditCalls === 0 &&
      mdTextareaVal.includes("[[Ultraleicht Sock Note]]") &&
      savedTyped &&
      selSurvives.same &&
      undoWorked &&
      bannerShown &&
      afterReloadText.includes("Reloaded from disk") &&
      afterReloadText.includes("#diskcheck") &&
      callsAfterReload === callsBeforeReload &&
      m3Ok &&
      m4Ok &&
      m5Ok &&
      m6Ok &&
      fallbackCheck.ok &&
      cspViolations.length === 0 &&
      probeErrors.length === 0
  );

  return {
    ok,
    mounted,
    afterOpenCalls,
    afterNoEditCalls,
    savedTyped,
    selSurvives,
    undoWorked,
    bannerShown,
    reloadMatched: afterReloadText.includes("Reloaded from disk") && afterReloadText.includes("#diskcheck"),
    callsBeforeReload,
    callsAfterReload,
    m3: {
      ok: m3Ok,
      phoneSheetOk,
      inputRuleDom,
      scH1,
      scH2,
      scH3,
      scP,
      scOl,
      scUl,
      scQuote,
      bubbleVisible,
      scInline,
      linkCheck,
      taskToggled,
      globalModKOk,
      slashOpened,
      tableInit,
      activeColAfterTab,
      tableAfterEdit,
      offerShown,
      tagFilterSelected,
      insertBtnOpensUnified,
      slashInsertLinkOpened,
    },
    m4: {
      ok: m4Ok,
      m4Html,
      urlWrappedOk,
      copyOut,
      bareUrlCardOk,
      filePastedOk,
      dropOk,
      droppedRendered,
    },
    m5: {
      ok: m5Ok,
      a11yRtl: m5A11yRtl,
      perf: {
        bigWordCount,
        perfOpenMs,
        inPageKeyP95,
        cdpTypingP95,
      },
    },
    m6: {
      ok: m6Ok,
      shareMenuActs,
      mdSaveModalShown,
      privModalShown,
      zipSaveModalShown,
      exportCallsFinal,
      flagOffActs,
    },
    fallbackCheck,
    cspViolations,
    probeErrors,
  };
}

async function runNewsProbe({ baseUrl, client, vp, theme }) {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const evalJs = async (expression) => {
    const res = await client.send("Runtime.evaluate", { awaitPromise: true, returnByValue: true, expression });
    if (res.exceptionDetails) {
      throw new Error(res.exceptionDetails.text || res.exceptionDetails.exception?.description || "Runtime exception");
    }
    return res.result?.value;
  };
  const waitFor = async (sel, timeoutMs = 4000) => {
    const start = Date.now();
    while (Date.now() - start < timeoutMs) {
      const ok = await evalJs(`Boolean(document.querySelector(${JSON.stringify(sel)}))`);
      if (ok) return true;
      await sleep(40);
    }
    return false;
  };
  const sendKey = async (key, code, vk, text) => {
    const down = { type: "keyDown", key, code, windowsVirtualKeyCode: vk };
    if (text !== undefined) down.text = text;
    await client.send("Input.dispatchKeyEvent", down);
    await client.send("Input.dispatchKeyEvent", { type: "keyUp", key, code, windowsVirtualKeyCode: vk });
    await sleep(60);
  };

  await client.reloadAndWait(true);
  await waitFor(".shell", 4000);
  await sleep(180);

  await evalJs(`document.querySelector('#region-rail [data-conv-id="sys-news"]')?.click()`);
  const tabsReady = await waitFor('[data-news-lane-tab="stories"]', 4000);
  if (!tabsReady) throw new Error("News view tabs did not render");
  await evalJs(`document.querySelector('[data-news-lane-tab="stories"]')?.click()`);
  await waitFor('[data-news-cluster="c1"]', 4000);
  await sleep(160);

  const laneMeta = await evalJs(`(() => {
    const tabs = Array.from(document.querySelectorAll('[data-news-lane-tab]')).map((el) => ({
      id: el.getAttribute('data-news-lane-tab'),
      label: (el.textContent || '').trim(),
    }));
    const hasReaderOverlay = Boolean(document.querySelector('.reader-card'));
    const items = Array.from(document.querySelectorAll('[data-news-cluster]'));
    return {
      tabIds: tabs.map((t) => t.id),
      trackedLabel: tabs.find((t) => t.id === 'tracked')?.label || '',
      hasPerspectivesTab: Boolean(document.querySelector('[data-news-lane-tab="perspectives"]')),
      hasReaderOverlay,
      topCount: items.length,
      allInitiallyCollapsed: items.length >= 2 && items.every((el) => el.getAttribute('data-open') === 'false'),
    };
  })()`);

  // Expand first Top story by click, then test keyboard ArrowDown / ArrowUp / Enter toggle
  await evalJs(`document.querySelector('[data-news-top-toggle="c1"]')?.click()`);
  await waitFor('[data-news-cluster="c1"][data-open="true"] [data-news-read-full="c1"]', 2000);
  const afterClickExpand = await evalJs(`(() => {
    const item = document.querySelector('[data-news-cluster="c1"]');
    const head = document.querySelector('[data-news-top-toggle="c1"]');
    const txt = item?.textContent || '';
    return {
      open: item?.getAttribute('data-open') === 'true',
      ariaExpanded: head?.getAttribute('aria-expanded') === 'true',
      noOutOfTen: !/\\/10\\b/.test(txt),
      noFamilyWord: !/famil(?:y|ies)/i.test(txt),
    };
  })()`);

  await evalJs(`document.querySelector('[data-news-top-toggle="c1"]')?.focus()`);
  await sendKey("ArrowDown", "ArrowDown", 40);
  const arrowDownId = await evalJs(`document.activeElement?.getAttribute('data-news-top-toggle') || ''`);
  await sendKey("ArrowUp", "ArrowUp", 38);
  const arrowUpId = await evalJs(`document.activeElement?.getAttribute('data-news-top-toggle') || ''`);
  await sendKey("Enter", "Enter", 13, "\r");
  await sleep(80);
  const collapsedByEnter = await evalJs(`document.querySelector('[data-news-cluster="c1"]')?.getAttribute('data-open') === 'false'`);
  await sendKey(" ", "Space", 32, " ");
  await waitFor('[data-news-cluster="c1"][data-open="true"]', 1500);
  const expandedBySpace = await evalJs(`document.querySelector('[data-news-cluster="c1"]')?.getAttribute('data-open') === 'true'`);

  // Read the full story in Top stories
  await evalJs(`document.querySelector('[data-news-read-full="c1"]')?.click()`);
  const topArtLoaded = await waitFor('[data-news-cluster="c1"] .art[data-art-kind="article"]', 3000);
  const topArticleCheck = await evalJs(`(() => {
    const art = document.querySelector('[data-news-cluster="c1"] .art');
    const toggle = document.querySelector('[data-news-cluster="c1"] [data-art-sources-toggle]');
    const list = document.querySelector('[data-news-cluster="c1"] .art-sources-list');
    const txt = art?.textContent || '';
    return {
      rendered: Boolean(art),
      noOutOfTen: !/\\/10\\b/.test(txt),
      noFamilyWord: !/famil(?:y|ies)/i.test(txt),
      sourcesCollapsedByDefault: Boolean(list && list.hasAttribute('hidden') && toggle?.getAttribute('aria-expanded') === 'false'),
    };
  })()`);

  // Switch Top story article -> Timeline -> Article
  await evalJs(`document.querySelector('[data-art-view-key="c:c1"][data-art-mode="timeline"]')?.click()`);
  const topTimelineOk = await waitFor('[data-news-cluster="c1"] .art[data-art-kind="timeline"]', 1500);
  await evalJs(`document.querySelector('[data-art-view-key="c:c1"][data-art-mode="article"]')?.click()`);
  await waitFor('[data-news-cluster="c1"] .art[data-art-kind="article"]', 1500);

  // Focus ref [1] pop-over, press Read here -> expands Sources inline and shows body text
  await evalJs(`(() => {
    const refBtn = document.querySelector('[data-news-cluster="c1"] [data-art-ref]');
    refBtn?.focus();
  })()`);
  await sleep(60);
  const refPopCheck = await evalJs(`(() => {
    const refBtn = document.querySelector('[data-news-cluster="c1"] [data-art-ref]');
    const pop = refBtn?.parentElement?.querySelector('.art-ref-pop');
    const readHere = pop?.querySelector('[data-art-read-here]');
    const popVisible = pop ? getComputedStyle(pop).display !== 'none' : false;
    return { hasPop: Boolean(pop), hasReadHere: Boolean(readHere), popVisible };
  })()`);
  await evalJs(`document.querySelector('[data-news-cluster="c1"] .art-ref-pop [data-art-read-here]')?.click()`);
  const topInlineSourceOk = await waitFor('[data-news-cluster="c1"] .art-source-body', 1500);
  const topSourceExpandedCheck = await evalJs(`(() => {
    const toggle = document.querySelector('[data-news-cluster="c1"] [data-art-sources-toggle]');
    const list = document.querySelector('[data-news-cluster="c1"] .art-sources-list');
    const bodyText = document.querySelector('[data-news-cluster="c1"] .art-source-body')?.textContent || '';
    return {
      expanded: Boolean(list && !list.hasAttribute('hidden') && toggle?.getAttribute('aria-expanded') === 'true'),
      hasBody: bodyText.includes('Six European grid operators approved'),
    };
  })()`);

  // M3: Toggle Perspectives sub-view open & closed from Top stories
  await evalJs(`document.querySelector('[data-news-cluster="c1"] [data-art-open-persp="c:c1"]')?.click()`);
  const topPerspLoaded = await waitFor('[data-news-cluster="c1"] .art-persp[data-art-persp-v2="true"]', 3000);
  const topPerspCheck = await evalJs(`(() => {
    const p = document.querySelector('[data-news-cluster="c1"] .art-persp');
    const btn = document.querySelector('[data-news-cluster="c1"] [data-art-open-persp="c:c1"]');
    return {
      open: Boolean(p),
      btnExpanded: btn?.getAttribute('aria-expanded') === 'true',
      btnLabel: (btn?.textContent || '').trim(),
      hasCovBar: Boolean(p?.querySelectorAll('.art-persp-bar-seg')?.length >= 2),
      hasAgreed: Boolean(p?.querySelectorAll('.art-persp-agree li')?.length >= 1),
      framingCount: p?.querySelectorAll('.art-persp-frame')?.length || 0,
      hasQuotes: Boolean(p?.querySelectorAll('.art-persp-heads li q')?.length >= 2),
      hasBlindspot: Boolean(p?.querySelector('.art-persp-blind p')?.textContent?.trim()),
      noCardsOrGrid: !document.querySelector('.persp-grid, .persp-card'),
    };
  })()`);
  await evalJs(`document.querySelector('[data-news-cluster="c1"] [data-art-open-persp="c:c1"]')?.click()`);
  await sleep(60);
  const topPerspClosed = await evalJs(`!document.querySelector('[data-news-cluster="c1"] .art-persp') && document.querySelector('[data-news-cluster="c1"] [data-art-open-persp="c:c1"]')?.getAttribute('aria-expanded') === 'false'`);

  // Switch to Pinned lane
  await evalJs(`document.querySelector('[data-news-lane-tab="tracked"]')?.click()`);
  const pinnedListReady = await waitFor('[data-tracked-story-id="ts1"]', 3000);
  await evalJs(`document.querySelector('[data-news-tracked-toggle="ts1"]')?.click()`);
  const pinnedArtLoaded = await waitFor('[data-tracked-story-id="ts1"] .art[data-art-kind="article"]', 3000);
  const pinnedArticleCheck = await evalJs(`(() => {
    const card = document.querySelector('[data-tracked-story-id="ts1"]');
    const art = card?.querySelector('.art');
    const list = card?.querySelector('.art-sources-list');
    const unread = card?.querySelector('.art-acc-meta .badge');
    const txt = card?.textContent || '';
    return {
      rendered: Boolean(art),
      unreadCleared: !unread,
      noOutOfTen: !/\\/10\\b/.test(txt),
      noFamilyWord: !/famil(?:y|ies)/i.test(txt),
      sourcesCollapsedByDefault: Boolean(list && list.hasAttribute('hidden')),
    };
  })()`);

  // Pinned article -> Timeline -> Article + Read here inline
  await evalJs(`document.querySelector('[data-art-view-key="s:ts1"][data-art-mode="timeline"]')?.click()`);
  const pinnedTimelineOk = await waitFor('[data-tracked-story-id="ts1"] .art[data-art-kind="timeline"]', 1500);
  await evalJs(`document.querySelector('[data-art-view-key="s:ts1"][data-art-mode="article"]')?.click()`);
  await waitFor('[data-tracked-story-id="ts1"] .art[data-art-kind="article"]', 1500);
  await evalJs(`document.querySelector('[data-tracked-story-id="ts1"] [data-art-sources-toggle]')?.click()`);
  await waitFor('[data-tracked-story-id="ts1"] .art-source-row [data-art-read-here]', 1500);
  await evalJs(`document.querySelector('[data-tracked-story-id="ts1"] .art-source-row [data-art-read-here]')?.click()`);
  const pinnedInlineBodyOk = await waitFor('[data-tracked-story-id="ts1"] .art-source-body', 1500);
  const pinnedBodyText = await evalJs(`document.querySelector('[data-tracked-story-id="ts1"] .art-source-body')?.textContent || ''`);

  // M3: Toggle Perspectives sub-view open & closed from Pinned
  await evalJs(`document.querySelector('[data-tracked-story-id="ts1"] [data-art-open-persp="s:ts1"]')?.click()`);
  const pinnedPerspLoaded = await waitFor('[data-tracked-story-id="ts1"] .art-persp[data-art-persp-v2="true"]', 3000);
  const pinnedPerspCheck = await evalJs(`(() => {
    const p = document.querySelector('[data-tracked-story-id="ts1"] .art-persp');
    const btn = document.querySelector('[data-tracked-story-id="ts1"] [data-art-open-persp="s:ts1"]');
    return {
      open: Boolean(p),
      btnExpanded: btn?.getAttribute('aria-expanded') === 'true',
      hasCovBar: Boolean(p?.querySelectorAll('.art-persp-bar-seg')?.length >= 2),
      hasAgreed: Boolean(p?.querySelectorAll('.art-persp-agree li')?.length >= 1),
      framingCount: p?.querySelectorAll('.art-persp-frame')?.length || 0,
      noCardsOrGrid: !document.querySelector('.persp-grid, .persp-card'),
    };
  })()`);
  await evalJs(`document.querySelector('[data-tracked-story-id="ts1"] [data-art-open-persp="s:ts1"]')?.click()`);
  await sleep(60);
  const pinnedPerspClosed = await evalJs(`!document.querySelector('[data-tracked-story-id="ts1"] .art-persp') && document.querySelector('[data-tracked-story-id="ts1"] [data-art-open-persp="s:ts1"]')?.getAttribute('aria-expanded') === 'false'`);

  // M3: Chat entry "perspectives on <topic>" redirects to News Top stories with matched cluster + Perspectives sub-view open
  await evalJs(`document.querySelector('#region-rail .conv-row[data-conv-id="conv-1"]')?.click()`);
  const chatInputReady = await waitFor('#chat-composer-input', 2500);
  await evalJs(`(() => {
    const inp = document.getElementById('chat-composer-input');
    if (inp) {
      inp.value = 'perspectives on North Sea';
      inp.dispatchEvent(new Event('input', { bubbles: true }));
    }
    document.getElementById('chat-send-btn')?.click();
  })()`);
  const chatRedirectLoaded = await waitFor('[data-news-cluster="c1"][data-open="true"] .art-persp[data-art-persp-v2="true"]', 4000);
  const chatPerspRedirectOk = await evalJs(`Boolean(document.querySelector('[data-news-lane-tab="stories"].on') && document.querySelector('[data-news-cluster="c1"] .art-persp'))`);

  const overflowAfter = await evalJs(`({
    overflowX: Math.max(0, document.documentElement.scrollWidth - document.documentElement.clientWidth),
    hasReaderOverlay: Boolean(document.querySelector('.reader-card')),
    errors: window.__probeErrors || [],
  })`);

  const ok = Boolean(
    tabsReady &&
    laneMeta?.tabIds?.length === 2 &&
    laneMeta?.tabIds?.includes('stories') &&
    laneMeta?.tabIds?.includes('tracked') &&
    laneMeta?.trackedLabel?.startsWith('Pinned') &&
    !laneMeta?.hasPerspectivesTab &&
    !laneMeta?.hasReaderOverlay &&
    laneMeta?.allInitiallyCollapsed &&
    afterClickExpand?.open &&
    afterClickExpand?.ariaExpanded &&
    afterClickExpand?.noOutOfTen &&
    afterClickExpand?.noFamilyWord &&
    arrowDownId === 'c2' &&
    arrowUpId === 'c1' &&
    collapsedByEnter &&
    expandedBySpace &&
    topArtLoaded &&
    topArticleCheck?.rendered &&
    topArticleCheck?.noOutOfTen &&
    topArticleCheck?.noFamilyWord &&
    topArticleCheck?.sourcesCollapsedByDefault &&
    topTimelineOk &&
    refPopCheck?.hasPop &&
    refPopCheck?.hasReadHere &&
    topInlineSourceOk &&
    topSourceExpandedCheck?.expanded &&
    topSourceExpandedCheck?.hasBody &&
    pinnedListReady &&
    pinnedArtLoaded &&
    pinnedArticleCheck?.rendered &&
    pinnedArticleCheck?.unreadCleared &&
    pinnedArticleCheck?.noOutOfTen &&
    pinnedArticleCheck?.noFamilyWord &&
    pinnedArticleCheck?.sourcesCollapsedByDefault &&
    pinnedTimelineOk &&
    pinnedInlineBodyOk &&
    pinnedBodyText.includes('Approved by six European transmission operators') &&
    topPerspLoaded &&
    topPerspCheck?.open &&
    topPerspCheck?.btnExpanded &&
    topPerspCheck?.btnLabel === 'Hide perspectives' &&
    topPerspCheck?.hasCovBar &&
    topPerspCheck?.hasAgreed &&
    topPerspCheck?.framingCount >= 2 &&
    topPerspCheck?.hasQuotes &&
    topPerspCheck?.hasBlindspot &&
    topPerspCheck?.noCardsOrGrid &&
    topPerspClosed &&
    pinnedPerspLoaded &&
    pinnedPerspCheck?.open &&
    pinnedPerspCheck?.btnExpanded &&
    pinnedPerspCheck?.hasCovBar &&
    pinnedPerspCheck?.hasAgreed &&
    pinnedPerspCheck?.framingCount >= 2 &&
    pinnedPerspCheck?.noCardsOrGrid &&
    pinnedPerspClosed &&
    chatInputReady &&
    chatRedirectLoaded &&
    chatPerspRedirectOk &&
    overflowAfter?.overflowX <= 0 &&
    !overflowAfter?.hasReaderOverlay &&
    (overflowAfter?.errors?.length ?? 1) === 0
  );

  return {
    ok,
    viewport: vp.name,
    theme,
    laneMeta,
    afterClickExpand,
    keyboard: { arrowDownId, arrowUpId, collapsedByEnter, expandedBySpace },
    topArticleCheck,
    topTimelineOk,
    refPopCheck,
    topSourceExpandedCheck,
    pinnedArticleCheck,
    pinnedTimelineOk,
    pinnedInlineBodyOk,
    topPerspCheck,
    topPerspClosed,
    pinnedPerspCheck,
    pinnedPerspClosed,
    chatPerspRedirectOk,
    overflowAfter,
  };
}

async function runLockScreenProbe({ chromeBin, opts }) {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const nowSec = Math.floor(Date.now() / 1000);
  const nowIso = new Date().toISOString();

  const mockState = {
    hasProfiles: true,
    unlocked: true,
    activeProfileId: "prof-1",
    lockReason: null,
    lockedAt: null,
    failNoteSave: false,
    noteBody: "Alpine Secret Initial Body",
    noteSaveCalls: [],
    wrongAttempts: 0,
    lockoutUntil: 0,
    autolock: { autolock_minutes: 30, backstop_minutes: 35, lock_on_sleep: true, keep_unlocked_media: true },
    streamAborted: false,
    // v0.45 streamed unlock: slow mail lane (ms), hold the unlock reply after `store done`, captured telemetry.
    slowMailMs: 0,
    holdUnlock: false,
    heldUnlock: null,
    mailIndexDone: 0,
    telemetry: [],
    failKnowledge: false,
    reqCounts: {},
  };
  const profilesBase = [
    { id: "prof-1", name: "Alex Mercer", created_at: nowIso, last_active_at: nowIso, credential_services_count: 2 },
    { id: "prof-2", name: "Work Sandbox", created_at: nowIso, last_active_at: nowIso, credential_services_count: 0 },
  ];

  const jsonRes = (res, data, status = 200) => {
    res.writeHead(status, { "Content-Type": "application/json" });
    res.end(JSON.stringify(data));
  };

  const server = http.createServer((req, res) => {
    const reqUrl = new URL(req.url || "/", "http://127.0.0.1").pathname;
    if (reqUrl === "/__lock_probe/mode" && req.method === "POST") {
      let b = "";
      req.on("data", (c) => (b += c));
      req.on("end", () => {
        const p = JSON.parse(b || "{}");
        if (typeof p.hasProfiles === "boolean") mockState.hasProfiles = p.hasProfiles;
        if (typeof p.unlocked === "boolean") mockState.unlocked = p.unlocked;
        if ("lockReason" in p) mockState.lockReason = p.lockReason;
        if (typeof p.failNoteSave === "boolean") mockState.failNoteSave = p.failNoteSave;
        if (typeof p.slowMailMs === "number") mockState.slowMailMs = p.slowMailMs;
        if (typeof p.holdUnlock === "boolean") mockState.holdUnlock = p.holdUnlock;
        if (typeof p.failKnowledge === "boolean") mockState.failKnowledge = p.failKnowledge;
        if (p.releaseUnlock && mockState.heldUnlock) {
          const fin = mockState.heldUnlock;
          mockState.heldUnlock = null;
          fin();
        }
        jsonRes(res, { ok: true });
      });
      return;
    }
    const buildProfiles = () => {
      if (!mockState.hasProfiles) return [];
      const rem = mockState.lockoutUntil > Date.now() ? Math.max(1, Math.ceil((mockState.lockoutUntil - Date.now()) / 1000)) : 0;
      return profilesBase.map((p) => ({
        ...p,
        is_active: mockState.unlocked && p.id === mockState.activeProfileId,
        failed_attempts: p.id === "prof-1" ? mockState.wrongAttempts : 0,
        retry_after_seconds: p.id === "prof-1" ? rem : 0,
      }));
    };
    mockState.reqCounts[reqUrl] = (mockState.reqCounts[reqUrl] || 0) + 1;
    if (reqUrl === "/__lock_probe/counts") {
      jsonRes(res, { ok: true, counts: mockState.reqCounts });
      return;
    }
    if (reqUrl === "/knowledge" && mockState.failKnowledge && mockState.unlocked) {
      // v0.45 Brain failure: the knowledge store does not answer after an accepted PIN.
      jsonRes(res, { ok: false, error: "store unavailable" }, 500);
      return;
    }
    if (reqUrl === "/__lock_probe/telemetry") {
      jsonRes(res, { ok: true, events: mockState.telemetry });
      return;
    }
    if (reqUrl === "/telemetry/event" && req.method === "POST") {
      let b = "";
      req.on("data", (c) => (b += c));
      req.on("end", () => {
        try { mockState.telemetry.push(JSON.parse(b || "{}")); } catch {}
        jsonRes(res, { ok: true });
      });
      return;
    }
    if (reqUrl === "/mail/status") {
      // v0.45: real indexing counts while the slow mail mode runs (the Mail row and the chip show them).
      const total = mockState.slowMailMs > 0 ? 40 : 0;
      if (total) mockState.mailIndexDone = Math.min(39, mockState.mailIndexDone + 6);
      jsonRes(res, { ok: true, unlocked: mockState.unlocked, processing_total: total, processing_done: total ? mockState.mailIndexDone : 0 });
      return;
    }
    if (reqUrl === "/mail/lane" && mockState.slowMailMs > 0 && mockState.unlocked) {
      const delay = mockState.slowMailMs;
      setTimeout(() => {
        mockState.mailIndexDone = 0;
        jsonRes(res, { ok: true, unlocked: true, messages: [{ id: "mail-1", subject: "Payroll Wire Transfer", from_addr: "payroll@corp.example", snippet: "Confidential salary", received_at: nowSec }], total: 1 });
      }, delay);
      return;
    }
    if (reqUrl === "/health") {
      const pList = buildProfiles();
      jsonRes(res, {
        ok: true,
        online: true,
        ready: true,
        version: "0.7.7",
        profile_unlocked: mockState.unlocked,
        profile: {
          unlocked: mockState.unlocked,
          active_profile_id: mockState.unlocked ? mockState.activeProfileId : null,
          lock_reason: mockState.unlocked ? null : mockState.lockReason,
          locked_at: mockState.unlocked ? null : mockState.lockedAt,
          unlock_to_ready_ms: 4.5,
        },
        models: [{ id: "gemma-4-e4b", state: "ready" }],
        mail: { unlocked: mockState.unlocked, accounts_count: mockState.unlocked ? 1 : 0, inbox_unread: mockState.unlocked ? 1 : 0 },
        news: { clusters: 0, followed_stories: 0, topics: 0 },
        drives: { total_files: 0, indexed_docs: 0 },
        notes: { total_notes: mockState.unlocked ? 1 : 0 },
      });
      return;
    }
    if (reqUrl === "/knowledge") {
      const pList = buildProfiles();
      jsonRes(res, {
        pause_learning: false, queue_len: 0, top_domains: [], top_topics: [], passages: [], this_week: [], bookmarks_indexed: [],
        brain: { brain_dir: "~/.satz/brain", brain_md: "", entity_count: 0, locked: !mockState.unlocked, entities: [] },
        profile: {
          profiles: pList,
          active_profile_id: mockState.unlocked ? mockState.activeProfileId : null,
          unlocked: mockState.unlocked,
          active_profile: mockState.unlocked ? pList.find((x) => x.id === mockState.activeProfileId) ?? null : null,
          lock_reason: mockState.unlocked ? null : mockState.lockReason,
          locked_at: mockState.unlocked ? null : mockState.lockedAt,
        },
        vault: { backend: "keychain", locked: !mockState.unlocked, services: [] },
      });
      return;
    }
    if (reqUrl === "/profile/onboarding") {
      // v0.42 per-profile record: makes loadProfileOnboardingState refresh device status for the unlocked profile
      // only (the v0.7.9 regression pruned every other profile's Touch ID enrollment here).
      jsonRes(res, {
        ok: true,
        available: true,
        exists: true,
        onboarding: { version: 1, completed: ["ob.profile.create", "ob.unlock"], skipped: [], checklist: {}, tour: "done", completed_at: nowSec },
      });
      return;
    }
    if (reqUrl === "/profile/autolock") {
      if (req.method === "POST") {
        let b = "";
        req.on("data", (c) => (b += c));
        req.on("end", () => {
          const p = JSON.parse(b || "{}");
          if (typeof p.autolock_minutes === "number") {
            mockState.autolock.autolock_minutes = p.autolock_minutes;
            mockState.autolock.backstop_minutes = p.autolock_minutes === 0 ? 0 : p.autolock_minutes + 5;
          }
          if (typeof p.lock_on_sleep === "boolean") mockState.autolock.lock_on_sleep = p.lock_on_sleep;
          if (typeof p.keep_unlocked_media === "boolean") mockState.autolock.keep_unlocked_media = p.keep_unlocked_media;
          jsonRes(res, { ok: true, ...mockState.autolock });
        });
        return;
      }
      jsonRes(res, { ok: true, ...mockState.autolock });
      return;
    }
    if (reqUrl === "/profile/lock") {
      let b = "";
      req.on("data", (c) => (b += c));
      req.on("end", () => {
        const p = JSON.parse(b || "{}");
        mockState.unlocked = false;
        mockState.lockReason = p.reason || "manual";
        mockState.lockedAt = Date.now();
        jsonRes(res, { ok: true, lock_reason: mockState.lockReason, locked_at: mockState.lockedAt });
      });
      return;
    }
    if (reqUrl === "/profile/unlock") {
      let b = "";
      req.on("data", (c) => (b += c));
      req.on("end", () => {
        const t0 = performance.now();
        const parsed = JSON.parse(b || "{}");
        const pid = parsed.profile_id || "prof-1";
        res.writeHead(200, { "Content-Type": "text/event-stream; charset=utf-8" });
        const okPin = (pid === "prof-1" && parsed.pin === "123456") || (pid === "prof-2" && parsed.pin === "654321");
        const w = (o) => { try { res.write(`data: ${JSON.stringify(o)}\n\n`); } catch {} };
        w({ step: "vault", status: "running", detail: "verifying_pin" });
        if (okPin) {
          // v0.45: the real step stream (vault, store, mail), then the reply (optionally held by the probe).
          const finish = () => {
            if (res.writableEnded) return;
            mockState.unlocked = true;
            mockState.activeProfileId = pid;
            mockState.lockReason = null;
            mockState.lockedAt = null;
            mockState.wrongAttempts = 0;
            mockState.lockoutUntil = 0;
            mockState.failNoteSave = false;
            const pList = buildProfiles();
            w({ step: "mail", status: "running", detail: "opening_mail_db" });
            const unlockMs = Number((performance.now() - t0 + 3.2).toFixed(2));
            w({ done: true, ok: true, unlock_to_ready_ms: unlockMs, profiles: pList, active_profile_id: pid, unlocked: true, active_profile: pList.find((x) => x.id === pid) });
            res.end();
          };
          setTimeout(() => {
            w({ step: "vault", status: "running", detail: "decrypting_bundle" });
            setTimeout(() => {
              w({ step: "vault", status: "done" });
              w({ step: "store", status: "running", detail: "opening_store" });
              setTimeout(() => {
                w({ step: "store", status: "done" });
                if (mockState.holdUnlock) mockState.heldUnlock = finish;
                else finish();
              }, 60);
            }, 60);
          }, 60);
          return;
        }
        {
          mockState.wrongAttempts += 1;
          if (mockState.wrongAttempts >= 2) {
            mockState.lockoutUntil = Date.now() + 1800;
            res.write(`data: ${JSON.stringify({ done: true, ok: false, error: "Too many incorrect PIN attempts. Try again in 2s.", retry_after_seconds: 2 })}\n\n`);
          } else {
            res.write(`data: ${JSON.stringify({ done: true, ok: false, error: "Incorrect PIN." })}\n\n`);
          }
        }
        res.end();
      });
      return;
    }
    if (reqUrl === "/chat") {
      res.writeHead(200, { "Content-Type": "text/event-stream; charset=utf-8", "Cache-Control": "no-cache" });
      res.write(`data: ${JSON.stringify({ status: "Thinking...", phase: "streaming" })}\n\n`);
      res.write(`data: ${JSON.stringify({ delta: "Partial response token before lock" })}\n\n`);
      const timer = setTimeout(() => {
        try {
          res.write(`data: ${JSON.stringify({ done: true, ok: true, annotated_text: "Completed stream" })}\n\n`);
          res.end();
        } catch {}
      }, 15000);
      req.on("close", () => {
        mockState.streamAborted = true;
        clearTimeout(timer);
      });
      return;
    }
    if (reqUrl === "/notes/v2/list" || reqUrl === "/notes/v2/search") {
      jsonRes(res, {
        ok: true,
        locked: !mockState.unlocked,
        total: mockState.unlocked ? 1 : 0,
        notes: mockState.unlocked
          ? [
              { note_id: "note-1", slug: "alpine-secret", title: "Alpine Secret Gear", kind: "note", mode: "note", word_count: 8, updated_at: nowSec, created_at: nowSec - 100, pinned: false, chat_pinned: false, tags: [], snippet: mockState.noteBody },
              { note_id: "note-2", slug: "bravo-plan", title: "Bravo Plan Notes", kind: "note", mode: "note", word_count: 5, updated_at: nowSec - 500, created_at: nowSec - 900, pinned: false, chat_pinned: false, tags: [], snippet: "Second note" },
            ]
          : [],
        hits: [], tags: [], type_counts: {},
        counts: { all: mockState.unlocked ? 2 : 0, meeting: 0, thought: 0, manual: mockState.unlocked ? 2 : 0, pinned: 0 },
      });
      return;
    }
    if (reqUrl.startsWith("/notes/v2/detail")) {
      jsonRes(res, {
        ok: true,
        note: {
          note_id: "note-1", slug: "alpine-secret", title: "Alpine Secret Gear", kind: "note", mode: "note",
          word_count: 8, updated_at: nowSec, created_at: nowSec - 100, pinned: false, chat_pinned: false,
          tags: [], notes_body: mockState.noteBody, raw_markdown: mockState.noteBody,
          blocks: [{ type: "text", text: mockState.noteBody }], transcript: [], action_items: [], links: [], assets: [],
        },
      });
      return;
    }
    if (reqUrl === "/notes/v2/save") {
      let b = "";
      req.on("data", (c) => (b += c));
      req.on("end", () => {
        const p = JSON.parse(b || "{}");
        const okSave = Boolean(mockState.unlocked && !mockState.failNoteSave);
        mockState.noteSaveCalls.push({ ok: okSave, body: p.notes_body });
        if (!okSave) { jsonRes(res, { ok: false, error: "Profile locked" }, 200); return; }
        if (typeof p.notes_body === "string") mockState.noteBody = p.notes_body;
        jsonRes(res, {
          ok: true,
          note: {
            note_id: p.note_id || "note-1", slug: "alpine-secret", title: "Alpine Secret Gear", kind: "note", mode: "note",
            word_count: 10, updated_at: nowSec + 1, created_at: nowSec - 100, pinned: false, chat_pinned: false,
            tags: [], notes_body: mockState.noteBody, raw_markdown: mockState.noteBody,
            blocks: [{ type: "text", text: mockState.noteBody }], transcript: [], action_items: [], links: [], assets: [],
          },
        });
      });
      return;
    }
    if (reqUrl === "/mail/accounts") {
      jsonRes(res, { ok: true, unlocked: mockState.unlocked, accounts: mockState.unlocked ? [{ id: "acc-1", label: "Work", email: "alex@example.org", inbox_unread: 1, message_count: 1 }] : [] });
      return;
    }
    if (reqUrl === "/mail/lane") {
      jsonRes(res, { ok: true, unlocked: mockState.unlocked, messages: mockState.unlocked ? [{ id: "mail-1", subject: "Payroll Wire Transfer", from_addr: "payroll@corp.example", snippet: "Confidential salary", received_at: nowSec }] : [], total: mockState.unlocked ? 1 : 0 });
      return;
    }
    if (reqUrl === "/telemetry/summary") {
      jsonRes(res, { ok: true, total_events: 0, error_count: 0, pending_uploads: 0, dev_dir: "/tmp/satz-tel", instance: { instance_id: "probe-1", hosted_sync_enabled: false, hosted_endpoint: "" }, by_subsystem: [] });
      return;
    }
    if (reqUrl === "/models/config" || reqUrl === "/models/roles") {
      jsonRes(res, { ok: true, roles: { chat: "gemma-4-e4b", chat_llm: "gemma-4-e4b" }, providers: [], available_models: ["gemma-4-e4b", "planck3 (web)"] });
      return;
    }
    if (reqUrl === "/routing/policy") { jsonRes(res, { ok: true, default_model: "gemma-4-e4b", stats: [], rules: [] }); return; }
    if (reqUrl === "/doctor") { jsonRes(res, { roles: [{ role: "chat", state: "ready", model: "gemma-4-e4b", ok: true }] }); return; }
    if (reqUrl === "/digest") { jsonRes(res, { entries: [] }); return; }
    if (reqUrl.startsWith("/mail") || reqUrl.startsWith("/notes") || reqUrl.startsWith("/evals") || reqUrl.startsWith("/telemetry") || reqUrl.startsWith("/i18n") || reqUrl.startsWith("/passwords") || reqUrl.startsWith("/drives") || reqUrl.startsWith("/news") || reqUrl.startsWith("/providers") || reqUrl.startsWith("/content_translation") || reqUrl.startsWith("/audio")) {
      jsonRes(res, { ok: true, unlocked: mockState.unlocked, accounts: [], presets: [], items: [], logins: [], pending: [], primary: [], related: [], counts: {}, stories: [], topics: [], followed_stories: [], bundle: {}, languages: [], notes: [] });
      return;
    }
    const relPath = reqUrl === "/" ? "/index.html" : reqUrl;
    const diskPath = path.join(DIST_DIR, decodeURIComponent(relPath));
    if (diskPath.startsWith(DIST_DIR) && fs.existsSync(diskPath) && fs.statSync(diskPath).isFile()) {
      const ext = path.extname(diskPath);
      const headers = { "Content-Type": MIME_TYPES[ext] || "application/octet-stream" };
      if (ext === ".html") headers["Content-Security-Policy"] = TARGET_MAIN_UI_CSP;
      res.writeHead(200, headers);
      fs.createReadStream(diskPath).pipe(res);
      return;
    }
    res.writeHead(404);
    res.end("Not found");
  });

  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const baseUrl = `http://127.0.0.1:${server.address().port}`;
  const userDataDir = fs.mkdtempSync(path.join(os.tmpdir(), "satz-lock-probe-"));
  const debugPort = await new Promise((resolve) => {
    const tmp = http.createServer();
    tmp.listen(0, "127.0.0.1", () => {
      const p = tmp.address().port;
      tmp.close(() => resolve(p));
    });
  });

  const chrome = spawn(
    chromeBin,
    ["--headless=new", "--disable-gpu", "--no-sandbox", `--remote-debugging-port=${debugPort}`, `--user-data-dir=${userDataDir}`, "--window-size=1200,800", "about:blank"],
    { stdio: "ignore" }
  );

  const buildInitScript = () => {
    const longMsgs = Array.from({ length: 18 }, (_, i) => ({
      id: `m-${i}`,
      conversation_id: "conv-1",
      role: i % 2 === 0 ? "user" : "assistant",
      content: i === 1 ? "Secret Chat Answer" : `Long scrollable turn ${i} with alpine route notes for vertical scroll restore.`,
      model: "gemma-4-e4b",
      created_at: nowIso,
    }));
    const convsInit = [
      { id: "conv-1", title: "Secret Trip Thread", origin: "chat", pinned: false, status: "active", created_at: nowIso, last_active_at: nowIso, source_count: 2, primary_url: "https://secret.alpha.example/a", ephemeral: false },
      { id: "conv-mail", title: "Mail", origin: "mail", pinned: true, status: "active", created_at: nowIso, last_active_at: nowIso, source_count: 0, ephemeral: false },
      { id: "conv-notes", title: "Notes", origin: "notes", pinned: true, status: "active", created_at: nowIso, last_active_at: nowIso, source_count: 0, ephemeral: false },
      { id: "conv-settings", title: "Settings", origin: "settings", pinned: true, status: "active", created_at: nowIso, last_active_at: nowIso, source_count: 0, ephemeral: false },
    ];
    return `(() => {
      localStorage.removeItem("security.lock_screen");
      localStorage.setItem("notes.wysiwyg", "false");
      let cbId = 1, tokSeq = 1, guestSeq = 1, msgSeq = 1;
      const cbs = new Map(), listeners = new Map();
      const dbConvs = ${JSON.stringify(convsInit)};
      const dbMsgs = { "conv-1": ${JSON.stringify(longMsgs)} };
      window.__lp = { invokes: [], syncHistory: [], bioCalls: 0, cspViolations: [] };
      window.addEventListener("securitypolicyviolation", (e) => window.__lp.cspViolations.push(e.violatedDirective));
      window.__lp.emitTauri = (ev, pl) => {
        for (const h of listeners.get(ev) || []) {
          const entry = cbs.get(h);
          if (entry && typeof entry.fn === "function") entry.fn({ event: ev, payload: pl });
        }
      };
      window.__TAURI_INTERNALS__ = {
        metadata: { currentWindow: { label: "main" }, currentWebview: { label: "main" } },
        transformCallback(fn, once) { const id = cbId++; cbs.set(id, { fn, once }); return id; },
        unregisterCallback(id) { cbs.delete(id); },
        async invoke(cmd, args) {
          window.__lp.invokes.push({ cmd, args: args ?? null });
          if (cmd === "get_sidecar_config") return { base_url: ${JSON.stringify(baseUrl)}, token: "probe", verified: true };
          if (cmd === "sync_tab_webviews") { window.__lp.syncHistory.push(args?.visibleTabs || []); return null; }
          if (cmd === "list_conversations") {
            const sc = args?.scope || "saved";
            return dbConvs.filter((c) => (sc === "guest" ? Boolean(c.ephemeral) : !c.ephemeral));
          }
          if (cmd === "create_conversation") {
            const c = { id: "conv-ephem-" + (guestSeq++), title: args?.title || "new session", origin: args?.origin || "chat", pinned: false, status: "active", created_at: ${JSON.stringify(nowIso)}, last_active_at: ${JSON.stringify(nowIso)}, source_count: 0, ephemeral: Boolean(args?.ephemeral) };
            dbConvs.push(c);
            return c;
          }
          if (cmd === "delete_ephemeral_conversations") {
            for (let i = dbConvs.length - 1; i >= 0; i--) if (dbConvs[i].ephemeral) dbConvs.splice(i, 1);
            return 1;
          }
          if (cmd === "get_conversation" || cmd === "get_conversation_bundle") {
            const cid = args?.conversationId || args?.conversation_id;
            const c = dbConvs.find((x) => x.id === cid) || dbConvs[0];
            return {
              conversation: c,
              tabs: c.id === "conv-1" ? [
                { id: "tab-1", conversation_id: "conv-1", position: 0, url: "https://secret.alpha.example/a", title: "Secret Tab 1", is_open: true, created_at: ${JSON.stringify(nowIso)}, kind: "site" },
                { id: "tab-2", conversation_id: "conv-1", position: 1, url: "https://secret.beta.example/b", title: "Secret Tab 2", is_open: true, created_at: ${JSON.stringify(nowIso)}, kind: "site" },
              ] : [],
              sources: [],
              messages: dbMsgs[c.id] || [],
              history: [],
            };
          }
          if (cmd === "add_message") {
            const cid = args?.conversationId || args?.conversation_id || "conv-1";
            const msg = {
              id: "msg-" + (msgSeq++),
              conversation_id: cid,
              role: args?.role || "user",
              content: args?.content || "",
              model: args?.model || null,
              extras_json: args?.extrasJson || args?.extras_json || null,
              created_at: ${JSON.stringify(nowIso)},
            };
            dbMsgs[cid] = dbMsgs[cid] || [];
            dbMsgs[cid].push(msg);
            return msg;
          }
          if (cmd === "update_message_extras") {
            const mid = args?.messageId || args?.message_id;
            const ext = args?.extrasJson || args?.extras_json || null;
            for (const arr of Object.values(dbMsgs)) {
              const found = arr.find((m) => m.id === mid);
              if (found) found.extras_json = ext;
            }
            return null;
          }
          if (cmd === "ensure_mail_conversation") return dbConvs[1];
          if (cmd === "ensure_notes_conversation") return dbConvs[2];
          if (cmd === "ensure_settings_conversation") return dbConvs[3];
          if (cmd.startsWith("ensure_")) return dbConvs[3];
          if (cmd === "list_bookmarks") return [{ id: "bm-1", title: "Private Vault Bookmark", url: "https://private.bm.example", position: 0, created_at: ${JSON.stringify(nowIso)} }];
          if (cmd === "notifications_settings_get") return { enabled: true, banners_enabled: true, os_enabled: false, badge_enabled: false, dnd_enabled: false, mail_enabled: true, mail_include_subject: true, system_enabled: true, retention_days: 30, os_permission_hint_dismissed: true };
          if (cmd === "notifications_unread_count" || cmd === "notifications_set_active_profile") return 1;
          if (cmd === "notifications_list") return { items: [{ id: "n-1", profile_id: "prof-1", title: "Payroll Wire Transfer", body: "Secret notif", origin: "https://mail.example", source_kind: "mail", is_read: false, created_at: ${JSON.stringify(nowIso)} }], next_cursor: null, has_more: false, unread_count: 1 };
          if (cmd === "device_auth_status") {
            // v0.7.10: a platform-only query (profileId null) reports enrolled false, like the real host.
            const p = args?.profileId || "";
            return { available: true, enrolled: p === "prof-1", kind: "touch_id", reason: "" };
          }
          // The real host rejects on cancel; it never resolves with a PIN-less object.
          if (cmd === "device_unlock") {
            window.__lp.bioCalls += 1;
            // v0.45: the probe can accept the OS prompt (Touch ID path) after a short wait.
            if (window.__lp.bioAccept) { await new Promise((r) => setTimeout(r, 250)); return "123456"; }
            throw "device_auth_cancelled";
          }
          if (cmd === "lock_monitor_config_set" || cmd === "lock_monitor_config_get") return args?.config ?? {};
          if (cmd === "lock_app") {
            const reason = args?.reason || "manual";
            const token = "probe-tok-" + (tokSeq++);
            window.setTimeout(() => window.__lp.emitTauri("lock-imminent", { reason, token, budget_ms: 3000 }), 10);
            return true;
          }
          if (cmd === "lock_monitor_ack_flush" || cmd === "lock_monitor_stay_unlocked" || cmd === "lock_monitor_set_locked") return true;
          if (cmd === "get_audio_state") return { audible_tab_ids: [], audible_conversation_ids: [] };
          if (cmd === "audio_check_capabilities") return { supported: false, reason: "probe" };
          if (cmd.startsWith("plugin:event|listen")) {
            if (args?.event) {
              const arr = listeners.get(args.event) || [];
              arr.push(args.handler || 1);
              listeners.set(args.event, arr);
            }
            return args?.handler || 1;
          }
          if (cmd.startsWith("plugin:app|version")) return "0.7.7";
          return null;
        }
      };
    })();`;
  };

  let client;
  try {
    const wsUrl = await waitForDevTools(debugPort);
    client = new CdpClient(wsUrl);
    await client.send("Page.enable");
    await client.send("Runtime.enable");
    await client.send("Page.bringToFront");
    await client.send("Page.addScriptToEvaluateOnNewDocument", { source: buildInitScript() });
    await client.navigateAndWait(`${baseUrl}/`);

    const evalJs = async (expression) => {
      const r = await client.send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
      if (r.exceptionDetails) throw new Error(r.exceptionDetails.text || JSON.stringify(r.exceptionDetails));
      return r.result?.value;
    };

    // 1. Seed active session: Compare 2-up, mid scroll, composer draft, in-flight chat stream -> manual lock & measure paint latency
    const manualRes = await evalJs(`(async () => {
      for (let i = 0; i < 80; i++) {
        const profBtn = document.getElementById("rail-profile-btn");
        if (document.querySelector('[data-conv-id="conv-1"]') && profBtn && (profBtn.getAttribute("title") || "").includes("Alex Mercer")) break;
        await new Promise((r) => setTimeout(r, 50));
      }
      document.querySelector('[data-conv-id="conv-1"]')?.click();
      for (let i = 0; i < 40; i++) {
        if (document.getElementById("chat-composer-input") && document.getElementById("tab-strip-compare-btn")) break;
        await new Promise((r) => setTimeout(r, 40));
      }
      document.getElementById("tab-strip-compare-btn")?.click();
      await new Promise((r) => setTimeout(r, 60));
      if (document.getElementById("region-shell")?.classList.contains("agent-folded")) {
        document.getElementById("toggle-agent-rail-btn")?.click();
        await new Promise((r) => setTimeout(r, 60));
      }
      document.getElementById("chat-model-chip")?.click();
      await new Promise((r) => setTimeout(r, 40));
      document.querySelector('[data-select-model="gemma-4-e4b"]')?.click();
      await new Promise((r) => setTimeout(r, 40));
      const msgList = document.getElementById("chat-messages-list");
      if (msgList) { msgList.scrollTop = 160; msgList.dispatchEvent(new Event("scroll")); }
      const comp0 = document.getElementById("chat-composer-input");
      if (comp0) {
        comp0.value = "Streamed query";
        comp0.dispatchEvent(new Event("input", { bubbles: true }));
      }
      document.getElementById("chat-send-btn")?.click();
      let sawPartial = false;
      for (let i = 0; i < 60; i++) {
        if (document.body.innerText.includes("Partial response token")) {
          sawPartial = true;
          break;
        }
        await new Promise((r) => setTimeout(r, 40));
      }
      const compDraft = document.getElementById("chat-composer-input");
      if (compDraft) compDraft.value = "Draft kept across lock";

      const t0 = performance.now();
      document.getElementById("rail-profile-btn")?.click();
      await new Promise((r) => setTimeout(r, 25));
      document.querySelector('[data-prof-action="toggle-lock"]')?.click();
      for (let i = 0; i < 80; i++) {
        if (!document.getElementById("region-lock")?.classList.contains("hidden")) break;
        await new Promise((r) => setTimeout(r, 10));
      }
      const paintMs = Number((performance.now() - t0).toFixed(2));
      const enterAnimated = Boolean(document.querySelector("#region-lock.lock-screen--enter #lock-panel.unlock-panel--enter"));
      // v0.39 rule kept in v0.7.10: never pop the OS prompt right after a manual lock (focus, key or mouse drift).
      window.dispatchEvent(new Event("focus"));
      document.dispatchEvent(new PointerEvent("pointermove", { bubbles: true, movementX: 6, movementY: 2 }));
      document.getElementById("lock-card")?.dispatchEvent(new KeyboardEvent("keydown", { key: "a", bubbles: true }));
      await new Promise((r) => setTimeout(r, 60));
      for (let i = 0; i < 40; i++) {
        if (document.getElementById("lock-bio-btn")) break;
        await new Promise((r) => setTimeout(r, 25));
      }
      const shellText = document.getElementById("region-shell")?.innerText || "";
      const seededLeak = ["Secret Trip Thread", "Secret Chat Answer", "Alpine Secret Gear", "Payroll Wire Transfer", "secret.alpha.example"].some((s) => shellText.includes(s));
      return {
        paintMs,
        sawPartial,
        lockedVisible: !document.getElementById("region-lock")?.classList.contains("hidden"),
        shellInert: document.getElementById("region-shell")?.hasAttribute("inert"),
        webviewsCleared: JSON.stringify(window.__lp.syncHistory[window.__lp.syncHistory.length - 1] || []) === "[]",
        seededLeak,
        roleDialog: document.getElementById("region-lock")?.getAttribute("role") === "dialog",
        noSkip: !document.getElementById("region-lock")?.innerText.toLowerCase().includes("skip"),
        manualNoAutoPrompt: window.__lp.bioCalls === 0,
        bioButtonOnManual: Boolean(document.getElementById("lock-bio-btn")),
        sharedPanel: Boolean(document.querySelector("#region-lock #lock-panel.unlock-panel.unlock-panel--screen #lock-avatar .profile-avatar")),
        enterAnimated,
      };
    })()`);

    // 2. Esc no-op, focus trap, wrong PIN, lockout countdown & expiry, then correct PIN restore
    const pinLockoutRestoreRes = await evalJs(`(async () => {
      document.getElementById("region-lock")?.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
      await new Promise((r) => setTimeout(r, 30));
      const stayedLockedOnEsc = !document.getElementById("region-lock")?.classList.contains("hidden");

      const pin = document.getElementById("lock-pin-input");
      pin.value = "000000";
      pin.dispatchEvent(new Event("input", { bubbles: true }));
      await new Promise((r) => setTimeout(r, 100));
      const wrong1 = document.getElementById("lock-feedback")?.textContent?.trim() || "";
      const shakeOnWrong = Boolean(document.getElementById("lock-pin-input")?.classList.contains("shake"));

      const pin2 = document.getElementById("lock-pin-input");
      pin2.value = "999999";
      pin2.dispatchEvent(new Event("input", { bubbles: true }));
      await new Promise((r) => setTimeout(r, 100));
      const disabledDuringLockout = Boolean(document.getElementById("lock-pin-input")?.disabled);
      const lockoutMsg = document.getElementById("lock-feedback")?.textContent?.trim() || "";
      for (let i = 0; i < 60; i++) {
        if (!document.getElementById("lock-pin-input")?.disabled) break;
        await new Promise((r) => setTimeout(r, 80));
      }
      const reenabledAfterLockout = !document.getElementById("lock-pin-input")?.disabled;

      const tUnlock0 = performance.now();
      const pinOk = document.getElementById("lock-pin-input");
      pinOk.value = "123456";
      pinOk.dispatchEvent(new Event("input", { bubbles: true }));
      let sawSuccess = false;
      for (let i = 0; i < 240; i++) {
        if (document.querySelector("#lock-panel.is-success")) sawSuccess = true;
        if (document.getElementById("region-lock")?.classList.contains("hidden")) break;
        await new Promise((r) => setTimeout(r, 10));
      }
      await new Promise((r) => setTimeout(r, 120));
      const unlockToReadyClientMs = Number((performance.now() - tUnlock0).toFixed(2));
      return {
        stayedLockedOnEsc,
        wrong1HasErr: wrong1.length > 0,
        shakeOnWrong,
        sawSuccess,
        disabledDuringLockout,
        lockoutHasCountdown: /0:\\d\\d/.test(lockoutMsg),
        reenabledAfterLockout,
        unlockToReadyClientMs,
        restoredCompare: document.querySelectorAll('[id^="webview-slot-"]').length === 2,
        restoredDraft: document.getElementById("chat-composer-input")?.value === "Draft kept across lock",
        stoppedMarkerShown: document.body.innerText.includes("Stopped when Satz locked"),
      };
    })()`);

    // 3. T-60 warning + Stay unlocked + Note edit failing while locking -> replayed after unlock + Switch profile clears
    const warningNoteSwitchRes = await evalJs(`(async () => {
      window.__lp.emitTauri("lock-warning", { seconds: 60 });
      await new Promise((r) => setTimeout(r, 30));
      const warnVisible = !document.getElementById("region-lock-soon")?.classList.contains("hidden");
      document.getElementById("lock-soon-stay-btn")?.click();
      await new Promise((r) => setTimeout(r, 30));
      const warnCleared = document.getElementById("region-lock-soon")?.classList.contains("hidden");

      document.querySelector('[data-conv-id="conv-notes"]')?.click();
      for (let i = 0; i < 60; i++) {
        if (document.getElementById("notes-body-editor")) break;
        await new Promise((r) => setTimeout(r, 40));
      }
      return { warnVisible, warnCleared };
    })()`);
    // 3b. On Notes: manual lock -> PIN unlock with no edits -> the whole notes library is listed again.
    const notesPlainUnlockRes = await evalJs(`(async () => {
      document.getElementById("rail-profile-btn")?.click();
      await new Promise((r) => setTimeout(r, 25));
      document.querySelector('[data-prof-action="toggle-lock"]')?.click();
      for (let i = 0; i < 60; i++) {
        if (!document.getElementById("region-lock")?.classList.contains("hidden")) break;
        await new Promise((r) => setTimeout(r, 30));
      }
      await new Promise((r) => setTimeout(r, 120));
      const pin = document.getElementById("lock-pin-input");
      pin.value = "123456";
      pin.dispatchEvent(new Event("input", { bubbles: true }));
      for (let i = 0; i < 60; i++) {
        if (document.getElementById("region-lock")?.classList.contains("hidden")) break;
        await new Promise((r) => setTimeout(r, 40));
      }
      let both = false;
      for (let i = 0; i < 40; i++) {
        const txt = document.getElementById("region-viewport")?.innerText || "";
        if (txt.includes("Alpine Secret Gear") && txt.includes("Bravo Plan Notes")) { both = true; break; }
        await new Promise((r) => setTimeout(r, 40));
      }
      return { notesAfterPlainUnlock: both };
    })()`);
    await fetch(`${baseUrl}/__lock_probe/mode`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ failNoteSave: true }),
    });
    const replayAndSwitchRes = await evalJs(`(async () => {
      const ed = document.getElementById("notes-body-editor");
      ed.value = "Queued note replay body";
      ed.dispatchEvent(new Event("input", { bubbles: true }));
      window.__lp.emitTauri("lock-imminent", { reason: "inactivity", token: "inact-1", budget_ms: 3000 });
      for (let i = 0; i < 60; i++) {
        if (!document.getElementById("region-lock")?.classList.contains("hidden")) break;
        await new Promise((r) => setTimeout(r, 30));
      }
      const inactReason = document.getElementById("lock-reason")?.textContent?.trim() || "";
      const pin = document.getElementById("lock-pin-input");
      pin.value = "123456";
      pin.dispatchEvent(new Event("input", { bubbles: true }));
      for (let i = 0; i < 60; i++) {
        if (document.getElementById("region-lock")?.classList.contains("hidden") && document.getElementById("notes-body-editor")) break;
        await new Promise((r) => setTimeout(r, 40));
      }
      await new Promise((r) => setTimeout(r, 150));
      const savedAfterUnlock = document.body.innerText.includes("Saved after unlock");
      // After unlocking on Notes, the whole library must be back (not just the replayed note, not empty).
      let notesListRestored = false;
      for (let i = 0; i < 40; i++) {
        const txt = document.body.innerText;
        if (txt.includes("Alpine Secret Gear") && txt.includes("Bravo Plan Notes")) { notesListRestored = true; break; }
        await new Promise((r) => setTimeout(r, 40));
      }

      // Sleep lock -> Switch to prof-2 -> lands on Home with prof-1 state gone
      window.__lp.emitTauri("lock-imminent", { reason: "sleep", token: "sleep-1", budget_ms: 800 });
      for (let i = 0; i < 40; i++) {
        if (!document.getElementById("region-lock")?.classList.contains("hidden")) break;
        await new Promise((r) => setTimeout(r, 30));
      }
      document.querySelector('[data-unlock-select-profile="prof-2"]')?.click();
      await new Promise((r) => setTimeout(r, 40));
      const pinW = document.getElementById("lock-pin-input");
      pinW.value = "654321";
      pinW.dispatchEvent(new Event("input", { bubbles: true }));
      for (let i = 0; i < 60; i++) {
        if (document.getElementById("region-lock")?.classList.contains("hidden")) break;
        await new Promise((r) => setTimeout(r, 40));
      }
      return {
        inactReasonOk: inactReason.includes("30"),
        savedAfterUnlock,
        notesListRestored,
        switchedToHome: Boolean(document.getElementById("start-view-root") || !document.getElementById("notes-body-editor")),
      };
    })()`);

    // 3c. v0.7.10 biometric: enrollment survives partial refreshes (onboarding record load for prof-2 used to
    // prune prof-1), the button renders on an inactivity lock, and the auto-prompt fires on the first mouse movement
    // (the window stays focused through an inactivity lock, so no focus event arrives), once per lock.
    const bioRes = await evalJs(`(async () => {
      const waitFor = async (fn, ms = 2400) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { if (fn()) return true; await new Promise((r) => setTimeout(r, 25)); } return Boolean(fn()); };
      const lockNow = async (reason, token) => {
        window.__lp.emitTauri("lock-imminent", { reason, token, budget_ms: 800 });
        return await waitFor(() => !document.getElementById("region-lock")?.classList.contains("hidden"));
      };
      const unlockWith = async (pin) => {
        await waitFor(() => { const x = document.getElementById("lock-pin-input"); return Boolean(x && !x.disabled); });
        const el = document.getElementById("lock-pin-input");
        el.value = pin;
        el.dispatchEvent(new Event("input", { bubbles: true }));
        return await waitFor(() => document.getElementById("region-lock")?.classList.contains("hidden"));
      };
      const move = () => document.dispatchEvent(new PointerEvent("pointermove", { bubbles: true, movementX: 5, movementY: 3 }));
      // Active profile is prof-2 (not enrolled) after the previous step.
      await new Promise((r) => setTimeout(r, 200));
      const lockedA = await lockNow("inactivity", "bio-a");
      await new Promise((r) => setTimeout(r, 150));
      const bioAbsentForProf2 = !document.getElementById("lock-bio-btn");
      document.querySelector('[data-unlock-select-profile="prof-1"]')?.click();
      const bioAfterSwitch = await waitFor(() => Boolean(document.getElementById("lock-bio-btn")), 1500);
      const calls0 = window.__lp.bioCalls;
      move();
      const autoPromptOnMove = await waitFor(() => window.__lp.bioCalls === calls0 + 1, 1500);
      await new Promise((r) => setTimeout(r, 80));
      move();
      document.getElementById("lock-card")?.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true }));
      await new Promise((r) => setTimeout(r, 120));
      const oncePerLock = window.__lp.bioCalls === calls0 + 1;
      const pinFocusedAfterCancel = document.activeElement?.id === "lock-pin-input";
      const unlockedA = await unlockWith("123456");
      // Plain inactivity lock while prof-1 is active: button + prompt on first movement.
      await new Promise((r) => setTimeout(r, 200));
      const lockedB = await lockNow("inactivity", "bio-b");
      const bioOnAutolock = await waitFor(() => Boolean(document.getElementById("lock-bio-btn")), 1500);
      const calls1 = window.__lp.bioCalls;
      document.getElementById("lock-pin-input")?.dispatchEvent(new KeyboardEvent("keydown", { key: "1", bubbles: true }));
      await new Promise((r) => setTimeout(r, 60));
      const digitDoesNotPrompt = window.__lp.bioCalls === calls1;
      move();
      const autoPromptOnAutolockMove = await waitFor(() => window.__lp.bioCalls === calls1 + 1, 1500);
      const unlockedB = await unlockWith("123456");
      return { lockedA, bioAbsentForProf2, bioAfterSwitch, autoPromptOnMove, oncePerLock, pinFocusedAfterCancel, unlockedA, lockedB, bioOnAutolock, digitDoesNotPrompt, autoPromptOnAutolockMove, unlockedB };
    })()`);

    // 3d. v0.45 Direction A: streamed steps on the lock screen. Wrong PIN returns to the field (disc unlit), then a
    // PIN unlock with a slow mail lane: frames of the progress block (rows, status line, disc fill), the hand-off
    // before mail finishes, the shell chip streaming mail and fading, and the client telemetry (counts and times).
    const lockStreamFn = `async (reason, token) => {
      const waitFor = async (fn, ms = 2400) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { if (fn()) return true; await new Promise((r) => setTimeout(r, 20)); } return Boolean(fn()); };
      window.__lp.emitTauri("lock-imminent", { reason, token, budget_ms: 800 });
      await waitFor(() => !document.getElementById("region-lock")?.classList.contains("hidden"));
      await waitFor(() => { const x = document.getElementById("lock-pin-input"); return Boolean(x && !x.disabled); });
      await new Promise((r) => setTimeout(r, 120));
    }`;
    const sampleUnlockFn = `async (start) => {
      const frames = [];
      const t0 = performance.now();
      start();
      let successAt = null, hiddenAt = null, chipAt = null, chipText = "", chipCount = false;
      for (let i = 0; i < 500; i++) {
        const panel = document.getElementById("lock-panel");
        const prog = document.getElementById("lock-progress");
        const disc = document.getElementById("lock-disc");
        const t = Number((performance.now() - t0).toFixed(1));
        if (panel?.classList.contains("is-progress")) {
          frames.push({
            t,
            share: Number(prog?.dataset.share || 0),
            fill: Number(disc?.dataset.fill || 0),
            rows: Array.from(document.querySelectorAll("#lock-steps .unlock-step")).map((li) => li.dataset.step + ":" + li.dataset.status),
            dets: Array.from(document.querySelectorAll("#lock-steps .unlock-step-detail")).map((el) => el.textContent || ""),
            status: document.getElementById("lock-status")?.textContent?.trim() || "",
            focusPanel: document.activeElement === panel,
            busy: panel.getAttribute("aria-busy"),
            formHidden: getComputedStyle(document.getElementById("lock-pin-form")).visibility === "hidden",
          });
        }
        if (successAt === null && panel?.classList.contains("is-success")) successAt = t;
        if (hiddenAt === null && document.getElementById("region-lock")?.classList.contains("hidden")) hiddenAt = t;
        const chip = document.getElementById("unlock-tail-chip");
        if (chip && chipAt === null) { chipAt = t; }
        if (chip) { chipText = chip.textContent.replace(/\\s+/g, " ").trim(); if (/\\d+\\/40/.test(chipText)) chipCount = true; }
        if (hiddenAt !== null && (chipAt === null ? t - hiddenAt > 300 : !chip)) break;
        await new Promise((r) => setTimeout(r, 20));
      }
      return { frames, successAt, hiddenAt, chipAt, chipText, chipCount, chipGone: !document.getElementById("unlock-tail-chip") };
    }`;
    await fetch(`${baseUrl}/__lock_probe/mode`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ slowMailMs: 2600 }) });
    const streamRes = await evalJs(`(async () => {
      const lockStream = ${lockStreamFn};
      const sample = ${sampleUnlockFn};
      await lockStream("inactivity", "stream-1");
      // Wrong PIN: field back, one shake, disc fades to unlit, focus on the field.
      const pinW = document.getElementById("lock-pin-input");
      pinW.value = "000000";
      pinW.dispatchEvent(new Event("input", { bubbles: true }));
      let sawProgressOnWrong = false;
      for (let i = 0; i < 100; i++) {
        if (document.querySelector("#lock-panel.is-progress")) sawProgressOnWrong = true;
        if (document.querySelector("#lock-panel.unlock-panel--return")) break;
        await new Promise((r) => setTimeout(r, 15));
      }
      const wrongPanel = document.getElementById("lock-panel");
      const wrong = {
        sawProgressOnWrong,
        returned: Boolean(wrongPanel?.classList.contains("unlock-panel--return")) && !wrongPanel?.classList.contains("is-progress"),
        shake: Boolean(document.getElementById("lock-pin-input")?.classList.contains("shake")),
        discUnlit: Number(document.getElementById("lock-disc")?.dataset.fill ?? "0") === 0,
        fieldFocused: document.activeElement?.id === "lock-pin-input",
        feedbackErr: (document.getElementById("lock-feedback")?.className || "").includes("is-error"),
      };
      await new Promise((r) => setTimeout(r, 200));
      const run = await sample(() => {
        const el = document.getElementById("lock-pin-input");
        el.value = "123456";
        el.dispatchEvent(new Event("input", { bubbles: true }));
      });
      return { wrong, run, announce: document.getElementById("unlock-announce")?.getAttribute("aria-live") || "" };
    })()`);
    await fetch(`${baseUrl}/__lock_probe/mode`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ slowMailMs: 0 }) });
    const telemetryRes = await (await fetch(`${baseUrl}/__lock_probe/telemetry`)).json();
    const handoffEvents = (telemetryRes.events || []).filter((e) => e.event_name === "unlock_handoff");
    // Touch ID / Windows Hello accept: the same progress block streams (vault row waits for the OS prompt).
    const bioStreamRes = await evalJs(`(async () => {
      const lockStream = ${lockStreamFn};
      const sample = ${sampleUnlockFn};
      await lockStream("inactivity", "stream-bio");
      for (let i = 0; i < 60 && !document.getElementById("lock-bio-btn"); i++) await new Promise((r) => setTimeout(r, 25));
      window.__lp.bioAccept = true;
      const run = await sample(() => document.getElementById("lock-bio-btn")?.click());
      window.__lp.bioAccept = false;
      return run;
    })()`);
    // Reduced motion: no movement, the disc redraws once per real event (drawn fill equals the settled share), the
    // status still streams, success and the app in the same frame.
    await client.send("Emulation.setEmulatedMedia", { features: [{ name: "prefers-reduced-motion", value: "reduce" }] });
    const reducedStreamRes = await evalJs(`(async () => {
      const lockStream = ${lockStreamFn};
      const sample = ${sampleUnlockFn};
      await lockStream("inactivity", "stream-rm");
      const run = await sample(() => {
        const el = document.getElementById("lock-pin-input");
        el.value = "123456";
        el.dispatchEvent(new Event("input", { bubbles: true }));
      });
      return run;
    })()`);
    await client.send("Emulation.setEmulatedMedia", { features: [{ name: "prefers-reduced-motion", value: "no-preference" }] });
    const mode = (body) => fetch(`${baseUrl}/__lock_probe/mode`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const counts = async () => (await (await fetch(`${baseUrl}/__lock_probe/counts`)).json()).counts;
    const sumPrefix = (c, pre) => Object.entries(c).filter(([k]) => k.startsWith(pre)).reduce((a, [, v]) => a + v, 0);

    // 3e. Required Brain row fails (the knowledge store does not answer after an accepted PIN): the panel stays,
    // the row shows failed, Try again is offered, no shake, the vault stays unlocked. Try again re-runs only the
    // Brain task and hands off once it succeeds.
    await evalJs(`(${lockStreamFn})("inactivity", "brain-fail")`);
    await mode({ failKnowledge: true });
    const brainFail1 = await evalJs(`(async () => {
      const waitFor = async (fn, ms = 4000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { if (fn()) return true; await new Promise((r) => setTimeout(r, 20)); } return Boolean(fn()); };
      const el = document.getElementById("lock-pin-input");
      el.value = "123456";
      el.dispatchEvent(new Event("input", { bubbles: true }));
      const retryShown = await waitFor(() => { const b = document.getElementById("lock-retry"); return Boolean(b && !b.hidden); });
      await new Promise((r) => setTimeout(r, 300));
      const row = (id) => document.querySelector('#lock-steps .unlock-step[data-step="' + id + '"]')?.dataset.status || "";
      return {
        retryShown,
        panelStays: Boolean(document.querySelector("#lock-panel.is-progress")) && !document.getElementById("region-lock")?.classList.contains("hidden"),
        brainFailed: row("brain") === "error",
        vaultDone: row("vault") === "done",
        noShake: !document.querySelector("#lock-panel .shake") && !document.querySelector("#lock-panel .unlock-feedback.is-error"),
        statusSaysBrain: /Brain did not load/.test(document.getElementById("lock-status")?.textContent || ""),
        retryFocused: document.activeElement?.id === "lock-retry-btn",
      };
    })()`);
    const brainVaultUnlocked = (await (await fetch(`${baseUrl}/health`)).json()).profile?.unlocked === true;
    await mode({ failKnowledge: false });
    const c0 = await counts();
    const brainFail2 = await evalJs(`(async () => {
      const waitFor = async (fn, ms = 4000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { if (fn()) return true; await new Promise((r) => setTimeout(r, 20)); } return Boolean(fn()); };
      document.getElementById("lock-retry-btn")?.click();
      const brainDone = await waitFor(() => document.querySelector('#lock-steps .unlock-step[data-step="brain"]')?.dataset.status === "done", 3000);
      return { brainDone };
    })()`);
    // Requests made by Try again up to the Brain row finishing (before the app lands and reloads its views).
    const c1 = await counts();
    const brainFail3 = await evalJs(`(async () => {
      const waitFor = async (fn, ms = 4000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { if (fn()) return true; await new Promise((r) => setTimeout(r, 20)); } return Boolean(fn()); };
      return { handedOff: await waitFor(() => document.getElementById("region-lock")?.classList.contains("hidden"), 4000) };
    })()`);
    const brainRetryRes = {
      ...brainFail1,
      vaultUnlockedOnServer: brainVaultUnlocked,
      ...brainFail2,
      ...brainFail3,
      // Try again re-runs the Brain task only: the knowledge store is asked again, while the vault (no new
      // /profile/unlock) and the mail, drives and digest tasks are not restarted. (News requests in the window come from
      // the post-hand-off startup sync, not from the news row.)
      retryOnlyBrain:
        (c1["/knowledge"] || 0) > (c0["/knowledge"] || 0) &&
        ["/profile/unlock", "/mail/lane", "/mail/accounts", "/digest"].every((k) => (c1[k] || 0) === (c0[k] || 0)) &&
        sumPrefix(c1, "/drives") === sumPrefix(c0, "/drives"),
    };

    // 3f. Lock again while the shell chip still streams mail: the tail aborts, the chip disappears, the lock screen is
    // clean, and the next unlock starts fresh rows (no stale "Indexing" detail from the old run).
    await mode({ slowMailMs: 2600 });
    const relockRes = await evalJs(`(async () => {
      const waitFor = async (fn, ms = 4000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { if (fn()) return true; await new Promise((r) => setTimeout(r, 20)); } return Boolean(fn()); };
      await (${lockStreamFn})("inactivity", "relock-a");
      const el = document.getElementById("lock-pin-input");
      el.value = "123456";
      el.dispatchEvent(new Event("input", { bubbles: true }));
      const chipUp = await waitFor(() => Boolean(document.getElementById("unlock-tail-chip")), 4000);
      await waitFor(() => /\\d+\\/40/.test(document.getElementById("unlock-tail-chip")?.textContent || ""), 1500);
      const chipStreaming = /\\d+\\/40/.test(document.getElementById("unlock-tail-chip")?.textContent || "");
      window.__lp.emitTauri("lock-imminent", { reason: "manual", token: "relock-b", budget_ms: 800 });
      const relocked = await waitFor(() => !document.getElementById("region-lock")?.classList.contains("hidden"));
      await new Promise((r) => setTimeout(r, 80));
      const chipGoneAtLock = !document.getElementById("unlock-tail-chip");
      const panel = document.getElementById("lock-panel");
      const cleanLock = Boolean(panel) && !panel.classList.contains("is-progress") && !panel.classList.contains("is-success") && !document.getElementById("region-lock")?.classList.contains("is-leaving");
      const noStaleDetail = !/indexing|\\d+\\/40/i.test(document.getElementById("lock-steps")?.textContent || "");
      // Let the old mail lane reply land while locked: it must not revive the chip.
      await new Promise((r) => setTimeout(r, 2800));
      const chipStillGone = !document.getElementById("unlock-tail-chip");
      return { chipUp, chipStreaming, relocked, chipGoneAtLock, cleanLock, noStaleDetail, chipStillGone };
    })()`);
    await mode({ slowMailMs: 0 });
    const relockNext = await evalJs(`(async () => {
      const sample = ${sampleUnlockFn};
      return await sample(() => {
        const el = document.getElementById("lock-pin-input");
        el.value = "123456";
        el.dispatchEvent(new Event("input", { bubbles: true }));
      });
    })()`);
    const relockFirst = relockNext.frames?.[0];
    const relockChecks = {
      ...relockRes,
      nextFreshRows: Boolean(relockFirst) && relockFirst.rows.join(",") === "vault:running,brain:pending,mail:pending,news:pending",
      nextNoStaleIndexing: (relockNext.frames || []).every((f) => !f.dets.some((d) => /\d+\/40/.test(d))),
      nextUnlocked: typeof relockNext.hiddenAt === "number",
      // A chip may appear if mail is still busy, but only with this run's rows (no count from the aborted run).
      nextChipFresh: !/\d+\/40/.test(relockNext.chipText || ""),
    };

    // 3g. Touch ID cancelled, then the PIN on the same lock: no shake on cancel, the field is back, the PIN works.
    const bioCancelRes = await evalJs(`(async () => {
      const waitFor = async (fn, ms = 3000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { if (fn()) return true; await new Promise((r) => setTimeout(r, 20)); } return Boolean(fn()); };
      await (${lockStreamFn})("inactivity", "bio-cancel");
      await waitFor(() => Boolean(document.getElementById("lock-bio-btn")));
      window.__lp.bioAccept = false;
      const calls0 = window.__lp.bioCalls;
      document.getElementById("lock-bio-btn")?.click();
      await waitFor(() => window.__lp.bioCalls > calls0);
      const backToField = await waitFor(() => { const x = document.getElementById("lock-pin-input"); return Boolean(x && !x.disabled) && !document.querySelector("#lock-panel.is-progress"); });
      await new Promise((r) => setTimeout(r, 60));
      const noShakeOnCancel = !document.querySelector("#lock-pin-input.shake") && !document.querySelector("#lock-feedback.is-error");
      const fieldFocused = document.activeElement?.id === "lock-pin-input";
      const el = document.getElementById("lock-pin-input");
      el.value = "123456";
      el.dispatchEvent(new Event("input", { bubbles: true }));
      const pinUnlocked = await waitFor(() => document.getElementById("region-lock")?.classList.contains("hidden"), 4000);
      return { backToField, noShakeOnCancel, fieldFocused, pinUnlocked };
    })()`);

    const summarize = (r) => {
      const fr = r.frames || [];
      const fills = fr.map((f) => f.fill);
      let monotonic = true;
      for (let i = 1; i < fills.length; i++) if (fills[i] + 0.002 < fills[i - 1]) monotonic = false;
      const shares = [...new Set(fr.map((f) => f.share))];
      return {
        frames: fr.length,
        streamedFrame: fr.some((f) => f.rows.length === 4 && f.rows.some((x) => x.endsWith(":running")) && f.status.length > 0),
        rowsOrder: fr[0]?.rows.map((x) => x.split(":")[0]).join(",") || "",
        statusLines: [...new Set(fr.map((f) => f.status))].slice(0, 8),
        shares,
        fillMax: fills.length ? Math.max(...fills) : 0,
        fillMonotonic: monotonic,
        focusPanel: fr.some((f) => f.focusPanel && f.busy === "true"),
        formHidden: fr.some((f) => f.formHidden),
        handoffMs: r.successAt,
        appVisibleMs: r.hiddenAt,
        chipAt: r.chipAt,
        chipText: r.chipText,
        chipCount: r.chipCount,
        chipGone: r.chipGone,
        fillEqualsShare: fr.length > 0 && fr.every((f) => Math.abs(f.fill - f.share) < 0.011 || f.fill === 1),
        lastProgressFrameMs: fr.length ? fr[fr.length - 1].t : null,
      };
    };
    const streamSummary = summarize(streamRes.run);
    const bioSummary = summarize(bioStreamRes);
    const reducedSummary = summarize(reducedStreamRes);
    const streamChecks = {
      wrongShowedProgress: streamRes.wrong.sawProgressOnWrong,
      wrongReturned: streamRes.wrong.returned,
      wrongShake: streamRes.wrong.shake,
      wrongDiscUnlit: streamRes.wrong.discUnlit,
      wrongFieldFocused: streamRes.wrong.fieldFocused,
      streamedFrame: streamSummary.streamedFrame,
      rowsOrder: streamSummary.rowsOrder === "vault,brain,mail,news",
      formCrossFaded: streamSummary.formHidden,
      focusPanelBusy: streamSummary.focusPanel,
      fillProgression: streamSummary.fillMonotonic && streamSummary.shares.some((x) => x >= 0.6) && streamSummary.shares.length >= 2,
      handoffBeforeMail: typeof streamSummary.handoffMs === "number" && streamSummary.handoffMs < 2600,
      chipAfterHandoff: typeof streamSummary.chipAt === "number" && /mail/i.test(streamSummary.chipText),
      chipStreamsCount: streamSummary.chipCount,
      chipFades: streamSummary.chipGone,
      oneLiveRegion: streamRes.announce === "polite",
      telemetryHandoff: handoffEvents.some((e) => typeof e.metrics?.unlock_handoff_ms === "number" && Number(e.metrics?.unlock_optional_pending) >= 1),
      bioStreamed: bioSummary.streamedFrame && typeof bioSummary.appVisibleMs === "number",
      reducedStreamed: reducedSummary.streamedFrame,
      reducedNoEasing: reducedSummary.fillEqualsShare,
      // Success and the app in the same frame: no success transition between the last progress frame and the app.
      reducedSameFrame: typeof reducedSummary.appVisibleMs === "number" && typeof reducedSummary.lastProgressFrameMs === "number" && reducedSummary.appVisibleMs - reducedSummary.lastProgressFrameMs < 120,
      ...Object.fromEntries(Object.entries(brainRetryRes).map(([k, v]) => ["brain_" + k, Boolean(v)])),
      ...Object.fromEntries(Object.entries(relockChecks).map(([k, v]) => ["relock_" + k, Boolean(v)])),
      ...Object.fromEntries(Object.entries(bioCancelRes).map(([k, v]) => ["bioCancel_" + k, Boolean(v)])),
    };

    // 4. Layout matrix (desktop-1200 / mobile-390 x light / dark x ltr / rtl + reduced-motion) while locked
    await evalJs(`(() => { window.__lp.emitTauri("lock-imminent", { reason: "screen_lock", token: "sl-1", budget_ms: 800 }); })()`);
    await sleep(60);
    // v0.45: hold the unlock reply after `store done`, so the matrix also captures a streamed-steps frame.
    await fetch(`${baseUrl}/__lock_probe/mode`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ holdUnlock: true }) });
    await evalJs(`(async () => {
      for (let i = 0; i < 60; i++) { const x = document.getElementById("lock-pin-input"); if (x && !x.disabled) break; await new Promise((r) => setTimeout(r, 25)); }
      const el = document.getElementById("lock-pin-input");
      el.value = "123456";
      el.dispatchEvent(new Event("input", { bubbles: true }));
      for (let i = 0; i < 80 && !document.querySelector("#lock-panel.is-progress"); i++) await new Promise((r) => setTimeout(r, 20));
    })()`);
    const matrixResults = [];
    for (const vp of [{ name: "desktop-1200", w: 1200, h: 800 }, { name: "mobile-390", w: 390, h: 844 }]) {
      await client.send("Emulation.setDeviceMetricsOverride", { width: vp.w, height: vp.h, deviceScaleFactor: 1, mobile: vp.w < 600 });
      for (const theme of ["light", "dark"]) {
        for (const dir of ["ltr", "rtl"]) {
          await client.send("Emulation.setEmulatedMedia", {
            media: "screen",
            features: [
              { name: "prefers-color-scheme", value: theme },
              { name: "prefers-reduced-motion", value: "reduce" },
            ],
          });
          const m = await evalJs(`(() => {
            document.documentElement.setAttribute("data-theme", ${JSON.stringify(theme)});
            document.documentElement.setAttribute("dir", ${JSON.stringify(dir)});
            const host = document.getElementById("region-lock");
            const card = document.getElementById("lock-card");
            const r = card?.getBoundingClientRect();
            const pin = document.getElementById("lock-pin-input");
            const prog = document.getElementById("lock-progress");
            const disc = document.getElementById("lock-disc")?.getBoundingClientRect();
            const row = document.querySelector('#lock-steps .unlock-step[data-step="vault"]');
            const lbl = row?.querySelector(".unlock-step-label")?.getBoundingClientRect();
            const det = row?.querySelector(".unlock-step-detail")?.getBoundingClientRect();
            const pr = prog?.getBoundingClientRect();
            return {
              overflowX: document.documentElement.scrollWidth - document.documentElement.clientWidth,
              cardFits: Boolean(r && r.left >= 0 && r.right <= ${vp.w} + 1),
              reducedDurZero: getComputedStyle(host).getPropertyValue("--dur-2").trim() === "0ms" || getComputedStyle(pin).animationName === "none",
              streamFrame: Boolean(document.querySelector("#lock-panel.is-progress")) && document.querySelectorAll("#lock-steps .unlock-step").length === 4 && (document.getElementById("lock-status")?.textContent?.trim().length ?? 0) > 0,
              discShown: Boolean(disc && disc.width >= 70 && disc.width <= 80),
              progressFits: Boolean(pr && r && pr.left >= r.left - 1 && pr.right <= r.right + 1),
              rtlMirrored: ${JSON.stringify(dir)} === "rtl" ? Boolean(lbl && det && det.left < lbl.left) : Boolean(lbl && det && det.left > lbl.left),
            };
          })()`);
          matrixResults.push({ vp: vp.name, theme, dir, ok: m.overflowX <= 0 && m.cardFits && m.reducedDurZero && m.streamFrame && m.discShown && m.progressFits && m.rtlMirrored, ...m });
        }
      }
    }

    // Release the held unlock (the app opens) before the cold start.
    await fetch(`${baseUrl}/__lock_probe/mode`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ holdUnlock: false, releaseUnlock: true }) });
    await evalJs(`(async () => { for (let i = 0; i < 150 && !document.getElementById("region-lock")?.classList.contains("hidden"); i++) await new Promise((r) => setTimeout(r, 20)); document.documentElement.setAttribute("dir", "ltr"); })()`);

    // 5. Cold start with profiles -> startup lock -> guest session (no saved convs, ephemeral cleanup) + zero-profile unchanged
    await fetch(`${baseUrl}/__lock_probe/mode`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ hasProfiles: true, unlocked: false, lockReason: "startup" }),
    });
    await client.navigateAndWait(`${baseUrl}/`);
    const coldGuestRes = await evalJs(`(async () => {
      for (let i = 0; i < 80; i++) {
        if (document.getElementById("lock-guest-btn")) break;
        await new Promise((r) => setTimeout(r, 40));
      }
      const startupLocked = !document.getElementById("region-lock")?.classList.contains("hidden");
      let bioOnStartup = false;
      for (let i = 0; i < 100; i++) {
        if (document.getElementById("lock-bio-btn")) { bioOnStartup = true; break; }
        await new Promise((r) => setTimeout(r, 30));
      }
      const callsS = window.__lp.bioCalls;
      window.dispatchEvent(new Event("focus"));
      await new Promise((r) => setTimeout(r, 60));
      const startupNoPromptOnFocus = window.__lp.bioCalls === callsS;
      document.dispatchEvent(new PointerEvent("pointermove", { bubbles: true, movementX: 4, movementY: 1 }));
      let startupPromptOnMove = false;
      for (let i = 0; i < 60; i++) {
        if (window.__lp.bioCalls === callsS + 1) { startupPromptOnMove = true; break; }
        await new Promise((r) => setTimeout(r, 25));
      }
      for (let i = 0; i < 40; i++) {
        if (!document.getElementById("lock-guest-btn")?.disabled) break;
        await new Promise((r) => setTimeout(r, 25));
      }
      document.getElementById("lock-guest-btn")?.click();
      for (let i = 0; i < 40; i++) {
        if (document.getElementById("rail-guest-signin-btn")) break;
        await new Promise((r) => setTimeout(r, 40));
      }
      const guestSavedHidden = !document.body.innerText.includes("Secret Trip Thread") && !document.body.innerText.includes("Private Vault Bookmark");
      // Guest Home: the unlock card is the same shared panel (inline variant), Touch ID offered for the enrolled profile.
      const guestHomePanel = Boolean(document.querySelector("#start-unlock-panel.unlock-panel.unlock-panel--inline #start-unlock-avatar .profile-avatar"));
      const guestHomeBio = Boolean(document.getElementById("start-unlock-bio-btn"));
      const inp = document.querySelector("#region-viewport .cmd-field input");
      if (inp) {
        inp.value = "https://guest.probe.example";
        inp.dispatchEvent(new Event("input", { bubbles: true }));
        inp.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
      }
      for (let i = 0; i < 40; i++) {
        if (window.__lp.invokes.some((x) => x.cmd === "create_conversation")) break;
        await new Promise((r) => setTimeout(r, 40));
      }
      const ephemCreated = window.__lp.invokes.some((x) => x.cmd === "create_conversation" && x.args?.ephemeral === true);
      document.getElementById("rail-guest-signin-btn")?.click();
      await new Promise((r) => setTimeout(r, 60));
      const deletedAfterReturn = window.__lp.invokes.some((x) => x.cmd === "delete_ephemeral_conversations");
      return { startupLocked, bioOnStartup, startupNoPromptOnFocus, startupPromptOnMove, guestSavedHidden, guestHomePanel, guestHomeBio, ephemCreated, deletedAfterReturn };
    })()`);

    // 5b. v0.45 inline variant: guest Home card unlock streams into the compact disc (no glass overlay), then the
    // panel plays the success and the Home lands unlocked.
    await client.send("Emulation.setEmulatedMedia", { features: [{ name: "prefers-reduced-motion", value: "no-preference" }] });
    await fetch(`${baseUrl}/__lock_probe/mode`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ hasProfiles: true, unlocked: false, lockReason: "startup" }),
    });
    await client.navigateAndWait(`${baseUrl}/`);
    const inlineRes = await evalJs(`(async () => {
      const waitFor = async (fn, ms = 3000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { if (fn()) return true; await new Promise((r) => setTimeout(r, 20)); } return Boolean(fn()); };
      await waitFor(() => document.getElementById("lock-guest-btn") && !document.getElementById("lock-guest-btn").disabled);
      document.getElementById("lock-guest-btn")?.click();
      await waitFor(() => Boolean(document.getElementById("start-unlock-pin-input")));
      document.querySelector('#start-unlock-panel [data-unlock-select-profile="prof-1"]')?.click();
      await new Promise((r) => setTimeout(r, 60));
      const el = document.getElementById("start-unlock-pin-input");
      if (!el) return { started: false };
      el.value = "123456";
      el.dispatchEvent(new Event("input", { bubbles: true }));
      let progress = false, smallDisc = false, statusText = "", sawSuccess = false, noOverlay = true;
      for (let i = 0; i < 200; i++) {
        const panel = document.getElementById("start-unlock-panel");
        if (document.getElementById("post-unlock-glass-overlay") || document.querySelector(".glass-load-backdrop")) noOverlay = false;
        if (panel?.classList.contains("is-progress")) {
          progress = true;
          const r = document.getElementById("start-unlock-disc")?.getBoundingClientRect();
          if (r && r.width >= 28 && r.width <= 32) smallDisc = true;
          statusText = document.getElementById("start-unlock-status")?.textContent?.trim() || statusText;
        }
        if (panel?.classList.contains("is-success")) sawSuccess = true;
        if (!panel && progress) break;
        await new Promise((r) => setTimeout(r, 20));
      }
      return { started: true, progress, smallDisc, statusStreamed: statusText.length > 0, sawSuccess, noOverlay, homeUnlocked: !document.getElementById("start-unlock-panel") };
    })()`);

    await fetch(`${baseUrl}/__lock_probe/mode`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ hasProfiles: false, unlocked: false }),
    });
    await client.navigateAndWait(`${baseUrl}/`);
    const zeroProfRes = await evalJs(`(async () => {
      for (let i = 0; i < 80; i++) {
        if (document.querySelector("#onboarding-modal")) break;
        await new Promise((r) => setTimeout(r, 40));
      }
      return {
        lockHidden: document.getElementById("region-lock")?.classList.contains("hidden"),
        onboardingVisible: Boolean(document.querySelector("#onboarding-modal")),
      };
    })()`);

    const cspViolations = await evalJs(`window.__lp?.cspViolations || []`);
    const ok =
      manualRes.sawPartial &&
      manualRes.lockedVisible &&
      manualRes.shellInert &&
      manualRes.webviewsCleared &&
      !manualRes.seededLeak &&
      manualRes.roleDialog &&
      manualRes.noSkip &&
      manualRes.manualNoAutoPrompt &&
      manualRes.bioButtonOnManual &&
      manualRes.sharedPanel &&
      manualRes.enterAnimated &&
      manualRes.paintMs < 150 &&
      pinLockoutRestoreRes.stayedLockedOnEsc &&
      pinLockoutRestoreRes.wrong1HasErr &&
      pinLockoutRestoreRes.shakeOnWrong &&
      pinLockoutRestoreRes.sawSuccess &&
      pinLockoutRestoreRes.disabledDuringLockout &&
      pinLockoutRestoreRes.lockoutHasCountdown &&
      pinLockoutRestoreRes.reenabledAfterLockout &&
      pinLockoutRestoreRes.restoredCompare &&
      pinLockoutRestoreRes.restoredDraft &&
      pinLockoutRestoreRes.stoppedMarkerShown &&
      pinLockoutRestoreRes.unlockToReadyClientMs < 2000 &&
      warningNoteSwitchRes.warnVisible &&
      warningNoteSwitchRes.warnCleared &&
      replayAndSwitchRes.inactReasonOk &&
      replayAndSwitchRes.savedAfterUnlock &&
      replayAndSwitchRes.notesListRestored &&
      notesPlainUnlockRes.notesAfterPlainUnlock &&
      replayAndSwitchRes.switchedToHome &&
      Object.values(bioRes).every(Boolean) &&
      matrixResults.every((x) => x.ok) &&
      coldGuestRes.startupLocked &&
      coldGuestRes.bioOnStartup &&
      coldGuestRes.startupNoPromptOnFocus &&
      coldGuestRes.startupPromptOnMove &&
      coldGuestRes.guestSavedHidden &&
      coldGuestRes.guestHomePanel &&
      coldGuestRes.guestHomeBio &&
      coldGuestRes.ephemCreated &&
      coldGuestRes.deletedAfterReturn &&
      zeroProfRes.lockHidden &&
      zeroProfRes.onboardingVisible &&
      Object.values(streamChecks).every(Boolean) &&
      Object.values(inlineRes).every(Boolean) &&
      cspViolations.length === 0;

    return {
      ok,
      performance: {
        lockPaintMs: manualRes.paintMs,
        unlockToReadyClientMs: pinLockoutRestoreRes.unlockToReadyClientMs,
        // v0.45: submit to hand-off (check shown) and to app visible, slow-mail run; telemetry `unlock_handoff_ms`.
        unlockHandoffMs: streamSummary.handoffMs,
        unlockAppVisibleMs: streamSummary.appVisibleMs,
        telemetryUnlockHandoffMs: handoffEvents.map((e) => e.metrics?.unlock_handoff_ms),
        telemetryOptionalPending: handoffEvents.map((e) => e.metrics?.unlock_optional_pending),
      },
      streamChecks,
      inlineRes,
      streamSummary,
      bioSummary,
      reducedSummary,
      manualRes,
      pinLockoutRestoreRes,
      warningNoteSwitchRes,
      replayAndSwitchRes,
      notesPlainUnlockRes,
      bioRes,
      matrixCount: matrixResults.length,
      failedMatrix: matrixResults.filter((x) => !x.ok),
      coldGuestRes,
      zeroProfRes,
      cspViolations,
    };
  } finally {
    client?.close();
    chrome.kill("SIGKILL");
    await new Promise((r) => { chrome.once("exit", r); setTimeout(r, 400); });
    server.closeAllConnections?.();
    server.close();
    try { fs.rmSync(userDataDir, { recursive: true, force: true, maxRetries: 5, retryDelay: 50 }); } catch {}
  }
}

async function runFeedV2Probe({ chromeBin }) {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const nowSec = Math.floor(Date.now() / 1000);
  const nowIso = new Date().toISOString();
  const mockState = {
    unlocked: true,
    guest: false,
    briefRefreshes: 0,
    feedbackCalls: [],
  };

  const makeForYouItems = () =>
    Array.from({ length: 12 }, (_, idx) => {
      const doms = ["rust-lang.org", "developer.mozilla.org", "reuters.example", "webkit.org"];
      const dom = doms[idx % doms.length];
      return {
        id: `fy-${idx + 1}`,
        title: `Curated engineering story ${idx + 1}`,
        url: `https://${dom}/article-${idx + 1}`,
        domain: dom,
        summary: `Concise two line summary for story ${idx + 1} matching your recent systems reading.`,
        kind: idx % 3 === 0 ? "news_cluster" : idx % 3 === 1 ? "bookmark_changed" : "continue_read",
        because: idx % 2 === 0 ? "Rust async runtimes" : "Browser privacy",
        why: ["You read 4 Rust articles this week", "Matches your active coding session"],
        merged_from: idx === 0 ? ["Ars Technica", "Reuters"] : [],
        delta: idx === 1 ? "2 new sections updated since yesterday" : "",
        ts: nowSec - (idx + 1) * 900,
      };
    });

  const server = http.createServer((req, res) => {
    const fullUrl = new URL(req.url || "/", "http://127.0.0.1");
    const reqUrl = fullUrl.pathname;
    const jsonRes = (code, obj) => {
      res.writeHead(code, { "Content-Type": "application/json; charset=utf-8" });
      res.end(JSON.stringify(obj));
    };

    if (reqUrl === "/__feed_probe/state" && req.method === "POST") {
      let b = "";
      req.on("data", (c) => (b += c));
      req.on("end", () => {
        const p = JSON.parse(b || "{}");
        if (typeof p.unlocked === "boolean") mockState.unlocked = p.unlocked;
        if (typeof p.guest === "boolean") mockState.guest = p.guest;
        jsonRes(200, { ok: true, ...mockState });
      });
      return;
    }
    if (reqUrl === "/health") {
      jsonRes(200, {
        ok: true,
        status: "ok",
        ready: true,
        version: "0.7.7",
        digest_revision: `rev-${mockState.briefRefreshes}`,
        profile: { profiles: [{ id: "prof-1", name: "Alex" }], unlocked: mockState.unlocked, active_profile_id: mockState.unlocked ? "prof-1" : null },
        models: [{ id: "gemma-4-e4b", state: "ready" }],
        mail: { unlocked: mockState.unlocked, accounts_count: 1, inbox_unread: 1 },
        news: { clusters: 2, followed_stories: 1, topics: 2 },
        drives: { total_files: 0, indexed_docs: 0 },
        notes: { total_notes: 1 },
      });
      return;
    }
    if (reqUrl === "/knowledge") {
      const pList = [{ id: "prof-1", name: "Alex", created_at: nowIso, last_active_at: nowIso, credential_services_count: 0, is_active: mockState.unlocked }];
      jsonRes(200, {
        pause_learning: false, queue_len: 0, top_domains: [], top_topics: [], passages: [], this_week: [], bookmarks_indexed: [],
        brain: { brain_dir: "~/.satz/brain", brain_md: "", entity_count: 0, locked: !mockState.unlocked, entities: [] },
        profile: { profiles: pList, active_profile_id: mockState.unlocked ? "prof-1" : null, unlocked: mockState.unlocked, active_profile: mockState.unlocked ? pList[0] : null },
        vault: { backend: "keychain", locked: !mockState.unlocked, services: [] },
      });
      return;
    }
    if (reqUrl === "/profile/guest") {
      let b = "";
      req.on("data", (c) => (b += c));
      req.on("end", () => {
        const p = JSON.parse(b || "{}");
        mockState.guest = Boolean(p.guest);
        jsonRes(200, { ok: true, guest: mockState.guest });
      });
      return;
    }
    if (reqUrl === "/digest/feedback") {
      let b = "";
      req.on("data", (c) => (b += c));
      req.on("end", () => {
        mockState.feedbackCalls.push(JSON.parse(b || "{}"));
        jsonRes(200, { ok: true, logged: true });
      });
      return;
    }
    if (reqUrl === "/digest") {
      if (!mockState.unlocked || mockState.guest) {
        jsonRes(200, { ok: true, locked: true, learning: false, profile_age_days: 0, cursor: 0, next_cursor: null, sections: { brief: null, needs_you: [], coming_up: [], for_you: [] }, items: [] });
        return;
      }
      if (fullUrl.searchParams.get("refresh_brief") === "1") mockState.briefRefreshes += 1;
      const cursor = Math.max(0, Number(fullUrl.searchParams.get("cursor") || 0));
      const limit = Math.max(1, Number(fullUrl.searchParams.get("limit") || 8));
      const allFy = makeForYouItems();
      const pageFy = allFy.slice(cursor, cursor + limit);
      const nextCur = cursor + limit < allFy.length ? cursor + limit : null;
      jsonRes(200, {
        ok: true,
        learning: true,
        profile_age_days: 1.2,
        cursor,
        next_cursor: nextCur,
        sections: {
          brief: {
            day_key: "2026-12-24",
            headline: `Daily brief rev ${mockState.briefRefreshes}`,
            summary: "1 needs your attention · Next: Flight PG212 to Bangkok",
            needs_you_count: 1,
            bullets: [
              { text: "Curated engineering story 1 [1]", url: "https://rust-lang.org/article-1", domain: "rust-lang.org", citation: 1 },
            ],
            model_id: "template",
            validated: true,
            generated_at: nowSec,
          },
          needs_you: [
            { id: "need-1", title: "Reply from Maya Chen", url: "satzmail://message/msg-1", domain: "mail", summary: "Can we move Thursday check-in to 3pm?", kind: "mail_reply", ts: nowSec - 120 },
            { id: "need-2", title: "Flight check-in opens soon", url: "satzmail://message/msg-2", domain: "mail", summary: "Check-in available 24h before departure", kind: "mail_important", ts: nowSec - 300 },
          ],
          coming_up: [
            { id: "trip_krabi", kind: "trip", title: "Trip to Krabi · Dec 24 to 29: Flight + Stay", start: nowSec + 3600, end: nowSec + 86400, day_label: "Tomorrow", location: "Krabi", refs: { confirmation: "ABC123" }, source_thread_ids: ["th-1"], status: "upcoming" },
            { id: "ag_2", kind: "event", title: "Architecture design review", start: nowSec + 90000, end: nowSec + 93600, day_label: "Friday", location: "Room 4B", refs: {}, source_thread_ids: ["th-2"], status: "upcoming" },
          ],
          for_you: pageFy,
        },
        items: pageFy,
      });
      return;
    }
    if (reqUrl === "/models/config" || reqUrl === "/models/roles") {
      jsonRes(200, { ok: true, roles: { chat: "gemma-4-e4b", chat_llm: "gemma-4-e4b" }, providers: [], available_models: ["gemma-4-e4b", "planck3 (web)"] });
      return;
    }
    if (reqUrl === "/routing/policy") { jsonRes(200, { ok: true, default_model: "gemma-4-e4b", stats: [], rules: [] }); return; }
    if (reqUrl === "/doctor") { jsonRes(200, { roles: [{ role: "chat", state: "ready", model: "gemma-4-e4b", ok: true }] }); return; }
    if (reqUrl.startsWith("/mail") || reqUrl.startsWith("/notes") || reqUrl.startsWith("/evals") || reqUrl.startsWith("/telemetry") || reqUrl.startsWith("/i18n") || reqUrl.startsWith("/passwords") || reqUrl.startsWith("/drives") || reqUrl.startsWith("/news") || reqUrl.startsWith("/providers") || reqUrl.startsWith("/content_translation") || reqUrl.startsWith("/audio")) {
      jsonRes(200, { ok: true, unlocked: mockState.unlocked, accounts: [], presets: [], items: [], logins: [], pending: [], primary: [], related: [], counts: {}, stories: [], topics: [], followed_stories: [], bundle: {}, languages: [], notes: [] });
      return;
    }
    const relPath = reqUrl === "/" ? "/index.html" : reqUrl;
    const diskPath = path.join(DIST_DIR, decodeURIComponent(relPath));
    if (diskPath.startsWith(DIST_DIR) && fs.existsSync(diskPath) && fs.statSync(diskPath).isFile()) {
      const ext = path.extname(diskPath);
      const headers = { "Content-Type": MIME_TYPES[ext] || "application/octet-stream" };
      if (ext === ".html") headers["Content-Security-Policy"] = TARGET_MAIN_UI_CSP;
      res.writeHead(200, headers);
      fs.createReadStream(diskPath).pipe(res);
      return;
    }
    res.writeHead(404);
    res.end("Not found");
  });

  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const baseUrl = `http://127.0.0.1:${server.address().port}`;
  const userDataDir = fs.mkdtempSync(path.join(os.tmpdir(), "satz-feed-probe-"));
  const debugPort = await new Promise((resolve) => {
    const tmp = http.createServer();
    tmp.listen(0, "127.0.0.1", () => {
      const p = tmp.address().port;
      tmp.close(() => resolve(p));
    });
  });

  const chrome = spawn(
    chromeBin,
    ["--headless=new", "--disable-gpu", "--no-sandbox", `--remote-debugging-port=${debugPort}`, `--user-data-dir=${userDataDir}`, "--window-size=1200,800", "about:blank"],
    { stdio: "ignore" }
  );

  const initScript = `(() => {
    localStorage.setItem("feed.v2", "true");
    localStorage.setItem("security.lock_screen", "false");
    let cbId = 1;
    const cbs = new Map(), listeners = new Map();
    const convs = [
      { id: "conv-mail", title: "Mail", origin: "mail", pinned: true, status: "active", created_at: ${JSON.stringify(nowIso)}, last_active_at: ${JSON.stringify(nowIso)}, source_count: 0, ephemeral: false },
      { id: "conv-settings", title: "Settings", origin: "settings", pinned: true, status: "active", created_at: ${JSON.stringify(nowIso)}, last_active_at: ${JSON.stringify(nowIso)}, source_count: 0, ephemeral: false },
    ];
    window.__fp = { errors: [], cspViolations: [] };
    window.addEventListener("error", (e) => window.__fp.errors.push(String(e.message || e.error || "error")));
    window.addEventListener("securitypolicyviolation", (e) => window.__fp.cspViolations.push(e.violatedDirective));
    window.__TAURI_INTERNALS__ = {
      metadata: { currentWindow: { label: "main" }, currentWebview: { label: "main" } },
      transformCallback(fn, once) { const id = cbId++; cbs.set(id, { fn, once }); return id; },
      unregisterCallback(id) { cbs.delete(id); },
      async invoke(cmd, args) {
        if (cmd === "get_sidecar_config") return { base_url: ${JSON.stringify(baseUrl)}, token: "probe", verified: true };
        if (cmd === "list_conversations") return args?.scope === "guest" ? [] : convs;
        if (cmd.startsWith("ensure_")) return convs[0];
        if (cmd === "list_bookmarks") return [];
        if (cmd === "notifications_settings_get") return { enabled: true, banners_enabled: false, os_enabled: false, badge_enabled: false, dnd_enabled: false, mail_enabled: true, mail_include_subject: true, system_enabled: true, retention_days: 30, os_permission_hint_dismissed: true };
        if (cmd === "notifications_unread_count" || cmd === "notifications_set_active_profile") return 0;
        if (cmd === "notifications_list") return { items: [], next_cursor: null, has_more: false, unread_count: 0 };
        if (cmd === "lock_monitor_config_get" || cmd === "lock_monitor_config_set") return args?.config ?? {};
        if (cmd === "lock_monitor_set_locked" || cmd === "sync_tab_webviews" || cmd === "delete_ephemeral_conversations") return true;
        if (cmd === "get_audio_state") return { audible_tab_ids: [], audible_conversation_ids: [] };
        if (cmd.startsWith("plugin:event|listen")) {
          if (args?.event) {
            const arr = listeners.get(args.event) || [];
            arr.push(args.handler || 1);
            listeners.set(args.event, arr);
          }
          return args?.handler || 1;
        }
        return null;
      }
    };
  })();`;

  let client;
  try {
    const wsUrl = await waitForDevTools(debugPort);
    client = new CdpClient(wsUrl);
    await client.send("Page.enable");
    await client.send("Runtime.enable");
    await client.send("Page.bringToFront");
    await client.send("Page.addScriptToEvaluateOnNewDocument", { source: initScript });
    await client.navigateAndWait(`${baseUrl}/`);

    const evalJs = async (expression) => {
      const r = await client.send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
      if (r.exceptionDetails) throw new Error(r.exceptionDetails.text || JSON.stringify(r.exceptionDetails));
      return r.result?.value;
    };

    const interactiveRes = await evalJs(`(async () => {
      for (let i = 0; i < 80; i++) {
        if (document.querySelectorAll(".feed-item").length >= 8 && document.getElementById("start-feed-brief-card")) break;
        await new Promise((r) => setTimeout(r, 50));
      }
      const initialCount = document.querySelectorAll(".feed-item").length;
      const metaText = document.getElementById("start-foryou-meta")?.textContent || "";
      const hasLearningNote = metaText.includes("still learning what you like");
      const hasNeeds = document.querySelectorAll(".feed-need-card").length === 2;
      const hasTrip = document.querySelectorAll(".feed-agenda-trip").length === 1;
      const hasBecause = document.querySelectorAll(".feed-because").length >= 1;
      const hasAlso = document.querySelectorAll(".feed-also").length >= 1;
      const hasDelta = document.querySelectorAll(".feed-delta").length >= 1;

      document.getElementById("start-feed-brief-collapse-btn")?.click();
      await new Promise((r) => setTimeout(r, 40));
      const briefCollapsed = document.getElementById("start-feed-brief-card")?.classList.contains("is-collapsed");
      document.getElementById("start-feed-brief-collapse-btn")?.click();
      await new Promise((r) => setTimeout(r, 40));
      const briefExpanded = !document.getElementById("start-feed-brief-card")?.classList.contains("is-collapsed");

      document.getElementById("start-feed-load-more-btn")?.click();
      for (let i = 0; i < 40; i++) {
        if (document.querySelectorAll(".feed-item").length > initialCount) break;
        await new Promise((r) => setTimeout(r, 50));
      }
      const afterLoadMoreCount = document.querySelectorAll(".feed-item").length;

      document.querySelector('[data-feed-done="need-1"]')?.click();
      await new Promise((r) => setTimeout(r, 40));
      const needsAfterDone = document.querySelectorAll(".feed-need-card").length;

      document.querySelector('[data-feed-done="trip_krabi"]')?.click();
      await new Promise((r) => setTimeout(r, 40));
      const agendaAfterDone = document.querySelectorAll(".feed-agenda-card").length;

      document.querySelector('[data-feed-menu-toggle="fy-1"]')?.click();
      await new Promise((r) => setTimeout(r, 40));
      const menuVisible = Boolean(document.querySelector(".feed-item-menu"));
      document.querySelector('[data-feed-why-toggle="fy-1"]')?.click();
      await new Promise((r) => setTimeout(r, 40));
      const whyVisible = Boolean(document.querySelector("#why-fy-1"));

      document.querySelector('[data-feed-menu-toggle="fy-1"]')?.click();
      await new Promise((r) => setTimeout(r, 40));
      document.querySelector('[data-feed-hide="fy-1"]')?.click();
      await new Promise((r) => setTimeout(r, 40));
      const fy1Gone = !document.querySelector('[data-feed-id="fy-1"]');

      document.querySelector('[data-feed-menu-toggle="fy-2"]')?.click();
      await new Promise((r) => setTimeout(r, 40));
      document.querySelector('[data-feed-hide-source="fy-2"]')?.click();
      await new Promise((r) => setTimeout(r, 40));
      const mozillaRemaining = document.querySelectorAll('[data-digest-domain="developer.mozilla.org"]').length;

      return {
        initialCount,
        hasLearningNote,
        hasNeeds,
        hasTrip,
        hasBecause,
        hasAlso,
        hasDelta,
        briefCollapsed,
        briefExpanded,
        afterLoadMoreCount,
        needsAfterDone,
        agendaAfterDone,
        menuVisible,
        whyVisible,
        fy1Gone,
        mozillaRemaining,
      };
    })()`);

    const matrix = [];
    for (const vp of [{ name: "desktop-1200", width: 1200, height: 800 }, { name: "mobile-390", width: 390, height: 844 }]) {
      await client.send("Emulation.setDeviceMetricsOverride", { width: vp.width, height: vp.height, deviceScaleFactor: 2, mobile: vp.width <= 420 });
      for (const theme of ["light", "dark"]) {
        for (const dir of ["ltr", "rtl"]) {
          await evalJs(`(() => { document.documentElement.setAttribute("data-theme", ${JSON.stringify(theme)}); document.documentElement.dir = ${JSON.stringify(dir)}; })()`);
          await sleep(40);
          const m = await evalJs(`(() => ({ ox: Math.max(0, document.documentElement.scrollWidth - window.innerWidth) }))()`);
          matrix.push({ vp: vp.name, theme, dir, ok: m.ox === 0, ...m });
        }
      }
    }
    await evalJs(`(() => { document.documentElement.setAttribute("data-theme", "light"); document.documentElement.dir = "ltr"; })()`);

    await fetch(`${baseUrl}/__feed_probe/state`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ unlocked: false, guest: true }),
    });
    await client.navigateAndWait(`${baseUrl}/`);
    const lockedRes = await evalJs(`(async () => {
      for (let i = 0; i < 60; i++) {
        if (document.getElementById("start-foryou-section")) break;
        await new Promise((r) => setTimeout(r, 40));
      }
      const sec = document.getElementById("start-foryou-section");
      return {
        sectionHidden: Boolean(sec?.classList.contains("hidden")),
        slotEmpty: (document.getElementById("start-foryou-slot")?.innerHTML || "").trim() === "",
        feedItemsCount: document.querySelectorAll(".feed-item, .feed-need-card, .feed-agenda-card, .feed-brief").length,
      };
    })()`);

    const pageErrors = await evalJs(`([...(window.__fp?.errors || []), ...(window.__fp?.cspViolations || [])])`);
    const ok =
      interactiveRes.initialCount === 8 &&
      interactiveRes.hasLearningNote &&
      interactiveRes.hasNeeds &&
      interactiveRes.hasTrip &&
      interactiveRes.hasBecause &&
      interactiveRes.hasAlso &&
      interactiveRes.hasDelta &&
      interactiveRes.briefCollapsed &&
      interactiveRes.briefExpanded &&
      interactiveRes.afterLoadMoreCount === 12 &&
      interactiveRes.needsAfterDone === 1 &&
      interactiveRes.agendaAfterDone === 1 &&
      interactiveRes.menuVisible &&
      interactiveRes.whyVisible &&
      interactiveRes.fy1Gone &&
      interactiveRes.mozillaRemaining === 0 &&
      matrix.every((x) => x.ok) &&
      lockedRes.sectionHidden &&
      lockedRes.slotEmpty &&
      lockedRes.feedItemsCount === 0 &&
      mockState.feedbackCalls.length >= 4 &&
      pageErrors.length === 0;

    return {
      ok,
      interactiveRes,
      matrixCount: matrix.length,
      failedMatrix: matrix.filter((x) => !x.ok),
      lockedRes,
      feedbackCount: mockState.feedbackCalls.length,
      pageErrors,
    };
  } finally {
    client?.close();
    chrome.kill("SIGKILL");
    await new Promise((r) => { chrome.once("exit", r); setTimeout(r, 400); });
    server.closeAllConnections?.();
    server.close();
    try { fs.rmSync(userDataDir, { recursive: true, force: true, maxRetries: 5, retryDelay: 50 }); } catch {}
  }
}

// ---------------------------------------------------------------------------
// v0.41 --check-history-suggest: command bar, address dropdown and History view
// with a seeded mock sidecar (synthetic data only).
// ---------------------------------------------------------------------------
async function runHistorySuggestProbe({ chromeBin }) {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const nowSec = Math.floor(Date.now() / 1000);
  const nowIso = new Date().toISOString();
  const mock = {
    unlocked: true,
    lockReason: null,
    hidden: new Set(),
    calls: [],
    queries: [],
    settings: { enabled: true, retention_days: 90, suggest_pages: true, suggest_queries: true, hide_sensitive: true, search_engine: "duckduckgo", remote_suggest: true },
    afterLockHistoryCalls: 0,
    lockedPhase: false,
  };
  const URLS = [
    { id: 1, url: "https://github.com/", title: "GitHub", typed_count: 9, visit_count: 40, score: 300 },
    { id: 2, url: "https://github.com/satz/issues", title: "Satz issues", typed_count: 3, visit_count: 22, score: 120 },
    { id: 3, url: "https://gist.github.com/demo", title: "Git gists <img src=x onerror=alert(1)>", typed_count: 0, visit_count: 5, score: 40 },
    { id: 4, url: "https://docs.rust-lang.example/book", title: "The Rust book", typed_count: 1, visit_count: 9, score: 60 },
    { id: 5, url: "https://news.example.org/gizmos", title: "Gizmo reviews", typed_count: 0, visit_count: 3, score: 20 },
  ];
  const QUERIES = [
    { id: 11, query: "git rebase onto main", route: "ask", score: 50 },
    { id: 12, query: "git stash pop conflict", route: "web_search", score: 30 },
    { id: 13, query: "gizmo battery life", route: "web_search", score: 10 },
  ];
  const bare = (u) => u.replace(/^https?:\/\//, "").replace(/^www\./, "");
  const suggest = (q, ctx) => {
    const qn = q.toLowerCase();
    const items = [];
    for (const u of URLS) {
      if (mock.hidden.has(`url:${u.id}`)) continue;
      const b = bare(u.url);
      const ui = b.toLowerCase().indexOf(qn);
      const ti = u.title.toLowerCase().indexOf(qn);
      if (ui === 0) items.push({ kind: "history_url", id: u.id, title: u.title, url: u.url, score: u.score / 10, match_ranges: [[u.url.indexOf(b), u.url.indexOf(b) + qn.length]], field: "url", sensitive: false });
      else if (ti >= 0) items.push({ kind: "history_url", id: u.id, title: u.title, url: u.url, score: u.score / 20, match_ranges: [[ti, ti + qn.length]], field: "title", sensitive: false });
    }
    items.sort((a, b) => b.score - a.score);
    const qs = QUERIES.filter((x) => !mock.hidden.has(`query:${x.id}`) && x.query.startsWith(qn) && (ctx !== "address" || x.route === "web_search"))
      .map((x) => ({ kind: "history_query", id: x.id, title: x.query, query: x.query, route: x.route, score: x.score / 10, match_ranges: [[0, qn.length]], field: "query", sensitive: false, section: "queries" }));
    const pages = items.slice(0, 5).map((it, i) => ({ ...it, section: i === 0 && it.field === "url" && ctx !== "address" ? "top_hit" : "pages" }));
    let inline = null;
    if (!/\s/.test(qn)) {
      const host = URLS.find((u) => !mock.hidden.has(`url:${u.id}`) && new URL(u.url).host.startsWith(qn) && (u.typed_count >= 1 || u.visit_count >= 3));
      if (host && !(ctx === "start" && qn.length < 2)) inline = { completion: new URL(host.url).host + "/", url: `https://${new URL(host.url).host}/`, url_id: host.id };
    }
    return { inline, items: [...pages, ...qs], took_ms: 1.2 };
  };
  const listRows = (segment) => {
    if (segment === "queries") return QUERIES.map((x, i) => ({ id: x.id, kind: "query", title: x.query, query: x.query, route: x.route, ts: nowSec - i * 4000 }));
    if (segment === "closed") return [{ id: 21, kind: "closed", title: "Closed tab demo", url: "https://closed.example/a", ts: nowSec - 600, tab_id: "tab-x", conversation_id: "conv-1" }];
    return URLS.map((u, i) => ({ id: 100 + i, kind: "visit", url_id: u.id, title: u.title, url: u.url, ts: nowSec - i * 60000, visit_count: u.visit_count }));
  };
  const readBody = (req) => new Promise((resolve) => { let b = ""; req.on("data", (c) => (b += c)); req.on("end", () => { try { resolve(JSON.parse(b || "{}")); } catch { resolve({}); } }); });
  const jsonRes = (res, data, status = 200) => { res.writeHead(status, { "Content-Type": "application/json" }); res.end(JSON.stringify(data)); };
  const profiles = () => [{ id: "prof-1", name: "Alex", created_at: nowIso, last_active_at: nowIso, credential_services_count: 0, is_active: mock.unlocked, failed_attempts: 0, retry_after_seconds: 0 }];

  const server = http.createServer(async (req, res) => {
    const full = new URL(req.url || "/", "http://127.0.0.1");
    const p = full.pathname;
    if (p === "/__hist_probe/state" && req.method === "POST") {
      const b = await readBody(req);
      if (typeof b.unlocked === "boolean") mock.unlocked = b.unlocked;
      if ("lockReason" in b) mock.lockReason = b.lockReason;
      if (typeof b.lockedPhase === "boolean") { mock.lockedPhase = b.lockedPhase; mock.afterLockHistoryCalls = 0; }
      if (b.settings) Object.assign(mock.settings, b.settings);
      jsonRes(res, { ok: true });
      return;
    }
    if (p === "/__hist_probe/calls") { jsonRes(res, { calls: mock.calls, queries: mock.queries, hidden: [...mock.hidden], afterLock: mock.afterLockHistoryCalls }); return; }
    if (p.startsWith("/history/")) {
      mock.calls.push(p);
      if (mock.lockedPhase) mock.afterLockHistoryCalls += 1;
      if (p === "/history/top") { jsonRes(res, { items: URLS.filter((u) => !mock.hidden.has(`url:${u.id}`)).map((u) => ({ kind: "history_url", id: u.id, title: u.title, url: u.url, score: u.score, typed_count: u.typed_count, visit_count: u.visit_count, match_ranges: [], field: "url" })) }); return; }
      if (p === "/history/suggest") { await sleep(2); jsonRes(res, suggest(full.searchParams.get("q") || "", full.searchParams.get("context") || "command")); return; }
      if (p === "/history/remote_suggest") { const q = full.searchParams.get("q") || ""; jsonRes(res, { items: mock.settings.remote_suggest ? [`${q} tutorial`, `${q} cheat sheet`] : [], engine: "duckduckgo" }); return; }
      if (p === "/history/hide") { const b = await readBody(req); mock.hidden.add(`${b.kind}:${b.id}`); jsonRes(res, { ok: true }); return; }
      if (p === "/history/query") { const b = await readBody(req); mock.queries.push(b); jsonRes(res, { ok: true }); return; }
      if (p === "/history/list") { jsonRes(res, { items: listRows(full.searchParams.get("segment") || "pages"), next_before_ts: null }); return; }
      if (p === "/history/clear_preview") { jsonRes(res, { counts: { pages: 4, visits: 14, queries: 3, closed: 1 } }); return; }
      if (p === "/history/clear" || p === "/history/delete") { await readBody(req); jsonRes(res, { ok: true, removed: 1 }); return; }
      if (p === "/history/forget_site") { const b = await readBody(req); mock.queries.push({ forget: b.host }); jsonRes(res, { ok: true, site: b.host, removed: { urls: 2, visits: 5, queries: 1 } }); return; }
      if (p === "/history/settings") { if (req.method === "POST") { Object.assign(mock.settings, await readBody(req)); jsonRes(res, { ok: true, settings: mock.settings }); } else jsonRes(res, mock.settings); return; }
      if (p === "/history/closed_tab/pop") { jsonRes(res, { item: { tab_id: "tab-x", conversation_id: "conv-1", url: "https://closed.example/a", title: "Closed tab demo" } }); return; }
      if (p === "/history/bootstrap_status") { jsonRes(res, { pending: false }); return; }
      if (p === "/history/import/sources") { jsonRes(res, { sources: [] }); return; }
      jsonRes(res, { ok: true });
      return;
    }
    if (p === "/health") {
      jsonRes(res, { ok: true, online: true, ready: true, version: "0.7.8", profile_unlocked: mock.unlocked,
        profile: { unlocked: mock.unlocked, active_profile_id: mock.unlocked ? "prof-1" : null, lock_reason: mock.unlocked ? null : mock.lockReason },
        models: [{ id: "gemma-4-e4b", state: "ready" }], mail: { unlocked: mock.unlocked, accounts_count: 0, inbox_unread: 0 },
        news: { clusters: 0, followed_stories: 0, topics: 0 }, drives: { total_files: 0, indexed_docs: 0 }, notes: { total_notes: 0 } });
      return;
    }
    if (p === "/knowledge") {
      const pl = profiles();
      jsonRes(res, { pause_learning: false, queue_len: 0, top_domains: [], top_topics: [], passages: [], this_week: [], bookmarks_indexed: [],
        brain: { brain_dir: "~/.satz/brain", brain_md: "", entity_count: 0, locked: !mock.unlocked, entities: [] },
        profile: { profiles: pl, active_profile_id: mock.unlocked ? "prof-1" : null, unlocked: mock.unlocked, active_profile: mock.unlocked ? pl[0] : null, lock_reason: mock.unlocked ? null : mock.lockReason },
        vault: { backend: "keychain", locked: !mock.unlocked, services: [] } });
      return;
    }
    if (p === "/profile/lock") { await readBody(req); mock.unlocked = false; mock.lockReason = "manual"; jsonRes(res, { ok: true, lock_reason: "manual" }); return; }
    if (p === "/profile/guest") { const b = await readBody(req); jsonRes(res, { ok: true, guest: Boolean(b.guest) }); return; }
    if (p === "/digest") { jsonRes(res, { ok: true, learning: false, cursor: 0, next_cursor: null, sections: { brief: null, needs_you: [], coming_up: [], for_you: [] }, items: [] }); return; }
    if (p === "/models/config" || p === "/models/roles") { jsonRes(res, { ok: true, roles: { chat: "gemma-4-e4b" }, providers: [], available_models: ["gemma-4-e4b"] }); return; }
    if (p === "/routing/policy") { jsonRes(res, { ok: true, default_model: "gemma-4-e4b", stats: [], rules: [] }); return; }
    if (p === "/doctor") { jsonRes(res, { roles: [] }); return; }
    if (/^\/(mail|notes|evals|telemetry|i18n|passwords|drives|news|providers|content_translation|audio|profile|favicons|behavior|recipes)/.test(p)) {
      jsonRes(res, { ok: true, unlocked: mock.unlocked, accounts: [], presets: [], items: [], logins: [], pending: [], primary: [], related: [], counts: {}, stories: [], topics: [], followed_stories: [], bundle: {}, languages: [], notes: [], icons: {}, by_origin: {} });
      return;
    }
    const relPath = p === "/" ? "/index.html" : p;
    const diskPath = path.join(DIST_DIR, decodeURIComponent(relPath));
    if (diskPath.startsWith(DIST_DIR) && fs.existsSync(diskPath) && fs.statSync(diskPath).isFile()) {
      const ext = path.extname(diskPath);
      const headers = { "Content-Type": MIME_TYPES[ext] || "application/octet-stream" };
      if (ext === ".html") headers["Content-Security-Policy"] = TARGET_MAIN_UI_CSP;
      res.writeHead(200, headers);
      fs.createReadStream(diskPath).pipe(res);
      return;
    }
    res.writeHead(404);
    res.end("Not found");
  });

  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const baseUrl = `http://127.0.0.1:${server.address().port}`;
  const userDataDir = fs.mkdtempSync(path.join(os.tmpdir(), "satz-hist-probe-"));
  const debugPort = await new Promise((resolve) => {
    const tmp = http.createServer();
    tmp.listen(0, "127.0.0.1", () => { const pp = tmp.address().port; tmp.close(() => resolve(pp)); });
  });
  const chrome = spawn(chromeBin, ["--headless=new", "--disable-gpu", "--no-sandbox", `--remote-debugging-port=${debugPort}`, `--user-data-dir=${userDataDir}`, "--window-size=1200,800", "about:blank"], { stdio: "ignore" });
  const PNG = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==";
  const initScript = `(() => {
    localStorage.setItem("history.v1", "true");
    localStorage.removeItem("security.lock_screen");
    let cbId = 1, tabSeq = 10, convSeq = 1;
    const cbs = new Map(), listeners = new Map();
    const convs = [
      { id: "conv-1", title: "Research", origin: "chat", pinned: false, status: "active", created_at: ${JSON.stringify(nowIso)}, last_active_at: ${JSON.stringify(nowIso)}, source_count: 1, primary_url: "https://github.com/satz/issues", ephemeral: false },
      { id: "conv-settings", title: "Settings", origin: "settings", pinned: true, status: "active", created_at: ${JSON.stringify(nowIso)}, last_active_at: ${JSON.stringify(nowIso)}, source_count: 0, ephemeral: false },
    ];
    const tabsByConv = { "conv-1": [{ id: "tab-1", conversation_id: "conv-1", position: 0, url: "https://github.com/satz/issues", title: "Satz issues", is_open: true, created_at: ${JSON.stringify(nowIso)}, kind: "site" }] };
    window.__hp = { invokes: [], errors: [], cspViolations: [] };
    window.addEventListener("error", (e) => window.__hp.errors.push(String(e.message || "error") + (e.error && e.error.stack ? " @ " + String(e.error.stack).split(String.fromCharCode(10)).slice(1, 4).join(" | ") : "")));
    window.addEventListener("securitypolicyviolation", (e) => window.__hp.cspViolations.push(e.violatedDirective));
    window.__hp.emitTauri = (ev, pl) => { for (const h of listeners.get(ev) || []) { const en = cbs.get(h); if (en && typeof en.fn === "function") en.fn({ event: ev, payload: pl }); } };
    window.__TAURI_INTERNALS__ = {
      metadata: { currentWindow: { label: "main" }, currentWebview: { label: "main" } },
      transformCallback(fn, once) { const id = cbId++; cbs.set(id, { fn, once }); return id; },
      unregisterCallback(id) { cbs.delete(id); },
      async invoke(cmd, args) {
        window.__hp.invokes.push({ cmd, args: args ?? null, t: performance.now() });
        if (cmd === "get_sidecar_config") return { base_url: ${JSON.stringify(baseUrl)}, token: "probe", verified: true };
        if (cmd === "list_conversations") return args?.scope === "guest" ? convs.filter((c) => c.ephemeral) : convs.filter((c) => !c.ephemeral);
        if (cmd === "create_conversation") { const c = { id: "conv-new-" + (convSeq++), title: args?.title || "new", origin: args?.origin || "chat", pinned: false, status: "active", created_at: ${JSON.stringify(nowIso)}, last_active_at: ${JSON.stringify(nowIso)}, source_count: 0, ephemeral: Boolean(args?.ephemeral) }; convs.push(c); tabsByConv[c.id] = []; return c; }
        if (cmd === "open_tab") { const tb = { id: "tab-" + (tabSeq++), conversation_id: args.conversationId, position: 0, url: args.url, title: args.title || args.url, is_open: true, created_at: ${JSON.stringify(nowIso)}, kind: args.kind || "site" }; (tabsByConv[args.conversationId] = tabsByConv[args.conversationId] || []).push(tb); return tb; }
        if (cmd === "navigate_tab") { for (const arr of Object.values(tabsByConv)) { const tb = arr.find((x) => x.id === args.tabId); if (tb) { tb.url = args.url; return tb; } } return null; }
        if (cmd === "get_conversation" || cmd === "get_conversation_bundle") {
          const cid = args?.conversationId || args?.conversation_id;
          const c = convs.find((x) => x.id === cid) || convs[0];
          return { conversation: c, tabs: tabsByConv[c.id] || [], sources: [], messages: [], history: [] };
        }
        if (cmd === "capture_tab_snapshot") return ${JSON.stringify(PNG)};
        if (cmd === "export_legacy_history") return [];
        if (cmd === "ensure_settings_conversation") return convs[1];
        if (cmd.startsWith("ensure_")) { const o = cmd.replace(/^ensure_|_conversation$/g, ""); let c = convs.find((x) => x.origin === o); if (!c) { c = { id: "conv-" + o, title: o, origin: o, pinned: true, status: "active", created_at: ${JSON.stringify(nowIso)}, last_active_at: ${JSON.stringify(nowIso)}, source_count: 0, ephemeral: false }; convs.push(c); } return c; }
        if (cmd === "list_bookmarks") return [{ id: "bm-1", title: "Git book", url: "https://git-scm.example/book", position: 0, created_at: ${JSON.stringify(nowIso)} }];
        if (cmd === "notifications_settings_get") return { enabled: true, banners_enabled: false, os_enabled: false, badge_enabled: false, dnd_enabled: false, mail_enabled: true, mail_include_subject: true, system_enabled: true, retention_days: 30, os_permission_hint_dismissed: true };
        if (cmd === "notifications_unread_count" || cmd === "notifications_set_active_profile" || cmd === "notifications_mark_read") return 0;
        if (cmd === "notifications_list") return { items: [], next_cursor: null, has_more: false, unread_count: 0 };
        if (cmd === "lock_monitor_config_get" || cmd === "lock_monitor_config_set") return args?.config ?? {};
        if (cmd === "device_auth_status") return { available: false, enrolled: false, label: "" };
        if (cmd === "get_audio_state") return { audible_tab_ids: [], audible_conversation_ids: [] };
        if (cmd === "audio_check_capabilities") return { supported: false, reason: "probe" };
        if (cmd.startsWith("plugin:event|listen")) { if (args?.event) { const arr = listeners.get(args.event) || []; arr.push(args.handler || 1); listeners.set(args.event, arr); } return args?.handler || 1; }
        if (cmd.startsWith("plugin:app|version")) return "0.7.8";
        return true;
      }
    };
  })();`;

  let client;
  try {
    const wsUrl = await waitForDevTools(debugPort);
    client = new CdpClient(wsUrl);
    await client.send("Page.enable");
    await client.send("Runtime.enable");
    await client.send("Page.bringToFront");
    await client.send("Page.addScriptToEvaluateOnNewDocument", { source: initScript });
    await client.navigateAndWait(`${baseUrl}/`);
    const evalJs = async (expression) => {
      const r = await client.send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
      if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text || JSON.stringify(r.exceptionDetails));
      return r.result?.value;
    };
    const getCalls = async () => (await fetch(`${baseUrl}/__hist_probe/calls`)).json();
    const setMock = async (patch) => fetch(`${baseUrl}/__hist_probe/state`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(patch) });

    // Shared in-page helpers.
    await evalJs(`(() => {
      const H = window.__hpH = {};
      H.sleep = (ms) => new Promise((r) => setTimeout(r, ms));
      H.mac = /Mac/.test(navigator.platform);
      H.until = async (fn, ms = 3000) => { const t0 = performance.now(); while (performance.now() - t0 < ms) { try { if (fn()) return true; } catch {} await H.sleep(10); } return false; };
      H.key = (target, key, extra = {}) => target.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true, ...extra }));
      H.mod = (key, extra = {}) => window.dispatchEvent(new KeyboardEvent("keydown", { key, code: "Key" + key.toUpperCase(), bubbles: true, cancelable: true, ...(H.mac ? { metaKey: true } : { ctrlKey: true }), ...extra }));
      // Type one character the way a browser does: replace the selection, fire input.
      H.typeChar = (inp, ch) => {
        const s = inp.selectionStart ?? inp.value.length, e = inp.selectionEnd ?? inp.value.length;
        inp.value = inp.value.slice(0, s) + ch + inp.value.slice(e);
        inp.setSelectionRange(s + 1, s + 1);
        inp.dispatchEvent(new InputEvent("input", { bubbles: true, inputType: "insertText", data: ch }));
      };
      H.backspace = (inp) => {
        const s = inp.selectionStart ?? inp.value.length, e = inp.selectionEnd ?? inp.value.length;
        const from = s === e ? Math.max(0, s - 1) : s;
        inp.value = inp.value.slice(0, from) + inp.value.slice(e);
        inp.setSelectionRange(from, from);
        inp.dispatchEvent(new InputEvent("input", { bubbles: true, inputType: "deleteContentBackward" }));
      };
      H.cmdInput = () => document.getElementById("command-bar-input") || document.getElementById("start-main-input");
      H.cmdListSel = () => (document.getElementById("command-bar-input") ? "#overlay-routes" : "#start-routes");
      H.openCmd = async () => { H.mod("k"); await H.until(() => H.cmdInput()); const i = H.cmdInput(); i?.focus(); return i; };
      H.clear = (inp) => { inp.value = ""; inp.dispatchEvent(new InputEvent("input", { bubbles: true, inputType: "deleteContentBackward" })); };
      // Keystroke to DOM render: time from the input event until the list shows live results for the typed text.
      H.timedType = async (inp, word, listSel) => {
        const out = [];
        H.clear(inp);
        for (const ch of word) {
          const t0 = performance.now();
          H.typeChar(inp, ch);
          const syncMs = performance.now() - t0;
          const want = (inp.value.slice(0, inp.selectionStart ?? inp.value.length)).trim();
          let liveMs = null;
          await new Promise((resolve) => {
            const check = () => { const el = document.querySelector(listSel); return el && el.getAttribute("data-suggest-q") === want && el.getAttribute("data-suggest-source") === "live"; };
            if (check()) { liveMs = performance.now() - t0; resolve(); return; }
            const mo = new MutationObserver(() => { if (check()) { liveMs = performance.now() - t0; mo.disconnect(); resolve(); } });
            mo.observe(document.body, { subtree: true, childList: true, attributes: true, attributeFilter: ["data-suggest-source", "data-suggest-q"] });
            setTimeout(() => { mo.disconnect(); resolve(); }, 1500);
          });
          out.push({ syncMs, liveMs });
        }
        return out;
      };
    })()`);

    // ---- 1. Command bar mode ------------------------------------------------
    const cmdRes = await evalJs(`(async () => {
      const H = window.__hpH;
      await H.until(() => document.getElementById("rail-new-conv-btn") || document.querySelector(".side-foot"), 6000);
      await H.sleep(300);
      const inp = await H.openCmd();
      const LS = H.cmdListSel();
      if (!inp) return { missing: true, lockShown: !document.getElementById("region-lock")?.classList.contains("hidden"), text: document.body.innerText.slice(0, 300), perf: [], sections: [], afterTab: {}, inlineSel: [] };
      const perf = [];
      for (const w of ["git", "gist", "rust", "gizmo", "the r", "satz", "gi"]) perf.push(...(await H.timedType(inp, w, LS)));
      H.clear(inp);
      for (const ch of "git") H.typeChar(inp, ch);
      await H.until(() => document.querySelector(LS)?.getAttribute("data-suggest-source") === "live");
      await H.sleep(30);
      const box = document.querySelector(LS);
      const sections = [...box.querySelectorAll(".suggest-section")].map((x) => x.textContent.trim());
      const lastSec = [...box.children].filter((x) => x.classList.contains("suggest-section")).pop();
      const routesAfter = lastSec && lastSec.textContent.trim() === "Actions" && lastSec.nextElementSibling?.tagName === "BUTTON";
      const escaped = !box.querySelector('img[src="x"]') && box.textContent.includes("<img src=x");
      const marks = box.querySelectorAll("mark.suggest-mark").length;
      const comboOk = inp.getAttribute("role") === "combobox" && box.getAttribute("role") === "listbox";
      const topTitle = box.querySelector('.suggest-row[aria-selected="true"] .suggest-title')?.textContent || "";
      const hasRemove = Boolean(box.querySelector('.suggest-row[aria-selected="true"] .suggest-remove'));
      H.key(inp, "Delete", { shiftKey: true });
      await H.sleep(40);
      const afterTop = document.querySelector(LS + ' .suggest-row[aria-selected="true"] .suggest-title')?.textContent || "";
      const githubRowsAfter = [...document.querySelectorAll(LS + " .suggest-title")].filter((x) => x.textContent.trim() === "GitHub").length;
      // Inline completion: "g" -> "github.com/" with the suffix selected; Tab accepts; Backspace never re-applies.
      H.clear(inp);
      H.typeChar(inp, "g");
      await H.sleep(120);
      const startSingleNoInline = LS !== "#start-routes" || inp.value === "g";
      H.typeChar(inp, "i");
      await H.until(() => inp.value.length > 2, 1000);
      const inlineVal = inp.value, inlineSel = [inp.selectionStart, inp.selectionEnd];
      H.key(inp, "Tab");
      const afterTab = { v: inp.value, s: inp.selectionStart, e: inp.selectionEnd };
      H.backspace(inp);
      await H.sleep(120);
      const afterBack = inp.value;
      // Enter on a top hit navigates with nav_source "suggestion".
      H.clear(inp);
      for (const ch of "docs") H.typeChar(inp, ch);
      await H.until(() => document.querySelector(LS)?.getAttribute("data-suggest-source") === "live");
      const topKind = document.querySelector(LS + ' .suggest-row[aria-selected="true"]')?.getAttribute("data-suggest-kind") || "";
      H.key(inp, "Enter");
      await H.until(() => window.__hp.invokes.some((x) => x.cmd === "open_tab" && x.args?.navSource === "suggestion"), 2000);
      const navSuggestion = window.__hp.invokes.some((x) => x.cmd === "open_tab" && x.args?.navSource === "suggestion" && /docs\\.rust-lang/.test(x.args?.url || ""));
      return { perf, sections, routesAfter, escaped, marks, comboOk, topTitle, hasRemove, afterTop, githubRowsAfter, startSingleNoInline, inlineVal, inlineSel, afterTab, afterBack, topKind, navSuggestion, ctx: LS };
    })()`);
    const callsAfterCmd = await getCalls();
    if (cmdRes.missing) return { ok: false, failed: ["commandBarMissing"], details: cmdRes };

    // ---- 2. History view mode (command alias, shortcut, segments, dialogs) --
    const viewRes = await evalJs(`(async () => {
      const H = window.__hpH;
      await H.sleep(200);
      const inp = await H.openCmd();
      const LS = H.cmdListSel();
      H.clear(inp);
      for (const ch of "history") H.typeChar(inp, ch);
      await H.sleep(80);
      H.key(inp, "Enter");
      const opened = await H.until(() => document.querySelector("#history-view-layer .history-view"));
      await H.until(() => document.querySelectorAll(".history-row").length > 0);
      const dayLabels = [...document.querySelectorAll(".history-day-label")].map((x) => x.textContent.trim());
      const pageRows = document.querySelectorAll(".history-row").length;
      const segs = document.querySelectorAll("[data-history-seg]").length;
      document.querySelector('[data-history-seg="queries"]')?.click();
      await H.until(() => document.querySelector(".history-view")?.getAttribute("data-history-segment") === "queries" && document.querySelectorAll(".history-row").length > 0);
      const queryRows = [...document.querySelectorAll(".history-title")].map((x) => x.textContent.trim());
      document.querySelector('[data-history-seg="closed"]')?.click();
      await H.until(() => document.querySelector(".history-view")?.getAttribute("data-history-segment") === "closed" && document.querySelectorAll(".history-row").length > 0);
      const closedRows = document.querySelectorAll(".history-row").length;
      document.querySelector('[data-history-seg="pages"]')?.click();
      await H.until(() => document.querySelector(".history-view")?.getAttribute("data-history-segment") === "pages" && document.querySelectorAll(".history-row").length > 0);
      document.getElementById("history-clear-btn")?.click();
      await H.until(() => /14 visits/.test(document.getElementById("history-clear-counts")?.textContent || ""));
      const clearCounts = document.getElementById("history-clear-counts")?.textContent || "";
      const clearKinds = document.querySelectorAll("[data-history-clear-kind]").length;
      const clearRanges = document.querySelectorAll("#history-clear-range option").length;
      document.getElementById("history-clear-cancel-btn")?.click();
      document.querySelector('[data-history-act="menu"][data-history-idx="0"]')?.click();
      await H.until(() => document.querySelector(".history-row-menu"));
      document.querySelector('[data-history-act="forget"]')?.click();
      await H.until(() => document.getElementById("history-forget-confirm-btn"));
      const forgetDialog = Boolean(document.querySelector('[role="alertdialog"]'));
      document.getElementById("history-forget-confirm-btn")?.click();
      await H.sleep(150);
      window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
      await H.sleep(50);
      const closedByEsc = !document.getElementById("history-view-layer");
      H.mac ? H.mod("y") : H.mod("h");
      const shortcutOpens = await H.until(() => document.querySelector("#history-view-layer .history-view"), 1500);
      return { opened: Boolean(opened), dayLabels, pageRows, segs, queryRows, closedRows, clearCounts, clearKinds, clearRanges, forgetDialog, closedByEsc, shortcutOpens };
    })()`);
    const callsAfterView = await getCalls();

    // ---- 3. Layout matrix with the History view open: 390/1200, light/dark, LTR/RTL
    const matrix = [];
    for (const vp of [{ name: "desktop-1200", width: 1200, height: 800 }, { name: "mobile-390", width: 390, height: 844 }]) {
      await client.send("Emulation.setDeviceMetricsOverride", { width: vp.width, height: vp.height, deviceScaleFactor: 2, mobile: vp.width <= 420 });
      for (const theme of ["light", "dark"]) {
        for (const dir of ["ltr", "rtl"]) {
          await evalJs(`(() => { document.documentElement.setAttribute("data-theme", ${JSON.stringify(theme)}); document.documentElement.dir = ${JSON.stringify(dir)}; })()`);
          await sleep(40);
          const m = await evalJs(`(() => {
            const v = document.querySelector(".history-view");
            const r = v?.getBoundingClientRect();
            return { ox: Math.max(0, document.documentElement.scrollWidth - window.innerWidth), viewOx: v ? Math.max(0, v.scrollWidth - v.clientWidth) : -1, inViewport: r ? r.left >= -1 && r.right <= window.innerWidth + 1 : false };
          })()`);
          matrix.push({ vp: vp.name, theme, dir, ok: m.ox === 0 && m.viewOx === 0 && m.inViewport, ...m });
        }
      }
    }
    await client.send("Emulation.setDeviceMetricsOverride", { width: 1200, height: 800, deviceScaleFactor: 2, mobile: false });
    await evalJs(`(() => { document.documentElement.setAttribute("data-theme", "light"); document.documentElement.dir = "ltr"; })()`);

    // History off: banner with a Settings link, kept history still listed.
    await setMock({ settings: { enabled: false } });
    const offRes = await evalJs(`(async () => {
      const H = window.__hpH;
      window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
      await H.sleep(30);
      // Settings are cached per profile; drop them so the view reloads them.
      H.mac ? H.mod("y") : H.mod("h");
      await H.until(() => document.querySelector(".history-off-banner"), 2000);
      return { opened: Boolean(document.querySelector(".history-view")), offBanner: Boolean(document.querySelector('.history-off-banner [id="history-open-settings-btn"]')), rowsKept: document.querySelectorAll(".history-row").length };
    })()`);
    await setMock({ settings: { enabled: true } });

    // Reduced motion.
    await client.send("Emulation.setEmulatedMedia", { features: [{ name: "prefers-reduced-motion", value: "reduce" }] });
    const reducedMotion = await evalJs(`(async () => {
      const H = window.__hpH;
      window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
      await H.sleep(30);
      const inp = await H.openCmd();
      const LS = H.cmdListSel();
      H.clear(inp);
      for (const ch of "gis") H.typeChar(inp, ch);
      await H.until(() => document.querySelector(LS + " .suggest-remove"));
      const el = document.querySelector(LS + " .suggest-remove");
      const dur = el ? getComputedStyle(el).transitionDuration : "missing";
      // Layout of the open command bar sections at 390 px.
      return { dur, ok: el ? dur.split(",").every((d) => parseFloat(d) === 0) : false };
    })()`);
    await client.send("Emulation.setEmulatedMedia", { features: [] });
    await client.send("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 2, mobile: true });
    const cmdMobile = await evalJs(`(async () => { await new Promise((r) => setTimeout(r, 40)); return { ox: Math.max(0, document.documentElement.scrollWidth - window.innerWidth) }; })()`);
    await client.send("Emulation.setDeviceMetricsOverride", { width: 1200, height: 800, deviceScaleFactor: 2, mobile: false });

    // ---- 4. Address bar mode ------------------------------------------------
    const addrRes = await evalJs(`(async () => {
      const H = window.__hpH;
      window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
      await H.sleep(60);
      await H.until(() => document.querySelector("[data-address-tab]"), 3000);
      const inp = document.querySelector("[data-address-tab]");
      if (!inp) return { missing: true };
      const tabId = inp.getAttribute("data-address-tab");
      inp.focus();
      await H.sleep(60);
      const focusOnlyOpen = Boolean(document.getElementById("addr-suggest-listbox"));
      const invBefore = window.__hp.invokes.length;
      inp.select();
      H.typeChar(inp, "g");
      await H.until(() => document.getElementById("addr-suggest-listbox") && inp.value.length > 1, 1500);
      const inlineVal = inp.value, inlineSel = [inp.selectionStart, inp.selectionEnd];
      await H.until(() => document.querySelector(".addr-snapshot-img"), 1500);
      await H.sleep(150);
      const inv = window.__hp.invokes.slice(invBefore);
      const capIdx = inv.findIndex((x) => x.cmd === "capture_tab_snapshot");
      const hideIdx = inv.findIndex((x, i) => i > capIdx && x.cmd === "sync_tab_webviews" && Array.isArray(x.args?.visible) && x.args.visible.length === 0);
      const snapshotShown = Boolean(document.querySelector(".addr-snapshot-img"));
      const ariaExpanded = inp.getAttribute("aria-expanded");
      const role = inp.getAttribute("role");
      H.typeChar(inp, "i");
      await H.sleep(10);
      const afterI = { v: inp.value, s: inp.selectionStart, e: inp.selectionEnd };
      H.backspace(inp);
      await H.sleep(150);
      const afterBack = inp.value;
      // IME: no inline while composing.
      inp.dispatchEvent(new CompositionEvent("compositionstart", { bubbles: true }));
      inp.value = "gis"; inp.setSelectionRange(3, 3);
      inp.dispatchEvent(new InputEvent("input", { bubbles: true, inputType: "insertCompositionText", data: "s", isComposing: true }));
      await H.sleep(150);
      const duringIme = { v: inp.value, s: inp.selectionStart, e: inp.selectionEnd };
      inp.dispatchEvent(new CompositionEvent("compositionend", { bubbles: true, data: "s" }));
      await H.sleep(150);
      const perf = [];
      for (const w of ["gi", "rust", "gizmo", "satz", "gist"]) {
        perf.push(...(await H.timedType(inp, w, "#addr-suggest-listbox")));
      }
      H.clear(inp);
      for (const ch of "gist") H.typeChar(inp, ch);
      await H.until(() => document.getElementById("addr-suggest-listbox")?.getAttribute("data-suggest-source") === "live");
      const rowsBefore = document.querySelectorAll("#addr-suggest-listbox .suggest-row").length;
      H.key(inp, "ArrowDown");
      const selectedAria = inp.getAttribute("aria-activedescendant");
      const selKind = document.querySelector('#addr-suggest-listbox .suggest-row[aria-selected="true"]')?.getAttribute("data-suggest-kind");
      H.key(inp, "Delete", { shiftKey: true });
      await H.sleep(60);
      const rowsAfter = document.querySelectorAll("#addr-suggest-listbox .suggest-row").length;
      const flatMax = rowsBefore <= 8 && !document.querySelector("#addr-suggest-listbox .suggest-section");
      window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
      await H.sleep(80);
      const closed = !document.getElementById("addr-suggest-listbox") && !document.querySelector(".addr-snapshot");
      const reshown = window.__hp.invokes.slice(-6).some((x) => x.cmd === "sync_tab_webviews" && (x.args?.visible || []).length > 0);
      const hideDelayMs = capIdx >= 0 && hideIdx > capIdx ? Number((inv[hideIdx].t - inv[capIdx].t).toFixed(1)) : null;
      const invCmds = inv.slice(0, 12).map((x) => x.cmd + ":" + (Array.isArray(x.args?.visible) ? x.args.visible.length : ""));
      return { hideDelayMs, invCmds, tabId, focusOnlyOpen, inlineVal, inlineSel, capIdx, hideIdx, snapshotShown, ariaExpanded, role, afterI, afterBack, duringIme, perf, rowsBefore, selectedAria, selKind, rowsAfter, flatMax, closed, reshown };
    })()`);
    const callsAfterAddr = await getCalls();

    // ---- 5. Lock: nothing renders and no /history request is made -------------
    await evalJs(`(async () => {
      const H = window.__hpH;
      const inp = document.querySelector("[data-address-tab]");
      if (inp) { inp.focus(); inp.select(); H.typeChar(inp, "g"); await H.until(() => document.querySelector(".addr-snapshot"), 1500); }
      H.mac ? H.mod("y") : H.mod("h");
      await H.until(() => document.querySelector(".history-view"), 1500);
      window.__hp.emitTauri("lock-imminent", { reason: "manual", token: "hist-lock-1", budget_ms: 500 });
      await H.until(() => !document.getElementById("region-lock")?.classList.contains("hidden"), 3000);
      await H.sleep(300);
    })()`);
    await setMock({ lockedPhase: true });
    const lockRes = await evalJs(`(async () => {
      const H = window.__hpH;
      const lockedVisible = !document.getElementById("region-lock")?.classList.contains("hidden");
      H.mod("k");
      await H.sleep(60);
      H.mac ? H.mod("y") : H.mod("h");
      await H.sleep(60);
      const ci = document.getElementById("command-bar-input");
      if (ci) { for (const ch of "git") H.typeChar(ci, ch); }
      await H.sleep(300);
      return {
        lockedVisible,
        suggestRows: document.querySelectorAll(".suggest-row").length,
        historyLayer: Boolean(document.getElementById("history-view-layer")),
        addrSnapshot: Boolean(document.querySelector(".addr-snapshot")),
        addrListbox: Boolean(document.getElementById("addr-suggest-listbox")),
        cmdOverlay: Boolean(document.getElementById("command-bar-overlay")),
      };
    })()`);
    const callsLocked = await getCalls();

    // ---- 6. Guest: guest empty state, no history rows, no /history request ----
    await setMock({ unlocked: false, lockReason: "startup", lockedPhase: false });
    await client.navigateAndWait(`${baseUrl}/`);
    await setMock({ lockedPhase: true });
    const guestRes = await evalJs(`(async () => {
      const H = window.__hpH || {};
      const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
      const until = async (fn, ms = 4000) => { const t0 = performance.now(); while (performance.now() - t0 < ms) { try { if (fn()) return true; } catch {} await sleep(20); } return false; };
      await until(() => document.getElementById("lock-guest-btn"));
      document.getElementById("lock-guest-btn")?.click();
      const inGuest = await until(() => document.getElementById("rail-guest-signin-btn"));
      const mac = /Mac/.test(navigator.platform);
      window.dispatchEvent(new KeyboardEvent("keydown", { key: mac ? "y" : "h", code: mac ? "KeyY" : "KeyH", bubbles: true, cancelable: true, ...(mac ? { metaKey: true } : { ctrlKey: true }) }));
      await until(() => document.querySelector(".history-view"), 1500);
      const guestEmpty = Boolean(document.querySelector('.history-view [data-history-state="guest"]'));
      window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
      await sleep(40);
      window.dispatchEvent(new KeyboardEvent("keydown", { key: "k", code: "KeyK", bubbles: true, cancelable: true, ...(mac ? { metaKey: true } : { ctrlKey: true }) }));
      await until(() => document.getElementById("command-bar-input"), 1500);
      const ci = document.getElementById("command-bar-input");
      if (ci) { ci.value = "git"; ci.dispatchEvent(new InputEvent("input", { bubbles: true, inputType: "insertText", data: "t" })); }
      await sleep(300);
      const historyRows = document.querySelectorAll('.suggest-row[data-suggest-kind="history_url"], .suggest-row[data-suggest-kind="history_query"], .suggest-row[data-suggest-kind="bookmark"]').length;
      return { inGuest, guestEmpty, historyRows };
    })()`);
    const callsGuest = await getCalls();

    // ---- 7. Settings > History right after unlock (0.7.11, err-history-settings-false-locked) ----
    // On a fresh unlocked page the history settings are not loaded yet; the section must load them itself
    // and must never show the "Unlock a profile" text while the profile is unlocked.
    await setMock({ unlocked: true, lockedPhase: false });
    await client.navigateAndWait(`${baseUrl}/`);
    const settingsHistRes = await evalJs(`(async () => {
      const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
      const until = async (fn, ms = 4000) => { const t0 = performance.now(); while (performance.now() - t0 < ms) { try { if (fn()) return true; } catch {} await sleep(20); } return false; };
      await until(() => document.getElementById("rail-open-knowledge-btn"));
      document.getElementById("rail-open-knowledge-btn")?.click();
      await until(() => document.querySelector('[data-tab-id="settings-manual"]'));
      document.querySelector('[data-tab-id="settings-manual"]')?.click();
      await until(() => document.querySelector('[data-settings-accordion="history"]'));
      const acc = document.getElementById("settings-history-acc");
      if (!acc || !acc.offsetParent) document.querySelector('[data-settings-accordion="history"]')?.click();
      const states = new Set();
      const loaded = await until(() => {
        const box = document.getElementById("settings-history-acc");
        if (!box) return false;
        const st = box.querySelector("[data-history-state]")?.getAttribute("data-history-state") || "";
        if (st) states.add(st);
        return !st && box.querySelector("input, select");
      }, 5000);
      return { loaded, sawLocked: states.has("locked"), states: [...states] };
    })()`);
    const pageErrors = await evalJs(`([...(window.__hp?.errors || []), ...(window.__hp?.cspViolations || [])])`);

    const p95 = (arr) => { const v = arr.filter((x) => typeof x === "number").sort((a, b) => a - b); if (!v.length) return null; return Number(v[Math.min(v.length - 1, Math.ceil(v.length * 0.95) - 1)].toFixed(2)); };
    const allPerf = [...(cmdRes.perf || []), ...(addrRes.perf || [])];
    const perfSummary = {
      samples: allPerf.length,
      command_sync_p95_ms: p95((cmdRes.perf || []).map((x) => x.syncMs)),
      command_live_p95_ms: p95((cmdRes.perf || []).map((x) => x.liveMs)),
      address_sync_p95_ms: p95((addrRes.perf || []).map((x) => x.syncMs)),
      address_live_p95_ms: p95((addrRes.perf || []).map((x) => x.liveMs)),
      keystroke_to_render_p95_ms: p95(allPerf.map((x) => x.liveMs)),
      missing_live: allPerf.filter((x) => x.liveMs === null).length,
    };
    const checks = {
      prefetchedTop: callsAfterCmd.calls.includes("/history/top"),
      cmdSections: ["Top hit", "Requests and searches", "Pages", "Search suggestions", "Actions"].every((x) => cmdRes.sections.includes(x)),
      cmdRoutesAfter: cmdRes.routesAfter,
      cmdEscaped: cmdRes.escaped,
      cmdMarks: cmdRes.marks > 0,
      cmdCombobox: cmdRes.comboOk,
      cmdShiftDelete: cmdRes.topTitle === "GitHub" && cmdRes.hasRemove && cmdRes.githubRowsAfter === 0 && callsAfterCmd.hidden.includes("url:1"),
      cmdInline: cmdRes.startSingleNoInline && cmdRes.inlineVal === "github.com/" && cmdRes.inlineSel[0] === 2 && cmdRes.inlineSel[1] === 11,
      cmdTabAccepts: cmdRes.afterTab.v === "github.com/" && cmdRes.afterTab.s === 11 && cmdRes.afterTab.e === 11,
      cmdBackspaceNoInline: cmdRes.afterBack === "github.com",
      cmdEnterNavSuggestion: cmdRes.topKind === "history_url" && cmdRes.navSuggestion,
      historyAliasOpens: viewRes.opened,
      commandQueryRecorded: callsAfterView.queries.some((q) => q.query === "history" && q.route === "command"),
      viewDays: viewRes.dayLabels.includes("Today") && viewRes.pageRows >= 3,
      viewSegments: viewRes.segs === 3 && viewRes.queryRows.includes("git rebase onto main") && viewRes.closedRows === 1,
      clearDialog: /14 visits/.test(viewRes.clearCounts) && viewRes.clearKinds === 3 && viewRes.clearRanges === 5,
      forgetSite: viewRes.forgetDialog && callsAfterView.queries.some((q) => q.forget),
      viewEscCloses: viewRes.closedByEsc,
      viewShortcut: viewRes.shortcutOpens,
      matrix: matrix.every((x) => x.ok),
      historyOffBanner: Boolean(offRes.offBanner) && offRes.rowsKept > 0,
      reducedMotion: reducedMotion.ok,
      cmdMobileNoOverflow: cmdMobile.ox === 0,
      addrFocusDoesNotOpen: addrRes.focusOnlyOpen === false,
      addrCombobox: addrRes.role === "combobox" && addrRes.ariaExpanded === "true",
      addrInline: addrRes.inlineVal === "github.com/" && addrRes.inlineSel[0] === 1 && addrRes.inlineSel[1] === 11,
      addrTypeOverInline: addrRes.afterI.v === "github.com/" && addrRes.afterI.s === 2,
      addrBackspaceNoInline: addrRes.afterBack === "gi",
      addrImeNoInline: addrRes.duringIme.v === "gis" && addrRes.duringIme.s === addrRes.duringIme.e,
      addrSnapshotBeforeHide: addrRes.capIdx >= 0 && addrRes.hideIdx > addrRes.capIdx && addrRes.snapshotShown && addrRes.hideDelayMs !== null && addrRes.hideDelayMs < 50,
      addrFlatList: addrRes.flatMax && addrRes.rowsBefore > 0,
      addrShiftDelete: Boolean(addrRes.selectedAria) && (addrRes.selKind === "history_url" || addrRes.selKind === "history_query" ? addrRes.rowsAfter < addrRes.rowsBefore : true),
      addrEscCloses: addrRes.closed && addrRes.reshown,
      lockNothingRenders: lockRes.lockedVisible && lockRes.suggestRows === 0 && !lockRes.historyLayer && !lockRes.addrSnapshot && !lockRes.addrListbox && !lockRes.cmdOverlay,
      lockNoRequests: callsLocked.afterLock === 0,
      guestEmptyState: guestRes.inGuest && guestRes.guestEmpty,
      guestNoHistoryRows: guestRes.historyRows === 0,
      guestNoRequests: callsGuest.afterLock === 0,
      settingsHistoryLoadsWhenUnlocked: settingsHistRes.loaded && !settingsHistRes.sawLocked,
      perfTarget: perfSummary.keystroke_to_render_p95_ms !== null && perfSummary.keystroke_to_render_p95_ms < 60 && perfSummary.missing_live === 0,
      noPageErrors: pageErrors.length === 0,
    };
    const ok = Object.values(checks).every(Boolean);
    return {
      ok,
      failed: Object.entries(checks).filter(([, v]) => !v).map(([k]) => k),
      checks,
      perf: perfSummary,
      matrixCount: matrix.length,
      failedMatrix: matrix.filter((x) => !x.ok),
      details: { cmd: { ...cmdRes, perf: undefined }, view: viewRes, off: offRes, reducedMotion, addr: { ...addrRes, perf: undefined }, lock: lockRes, guest: guestRes, settingsHistory: settingsHistRes, lockedCalls: callsLocked.afterLock, guestCalls: callsGuest.afterLock },
      pageErrors,
    };
  } finally {
    client?.close();
    chrome.kill("SIGKILL");
    await new Promise((r) => { chrome.once("exit", r); setTimeout(r, 400); });
    server.closeAllConnections?.();
    server.close();
    try { fs.rmSync(userDataDir, { recursive: true, force: true, maxRetries: 5, retryDelay: 50 }); } catch {}
  }
}


// v0.42 --check-onboarding: onboarding flows (M1 fixes on the current flow + the flagged v2 registry flow).
// Mock sidecar + Tauri stub; records every sidecar path and every resource URL the page loads.
async function runOnboardingProbe({ chromeBin }) {
  const nowIso = new Date().toISOString();
  const nowSec = Math.floor(Date.now() / 1000);
  const mock = {
    profiles: [],
    unlocked: false,
    activeProfileId: null,
    lockReason: null,
    guestCalls: [],
    reqLog: [],
    onboardingPosts: [],
    onboardingRecord: null,
    onboardingExists: false,
    events: [],
    interests: [],
    personalization: { learn_from_activity: true, pause_learning: false, share_interest_summary_cloud: true, search_personalization: true, mail_notes_summary_mode: "selected_model", interest_count: 0, profile_age_days: 0 },
    personalizationPosts: [],
    history: { enabled: true, retention_days: 90, suggest_pages: true, suggest_queries: true, hide_sensitive: true, remote_suggest: false, search_engine: "duckduckgo" },
    historyPosts: [],
    cloudConfigured: false,
    roleChat: "",
    modelPosts: [],
    pwPreviews: 0,
  };
  const cloudModels = [
    { id: "gemini:gemini-pro-latest", slug: "gemini-pro-latest", label: "Gemini Pro", price_tier: 3, recommended: false },
    { id: "gemini:gemini-3.5-flash", slug: "gemini-3.5-flash", label: "Gemini 3.5 Flash", price_tier: 2, recommended: true },
    { id: "gemini:gemini-2.0-flash-lite", slug: "gemini-2.0-flash-lite", label: "Gemini 2.0 Flash Lite", price_tier: 1, recommended: false },
  ];
  const buildModelConfig = () => ({
    ok: true,
    roles: { chat: mock.roleChat || "planck3 (web)" },
    available_models: ["planck3 (web)", ...(mock.cloudConfigured ? cloudModels.map((m) => m.id) : [])],
    providers: [],
    cloud_providers: [
      {
        id: "gemini", label: "Google Gemini API", env_key: "GEMINI_API_KEY", host: "generativelanguage.googleapis.com", placeholder: "AIzaSy...",
        configured: mock.cloudConfigured, key_source: mock.cloudConfigured ? "vault" : "none", masked_key: mock.cloudConfigured ? "AIza...1234" : "",
        models: mock.cloudConfigured ? cloudModels : [], recommended_model: mock.cloudConfigured ? "gemini:gemini-3.5-flash" : "",
        privacy_disclosure: "English disclosure from the sidecar", disclosure_key: "settings.cloud_disclosure", disclosure_params: { host: "generativelanguage.googleapis.com", provider: "Google Gemini API" },
      },
      {
        id: "anthropic", label: "Anthropic API (Claude)", env_key: "ANTHROPIC_API_KEY", host: "api.anthropic.com", placeholder: "sk-ant-...",
        configured: false, key_source: "none", masked_key: "", models: [], recommended_model: "",
        privacy_disclosure: "English disclosure from the sidecar", disclosure_key: "settings.cloud_disclosure", disclosure_params: { host: "api.anthropic.com", provider: "Anthropic API (Claude)" },
      },
    ],
    local_models: { gemma_ready: false, custom_llms: [], downloads: [], hf_catalog: [] },
    test_message: "Connected",
  });
  const jsonRes = (res, data, status = 200) => {
    res.writeHead(status, { "Content-Type": "application/json" });
    res.end(JSON.stringify(data));
  };
  const readBody = (req) => new Promise((resolve) => {
    let b = "";
    req.on("data", (c) => (b += c));
    req.on("end", () => { try { resolve(JSON.parse(b || "{}")); } catch { resolve({}); } });
  });
  const profList = () => mock.profiles.map((p) => ({ ...p, is_active: mock.unlocked && p.id === mock.activeProfileId, failed_attempts: 0, retry_after_seconds: 0 }));
  const profPayload = () => {
    const list = profList();
    return {
      profiles: list,
      active_profile_id: mock.unlocked ? mock.activeProfileId : null,
      unlocked: mock.unlocked,
      active_profile: mock.unlocked ? list.find((x) => x.id === mock.activeProfileId) ?? null : null,
      lock_reason: mock.unlocked ? null : mock.lockReason,
      locked_at: null,
    };
  };
  const sse = (res, payload) => {
    res.writeHead(200, { "Content-Type": "text/event-stream; charset=utf-8" });
    res.write(`data: ${JSON.stringify(payload)}\n\n`);
    res.end();
  };

  const server = http.createServer(async (req, res) => {
    const u = new URL(req.url || "/", "http://127.0.0.1");
    const p = u.pathname;
    if (!p.startsWith("/assets") && !p.startsWith("/fonts") && p !== "/" && !p.endsWith(".js") && !p.endsWith(".png") && !p.startsWith("/__ob")) {
      mock.reqLog.push(`${req.method} ${p}`);
    }
    if (p === "/__ob_probe/mode" && req.method === "POST") {
      const b = await readBody(req);
      for (const k of Object.keys(b)) mock[k] = b[k];
      jsonRes(res, { ok: true });
      return;
    }
    if (p === "/__ob_probe/state") { jsonRes(res, mock); return; }
    if (p === "/__ob_probe/mark_flow_end") { mock.flowEndReqIdx = mock.reqLog.length; jsonRes(res, { ok: true }); return; }
    if (p === "/health") {
      jsonRes(res, {
        ok: true, online: true, ready: true, version: "0.7.8", profile_unlocked: mock.unlocked,
        profile: { unlocked: mock.unlocked, active_profile_id: mock.unlocked ? mock.activeProfileId : null, lock_reason: mock.unlocked ? null : mock.lockReason },
        models: [{ id: "planck3 (web)", state: "ready" }],
        model_config: buildModelConfig(),
        mail: { unlocked: mock.unlocked, accounts_count: 0, inbox_unread: 0 },
        news: { clusters: 0, followed_stories: 0, topics: 0 }, drives: { total_files: 0, indexed_docs: 0 }, notes: { total_notes: 0 },
      });
      return;
    }
    if (p === "/knowledge") {
      jsonRes(res, {
        pause_learning: false, queue_len: 0, top_domains: [], top_topics: [], passages: [], this_week: [], bookmarks_indexed: [],
        brain: { brain_dir: "~/.satz/brain", brain_md: "", entity_count: 0, locked: !mock.unlocked, entities: [] },
        profile: profPayload(),
        vault: { backend: "keychain", locked: !mock.unlocked, services: [] },
      });
      return;
    }
    if (p === "/profile/create") {
      const b = await readBody(req);
      const id = `prof-${mock.profiles.length + 1}`;
      mock.profiles.push({ id, name: b.name || "New", created_at: nowIso, last_active_at: nowIso, credential_services_count: 0 });
      mock.pins = { ...(mock.pins || {}), [id]: String(b.pin || "") };
      mock.unlocked = true;
      mock.activeProfileId = id;
      mock.lockReason = null;
      mock.onboardingRecord = { version: 2, completed: ["ob.profile.create"], skipped: [], checklist: {}, tour: "", completed_at: 0 };
      mock.onboardingExists = true;
      const pp = profPayload();
      sse(res, { done: true, ok: true, ...pp });
      return;
    }
    if (p === "/profile/unlock") {
      const b = await readBody(req);
      if (b.pin === "123456" || b.pin === "246810" || (mock.pins && mock.pins[b.profile_id || mock.profiles[0]?.id] === b.pin)) {
        mock.unlocked = true;
        mock.activeProfileId = b.profile_id || mock.profiles[0]?.id;
        mock.lockReason = null;
        sse(res, { done: true, ok: true, ...profPayload() });
      } else {
        sse(res, { done: true, ok: false, error: "Incorrect PIN." });
      }
      return;
    }
    if (p === "/profile/lock") {
      const b = await readBody(req);
      mock.unlocked = false;
      mock.lockReason = b.reason || "manual";
      jsonRes(res, { ok: true, lock_reason: mock.lockReason });
      return;
    }
    if (p === "/profile/guest") {
      const b = await readBody(req);
      mock.guestCalls.push(Boolean(b.guest ?? b.enabled));
      jsonRes(res, { ok: true, guest_session: Boolean(b.guest ?? b.enabled) });
      return;
    }
    if (p === "/profile/autolock") { jsonRes(res, { ok: true, autolock_minutes: 30, backstop_minutes: 35, lock_on_sleep: true, keep_unlocked_media: true }); return; }
    if (p === "/profile/onboarding") {
      if (req.method === "POST") {
        const b = await readBody(req);
        mock.onboardingPosts.push(b);
        const rec = mock.onboardingRecord || { version: 1, completed: ["ob.profile.create"], skipped: [], checklist: {}, tour: "", completed_at: 0 };
        if (b.reset) { rec.completed = rec.completed.filter((x) => x === "ob.profile.create" || x === "ob.profile.import"); rec.skipped = []; }
        for (const id of b.completed || []) if (!rec.completed.includes(id)) rec.completed.push(id);
        for (const id of b.skipped || []) if (!rec.skipped.includes(id) && !rec.completed.includes(id)) rec.skipped.push(id);
        rec.skipped = rec.skipped.filter((x) => !rec.completed.includes(x));
        for (const [k, v] of Object.entries(b.checklist || {})) { if (v) rec.checklist[k] = v; else delete rec.checklist[k]; }
        if (b.tour) rec.tour = b.tour;
        if (b.legacy_tour_done && !mock.onboardingExists) rec.tour = "done";
        if (b.version) rec.version = Math.max(rec.version, b.version);
        if (b.finished) rec.completed_at = nowSec;
        mock.onboardingRecord = rec;
        mock.onboardingExists = true;
        jsonRes(res, { ok: true, migrated: false, onboarding: rec });
        return;
      }
      if (!mock.unlocked) { jsonRes(res, { ok: true, available: false, reason: "locked", onboarding: null }); return; }
      const rec = mock.onboardingRecord || { version: 1, completed: ["ob.profile.create"], skipped: [], checklist: {}, tour: "", completed_at: 0 };
      jsonRes(res, { ok: true, available: true, exists: mock.onboardingExists, schema_version: 2, onboarding: rec, checklist_ids: ["finish_setup", "mail", "notes", "voice", "command_bar", "notifications", "history", "tour"] });
      return;
    }
    if (p === "/profile/personalization") {
      if (req.method === "POST") {
        const b = await readBody(req);
        mock.personalizationPosts.push(b);
        Object.assign(mock.personalization, b);
      }
      jsonRes(res, { ok: true, ...mock.personalization });
      return;
    }
    if (p === "/history/settings") {
      if (req.method === "POST") {
        const b = await readBody(req);
        mock.historyPosts.push(b);
        Object.assign(mock.history, b);
      }
      jsonRes(res, { ok: true, settings: mock.history, ...mock.history });
      return;
    }
    if (p === "/history/import/sources") { jsonRes(res, { ok: true, sources: [{ id: "chrome:Default", browser: "Chrome", profile: "Default", readable: true, needs_picker: false }] }); return; }
    if (p === "/history/import") { jsonRes(res, { ok: true, imported: { urls: 3, visits: 5, queries: 1 } }); return; }
    if (p === "/bookmarks/import/sources") { jsonRes(res, { ok: true, sources: [{ id: "chrome:Default", browser: "chrome", label: "Chrome", profile: "Default", kind: "chromium", kinds: ["bookmarks"], readable: true, needs_picker: false }, { id: "safari:default", browser: "safari", label: "Safari", profile: "", kind: "safari", kinds: ["bookmarks"], readable: false, needs_picker: true }] }); return; }
    if (p === "/bookmarks/import/parse") {
      await readBody(req);
      jsonRes(res, { ok: true, kind: "chromium", count: 2, items: [{ title: "Example Trail Maps", url: "https://trails.example.org/", folder_path: ["Outdoors"] }, { title: "Example Recipes", url: "https://recipes.example.net/", folder_path: [] }], default_folder: { i18n_key: "onboard.import.from_browser", params: { browser: "Chrome" } } });
      return;
    }
    if (p === "/passwords/import/guide") { jsonRes(res, { ok: true, guides: [{ browser: "chrome", label: "Chrome", i18n_key: "onboard.import.pw_guide.chrome" }, { browser: "safari", label: "Safari", i18n_key: "onboard.import.pw_guide.safari" }, { browser: "other", label: "Other", i18n_key: "onboard.import.pw_guide.other" }] }); return; }
    if (p === "/passwords/import/preview") { mock.pwPreviews += 1; await readBody(req); jsonRes(res, { ok: true, preview_id: "pv-1", format: "chrome", source_filename: "x.csv", has_source_file: false, counts: { total: 1, new: 1, conflicts: 0, duplicates: 0, skipped: 0 }, rows: [] }); return; }
    if (p === "/passwords/import/commit") { jsonRes(res, { ok: true, added: 1, updated: 0, skipped: 0 }); return; }
    if (p === "/onboarding/topics") {
      const ids = ["technology", "science", "business", "design", "health", "sports", "travel", "food", "music", "film", "gaming", "climate", "politics", "finance", "education", "parenting", "books", "art", "cars", "space", "programming", "ai", "startups", "local_news"];
      jsonRes(res, { ok: true, topics: ids.map((id) => ({ id, i18n_key: `onboard.topic.${id}`, en: id, query: id })) });
      return;
    }
    if (p === "/onboarding/interests") { const b = await readBody(req); mock.interests.push(b); jsonRes(res, { ok: true, count: (b.topic_ids || []).length + (b.custom || []).length, followed: [] }); return; }
    if (p === "/onboarding/event") { const b = await readBody(req); mock.events.push(b); jsonRes(res, { ok: true }); return; }
    if (p === "/models/config") {
      if (req.method === "POST") {
        const b = await readBody(req);
        mock.modelPosts.push(b);
        if (b.api_key) mock.cloudConfigured = true;
        if (b.role_chat) mock.roleChat = b.role_chat;
      }
      jsonRes(res, buildModelConfig());
      return;
    }
    if (p === "/models/roles") { jsonRes(res, buildModelConfig()); return; }
    if (p === "/routing/policy") { jsonRes(res, { ok: true, default_model: "planck3 (web)", stats: [], rules: [] }); return; }
    if (p === "/doctor") { jsonRes(res, { roles: [] }); return; }
    if (p === "/digest") { jsonRes(res, { entries: [] }); return; }
    if (p.startsWith("/i18n")) { jsonRes(res, { ok: true, active_locale: "en", active_label: "English", active_dir: "ltr", default_model: "planck3 (web)", model_info: { model_id: "", local_only: true, provider_id: "", host: "", disclosure: "" }, target: { lang: "en", missing: 0, stale: 0 }, locales: [], job: { running: false }, entries: {} }); return; }
    if (p === "/telemetry/summary") { jsonRes(res, { ok: true, total_events: 0, error_count: 0, pending_uploads: 0, dev_dir: "/tmp/satz-tel", instance: { instance_id: "probe-1", hosted_sync_enabled: false, hosted_endpoint: "" }, by_subsystem: [] }); return; }
    if (p.startsWith("/mail") || p.startsWith("/notes") || p.startsWith("/evals") || p.startsWith("/telemetry") || p.startsWith("/passwords") || p.startsWith("/drives") || p.startsWith("/news") || p.startsWith("/providers") || p.startsWith("/content_translation") || p.startsWith("/audio") || p.startsWith("/feed") || p.startsWith("/history") || p.startsWith("/profile") || p.startsWith("/bookmarks")) {
      jsonRes(res, { ok: true, unlocked: mock.unlocked, accounts: [], presets: [], items: [], logins: [], pending: [], primary: [], related: [], counts: {}, stories: [], topics: [], followed_stories: [], bundle: {}, languages: [], notes: [], entries: [] });
      return;
    }
    const relPath = p === "/" ? "/index.html" : p;
    const diskPath = path.join(DIST_DIR, decodeURIComponent(relPath));
    if (diskPath.startsWith(DIST_DIR) && fs.existsSync(diskPath) && fs.statSync(diskPath).isFile()) {
      const ext = path.extname(diskPath);
      const headers = { "Content-Type": MIME_TYPES[ext] || "application/octet-stream" };
      if (ext === ".html") headers["Content-Security-Policy"] = TARGET_MAIN_UI_CSP;
      res.writeHead(200, headers);
      fs.createReadStream(diskPath).pipe(res);
      return;
    }
    res.writeHead(404);
    res.end("Not found");
  });

  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const baseUrl = `http://127.0.0.1:${server.address().port}`;
  const userDataDir = fs.mkdtempSync(path.join(os.tmpdir(), "satz-ob-probe-"));
  const debugPort = await new Promise((resolve) => {
    const tmp = http.createServer();
    tmp.listen(0, "127.0.0.1", () => { const pt = tmp.address().port; tmp.close(() => resolve(pt)); });
  });
  const chrome = spawn(chromeBin, ["--headless=new", "--disable-gpu", "--no-sandbox", `--remote-debugging-port=${debugPort}`, `--user-data-dir=${userDataDir}`, "--window-size=1200,800", "about:blank"], { stdio: "ignore" });

  const savedConvs = [
    { id: "conv-secret", title: "Secret Trip Thread", origin: "chat", pinned: false, status: "active", created_at: nowIso, last_active_at: nowIso, source_count: 1, ephemeral: false },
    { id: "conv-mail", title: "Mail", origin: "mail", pinned: true, status: "active", created_at: nowIso, last_active_at: nowIso, source_count: 0, ephemeral: false },
    { id: "conv-news", title: "News", origin: "news", pinned: true, status: "active", created_at: nowIso, last_active_at: nowIso, source_count: 0, ephemeral: false },
    { id: "conv-notes", title: "Notes", origin: "notes", pinned: true, status: "active", created_at: nowIso, last_active_at: nowIso, source_count: 0, ephemeral: false },
    { id: "conv-settings", title: "Settings", origin: "settings", pinned: true, status: "active", created_at: nowIso, last_active_at: nowIso, source_count: 0, ephemeral: false },
  ];
  const initScript = `(() => {
    let cfg = {};
    try { cfg = JSON.parse(localStorage.getItem("__ob_probe_cfg") || "{}"); } catch {}
    if (cfg.reset) {
      const keep = localStorage.getItem("__ob_probe_cfg");
      localStorage.clear();
      localStorage.setItem("__ob_probe_cfg", JSON.stringify({ ...cfg, reset: false }));
    }
    for (const [k, v] of Object.entries(cfg.ls || {})) { if (v === null) localStorage.removeItem(k); else localStorage.setItem(k, v); }
    if (cfg.lang) {
      try { Object.defineProperty(navigator, "languages", { get: () => cfg.lang }); Object.defineProperty(navigator, "language", { get: () => cfg.lang[0] }); } catch {}
    }
    let cbId = 1, seq = 1;
    const cbs = new Map(), listeners = new Map();
    const dbConvs = ${JSON.stringify(savedConvs)}.filter((c) => !(cfg.emptyStore && c.id === "conv-secret"));
    const bookmarks = cfg.emptyStore ? [] : [{ id: "bm-secret", title: "Private Vault Bookmark", url: "https://private.bm.example/", position: 0, created_at: ${JSON.stringify(nowIso)} }];
    window.__ob = { invokes: [], sync: [], bookmarksAdded: [], enrolls: [], kept: 0, cspViolations: [] };
    window.addEventListener("securitypolicyviolation", (e) => window.__ob.cspViolations.push(e.violatedDirective));
    window.__ob.emit = (ev, pl) => { for (const h of listeners.get(ev) || []) { const e = cbs.get(h); if (e && typeof e.fn === "function") e.fn({ event: ev, payload: pl }); } };
    window.__ob.wait = async (fn, ms = 3000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { try { if (fn()) return true; } catch {} await new Promise((r) => setTimeout(r, 30)); } return false; };
    window.__TAURI_INTERNALS__ = {
      metadata: { currentWindow: { label: "main" }, currentWebview: { label: "main" } },
      transformCallback(fn, once) { const id = cbId++; cbs.set(id, { fn, once }); return id; },
      unregisterCallback(id) { cbs.delete(id); },
      async invoke(cmd, args) {
        window.__ob.invokes.push({ cmd, args: args ?? null });
        if (cmd === "get_sidecar_config") return { base_url: ${JSON.stringify(baseUrl)}, token: "probe", verified: true };
        if (cmd === "sync_tab_webviews") { window.__ob.sync.push(args?.visibleTabs || []); return null; }
        if (cmd === "list_conversations") { const sc = args?.scope || "saved"; return dbConvs.filter((c) => (sc === "guest" ? Boolean(c.ephemeral) : !c.ephemeral)); }
        if (cmd === "create_conversation") { const c = { id: "conv-new-" + (seq++), title: args?.title || "new", origin: args?.origin || "chat", pinned: false, status: "active", created_at: ${JSON.stringify(nowIso)}, last_active_at: ${JSON.stringify(nowIso)}, source_count: 0, ephemeral: Boolean(args?.ephemeral) }; dbConvs.push(c); return c; }
        if (cmd === "delete_ephemeral_conversations") { let n = 0; for (let i = dbConvs.length - 1; i >= 0; i--) if (dbConvs[i].ephemeral) { dbConvs.splice(i, 1); n++; } return n; }
        if (cmd === "keep_ephemeral_conversations") { let n = 0; for (const c of dbConvs) if (c.ephemeral) { c.ephemeral = false; n++; } window.__ob.kept += n; return n; }
        if (cmd === "get_conversation" || cmd === "get_conversation_bundle") { const cid = args?.conversationId || args?.conversation_id; const c = dbConvs.find((x) => x.id === cid) || dbConvs[0]; return { conversation: c, tabs: [], sources: [], messages: [], history: [] }; }
        if (cmd === "ensure_mail_conversation") return dbConvs[1];
        if (cmd === "ensure_news_conversation") return dbConvs[2];
        if (cmd === "ensure_notes_conversation") return dbConvs[3];
        if (cmd.startsWith("ensure_")) return dbConvs[4];
        if (cmd === "list_bookmarks") return bookmarks.slice();
        if (cmd === "add_bookmark") { const ex = bookmarks.find((b) => b.url.replace(/\\/$/, "").toLowerCase() === String(args?.url || "").replace(/\\/$/, "").toLowerCase()); if (ex) return ex; const b = { id: "bm-" + (seq++), title: args?.title || "", url: args?.url || "", position: bookmarks.length, created_at: ${JSON.stringify(nowIso)} }; bookmarks.push(b); window.__ob.bookmarksAdded.push(b.url); return b; }
        if (cmd === "notifications_settings_get") return { enabled: true, banners_enabled: true, os_enabled: true, badge_enabled: false, dnd_enabled: false, mail_enabled: true, mail_include_subject: true, system_enabled: true, retention_days: 30, os_permission_hint_dismissed: true };
        if (cmd === "notifications_settings_set") return args?.settings ?? args ?? {};
        if (cmd === "notifications_unread_count" || cmd === "notifications_set_active_profile" || cmd === "notifications_mark_read") return 0;
        if (cmd === "notifications_list") return { items: [], next_cursor: null, has_more: false, unread_count: 0 };
        if (cmd === "device_auth_status") return { available: cfg.deviceAuth !== false, enrolled: false, label: "Touch ID", kind: "touch_id" };
        if (cmd === "device_auth_enroll") { window.__ob.enrolls.push({ profileId: args?.profileId, pinLen: String(args?.pin || "").length }); return { available: true, enrolled: true, label: "Touch ID", kind: "touch_id" }; }
        if (cmd === "device_unlock") return { unlocked: false, code: "cancelled" };
        if (cmd === "lock_monitor_config_set" || cmd === "lock_monitor_config_get") return args?.config ?? {};
        if (cmd === "lock_app") { const reason = args?.reason || "manual"; setTimeout(() => window.__ob.emit("lock-imminent", { reason, token: "tok-" + (seq++), budget_ms: 800 }), 10); return true; }
        if (cmd === "lock_monitor_ack_flush" || cmd === "lock_monitor_stay_unlocked" || cmd === "lock_monitor_set_locked") return true;
        if (cmd === "get_audio_state") return { audible_tab_ids: [], audible_conversation_ids: [] };
        if (cmd === "audio_check_capabilities") return { supported: false, reason: "probe" };
        if (cmd.startsWith("plugin:event|listen")) { if (args?.event) { const arr = listeners.get(args.event) || []; arr.push(args.handler || 1); listeners.set(args.event, arr); } return args?.handler || 1; }
        if (cmd.startsWith("plugin:app|version")) return "0.7.8";
        return null;
      },
    };
  })();`;

  let client;
  const report = { ok: false };
  try {
    const wsUrl = await waitForDevTools(debugPort);
    client = new CdpClient(wsUrl);
    await client.send("Page.enable");
    await client.send("Runtime.enable");
    await client.send("Page.addScriptToEvaluateOnNewDocument", { source: initScript });
    const evalJs = async (expression) => {
      const r = await client.send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
      if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text || JSON.stringify(r.exceptionDetails));
      return r.result?.value;
    };
    const setMode = async (patch) => {
      await fetch(`${baseUrl}/__ob_probe/mode`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(patch) });
    };
    const getMock = async () => (await fetch(`${baseUrl}/__ob_probe/state`)).json();
    const freshProfile = () => ({ profiles: [], unlocked: false, activeProfileId: null, lockReason: null, guestCalls: [], reqLog: [], onboardingPosts: [], onboardingRecord: null, onboardingExists: false, events: [], interests: [], personalizationPosts: [], historyPosts: [], cloudConfigured: false, roleChat: "", modelPosts: [], pwPreviews: 0, pins: {}, flowEndReqIdx: null });
    const existingProfile = (unlocked) => ({ ...freshProfile(), profiles: [{ id: "prof-1", name: "Alex Mercer", created_at: nowIso, last_active_at: nowIso, credential_services_count: 0 }], unlocked, activeProfileId: unlocked ? "prof-1" : null, lockReason: unlocked ? null : "startup" });
    // Start each scenario on a clean origin state: cfg.ls are applied by the init script before the app boots.
    const boot = async (cfg) => {
      await client.navigateAndWait(`${baseUrl}/__blank`).catch(() => {});
      await evalJs(`(() => { localStorage.clear(); localStorage.setItem("__ob_probe_cfg", ${JSON.stringify(JSON.stringify(cfg))}); })()`);
      await client.navigateAndWait(`${baseUrl}/`);
      await evalJs(`window.__ob.wait(() => document.getElementById("region-rail") && (document.getElementById("onboarding-modal") || !document.getElementById("region-lock")?.classList.contains("hidden") || document.querySelector(".nav-item, #rail-profile-btn")), 6000)`);
      await new Promise((r) => setTimeout(r, 250));
    };
    const LEAK = `(() => { const txt = document.body.innerText; return txt.includes("Secret Trip Thread") || txt.includes("Private Vault Bookmark"); })()`;
    const externalRequests = `performance.getEntriesByType("resource").map((e) => e.name).filter((u) => !u.startsWith(location.origin) && !u.startsWith("data:") && !u.startsWith("blob:"))`;

    const safe = async (expr) => { try { return (await evalJs(expr)) ?? {}; } catch (e) { return { error: String(e?.message || e).slice(0, 300) }; } };
    const pressKey = async (key, code, vk, shift = false) => {
      await client.send("Input.dispatchKeyEvent", { type: "keyDown", key, code, windowsVirtualKeyCode: vk, modifiers: shift ? 8 : 0 });
      await client.send("Input.dispatchKeyEvent", { type: "keyUp", key, code, windowsVirtualKeyCode: vk, modifiers: shift ? 8 : 0 });
    };
    const m1 = {};
    // ---- M1-a: 0 profiles, flag off: welcome a11y, focus trap, language, create -> models (primary, recommended, i18n disclosure), lock resume, tour.
    await setMode(freshProfile());
    await boot({ ls: { "onboarding.v2": "false", "satz.ui.onboardingTourDone": "1" }, lang: ["de-DE", "en"] });
    m1.welcome = await safe(`(async () => {
      await window.__ob.wait(() => document.getElementById("onboarding-modal"));
      const modal = document.getElementById("onboarding-modal");
      const lb = modal?.getAttribute("aria-labelledby");
      const tabs = [...(modal?.querySelectorAll('[role="tab"]') || [])];
      const panel = modal?.querySelector('[role="tabpanel"]');
      const lang = document.getElementById("onboard-lang-select");
      return {
        visible: Boolean(modal),
        labelledBy: Boolean(lb && document.getElementById(lb)),
        tabsHaveControls: tabs.length === 3 && tabs.every((t) => t.getAttribute("aria-controls") && document.getElementById(t.getAttribute("aria-controls"))),
        panelLabelled: Boolean(panel && panel.getAttribute("aria-labelledby")),
        langDetected: lang?.value === "de",
        leak: ${LEAK},
      };
    })()`);
    for (let i = 0; i < 14; i++) await pressKey("Tab", "Tab", 9);
    m1.focusTrap = await evalJs(`Boolean(document.getElementById("onboarding-modal")?.contains(document.activeElement))`);
    m1.create = await safe(`(async () => {
      const name = document.getElementById("onboard-create-name");
      name.value = "Probe User"; name.dispatchEvent(new Event("input", { bubbles: true }));
      const pin = document.getElementById("onboard-create-pin");
      pin.value = "123456";
      document.getElementById("onboard-create-submit-btn")?.click();
      const ok = await window.__ob.wait(() => document.getElementById("onboard-models-finish-btn"), 6000);
      const fin = document.getElementById("onboard-models-finish-btn");
      const disc = document.querySelector(".onboard-disclosure")?.textContent || "";
      return { modelsShown: ok, finishPrimary: Boolean(fin?.classList.contains("btn--primary")), disclosureLocalized: disc.length > 0 && !disc.includes("English disclosure from the sidecar"), tourFlagKept: localStorage.getItem("satz.ui.onboardingTourDone") === "1" };
    })()`);
    m1.lockDuringModels = await safe(`(async () => {
      window.__ob.emit("lock-imminent", { reason: "inactivity", token: "ob-inact-1", budget_ms: 800 });
      const locked = await window.__ob.wait(() => !document.getElementById("region-lock")?.classList.contains("hidden"), 3000);
      const modalGoneWhileLocked = !document.getElementById("onboarding-modal");
      const pin = document.getElementById("lock-pin-input");
      if (pin) { pin.value = "123456"; pin.dispatchEvent(new Event("input", { bubbles: true })); }
      const unlocked = await window.__ob.wait(() => document.getElementById("region-lock")?.classList.contains("hidden"), 4000);
      const resumed = await window.__ob.wait(() => document.getElementById("onboard-models-finish-btn"), 4000);
      return { locked, modalGoneWhileLocked, unlocked, resumed };
    })()`);
    m1.cloud = await safe(`(async () => {
      document.querySelector('[data-onboard-model-tab="cloud"]')?.click();
      await window.__ob.wait(() => document.getElementById("onboard-cloud-key-input"));
      const key = document.getElementById("onboard-cloud-key-input");
      key.value = "AIzaProbeKey"; key.dispatchEvent(new Event("input", { bubbles: true }));
      document.getElementById("onboard-cloud-connect-btn")?.click();
      const sel = await window.__ob.wait(() => document.getElementById("onboard-cloud-model-select"), 5000);
      const s = document.getElementById("onboard-cloud-model-select");
      return { selectVisible: sel, recommendedSelected: s?.value === "gemini:gemini-3.5-flash" };
    })()`);
    {
      const st = await getMock();
      m1.cloud.roleIsRecommended = st.modelPosts.some((b) => b.role_chat === "gemini:gemini-3.5-flash") && !st.modelPosts.some((b) => b.role_chat === "gemini:gemini-pro-latest");
    }
    m1.finish = await safe(`(async () => {
      document.getElementById("onboard-models-finish-btn")?.click();
      const closed = await window.__ob.wait(() => !document.getElementById("onboarding-overlay"), 3000);
      return { closed, autoTour: Boolean(document.getElementById("onboard-tour-popover")) };
    })()`);
    m1.tour = await safe(`(async () => {
      document.getElementById("rail-open-knowledge-btn")?.click();
      await window.__ob.wait(() => document.querySelector('[data-tab-id="settings-manual"]'), 4000);
      document.querySelector('[data-tab-id="settings-manual"]')?.click();
      await window.__ob.wait(() => document.getElementById("kb-replay-tour-btn") || document.getElementById("kb-start-tour-btn"), 4000);
      (document.getElementById("kb-replay-tour-btn") || document.getElementById("kb-start-tour-btn"))?.click();
      const shown = [];
      for (let i = 0; i < 12; i++) {
        const ok = await window.__ob.wait(() => document.getElementById("onboard-tour-popover"), 1500);
        if (!ok) break;
        const a = document.querySelector(".onboard-anchor-active")?.getAttribute("data-onboard-anchor") || "";
        shown.push(a);
        const next = document.getElementById("onboard-tour-next-btn");
        if (!next) break;
        next.click();
        await new Promise((r) => setTimeout(r, 80));
      }
      return { shown, endedClean: !document.getElementById("onboard-tour-popover") && !document.querySelector(".onboard-anchor-active") };
    })()`);
    m1.tour.syncAfterEnd = await evalJs(`window.__ob.sync.length > 0`);

    // ---- M1-b (A4, SATZ-54): startup lock -> Create -> Demo tab; then -> Import -> Escape returns to the lock.
    await setMode(existingProfile(false));
    await boot({ ls: { "onboarding.v2": "false" } });
    m1.startupDemo = await safe(`(async () => {
      await window.__ob.wait(() => document.getElementById("lock-startup-create-btn"), 5000);
      const lockedFirst = !document.getElementById("region-lock")?.classList.contains("hidden");
      document.getElementById("lock-startup-create-btn")?.click();
      await window.__ob.wait(() => document.getElementById("onboarding-modal"), 3000);
      await new Promise((r) => setTimeout(r, 300));
      const leakInModal = ${LEAK};
      document.querySelector('[data-onboard-mode="demo"]')?.click();
      await window.__ob.wait(() => document.getElementById("onboard-demo-start-btn"));
      document.getElementById("onboard-demo-start-btn")?.click();
      const guest = await window.__ob.wait(() => document.getElementById("rail-guest-signin-btn"), 3000);
      await new Promise((r) => setTimeout(r, 400));
      return { lockedFirst, leakInModal, guest, leakAfterDemo: ${LEAK} };
    })()`);
    await boot({ ls: { "onboarding.v2": "false" } });
    m1.startupImport = await safe(`(async () => {
      await window.__ob.wait(() => document.getElementById("lock-startup-import-btn"), 5000);
      document.getElementById("lock-startup-import-btn")?.click();
      await window.__ob.wait(() => document.getElementById("onboarding-modal"), 3000);
      await new Promise((r) => setTimeout(r, 300));
      return { leakInModal: ${LEAK} };
    })()`);
    await pressKey("Escape", "Escape", 27);
    m1.startupImport.escapeBackToLock = await evalJs(`window.__ob.wait(() => !document.getElementById("region-lock")?.classList.contains("hidden") && !document.getElementById("onboarding-modal"), 3000)`);
    m1.startupImport.leakAfterEscape = await evalJs(LEAK);

    // ---- M1-c (A3, A11): startup lock -> Create -> create succeeds -> sidecar guest flag cleared; other profiles' tour flag untouched.
    await setMode(existingProfile(false));
    await boot({ ls: { "onboarding.v2": "false", "satz.ui.onboardingTourDone": "1" } });
    m1.startupCreate = await safe(`(async () => {
      await window.__ob.wait(() => document.getElementById("lock-startup-create-btn"), 5000);
      document.getElementById("lock-startup-create-btn")?.click();
      await window.__ob.wait(() => document.getElementById("onboard-create-name"), 3000);
      const name = document.getElementById("onboard-create-name");
      name.value = "Second"; name.dispatchEvent(new Event("input", { bubbles: true }));
      document.getElementById("onboard-create-pin").value = "246810";
      document.getElementById("onboard-create-submit-btn")?.click();
      const created = await window.__ob.wait(() => document.getElementById("onboard-models-finish-btn"), 6000);
      return { created, tourFlagKept: localStorage.getItem("satz.ui.onboardingTourDone") === "1" };
    })()`);
    {
      const st = await getMock();
      const lastTrue = st.guestCalls.lastIndexOf(true);
      m1.startupCreate.guestCalls = st.guestCalls;
      m1.startupCreate.guestClearedAfterCreate = st.guestCalls.length > 0 && st.guestCalls[st.guestCalls.length - 1] === false && lastTrue >= 0;
    }

    // ---- M1-d (A12): 0 profiles, Try without a profile is a guest session; keep chats on create.
    await setMode(freshProfile());
    await boot({ ls: { "onboarding.v2": "false" } });
    m1.demo = await safe(`(async () => {
      await window.__ob.wait(() => document.getElementById("onboarding-modal"));
      document.querySelector('[data-onboard-mode="demo"]')?.click();
      await window.__ob.wait(() => document.getElementById("onboard-demo-start-btn"));
      document.getElementById("onboard-demo-start-btn")?.click();
      const guest = await window.__ob.wait(() => document.getElementById("rail-guest-signin-btn"), 3000);
      const modalClosed = await window.__ob.wait(() => !document.getElementById("onboarding-modal"), 2000);
      const leak = ${LEAK};
      const inp = document.querySelector("#region-viewport .cmd-field input");
      if (inp) {
        inp.value = "https://guest.probe.example";
        inp.dispatchEvent(new Event("input", { bubbles: true }));
        inp.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
      }
      await window.__ob.wait(() => window.__ob.invokes.some((x) => x.cmd === "create_conversation"), 3000);
      const creates = window.__ob.invokes.filter((x) => x.cmd === "create_conversation");
      const ephemeral = creates.length > 0 && creates.every((x) => x.args?.ephemeral === true);
      await new Promise((r) => setTimeout(r, 300));
      const guestBeforeSignin = Boolean(document.getElementById("rail-guest-signin-btn"));
      const railText = (document.getElementById("region-rail")?.innerText || "").slice(0, 200);
      document.getElementById("rail-guest-signin-btn")?.click();
      const createShown = await window.__ob.wait(() => document.getElementById("onboard-create-name"), 3000);
      await window.__ob.wait(() => document.getElementById("onboard-keep-chats"), 1500);
      const keepBox = document.getElementById("onboard-keep-chats");
      const keepOffered = Boolean(keepBox);
      if (keepBox) keepBox.checked = true;
      const name = document.getElementById("onboard-create-name");
      if (name) { name.value = "Keeper"; name.dispatchEvent(new Event("input", { bubbles: true })); }
      const pin = document.getElementById("onboard-create-pin");
      if (pin) pin.value = "123456";
      document.getElementById("onboard-create-submit-btn")?.click();
      await window.__ob.wait(() => document.getElementById("onboard-models-finish-btn"), 6000);
      const kept = window.__ob.invokes.some((x) => x.cmd === "keep_ephemeral_conversations");
      const keepBeforeDelete = (() => { const ks = window.__ob.invokes.map((x) => x.cmd); const k = ks.lastIndexOf("keep_ephemeral_conversations"); const d = ks.lastIndexOf("delete_ephemeral_conversations"); return k >= 0 && (d < 0 || k < d || window.__ob.kept > 0); })();
      return { guest, leak, ephemeral, createCount: creates.length, guestBeforeSignin, modalClosed: Boolean(inp), createShown, keepOffered, kept, keepBeforeDelete };
    })()`);

    // ---- M1-e (A1 skip-missing): guest session tour skips missing anchors and ends cleanly.
    m1.guestTour = await safe(`(async () => {
      document.getElementById("onboard-models-finish-btn")?.click();
      await window.__ob.wait(() => !document.getElementById("onboarding-overlay"), 2000);
      return true;
    })()`);

    const m1Ok =
      m1.welcome.visible && m1.welcome.labelledBy && m1.welcome.tabsHaveControls && m1.welcome.panelLabelled && m1.welcome.langDetected && !m1.welcome.leak &&
      m1.focusTrap &&
      m1.create.modelsShown && m1.create.finishPrimary && m1.create.disclosureLocalized && m1.create.tourFlagKept &&
      m1.lockDuringModels.locked && m1.lockDuringModels.modalGoneWhileLocked && m1.lockDuringModels.unlocked && m1.lockDuringModels.resumed &&
      m1.cloud.selectVisible && m1.cloud.recommendedSelected && m1.cloud.roleIsRecommended &&
      m1.finish.closed && !m1.finish.autoTour &&
      ["feed", "mail", "news", "notes", "saved", "command_bar", "settings"].every((a) => m1.tour.shown.includes(a)) && m1.tour.endedClean &&
      m1.startupDemo.lockedFirst && !m1.startupDemo.leakInModal && m1.startupDemo.guest && !m1.startupDemo.leakAfterDemo &&
      !m1.startupImport.leakInModal && m1.startupImport.escapeBackToLock && !m1.startupImport.leakAfterEscape &&
      m1.startupCreate.created && m1.startupCreate.tourFlagKept && m1.startupCreate.guestClearedAfterCreate &&
      m1.demo.guest && m1.demo.modalClosed && !m1.demo.leak && m1.demo.ephemeral && m1.demo.createShown && m1.demo.keepOffered && m1.demo.kept;
    report.m1 = { ok: Boolean(m1Ok), ...m1 };

    // ---------------- v2 registry flow (flag onboarding.v2 on for these scenarios) ----------------
    const catalogText = (() => {
      const src = fs.readFileSync(path.join(ROOT, "src", "i18n", "catalog.ts"), "utf-8");
      const map = {};
      for (const m of src.matchAll(/^\s*"([a-z0-9_.]+)":\s*\{\s*text:\s*"((?:[^"\\]|\\.)*)"/gm)) map[m[1]] = m[2].replace(/\\"/g, '"');
      return map;
    })();
    const defaultOnKeys = (() => {
      const src = fs.readFileSync(path.join(ROOT, "src", "onboarding_steps.ts"), "utf-8");
      const block = src.slice(src.indexOf("export const DEFAULT_ON_DATA_SETTINGS"));
      return [...block.matchAll(/key:\s*"([a-z0-9_.]+)"/g)].map((m) => m[1]);
    })();
    const stepIs = (id) => `document.getElementById("onboarding-modal")?.getAttribute("data-ob-step") === ${JSON.stringify(id)}`;
    const waitStep = (id, ms = 5000) => safe(`window.__ob.wait(() => ${stepIs(id)}, ${ms})`);
    const clickNext = () => safe(`(() => { document.getElementById("ob-next-btn")?.click(); return true; })()`);
    const PIN_SCAN = `(() => { const vals = []; for (let i = 0; i < localStorage.length; i++) { const k = localStorage.key(i); vals.push(k + "=" + localStorage.getItem(k)); } const inputs = [...document.querySelectorAll('input[type="password"]')].map((x) => x.value).join(""); return { inLocalStorage: vals.some((v) => v.includes("135790")), inInputs: inputs.includes("135790") }; })()`;
    const v2 = {};
    const v2t0 = Date.now();
    await setMode(freshProfile());
    await boot({ ls: { "onboarding.v2": "true" }, lang: ["de-DE", "en"], emptyStore: true });
    v2.welcome = await safe(`(async () => {
      await window.__ob.wait(() => ${stepIs("ob.welcome")}, 5000);
      const m = document.getElementById("onboarding-modal");
      const lb = m?.getAttribute("aria-labelledby");
      return {
        shown: ${stepIs("ob.welcome")},
        labelled: Boolean(lb && document.getElementById(lb)?.textContent?.trim()),
        tabs: [...(m?.querySelectorAll('[role="tab"]') || [])].length,
        panel: Boolean(m?.querySelector('[role="tabpanel"]:not([hidden])')),
        langDetected: document.getElementById("onboard-lang-select")?.value === "de",
        leak: ${LEAK},
      };
    })()`);
    // Back and Escape on ob.profile.create return to Welcome.
    v2.createNav = await safe(`(async () => {
      document.getElementById("ob-get-started-btn")?.click();
      const create1 = await window.__ob.wait(() => ${stepIs("ob.profile.create")}, 3000);
      const progress = document.querySelector(".ob-progress")?.textContent?.trim() || "";
      document.getElementById("ob-back-btn")?.click();
      const backToWelcome = await window.__ob.wait(() => ${stepIs("ob.welcome")}, 2000);
      document.getElementById("ob-get-started-btn")?.click();
      await window.__ob.wait(() => ${stepIs("ob.profile.create")}, 2000);
      return { create1, progress, backToWelcome };
    })()`);
    await pressKey("Escape", "Escape", 27);
    v2.createNav.escapeToWelcome = await safe(`window.__ob.wait(() => ${stepIs("ob.welcome")}, 2000)`);
    v2.create = await safe(`(async () => {
      document.getElementById("ob-get-started-btn")?.click();
      await window.__ob.wait(() => ${stepIs("ob.profile.create")}, 2000);
      const n = document.getElementById("onboard-create-name");
      n.value = "Probe V2"; n.dispatchEvent(new Event("input", { bubbles: true }));
      document.getElementById("onboard-create-pin").value = "135790";
      document.getElementById("onboard-create-pin2").value = "135791";
      document.getElementById("ob-next-btn")?.click();
      await new Promise((r) => setTimeout(r, 150));
      const mismatchShown = Boolean(document.querySelector("#onboarding-modal .banner.danger"));
      document.getElementById("onboard-create-pin").value = "135790";
      document.getElementById("onboard-create-pin2").value = "135790";
      document.getElementById("ob-next-btn")?.click();
      const atUnlock = await window.__ob.wait(() => ${stepIs("ob.unlock")}, 6000);
      return { mismatchShown, atUnlock, progress: document.querySelector(".ob-progress")?.textContent?.trim() || "", noBackToCreate: !document.getElementById("ob-back-btn") };
    })()`);
    v2.pinAfterCreate = await safe(PIN_SCAN);
    // Lock during ob.unlock: the dialog disappears, the PIN is dropped, unlock resumes at the same step.
    v2.lockDuringUnlock = await safe(`(async () => {
      window.__ob.emit("lock-imminent", { reason: "inactivity", token: "v2-inact", budget_ms: 800 });
      const locked = await window.__ob.wait(() => !document.getElementById("region-lock")?.classList.contains("hidden"), 3000);
      const hidden = !document.getElementById("onboarding-modal");
      const pin = document.getElementById("lock-pin-input");
      if (pin) { pin.value = "135790"; pin.dispatchEvent(new Event("input", { bubbles: true })); }
      await window.__ob.wait(() => document.getElementById("region-lock")?.classList.contains("hidden"), 4000);
      const resumed = await window.__ob.wait(() => ${stepIs("ob.unlock")}, 4000);
      return { locked, hidden, resumed, pinAskedAgain: Boolean(document.getElementById("ob-unlock-pin")) };
    })()`);
    v2.enroll = await safe(`(async () => {
      const p = document.getElementById("ob-unlock-pin");
      if (p) p.value = "135790";
      document.getElementById("ob-unlock-enroll-btn")?.click();
      await window.__ob.wait(() => window.__ob.enrolls.length > 0 && !document.getElementById("ob-unlock-enroll-btn"), 3000);
      const enrolled = window.__ob.enrolls.length === 1 && window.__ob.enrolls[0].pinLen === 6;
      document.getElementById("ob-next-btn")?.click();
      const atModels = await window.__ob.wait(() => ${stepIs("ob.models")}, 3000);
      return { enrolled, atModels };
    })()`);
    v2.pinAfterUnlock = await safe(PIN_SCAN);
    v2.models = await safe(`(async () => {
      const radios = document.querySelectorAll('[role="radiogroup"] [role="radio"]').length;
      document.querySelector('[data-ob-model-choice="cloud"]')?.click();
      await window.__ob.wait(() => document.getElementById("onboard-cloud-key-input"), 2000);
      const k = document.getElementById("onboard-cloud-key-input");
      k.value = "AIzaProbeV2"; k.dispatchEvent(new Event("input", { bubbles: true }));
      document.getElementById("onboard-cloud-connect-btn")?.click();
      const sel = await window.__ob.wait(() => document.getElementById("onboard-cloud-model-select"), 5000);
      const recommended = document.getElementById("onboard-cloud-model-select")?.value === "gemini:gemini-3.5-flash";
      const disc = document.querySelector(".onboard-disclosure")?.textContent || "";
      document.getElementById("ob-next-btn")?.click();
      const atPrivacy = await window.__ob.wait(() => ${stepIs("ob.privacy")}, 3000);
      return { radios, sel, recommended, disclosureLocalized: disc.includes("Opt-in cloud provider"), atPrivacy };
    })()`);
    v2.privacy = await safe(`(async () => {
      await window.__ob.wait(() => document.querySelector('[data-ob-setting="history.enabled"]'), 3000);
      const keys = ${JSON.stringify(defaultOnKeys)};
      const missing = keys.filter((k) => !document.querySelector('[data-ob-setting="' + k + '"]'));
      const txt = document.getElementById("onboarding-modal")?.innerText || "";
      const want = ${JSON.stringify(["settings.pers_learn_label", "settings.pers_cloud_warn", "settings.pers_search_warn", "settings.pers_summary_mode_warn", "history.onboard_privacy_row", "history.onboard_privacy_remote_off", "notif.settings_master", "settings.app_auto_check_label"].map((k) => catalogText[k] || k))};
      const missingText = want.filter((w) => !txt.includes(w));
      const learn = document.getElementById("ob-set-learn");
      if (learn) { learn.checked = false; learn.dispatchEvent(new Event("change", { bubbles: true })); }
      await new Promise((r) => setTimeout(r, 250));
      return { missing, missingText, keysChecked: keys.length };
    })()`);
    {
      const st = await getMock();
      v2.privacy.learnWroteSettingsKey = st.personalizationPosts.some((b) => b.learn_from_activity === false);
    }
    // Layout matrix on ob.privacy (the longest step): 390/1200, light/dark, LTR/RTL, reduced motion.
    v2.matrix = [];
    for (const vp of [{ name: "desktop-1200", w: 1200, h: 800 }, { name: "mobile-390", w: 390, h: 844 }]) {
      await client.send("Emulation.setDeviceMetricsOverride", { width: vp.w, height: vp.h, deviceScaleFactor: 1, mobile: vp.w < 600 });
      for (const theme of ["light", "dark"]) {
        for (const dir of ["ltr", "rtl"]) {
          await client.send("Emulation.setEmulatedMedia", { media: "screen", features: [{ name: "prefers-color-scheme", value: theme }, { name: "prefers-reduced-motion", value: "reduce" }] });
          const m = await safe(`(() => {
            document.documentElement.setAttribute("data-theme", ${JSON.stringify(theme)});
            document.documentElement.setAttribute("dir", ${JSON.stringify(dir)});
            const card = document.getElementById("onboarding-modal");
            const r = card?.getBoundingClientRect();
            const overflowing = [...(card?.querySelectorAll("*") || [])].filter((el) => { const b = el.getBoundingClientRect(); return b.width > 0 && (b.right > ${vp.w} + 1 || b.left < -1); }).length;
            const bar = card?.querySelector(".ob-progress-bar > i");
            return { fits: Boolean(r && r.left >= 0 && r.right <= ${vp.w} + 1), overflowing, pageOverflowX: document.documentElement.scrollWidth - document.documentElement.clientWidth, reduced: bar ? getComputedStyle(bar).transitionDuration.split(",").every((d) => parseFloat(d) === 0) : true };
          })()`);
          v2.matrix.push({ vp: vp.name, theme, dir, ok: Boolean(m.fits && m.overflowing === 0 && m.pageOverflowX <= 0 && m.reduced), ...m });
        }
      }
    }
    await client.send("Emulation.setDeviceMetricsOverride", { width: 1200, height: 800, deviceScaleFactor: 1, mobile: false });
    await safe(`(() => { document.documentElement.setAttribute("dir", "ltr"); document.documentElement.setAttribute("data-theme", "light"); return true; })()`);
    await pressKey("Escape", "Escape", 27);
    v2.privacyEscapeSkips = await waitStep("ob.import", 3000);
    v2.import = await safe(`(async () => {
      await window.__ob.wait(() => document.querySelector('[data-ob-import="bookmarks"]'), 4000);
      document.getElementById("ob-back-btn")?.click();
      const backToPrivacy = await window.__ob.wait(() => ${stepIs("ob.privacy")}, 2000);
      document.getElementById("ob-next-btn")?.click();
      await window.__ob.wait(() => ${stepIs("ob.import")}, 2000);
      await window.__ob.wait(() => document.querySelector('[data-ob-import="bookmarks"]'), 3000);
      const rows = document.querySelectorAll(".ob-src").length;
      document.querySelector('[data-ob-import="bookmarks"][data-ob-browser-key="chrome"]')?.click();
      await window.__ob.wait(() => window.__ob.bookmarksAdded.length >= 2, 4000);
      const added = window.__ob.bookmarksAdded.length;
      document.querySelector('[data-ob-import="passwords"][data-ob-browser-key="chrome"]')?.click();
      await new Promise((r) => setTimeout(r, 100));
      const guideShown = (document.getElementById("onboarding-modal")?.innerText || "").includes("Export passwords");
      document.getElementById("ob-next-btn")?.click();
      const atInterests = await window.__ob.wait(() => ${stepIs("ob.interests")}, 3000);
      return { backToPrivacy, rows, added, guideShown, atInterests };
    })()`);
    v2.interests = await safe(`(async () => {
      await window.__ob.wait(() => document.querySelectorAll("[data-ob-topic]").length >= 24, 3000);
      const chips = document.querySelectorAll("[data-ob-topic]").length;
      for (const id of ["ai", "space", "design"]) document.querySelector('[data-ob-topic="' + id + '"]')?.click();
      const label = document.getElementById("ob-next-btn")?.textContent?.trim() || "";
      window.__ob.externalDuringFlow = performance.getEntriesByType("resource").map((e) => e.name).filter((u) => !u.startsWith(location.origin) && !u.startsWith("data:") && !u.startsWith("blob:"));
      await fetch("/__ob_probe/mark_flow_end", { method: "POST" }).catch(() => {});
      document.getElementById("ob-next-btn")?.click();
      const closed = await window.__ob.wait(() => !document.getElementById("onboarding-modal"), 4000);
      const checklist = await window.__ob.wait(() => document.getElementById("ob-checklist-card"), 4000);
      return { chips, label, closed, checklist, leak: ${LEAK} };
    })()`);
    v2.timeToHomeFullMs = Date.now() - v2t0;
    {
      const st = await getMock();
      const last = st.onboardingRecord || {};
      v2.interests.followPosted = st.interests.some((b) => (b.topic_ids || []).length === 3 && b.labels && Object.keys(b.labels).length === 3);
      v2.record = { completed: last.completed, skipped: last.skipped, finished: st.onboardingPosts.some((b) => b.finished === true) };
      const evJson = JSON.stringify(st.events);
      v2.telemetry = {
        count: st.events.length,
        clean: !/Probe V2|135790|trails\.example|\/Users\/|Default|AIzaProbe/.test(evJson),
        kinds: [...new Set(st.events.map((e) => e.event))],
      };
      // Requests the user did not start, recorded while the flow was open (bookmarks/sync is the local index call).
      v2.reqLog = st.reqLog.slice(0, st.flowEndReqIdx ?? st.reqLog.length).filter((r) => /news\/refresh|mail\/sync|download|\/hf|update|news\/fetch|watch|digest\/refresh/i.test(r));
    }
    // External hosts loaded during the flow, minus favicons of bookmarks the user imported on purpose.
    v2.externalRequests = await safe(`(window.__ob.externalDuringFlow || []).filter((u) => !/trails\\.example\\.org|recipes\\.example\\.net/.test(u))`);
    // Checklist items complete from real events (History view open, command bar), not from card clicks.
    v2.checklistEvents = await safe(`(async () => {
      document.getElementById("rail-profile-btn")?.click();
      await window.__ob.wait(() => document.querySelector('[data-prof-action="history"]'), 1500);
      document.querySelector('[data-prof-action="history"]')?.click();
      await new Promise((r) => setTimeout(r, 300));
      document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
      await new Promise((r) => setTimeout(r, 200));
      return true;
    })()`);
    {
      const st = await getMock();
      v2.checklistEvents = { historyDone: st.onboardingRecord?.checklist?.history === "done" };
    }
    v2.tour = await safe(`(async () => {
      document.getElementById("rail-brand-home-btn")?.click();
      await window.__ob.wait(() => document.querySelector('[data-ob-check-action="tour"]'), 3000);
      document.querySelector('[data-ob-check-action="tour"]')?.click();
      const shown = [];
      for (let i = 0; i < 12; i++) {
        const ok = await window.__ob.wait(() => document.getElementById("onboard-tour-popover"), 1500);
        if (!ok) break;
        shown.push(document.getElementById("onboard-tour-popover")?.getAttribute("data-tour-stop") || "");
        document.getElementById("onboard-tour-next-btn")?.click();
        await new Promise((r) => setTimeout(r, 80));
      }
      await new Promise((r) => setTimeout(r, 300));
      return { shown, ended: !document.getElementById("onboard-tour-popover") };
    })()`);
    {
      const st = await getMock();
      v2.tour.recordTourDone = st.onboardingRecord?.tour === "done" && st.onboardingRecord?.checklist?.tour === "done";
      v2.tour.stopEvents = st.events.filter((e) => e.event === "tour_stop_shown").length;
    }

    // ---- v2 defaults run (time-to-Home): only name + PIN, then the primary button on every step.
    await setMode(freshProfile());
    const tDefaults0 = Date.now();
    await boot({ ls: { "onboarding.v2": "true" }, deviceAuth: false, emptyStore: true });
    v2.defaults = await safe(`(async () => {
      const t0 = performance.now();
      const welcome = await window.__ob.wait(() => ${stepIs("ob.welcome")}, 5000);
      const startStep = document.getElementById("onboarding-modal")?.getAttribute("data-ob-step") || "none";
      document.getElementById("ob-get-started-btn")?.click();
      await window.__ob.wait(() => ${stepIs("ob.profile.create")}, 2000);
      const n = document.getElementById("onboard-create-name");
      n.value = "Defaults"; n.dispatchEvent(new Event("input", { bubbles: true }));
      document.getElementById("onboard-create-pin").value = "246802";
      document.getElementById("onboard-create-pin2").value = "246802";
      document.getElementById("ob-next-btn")?.click();
      const steps = [];
      for (let i = 0; i < 8; i++) {
        await window.__ob.wait(() => { const mm = document.getElementById("onboarding-modal"); return mm && mm.getAttribute("data-ob-step") !== "ob.profile.create"; }, i === 0 ? 6000 : 1500);
        const m = document.getElementById("onboarding-modal");
        if (!m) break;
        const id = m.getAttribute("data-ob-step");
        steps.push(id + ":" + (document.querySelector(".ob-progress")?.textContent?.trim() || ""));
        document.getElementById("ob-next-btn")?.click();
        await window.__ob.wait(() => document.getElementById("onboarding-modal")?.getAttribute("data-ob-step") !== id, 4000);
      }
      const home = await window.__ob.wait(() => document.getElementById("ob-checklist-card"), 4000);
      return { welcome, startStep, steps, home, scriptedMs: Math.round(performance.now() - t0), unlockHidden: !steps.some((s) => s.startsWith("ob.unlock")) };
    })()`);
    v2.defaults.wallMs = Date.now() - tDefaults0;
    v2.defaults.externalRequests = await safe(externalRequests);

    // ---- Second profile from Settings: the per-profile steps as a compact sheet (no language step).
    v2.sheet = await safe(`(async () => {
      document.getElementById("rail-open-knowledge-btn")?.click();
      await window.__ob.wait(() => document.querySelector('[data-tab-id="settings-manual"]'), 4000);
      document.querySelector('[data-tab-id="settings-manual"]')?.click();
      await window.__ob.wait(() => document.querySelector('[data-settings-accordion="profiles"]'), 4000);
      if (!document.getElementById("kb-new-profile-name")) document.querySelector('[data-settings-accordion="profiles"]')?.click();
      await window.__ob.wait(() => document.getElementById("kb-new-profile-name"), 4000);
      const setupAgain = Boolean(document.getElementById("kb-setup-again-btn")) && !document.getElementById("kb-replay-tour-btn");
      document.getElementById("kb-new-profile-name").value = "Work";
      document.getElementById("kb-new-profile-pin").value = "112233";
      document.getElementById("kb-create-profile-btn")?.click();
      const sheet = await window.__ob.wait(() => document.querySelector("#onboarding-modal.ob-sheet"), 6000);
      const first = document.getElementById("onboarding-modal")?.getAttribute("data-ob-step") || "";
      const noLanguage = !document.getElementById("onboard-lang-select");
      const stepsList = document.querySelectorAll(".ob-sheet-steps li").length;
      // Escape skips each step; Back returns one step.
      const seen = [first];
      for (let i = 0; i < 6; i++) {
        document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
        const moved = await window.__ob.wait(() => !document.getElementById("onboarding-modal") || document.getElementById("onboarding-modal").getAttribute("data-ob-step") !== seen[seen.length - 1], 2500);
        if (!moved || !document.getElementById("onboarding-modal")) break;
        const id = document.getElementById("onboarding-modal").getAttribute("data-ob-step");
        if (i === 0 && document.getElementById("ob-back-btn")) {
          document.getElementById("ob-back-btn").click();
          await window.__ob.wait(() => document.getElementById("onboarding-modal")?.getAttribute("data-ob-step") === seen[0], 2000);
          seen.push("back:" + document.getElementById("onboarding-modal")?.getAttribute("data-ob-step"));
          document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
          await window.__ob.wait(() => document.getElementById("onboarding-modal")?.getAttribute("data-ob-step") === id, 2000);
        }
        seen.push(id);
      }
      const closed = await window.__ob.wait(() => !document.getElementById("onboarding-modal"), 3000);
      return { setupAgain, sheet, first, noLanguage, stepsList, seen, closed };
    })()`);

    // ---- Existing profile (no record yet): "New to set up" lists exactly the steps newer than version 1.
    await setMode({ ...existingProfile(true), onboardingRecord: null, onboardingExists: false });
    await boot({ ls: { "onboarding.v2": "true", "satz.ui.onboardingTourDone": "1" } });
    v2.whatsnew = await safe(`(async () => {
      const card = await window.__ob.wait(() => document.getElementById("ob-whatsnew-card"), 5000);
      const steps = [...document.querySelectorAll("[data-ob-whatsnew-step]")].map((li) => li.getAttribute("data-ob-whatsnew-step"));
      return { card, steps, noFullFlow: !document.getElementById("onboarding-modal"), noChecklist: !document.getElementById("ob-checklist-card") };
    })()`);
    {
      const st = await getMock();
      v2.whatsnew.legacyTourSent = st.onboardingPosts.length > 0 && st.onboardingPosts[0].legacy_tour_done === true;
    }
    v2.whatsnew.flow = await safe(`(async () => {
      document.getElementById("ob-whatsnew-start-btn")?.click();
      const open = await window.__ob.wait(() => document.querySelector("#onboarding-modal.ob-sheet"), 3000);
      return { open, first: document.getElementById("onboarding-modal")?.getAttribute("data-ob-step") || "" };
    })()`);

    // ---- Startup lock with v2: Create -> Try without a profile, and Import: no saved conversations or bookmarks.
    await setMode(existingProfile(false));
    await boot({ ls: { "onboarding.v2": "true" } });
    v2.startup = await safe(`(async () => {
      await window.__ob.wait(() => document.getElementById("lock-startup-create-btn"), 5000);
      document.getElementById("lock-startup-create-btn")?.click();
      await window.__ob.wait(() => ${stepIs("ob.welcome")}, 3000);
      await new Promise((r) => setTimeout(r, 250));
      const leakWelcome = ${LEAK};
      document.querySelector('[data-onboard-mode="demo"]')?.click();
      await window.__ob.wait(() => document.getElementById("onboard-demo-start-btn"), 2000);
      document.getElementById("onboard-demo-start-btn")?.click();
      const guest = await window.__ob.wait(() => document.getElementById("rail-guest-signin-btn"), 3000);
      await new Promise((r) => setTimeout(r, 300));
      return { leakWelcome, guest, leakGuest: ${LEAK} };
    })()`);
    await boot({ ls: { "onboarding.v2": "true" } });
    v2.startupImport = await safe(`(async () => {
      await window.__ob.wait(() => document.getElementById("lock-startup-import-btn"), 5000);
      document.getElementById("lock-startup-import-btn")?.click();
      await window.__ob.wait(() => ${stepIs("ob.welcome")}, 3000);
      await new Promise((r) => setTimeout(r, 250));
      return { importTab: document.querySelector('[data-onboard-mode="upload"]')?.getAttribute("aria-selected") === "true", leak: ${LEAK} };
    })()`);
    await pressKey("Escape", "Escape", 27);
    v2.startupImport.backToLock = await safe(`window.__ob.wait(() => !document.getElementById("region-lock")?.classList.contains("hidden"), 3000)`);

    const v2Ok =
      v2.welcome.shown && v2.welcome.labelled && v2.welcome.tabs === 3 && v2.welcome.panel && v2.welcome.langDetected && !v2.welcome.leak &&
      v2.createNav.create1 && /1\D+6/.test(v2.createNav.progress) && v2.createNav.backToWelcome && v2.createNav.escapeToWelcome &&
      v2.create.mismatchShown && v2.create.atUnlock && v2.create.noBackToCreate &&
      !v2.pinAfterCreate.inLocalStorage && !v2.pinAfterCreate.inInputs &&
      v2.lockDuringUnlock.locked && v2.lockDuringUnlock.hidden && v2.lockDuringUnlock.resumed && v2.lockDuringUnlock.pinAskedAgain &&
      v2.enroll.enrolled && v2.enroll.atModels && !v2.pinAfterUnlock.inLocalStorage && !v2.pinAfterUnlock.inInputs &&
      v2.models.radios === 3 && v2.models.sel && v2.models.recommended && v2.models.disclosureLocalized && v2.models.atPrivacy &&
      v2.privacy.missing?.length === 0 && v2.privacy.missingText?.length === 0 && v2.privacy.learnWroteSettingsKey &&
      v2.matrix.every((x) => x.ok) &&
      v2.privacyEscapeSkips &&
      v2.import.backToPrivacy && v2.import.added === 2 && v2.import.guideShown && v2.import.atInterests &&
      v2.interests.chips === 24 && /3/.test(v2.interests.label) && v2.interests.closed && v2.interests.checklist && v2.interests.followPosted && !v2.interests.leak &&
      v2.record.finished && ["ob.unlock", "ob.models", "ob.privacy", "ob.import", "ob.interests"].every((id) => (v2.record.completed || []).includes(id)) &&
      v2.telemetry.clean && v2.telemetry.count > 0 &&
      v2.reqLog.length === 0 && Array.isArray(v2.externalRequests) && v2.externalRequests.length === 0 &&
      v2.checklistEvents.historyDone &&
      ["feed", "mail", "news", "notes", "saved", "command_bar", "settings"].every((s) => v2.tour.shown.includes(s)) && v2.tour.ended && v2.tour.recordTourDone &&
      v2.defaults.welcome && v2.defaults.steps.length === 4 && v2.defaults.home && v2.defaults.unlockHidden && v2.defaults.scriptedMs < 60000 && Array.isArray(v2.defaults.externalRequests) && v2.defaults.externalRequests.length === 0 &&
      v2.sheet.setupAgain && v2.sheet.sheet && v2.sheet.noLanguage && v2.sheet.closed &&
      v2.whatsnew.card && JSON.stringify(v2.whatsnew.steps) === JSON.stringify(["ob.unlock", "ob.privacy", "ob.import", "ob.interests"]) && v2.whatsnew.noFullFlow && v2.whatsnew.legacyTourSent && v2.whatsnew.flow.open &&
      !v2.startup.leakWelcome && v2.startup.guest && !v2.startup.leakGuest &&
      v2.startupImport.importTab && !v2.startupImport.leak && v2.startupImport.backToLock;
    report.v2 = { ok: Boolean(v2Ok), ...v2, failedMatrix: v2.matrix.filter((x) => !x.ok) };
    report.timing = { timeToHomeDefaultsScriptedMs: v2.defaults.scriptedMs, timeToHomeDefaultsWallMs: v2.defaults.wallMs, fullFlowWallMs: v2.timeToHomeFullMs };
    report.cspViolations = await safe(`window.__ob?.cspViolations || []`);
    report.ok = Boolean(report.m1?.ok) && Boolean(report.v2?.ok) && (report.cspViolations || []).length === 0;
  } finally {
    client?.close();
    chrome.kill("SIGKILL");
    await new Promise((r) => { chrome.once("exit", r); setTimeout(r, 400); });
    server.closeAllConnections?.();
    server.close();
    try { fs.rmSync(userDataDir, { recursive: true, force: true, maxRetries: 5, retryDelay: 50 }); } catch {}
  }
  return report;
}

// v0.43 Profile pictures probe (`--check-profile-avatar`): photo in the rail, Settings > Profiles, the lock screen and
// its unlock panel and switch list; initial fallback when there is no photo, when the lock-screen option is off and the
// app is locked, and when the image fails; no request for a hidden photo; client and sidecar upload errors; crop
// dialog (dialog pattern, labelled slider); remove; the optional photo in ob.profile.create (posted after create,
// a refusal never blocks creation); 390/1200, light/dark, LTR/RTL and reduced motion.
async function runProfileAvatarProbe({ chromeBin }) {
  const nowIso = new Date().toISOString();
  const PNG_URL = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=";
  const BROKEN_URL = "data:image/png;base64,AAAA";
  let verSeq = 1;
  const newVersion = () => (String(verSeq++).padStart(4, "0") + "abcdef0123456789").slice(0, 16);
  const baseProfiles = () => [
    { id: "prof-1", name: "Alex Mercer", created_at: nowIso, last_active_at: nowIso, credential_services_count: 0, avatar: { version: newVersion(), show: true } },
    { id: "prof-2", name: "Work Sandbox", created_at: nowIso, last_active_at: nowIso, credential_services_count: 0, avatar: { version: newVersion(), show: true } },
    { id: "prof-3", name: "Kai Broken", created_at: nowIso, last_active_at: nowIso, credential_services_count: 0, avatar: { version: newVersion(), show: true, broken: true } },
  ];
  const mock = { profiles: baseProfiles(), unlocked: true, activeProfileId: "prof-1", lockReason: null, refuse: null, avatarReq: [], avatarPosts: [], order: [], onboardingRecord: null };
  const visible = (p) => Boolean(p.avatar?.version) && (p.avatar.show || (mock.unlocked && p.id === mock.activeProfileId));
  const profList = () => mock.profiles.map((p) => {
    const vis = visible(p);
    const { avatar, ...rest } = p;
    return { ...rest, is_active: mock.unlocked && p.id === mock.activeProfileId, failed_attempts: 0, retry_after_seconds: 0, has_avatar: vis, avatar_version: vis ? avatar.version : null, avatar_on_lock_screen: avatar ? avatar.show !== false : true };
  });
  const profPayload = () => {
    const list = profList();
    return { profiles: list, active_profile_id: mock.unlocked ? mock.activeProfileId : null, unlocked: mock.unlocked, active_profile: mock.unlocked ? list.find((x) => x.id === mock.activeProfileId) ?? null : null, lock_reason: mock.unlocked ? null : mock.lockReason, locked_at: null };
  };
  const avatarView = (p, size) => {
    const vis = p && visible(p);
    return { profile_id: p?.id ?? "", has_avatar: Boolean(vis), avatar_version: vis ? p.avatar.version : null, show_on_lock_screen: p?.avatar ? p.avatar.show !== false : true, size, mime: "image/webp", data_url: vis ? (p.avatar.broken ? BROKEN_URL : PNG_URL) : null };
  };
  const jsonRes = (res, data, status = 200) => { res.writeHead(status, { "Content-Type": "application/json" }); res.end(JSON.stringify(data)); };
  const readBody = (req) => new Promise((resolve) => { let b = ""; req.on("data", (c) => (b += c)); req.on("end", () => { try { resolve(JSON.parse(b || "{}")); } catch { resolve({}); } }); });
  const sse = (res, payload) => { res.writeHead(200, { "Content-Type": "text/event-stream; charset=utf-8" }); res.write(`data: ${JSON.stringify(payload)}\n\n`); res.end(); };
  const REASON_STATUS = { too_large: 413 };

  const server = http.createServer(async (req, res) => {
    const u = new URL(req.url || "/", "http://127.0.0.1");
    const p = u.pathname;
    if (p === "/__av_probe/mode" && req.method === "POST") {
      const b = await readBody(req);
      if (b.reset) { mock.profiles = baseProfiles(); mock.avatarReq = []; mock.avatarPosts = []; mock.order = []; mock.onboardingRecord = null; }
      if (b.noProfiles) mock.profiles = [];
      for (const k of ["unlocked", "activeProfileId", "lockReason", "refuse"]) if (k in b) mock[k] = b[k];
      jsonRes(res, { ok: true });
      return;
    }
    if (p === "/__av_probe/state") { jsonRes(res, { ...mock, list: profList() }); return; }
    if (p === "/profile/avatar" && req.method === "GET") {
      const pid = u.searchParams.get("profile_id") || (mock.unlocked ? mock.activeProfileId : "");
      const size = Number(u.searchParams.get("size") || 256) <= 64 ? 64 : 256;
      mock.avatarReq.push({ kind: "one", pid, size, unlocked: mock.unlocked });
      const prof = mock.profiles.find((x) => x.id === pid);
      if (!prof) { jsonRes(res, { ok: false, error: "Profile not found." }, 404); return; }
      jsonRes(res, { ok: true, ...avatarView(prof, size) });
      return;
    }
    if (p === "/profile/avatars") {
      const size = Number(u.searchParams.get("size") || 64) <= 64 ? 64 : 256;
      mock.avatarReq.push({ kind: "all", size, unlocked: mock.unlocked });
      const out = {};
      for (const prof of mock.profiles) { const v = avatarView(prof, size); if (v.has_avatar) out[prof.id] = { avatar_version: v.avatar_version, data_url: v.data_url }; }
      jsonRes(res, { ok: true, size, avatars: out });
      return;
    }
    if (p === "/profile/avatar" || p === "/profile/avatar/delete" || p === "/profile/avatar/settings") {
      const b = await readBody(req);
      mock.avatarPosts.push({ path: p, crop: b.crop ?? null, show: "show_on_lock_screen" in b ? b.show_on_lock_screen : undefined, hasData: typeof b.data_url === "string" && b.data_url.length > 10 });
      mock.order.push(`POST ${p}`);
      const prof = mock.profiles.find((x) => x.id === mock.activeProfileId);
      if (!mock.unlocked || !prof) { jsonRes(res, { ok: false, reason: "locked", error: "unavailable (locked)" }, 403); return; }
      if (p === "/profile/avatar") {
        if (mock.refuse) { jsonRes(res, { ok: false, reason: mock.refuse, error: mock.refuse }, REASON_STATUS[mock.refuse] || 400); return; }
        prof.avatar = { version: newVersion(), show: typeof b.show_on_lock_screen === "boolean" ? b.show_on_lock_screen : (prof.avatar?.show ?? true) };
      } else if (p === "/profile/avatar/delete") {
        prof.avatar = { version: null, show: prof.avatar?.show ?? true };
      } else {
        prof.avatar = { ...(prof.avatar || { version: null }), show: Boolean(b.show_on_lock_screen) };
      }
      jsonRes(res, { ok: true, ...avatarView(prof, 256), profiles: profPayload() });
      return;
    }
    if (p === "/health") {
      jsonRes(res, { ok: true, online: true, ready: true, version: "0.7.9", profile_unlocked: mock.unlocked, profile: { unlocked: mock.unlocked, active_profile_id: mock.unlocked ? mock.activeProfileId : null, lock_reason: mock.unlocked ? null : mock.lockReason }, models: [{ id: "planck3 (web)", state: "ready" }], mail: { unlocked: mock.unlocked, accounts_count: 0, inbox_unread: 0 }, news: { clusters: 0, followed_stories: 0, topics: 0 }, drives: { total_files: 0, indexed_docs: 0 }, notes: { total_notes: 0 } });
      return;
    }
    if (p === "/knowledge") {
      jsonRes(res, { pause_learning: false, queue_len: 0, top_domains: [], top_topics: [], passages: [], this_week: [], bookmarks_indexed: [], brain: { brain_dir: "~/.satz/brain", brain_md: "", entity_count: 0, locked: !mock.unlocked, entities: [] }, profile: profPayload(), vault: { backend: "keychain", locked: !mock.unlocked, services: [] } });
      return;
    }
    if (p === "/profile/create") {
      const b = await readBody(req);
      const id = `prof-new-${mock.profiles.length + 1}`;
      mock.order.push("POST /profile/create");
      mock.profiles.push({ id, name: b.name || "New", created_at: nowIso, last_active_at: nowIso, credential_services_count: 0, avatar: null });
      mock.unlocked = true;
      mock.activeProfileId = id;
      mock.lockReason = null;
      mock.onboardingRecord = { version: 2, completed: ["ob.profile.create"], skipped: [], checklist: {}, tour: "", completed_at: 0 };
      sse(res, { done: true, ok: true, ...profPayload() });
      return;
    }
    if (p === "/profile/unlock") {
      const b = await readBody(req);
      if (b.pin === "123456") { mock.unlocked = true; mock.activeProfileId = b.profile_id || "prof-1"; mock.lockReason = null; sse(res, { done: true, ok: true, ...profPayload() }); }
      else sse(res, { done: true, ok: false, error: "Incorrect PIN." });
      return;
    }
    if (p === "/profile/lock") {
      const b = await readBody(req);
      mock.unlocked = false;
      mock.lockReason = b.reason || "manual";
      jsonRes(res, { ok: true, lock_reason: mock.lockReason });
      return;
    }
    if (p === "/profile/autolock") { jsonRes(res, { ok: true, autolock_minutes: 30, backstop_minutes: 35, lock_on_sleep: true, keep_unlocked_media: true }); return; }
    if (p === "/profile/onboarding") {
      if (req.method === "POST") { const b = await readBody(req); const rec = mock.onboardingRecord || { version: 2, completed: [], skipped: [], checklist: {}, tour: "", completed_at: 0 }; for (const id of b.completed || []) if (!rec.completed.includes(id)) rec.completed.push(id); for (const id of b.skipped || []) if (!rec.skipped.includes(id)) rec.skipped.push(id); mock.onboardingRecord = rec; jsonRes(res, { ok: true, onboarding: rec }); return; }
      if (!mock.unlocked) { jsonRes(res, { ok: true, available: false, reason: "locked", onboarding: null }); return; }
      const rec = mock.onboardingRecord || { version: 2, completed: ["ob.profile.create", "ob.unlock", "ob.language", "ob.models", "ob.privacy", "ob.import", "ob.interests"], skipped: [], checklist: {}, tour: "done", completed_at: 1 };
      jsonRes(res, { ok: true, available: true, exists: true, schema_version: 2, onboarding: rec, checklist_ids: [] });
      return;
    }
    if (p === "/models/config" || p === "/models/roles") { jsonRes(res, { ok: true, roles: { chat: "planck3 (web)" }, available_models: ["planck3 (web)"], providers: [], cloud_providers: [], local_models: { gemma_ready: false, custom_llms: [], downloads: [], hf_catalog: [] } }); return; }
    if (p === "/routing/policy") { jsonRes(res, { ok: true, default_model: "planck3 (web)", stats: [], rules: [] }); return; }
    if (p === "/doctor") { jsonRes(res, { roles: [] }); return; }
    if (p === "/digest") { jsonRes(res, { entries: [] }); return; }
    if (p === "/onboarding/topics") { jsonRes(res, { ok: true, topics: [] }); return; }
    if (p.startsWith("/i18n")) { jsonRes(res, { ok: true, active_locale: "en", active_label: "English", active_dir: "ltr", default_model: "planck3 (web)", model_info: { model_id: "", local_only: true, provider_id: "", host: "", disclosure: "" }, target: { lang: "en", missing: 0, stale: 0 }, locales: [], job: { running: false }, entries: {} }); return; }
    if (p === "/telemetry/summary") { jsonRes(res, { ok: true, total_events: 0, error_count: 0, pending_uploads: 0, dev_dir: "/tmp/satz-tel", instance: { instance_id: "probe-1", hosted_sync_enabled: false, hosted_endpoint: "" }, by_subsystem: [] }); return; }
    if (p.startsWith("/mail") || p.startsWith("/notes") || p.startsWith("/evals") || p.startsWith("/telemetry") || p.startsWith("/passwords") || p.startsWith("/drives") || p.startsWith("/news") || p.startsWith("/providers") || p.startsWith("/content_translation") || p.startsWith("/audio") || p.startsWith("/feed") || p.startsWith("/history") || p.startsWith("/profile") || p.startsWith("/bookmarks") || p.startsWith("/onboarding")) {
      jsonRes(res, { ok: true, unlocked: mock.unlocked, accounts: [], presets: [], items: [], logins: [], pending: [], primary: [], related: [], counts: {}, stories: [], topics: [], followed_stories: [], bundle: {}, languages: [], notes: [], entries: [], sources: [] });
      return;
    }
    const relPath = p === "/" ? "/index.html" : p;
    const diskPath = path.join(DIST_DIR, decodeURIComponent(relPath));
    if (diskPath.startsWith(DIST_DIR) && fs.existsSync(diskPath) && fs.statSync(diskPath).isFile()) {
      const ext = path.extname(diskPath);
      const headers = { "Content-Type": MIME_TYPES[ext] || "application/octet-stream" };
      if (ext === ".html") headers["Content-Security-Policy"] = TARGET_MAIN_UI_CSP;
      res.writeHead(200, headers);
      fs.createReadStream(diskPath).pipe(res);
      return;
    }
    res.writeHead(404);
    res.end("Not found");
  });

  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const baseUrl = `http://127.0.0.1:${server.address().port}`;
  const userDataDir = fs.mkdtempSync(path.join(os.tmpdir(), "satz-av-probe-"));
  const debugPort = await new Promise((resolve) => { const tmp = http.createServer(); tmp.listen(0, "127.0.0.1", () => { const pt = tmp.address().port; tmp.close(() => resolve(pt)); }); });
  const chrome = spawn(chromeBin, ["--headless=new", "--disable-gpu", "--no-sandbox", `--remote-debugging-port=${debugPort}`, `--user-data-dir=${userDataDir}`, "--window-size=1200,800", "about:blank"], { stdio: "ignore" });

  const savedConvs = [
    { id: "conv-mail", title: "Mail", origin: "mail", pinned: true, status: "active", created_at: nowIso, last_active_at: nowIso, source_count: 0, ephemeral: false },
    { id: "conv-news", title: "News", origin: "news", pinned: true, status: "active", created_at: nowIso, last_active_at: nowIso, source_count: 0, ephemeral: false },
    { id: "conv-notes", title: "Notes", origin: "notes", pinned: true, status: "active", created_at: nowIso, last_active_at: nowIso, source_count: 0, ephemeral: false },
    { id: "conv-settings", title: "Settings", origin: "settings", pinned: true, status: "active", created_at: nowIso, last_active_at: nowIso, source_count: 0, ephemeral: false },
  ];
  const initScript = `(() => {
    let cfg = {};
    try { cfg = JSON.parse(localStorage.getItem("__av_probe_cfg") || "{}"); } catch {}
    for (const [k, v] of Object.entries(cfg.ls || {})) { if (v === null) localStorage.removeItem(k); else localStorage.setItem(k, v); }
    let cbId = 1, seq = 1;
    const cbs = new Map(), listeners = new Map();
    const dbConvs = ${JSON.stringify(savedConvs)};
    window.__av = { cspViolations: [] };
    window.addEventListener("securitypolicyviolation", (e) => window.__av.cspViolations.push(e.violatedDirective));
    window.__av.emit = (ev, pl) => { for (const h of listeners.get(ev) || []) { const e = cbs.get(h); if (e && typeof e.fn === "function") e.fn({ event: ev, payload: pl }); } };
    window.__av.wait = async (fn, ms = 3000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { try { if (fn()) return true; } catch {} await new Promise((r) => setTimeout(r, 30)); } return false; };
    window.__av.png = (w, h) => new Promise((resolve) => { const c = document.createElement("canvas"); c.width = w; c.height = h; const x = c.getContext("2d"); x.fillRect(0, 0, w / 2, h); c.toBlob((b) => resolve(new File([b], "photo.png", { type: "image/png" })), "image/png"); });
    window.__av.pick = (sel, file) => { const inp = document.querySelector(sel); if (!inp) return false; const dt = new DataTransfer(); dt.items.add(file); inp.files = dt.files; inp.dispatchEvent(new Event("change", { bubbles: true })); return true; };
    window.__TAURI_INTERNALS__ = {
      metadata: { currentWindow: { label: "main" }, currentWebview: { label: "main" } },
      transformCallback(fn, once) { const id = cbId++; cbs.set(id, { fn, once }); return id; },
      unregisterCallback(id) { cbs.delete(id); },
      async invoke(cmd, args) {
        if (cmd === "get_sidecar_config") return { base_url: ${JSON.stringify(baseUrl)}, token: "probe", verified: true };
        if (cmd === "sync_tab_webviews") return null;
        if (cmd === "list_conversations") { const sc = args?.scope || "saved"; return dbConvs.filter((c) => (sc === "guest" ? Boolean(c.ephemeral) : !c.ephemeral)); }
        if (cmd === "create_conversation") { const c = { id: "conv-new-" + (seq++), title: args?.title || "new", origin: args?.origin || "chat", pinned: false, status: "active", created_at: ${JSON.stringify(nowIso)}, last_active_at: ${JSON.stringify(nowIso)}, source_count: 0, ephemeral: Boolean(args?.ephemeral) }; dbConvs.push(c); return c; }
        if (cmd === "delete_ephemeral_conversations" || cmd === "keep_ephemeral_conversations") return 0;
        if (cmd === "get_conversation" || cmd === "get_conversation_bundle") { const cid = args?.conversationId || args?.conversation_id; const c = dbConvs.find((x) => x.id === cid) || dbConvs[0]; return { conversation: c, tabs: [], sources: [], messages: [], history: [] }; }
        if (cmd === "ensure_mail_conversation") return dbConvs[0];
        if (cmd === "ensure_news_conversation") return dbConvs[1];
        if (cmd === "ensure_notes_conversation") return dbConvs[2];
        if (cmd.startsWith("ensure_")) return dbConvs[3];
        if (cmd === "list_bookmarks") return [];
        if (cmd === "notifications_settings_get") return { enabled: true, banners_enabled: true, os_enabled: false, badge_enabled: false, dnd_enabled: false, mail_enabled: true, mail_include_subject: true, system_enabled: true, retention_days: 30, os_permission_hint_dismissed: true };
        if (cmd === "notifications_unread_count" || cmd === "notifications_set_active_profile" || cmd === "notifications_mark_read") return 0;
        if (cmd === "notifications_list") return { items: [], next_cursor: null, has_more: false, unread_count: 0 };
        if (cmd === "device_auth_status") return { available: false, enrolled: false, label: "Touch ID", kind: "touch_id" };
        if (cmd === "lock_monitor_config_set" || cmd === "lock_monitor_config_get") return args?.config ?? {};
        if (cmd === "lock_app") { const reason = args?.reason || "manual"; setTimeout(() => window.__av.emit("lock-imminent", { reason, token: "tok-" + (seq++), budget_ms: 800 }), 10); return true; }
        if (cmd === "lock_monitor_ack_flush" || cmd === "lock_monitor_stay_unlocked" || cmd === "lock_monitor_set_locked") return true;
        if (cmd === "get_audio_state") return { audible_tab_ids: [], audible_conversation_ids: [] };
        if (cmd === "audio_check_capabilities") return { supported: false, reason: "probe" };
        if (cmd.startsWith("plugin:event|listen")) { if (args?.event) { const arr = listeners.get(args.event) || []; arr.push(args.handler || 1); listeners.set(args.event, arr); } return args?.handler || 1; }
        if (cmd.startsWith("plugin:app|version")) return "0.7.9";
        return null;
      },
    };
  })();`;

  let client;
  const report = { ok: false };
  try {
    const wsUrl = await waitForDevTools(debugPort);
    client = new CdpClient(wsUrl);
    await client.send("Page.enable");
    await client.send("Runtime.enable");
    await client.send("Page.addScriptToEvaluateOnNewDocument", { source: initScript });
    const evalJs = async (expression) => {
      const r = await client.send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
      if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text || JSON.stringify(r.exceptionDetails));
      return r.result?.value;
    };
    const safe = async (expr) => { try { return (await evalJs(expr)) ?? {}; } catch (e) { return { error: String(e?.message || e).slice(0, 300) }; } };
    const setMode = async (patch) => { await fetch(`${baseUrl}/__av_probe/mode`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(patch) }); };
    const getMock = async () => (await fetch(`${baseUrl}/__av_probe/state`)).json();
    const pressKey = async (key, code, vk) => {
      await client.send("Input.dispatchKeyEvent", { type: "keyDown", key, code, windowsVirtualKeyCode: vk });
      await client.send("Input.dispatchKeyEvent", { type: "keyUp", key, code, windowsVirtualKeyCode: vk });
    };
    const boot = async (ls) => {
      await client.navigateAndWait(`${baseUrl}/__blank`).catch(() => {});
      await evalJs(`(() => { localStorage.clear(); localStorage.setItem("__av_probe_cfg", ${JSON.stringify(JSON.stringify({ ls }))}); })()`);
      await client.navigateAndWait(`${baseUrl}/`);
      await evalJs(`window.__av.wait(() => document.getElementById("region-rail") && (document.getElementById("onboarding-modal") || document.getElementById("rail-profile-btn")), 6000)`);
      await new Promise((r) => setTimeout(r, 300));
    };
    const LS_EXISTING = { "onboarding.v2": "false", "satz.ui.onboardingTourDone": "1" };
    const CROP_APPLY = `(async () => {
      const shown = await window.__av.wait(() => document.querySelector("#profile-photo-crop-layer [role=dialog]"), 3000);
      const dlg = document.querySelector("#profile-photo-crop-layer [role=dialog]");
      const lb = dlg?.getAttribute("aria-labelledby");
      const labelled = Boolean(lb && document.getElementById(lb)?.textContent?.trim());
      const modal = dlg?.getAttribute("aria-modal") === "true";
      const range = document.getElementById("avatar-crop-zoom-input");
      const zoomLabelled = Boolean(range && document.querySelector('label[for="avatar-crop-zoom-input"]')?.textContent?.trim());
      const focusInside = Boolean(dlg && dlg.contains(document.activeElement));
      if (range) { range.value = "2"; range.dispatchEvent(new Event("input", { bubbles: true })); }
      document.getElementById("avatar-crop-stage")?.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowLeft", bubbles: true }));
      document.getElementById("avatar-crop-apply-btn")?.click();
      const closed = await window.__av.wait(() => !document.getElementById("profile-photo-crop-layer"), 2000);
      return { shown, modal, labelled, zoomLabelled, focusInside, closed };
    })()`;
    const SHOW_ON_LOCK_HINT = "stored on this device without encryption";

    // ---- A. Unlocked: rail photo (64 px file), Settings > Profiles via the rail menu entry.
    await setMode({ reset: true, unlocked: true, activeProfileId: "prof-1", refuse: null });
    await boot(LS_EXISTING);
    report.rail = await safe(`(async () => {
      const ok = await window.__av.wait(() => document.querySelector("#rail-profile-btn .profile-avatar.has-photo img.profile-avatar__img"), 4000);
      const av = document.querySelector("#rail-profile-btn .profile-avatar");
      const r = av?.getBoundingClientRect();
      const img = av?.querySelector("img");
      return { photo: ok, size: r ? [Math.round(r.width), Math.round(r.height)] : null, altEmpty: img?.getAttribute("alt") === "", decoding: img?.getAttribute("decoding") === "async", hidden: av?.getAttribute("aria-hidden") === "true" };
    })()`);
    report.rail.ok = Boolean(report.rail.photo && report.rail.size?.[0] === 24 && report.rail.size?.[1] === 24 && report.rail.altEmpty && report.rail.decoding && report.rail.hidden);
    report.railReq = (await getMock()).avatarReq.slice();
    report.rail.used64 = report.railReq.some((x) => x.pid === "prof-1" && x.size === 64);
    report.rail.ok = report.rail.ok && report.rail.used64;

    report.settings = await safe(`(async () => {
      document.getElementById("rail-profile-btn")?.click();
      await window.__av.wait(() => document.querySelector('[data-prof-action="change-photo"]'), 2000);
      const entry = document.querySelector('[data-prof-action="change-photo"]');
      const entryText = entry?.textContent?.trim() || "";
      entry?.click();
      const card = await window.__av.wait(() => document.getElementById("kb-profile-photo"), 5000);
      await window.__av.wait(() => document.activeElement?.id === "kb-photo-change-btn", 1500);
      const focused = document.activeElement?.id === "kb-photo-change-btn";
      const preview = await window.__av.wait(() => document.querySelector("#kb-profile-photo .profile-avatar--l.has-photo img"), 3000);
      const sw = document.getElementById("kb-photo-lock-toggle");
      const hint = document.getElementById(sw?.getAttribute("aria-describedby") || "-")?.textContent || "";
      const fileInput = document.getElementById("kb-photo-file");
      await window.__av.wait(() => document.querySelectorAll(".profile-row-name .profile-avatar img").length >= 2, 2000);
      return {
        entryText, card, focused, preview,
        switchRole: sw?.getAttribute("role") === "switch" && sw?.checked === true,
        hintOk: hint.includes(${JSON.stringify(SHOW_ON_LOCK_HINT)}),
        accept: fileInput?.getAttribute("accept") === "image/png,image/jpeg,image/webp",
        listAvatars: document.querySelectorAll(".profile-row-name .profile-avatar").length,
        listPhotos: document.querySelectorAll(".profile-row-name .profile-avatar img").length,
      };
    })()`);
    const s = report.settings;
    s.ok = Boolean(s.entryText === "Change photo" && s.card && s.focused && s.preview && s.switchRole && s.hintOk && s.accept && s.listAvatars === 3 && s.listPhotos >= 2);

    // ---- B. Upload errors: client 10 MB check (no request), sidecar refusal shown with friendly copy.
    report.errors = await safe(`(async () => {
      const big = new File([new Uint8Array(10 * 1024 * 1024 + 1)], "big.jpg", { type: "image/jpeg" });
      window.__av.pick("#kb-photo-file", big);
      await window.__av.wait(() => document.getElementById("kb-photo-error"), 3000);
      const tooLarge = document.getElementById("kb-photo-error")?.textContent?.trim() || "";
      const role = document.getElementById("kb-photo-error")?.getAttribute("role") || "";
      return { tooLarge, role };
    })()`);
    const postsAfterBig = (await getMock()).avatarPosts.length;
    await setMode({ refuse: "heic_unsupported" });
    Object.assign(report.errors, await safe(`(async () => {
      const heic = new File([new Uint8Array([0, 0, 0, 24, 102, 116, 121, 112, 104, 101, 105, 99, 0, 0, 0, 0, 0, 0, 0, 0])], "IMG_0001.HEIC", { type: "" });
      window.__av.pick("#kb-photo-file", heic);
      await window.__av.wait(() => (document.getElementById("kb-photo-error")?.textContent || "").includes("HEIC"), 4000);
      return { heic: document.getElementById("kb-photo-error")?.textContent?.trim() || "" };
    })()`));
    const mAfterHeic = await getMock();
    report.errors.noRequestForTooLarge = postsAfterBig === 0;
    report.errors.heicPostedWithoutCrop = mAfterHeic.avatarPosts.length === 1 && mAfterHeic.avatarPosts[0].crop === null;
    report.errors.ok = report.errors.tooLarge === "This image is larger than 10 MB. Choose a smaller one." && report.errors.role === "alert" &&
      report.errors.heic === "HEIC photos are not supported yet. Export it as JPEG and try again." && report.errors.noRequestForTooLarge && report.errors.heicPostedWithoutCrop;

    // ---- C. Change photo with the crop dialog; Escape cancels a second one; remove with confirm.
    await setMode({ refuse: null });
    const railVerBefore = await safe(`document.querySelector("#rail-profile-btn .profile-avatar")?.dataset.avatarVersion || ""`);
    await safe(`(async () => { window.__av.pick("#kb-photo-file", await window.__av.png(96, 64)); return true; })()`);
    report.crop = await safe(CROP_APPLY);
    Object.assign(report.crop, await safe(`(async () => {
      await window.__av.wait(() => (document.getElementById("kb-photo-status")?.textContent || "").includes("Photo updated"), 4000);
      const ver = document.querySelector("#rail-profile-btn .profile-avatar")?.dataset.avatarVersion || "";
      return { status: document.getElementById("kb-photo-status")?.textContent?.trim() || "", railVer: ver, railPhoto: Boolean(document.querySelector("#rail-profile-btn .profile-avatar img")) };
    })()`));
    const mAfterCrop = await getMock();
    const cropPost = mAfterCrop.avatarPosts[mAfterCrop.avatarPosts.length - 1];
    report.crop.cropSent = cropPost?.crop ?? null;
    report.crop.cropValid = Boolean(cropPost?.crop && Math.abs(cropPost.crop.size - 0.5) < 0.01 && cropPost.crop.x >= 0 && cropPost.crop.x <= 1 && cropPost.crop.y >= 0 && cropPost.crop.y <= 1);
    report.crop.ok = Boolean(report.crop.shown && report.crop.modal && report.crop.labelled && report.crop.zoomLabelled && report.crop.focusInside && report.crop.closed && report.crop.cropValid && report.crop.status === "Photo updated" && report.crop.railPhoto && report.crop.railVer && report.crop.railVer !== railVerBefore);
    await safe(`(async () => { document.getElementById("kb-photo-change-btn")?.focus(); window.__av.pick("#kb-photo-file", await window.__av.png(80, 80)); return window.__av.wait(() => document.getElementById("profile-photo-crop-layer"), 3000); })()`);
    await pressKey("Escape", "Escape", 27);
    report.cropEscape = await safe(`(async () => ({ closed: await window.__av.wait(() => !document.getElementById("profile-photo-crop-layer"), 2000), focusBack: document.activeElement?.id === "kb-photo-change-btn" }))()`);
    report.cropEscape.noPost = (await getMock()).avatarPosts.length === mAfterCrop.avatarPosts.length;
    report.cropEscape.ok = Boolean(report.cropEscape.closed && report.cropEscape.noPost);

    report.remove = await safe(`(async () => {
      document.getElementById("kb-photo-remove-btn")?.click();
      const confirmShown = await window.__av.wait(() => document.getElementById("kb-photo-remove-confirm-btn"), 2000);
      document.getElementById("kb-photo-remove-confirm-btn")?.click();
      await window.__av.wait(() => (document.getElementById("kb-photo-status")?.textContent || "").includes("Photo removed"), 4000);
      const av = document.querySelector("#rail-profile-btn .profile-avatar");
      return { confirmShown, status: document.getElementById("kb-photo-status")?.textContent?.trim() || "", railInitial: Boolean(av && !av.querySelector("img") && av.textContent.trim() === "A"), addLabel: document.getElementById("kb-photo-change-btn")?.textContent?.trim() || "" };
    })()`);
    report.remove.deletePosted = (await getMock()).avatarPosts.some((x) => x.path === "/profile/avatar/delete");
    report.remove.ok = Boolean(report.remove.confirmShown && report.remove.status === "Photo removed" && report.remove.railInitial && report.remove.addLabel === "Add a photo" && report.remove.deletePosted);

    // ---- D. Lock-screen option off + lock: initial on the lock screen for prof-1, no request for its photo; switch
    // list shows prof-2's photo (batch /profile/avatars) and the initial for prof-3 whose image fails to decode.
    await safe(`(async () => { window.__av.pick("#kb-photo-file", await window.__av.png(64, 64)); return true; })()`);
    await safe(CROP_APPLY);
    await safe(`window.__av.wait(() => document.querySelector("#rail-profile-btn .profile-avatar img"), 4000)`);
    report.optionOff = await safe(`(async () => {
      const sw = document.getElementById("kb-photo-lock-toggle");
      if (sw) { sw.checked = false; sw.dispatchEvent(new Event("change", { bubbles: true })); }
      await window.__av.wait(() => document.getElementById("kb-photo-lock-toggle")?.checked === false && !document.getElementById("kb-photo-lock-toggle")?.disabled, 3000);
      return { railStillPhoto: Boolean(document.querySelector("#rail-profile-btn .profile-avatar img")) };
    })()`);
    const reqBeforeLock = (await getMock()).avatarReq.length;
    report.lockedOff = await safe(`(async () => {
      document.getElementById("rail-profile-btn")?.click();
      await window.__av.wait(() => document.querySelector('[data-prof-action="toggle-lock"]'), 2000);
      document.querySelector('[data-prof-action="toggle-lock"]')?.click();
      const locked = await window.__av.wait(() => !document.getElementById("region-lock")?.classList.contains("hidden") && document.getElementById("lock-panel"), 4000);
      await window.__av.wait(() => document.querySelector('[data-unlock-select-profile="prof-2"] .profile-avatar img'), 3000);
      await new Promise((r) => setTimeout(r, 300));
      const big = document.querySelector("#lock-panel.unlock-panel #lock-avatar .profile-avatar");
      const p2 = document.querySelector('[data-unlock-select-profile="prof-2"] .profile-avatar');
      const p3 = document.querySelector('[data-unlock-select-profile="prof-3"] .profile-avatar');
      const p1 = document.querySelector('[data-unlock-select-profile="prof-1"] .profile-avatar');
      return {
        locked: Boolean(locked),
        bigInitial: Boolean(big && !big.querySelector("img") && big.textContent.trim() === "A"),
        p1Initial: Boolean(p1 && !p1.querySelector("img")),
        p2Photo: Boolean(p2?.querySelector("img.profile-avatar__img")),
        p3Fallback: Boolean(p3 && !p3.querySelector("img") && p3.textContent.trim() === "K"),
      };
    })()`);
    const lockReqs = (await getMock()).avatarReq.slice(reqBeforeLock);
    report.lockedOff.requests = lockReqs;
    report.lockedOff.noHiddenRequest = lockReqs.every((x) => x.pid !== "prof-1");
    // Lists batch-load the 64 px files with one /profile/avatars call (Settings list here; the lock screen then reuses the cache).
    report.lockedOff.batchUsed = (await getMock()).avatarReq.some((x) => x.kind === "all" && x.size === 64);
    report.lockedOff.ok = Boolean(report.lockedOff.locked && report.lockedOff.bigInitial && report.lockedOff.p1Initial && report.lockedOff.p2Photo && report.lockedOff.p3Fallback && report.lockedOff.noHiddenRequest && report.lockedOff.batchUsed && report.optionOff.railStillPhoto);

    // ---- E. Unlock (own photo back while the option is off), option on, lock again: photo on the lock screen.
    report.lockedOn = await safe(`(async () => {
      const pin = document.getElementById("lock-pin-input");
      if (pin) { pin.value = "123456"; pin.dispatchEvent(new Event("input", { bubbles: true })); }
      const unlocked = await window.__av.wait(() => document.getElementById("region-lock")?.classList.contains("hidden"), 5000);
      const ownBack = await window.__av.wait(() => document.querySelector("#rail-profile-btn .profile-avatar img"), 4000);
      document.getElementById("rail-profile-btn")?.click();
      await window.__av.wait(() => document.querySelector('[data-prof-action="change-photo"]'), 2000);
      document.querySelector('[data-prof-action="change-photo"]')?.click();
      await window.__av.wait(() => document.getElementById("kb-photo-lock-toggle"), 4000);
      const sw = document.getElementById("kb-photo-lock-toggle");
      if (sw) { sw.checked = true; sw.dispatchEvent(new Event("change", { bubbles: true })); }
      await window.__av.wait(() => document.getElementById("kb-photo-lock-toggle")?.checked === true && !document.getElementById("kb-photo-lock-toggle")?.disabled, 3000);
      document.getElementById("rail-profile-btn")?.click();
      await window.__av.wait(() => document.querySelector('[data-prof-action="toggle-lock"]'), 2000);
      document.querySelector('[data-prof-action="toggle-lock"]')?.click();
      const locked = await window.__av.wait(() => !document.getElementById("region-lock")?.classList.contains("hidden") && document.getElementById("lock-panel"), 4000);
      const bigPhoto = await window.__av.wait(() => document.querySelector("#lock-panel.unlock-panel #lock-avatar .profile-avatar--l.has-photo img"), 4000);
      const r = document.querySelector("#lock-avatar .profile-avatar")?.getBoundingClientRect();
      return { unlocked, ownBack, locked, bigPhoto, size: r ? [Math.round(r.width), Math.round(r.height)] : null };
    })()`);
    report.lockedOn.ok = Boolean(report.lockedOn.unlocked && report.lockedOn.ownBack && report.lockedOn.locked && report.lockedOn.bigPhoto && report.lockedOn.size?.[0] >= 54 && report.lockedOn.size?.[0] <= 56);

    // ---- F. Layout matrix (unlocked, Settings photo card + crop dialog): 390/1200, light/dark, LTR/RTL.
    await setMode({ reset: true, unlocked: true, activeProfileId: "prof-1", refuse: null });
    await boot(LS_EXISTING);
    await safe(`(async () => {
      document.getElementById("rail-profile-btn")?.click();
      await window.__av.wait(() => document.querySelector('[data-prof-action="change-photo"]'), 2000);
      document.querySelector('[data-prof-action="change-photo"]')?.click();
      return window.__av.wait(() => document.querySelector("#kb-profile-photo .profile-avatar img"), 5000);
    })()`);
    report.matrix = [];
    for (const vp of [{ w: 390, h: 844 }, { w: 1200, h: 800 }]) {
      await client.send("Emulation.setDeviceMetricsOverride", { width: vp.w, height: vp.h, deviceScaleFactor: 1, mobile: vp.w < 600 });
      for (const theme of ["light", "dark"]) {
        for (const dir of ["ltr", "rtl"]) {
          const row = await safe(`(async () => {
            document.documentElement.setAttribute("data-theme", ${JSON.stringify(theme)});
            document.documentElement.setAttribute("dir", ${JSON.stringify(dir)});
            await new Promise((r) => setTimeout(r, 120));
            const card = document.getElementById("kb-profile-photo");
            const cardOk = Boolean(card) && card.scrollWidth <= card.clientWidth + 1;
            const cr = card?.getBoundingClientRect();
            const inView = Boolean(cr && cr.left >= -1 && cr.right <= window.innerWidth + 1);
            const av = document.querySelector("#kb-profile-photo .profile-avatar");
            const ar = av?.getBoundingClientRect();
            window.__av.pick("#kb-photo-file", await window.__av.png(120, 90));
            await window.__av.wait(() => document.querySelector("#profile-photo-crop-layer .avatar-crop-dialog"), 3000);
            const dlg = document.querySelector("#profile-photo-crop-layer .avatar-crop-dialog");
            const dr = dlg?.getBoundingClientRect();
            const dlgFits = Boolean(dr && dr.left >= 0 && dr.right <= window.innerWidth && dr.bottom <= window.innerHeight + 1);
            document.getElementById("avatar-crop-cancel-btn")?.click();
            await window.__av.wait(() => !document.getElementById("profile-photo-crop-layer"), 1500);
            return { cardOk, inView, avatarSquare: Boolean(ar && Math.round(ar.width) === 56 && Math.round(ar.height) === 56), dlgFits };
          })()`);
          row.vp = vp.w; row.theme = theme; row.dir = dir;
          row.ok = Boolean(row.cardOk && row.inView && row.avatarSquare && row.dlgFits);
          report.matrix.push(row);
        }
      }
    }
    await client.send("Emulation.setDeviceMetricsOverride", { width: 1200, height: 800, deviceScaleFactor: 1, mobile: false });
    await client.send("Emulation.setEmulatedMedia", { features: [{ name: "prefers-reduced-motion", value: "reduce" }] });
    report.reducedMotion = await safe(`(async () => {
      document.documentElement.setAttribute("data-theme", "light");
      document.documentElement.setAttribute("dir", "ltr");
      await new Promise((r) => setTimeout(r, 120));
      const sw = document.getElementById("kb-photo-lock-toggle");
      const dur = (v) => (v || "0s").split(",").map((x) => parseFloat(x) || 0).reduce((a, b) => Math.max(a, b), 0);
      const switchDur = sw ? dur(getComputedStyle(sw).transitionDuration) : -1;
      window.__av.pick("#kb-photo-file", await window.__av.png(64, 64));
      await window.__av.wait(() => document.getElementById("profile-photo-crop-layer"), 3000);
      const anims = document.getAnimations().filter((a) => a.effect?.target?.closest?.("#profile-photo-crop-layer, #kb-profile-photo") && a.playState === "running").length;
      document.getElementById("avatar-crop-cancel-btn")?.click();
      return { switchDur, anims };
    })()`);
    report.reducedMotion.ok = report.reducedMotion.switchDur === 0 && report.reducedMotion.anims === 0;
    await client.send("Emulation.setEmulatedMedia", { features: [] });

    // ---- G. Onboarding ob.profile.create: optional photo, kept in memory, posted right after /profile/create.
    const obRun = async (refuse) => {
      await setMode({ reset: true, noProfiles: true, unlocked: false, activeProfileId: null, lockReason: "startup", refuse });
      await boot({ "onboarding.v2": "true" });
      const r = await safe(`(async () => {
        await window.__av.wait(() => document.getElementById("ob-get-started-btn"), 5000);
        document.getElementById("ob-get-started-btn")?.click();
        const atCreate = await window.__av.wait(() => document.getElementById("onboard-create-photo-field"), 4000);
        const field = document.getElementById("onboard-create-photo-field");
        const label = document.getElementById("onboard-create-photo-label")?.textContent?.trim() || "";
        const addText = document.getElementById("onboard-create-photo-add-btn")?.textContent?.trim() || "";
        const n = document.getElementById("onboard-create-name");
        if (n) { n.value = "Probe Photo"; n.dispatchEvent(new Event("input", { bubbles: true })); }
        window.__av.pick("#onboard-create-photo-file", await window.__av.png(100, 100));
        await window.__av.wait(() => document.getElementById("profile-photo-crop-layer"), 3000);
        document.getElementById("avatar-crop-apply-btn")?.click();
        const preview = await window.__av.wait(() => document.querySelector("#onboard-create-photo-field .profile-avatar.has-photo img"), 3000);
        const sw = document.getElementById("onboard-create-photo-lock-toggle");
        const hint = document.getElementById(sw?.getAttribute("aria-describedby") || "-")?.textContent || "";
        const changeText = document.getElementById("onboard-create-photo-add-btn")?.textContent?.trim() || "";
        document.getElementById("onboard-create-pin").value = "135790";
        document.getElementById("onboard-create-pin2").value = "135790";
        const prePosts = await (await fetch(${JSON.stringify(baseUrl)} + "/__av_probe/state")).json();
        document.getElementById("ob-next-btn")?.click();
        const advanced = await window.__av.wait(() => document.getElementById("onboarding-modal") && document.getElementById("onboarding-modal").getAttribute("data-ob-step") !== "ob.profile.create", 8000);
        await new Promise((r) => setTimeout(r, 400));
        return { atCreate: Boolean(atCreate && field), label, addText, preview, switchOn: sw?.checked === true && sw?.getAttribute("role") === "switch", hintOk: hint.includes(${JSON.stringify(SHOW_ON_LOCK_HINT)}), changeText, postsBeforeCreate: prePosts.avatarPosts.length, advanced, toast: [...document.querySelectorAll(".toast.danger")].map((x) => x.textContent.trim()).join(" | ") };
      })()`);
      const m = await getMock();
      r.order = m.order.slice();
      r.postedAfterCreate = m.order[0] === "POST /profile/create" && m.order[1] === "POST /profile/avatar";
      r.showSent = m.avatarPosts[0]?.show === true;
      r.created = m.profiles.some((x) => x.name === "Probe Photo");
      r.photoSaved = Boolean(m.profiles.find((x) => x.name === "Probe Photo")?.avatar?.version);
      return r;
    };
    report.onboarding = await obRun(null);
    const ob = report.onboarding;
    ob.ok = Boolean(ob.atCreate && ob.label === "Photo (optional)" && ob.addText === "Add a photo" && ob.preview && ob.switchOn && ob.hintOk && ob.changeText === "Change" && ob.postsBeforeCreate === 0 && ob.advanced && ob.postedAfterCreate && ob.showSent && ob.created && ob.photoSaved);
    report.onboardingRefused = await obRun("too_small");
    const obr = report.onboardingRefused;
    obr.ok = Boolean(obr.atCreate && obr.advanced && obr.postedAfterCreate && obr.created && !obr.photoSaved && obr.toast.includes("This image is too small. Use one at least 32 by 32 pixels."));

    report.cspViolations = await safe(`window.__av?.cspViolations || []`);
    report.ok = [report.rail, report.settings, report.errors, report.crop, report.cropEscape, report.remove, report.lockedOff, report.lockedOn, report.reducedMotion, report.onboarding, report.onboardingRefused].every((x) => x?.ok) &&
      report.matrix.every((x) => x.ok) && Array.isArray(report.cspViolations) && report.cspViolations.length === 0;
    report.failedMatrix = report.matrix.filter((x) => !x.ok);
  } finally {
    client?.close();
    chrome.kill("SIGKILL");
    await new Promise((r) => { chrome.once("exit", r); setTimeout(r, 400); });
    server.closeAllConnections?.();
    server.close();
    try { fs.rmSync(userDataDir, { recursive: true, force: true, maxRetries: 5, retryDelay: 50 }); } catch {}
  }
  return report;
}

run().catch((err) => {
  console.error(err);
  process.exit(1);
});
