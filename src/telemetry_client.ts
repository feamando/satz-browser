import { sidecarRecordTelemetryEvent } from "./api";
import { extractDomain, getUiLayoutPref, getUiThemePref, state } from "./state";
import { getUiLocale } from "./i18n";
import type { FeedbackDraftState, FeedbackKind, TelemetryBugContextResponse } from "./types";

const ENV_FEEDBACK_EMAIL = (
  (import.meta as { env?: Record<string, string | undefined> }).env?.VITE_SATZ_FEEDBACK_EMAIL ?? ""
).trim();

export const SATZ_FEEDBACK_EMAIL = ENV_FEEDBACK_EMAIL || "ngorshkov@proton.me";

export interface ClientBreadcrumb {
  tsMs: number;
  subsystem: string;
  eventName: string;
  ok: boolean;
  durationMs?: number | null;
  errorCode?: string;
  metrics?: Record<string, unknown>;
}

const MAX_BREADCRUMBS = 60;
const MAX_PENDING_QUEUE = 50;
const CLIENT_BREADCRUMBS: ClientBreadcrumb[] = [];
const PENDING_SIDECAR_EVENTS: Array<{
  subsystem: string;
  event_name: string;
  ok: boolean;
  duration_ms?: number | null;
  error_code?: string;
  metrics?: Record<string, unknown>;
}> = [];

let listenersInitialized = false;
let flushInFlight = false;

const SENSITIVE_KEY_RE = /^(?:prompt|user_msg|answer|password|secret|token|api_key|cookie|authorization|email|body|raw_html)$/i;
const API_SECRET_RE = /(?:AIza[0-9A-Za-z\-_]{20,}|sk-(?:ant-|proj-)?[0-9A-Za-z\-_]{16,}|hf_[0-9A-Za-z]{10,}|gh[pousr]_[0-9A-Za-z]{16,}|Bearer\s+[0-9A-Za-z\-._~+/]+=*)/gi;
const URL_SECRET_PARAM_RE = /([?&](?:token|tok|auth|secret|api_key|apikey|password|passwd|pwd|session|sid|sig|signature|key|code|u)=)([^&#\s"'<>]+)/gi;
const EMAIL_RE = /[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/g;
const URL_RE = /https?:\/\/[^\s"'<>]+/gi;
const PATH_USER_RE = /(?:[A-Za-z]:\\Users\\|\/Users\/|\/home\/)[^\\/\s]+/gi;
const IBAN_RE = /\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]{4}){2,7}(?:\s?[A-Z0-9]{1,4})?\b/g;

export function scrubTelemetryText(raw: string, maxLen = 240): string {
  const s = String(raw || "");
  if (!s) return "";
  let cleaned = s.replace(API_SECRET_RE, "[redacted-token]");
  cleaned = cleaned.replace(URL_SECRET_PARAM_RE, "$1[redacted]");
  cleaned = cleaned.replace(IBAN_RE, "[redacted-iban]");
  cleaned = cleaned.replace(EMAIL_RE, "[email]");
  cleaned = cleaned.replace(URL_RE, (m) => {
    const dom = extractDomain(m);
    return dom || "[url]";
  });
  cleaned = cleaned.replace(PATH_USER_RE, "<user_home>");
  return cleaned.slice(0, maxLen);
}

export function scrubTelemetryMetrics(
  metrics?: Record<string, unknown>
): Record<string, unknown> {
  if (!metrics || typeof metrics !== "object") return {};
  const out: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(metrics).slice(0, 24)) {
    const keyStr = String(k);
    if (
      SENSITIVE_KEY_RE.test(keyStr) ||
      /secret|password|token|api_key/i.test(keyStr)
    ) {
      out[keyStr] = "[redacted]";
      continue;
    }
    if (typeof v === "string") {
      out[keyStr] = scrubTelemetryText(v, 180);
    } else if (typeof v === "number" || typeof v === "boolean" || v === null) {
      out[keyStr] = v;
    } else if (Array.isArray(v)) {
      out[keyStr] = v.slice(0, 12).map((item) =>
        typeof item === "string" ? scrubTelemetryText(item, 120) : item
      );
    } else {
      out[keyStr] = scrubTelemetryText(String(v), 120);
    }
  }
  return out;
}

export function flushPendingClientTelemetry(): void {
  if (flushInFlight || !state.sidecar.online || PENDING_SIDECAR_EVENTS.length === 0) {
    return;
  }
  flushInFlight = true;
  const batch = PENDING_SIDECAR_EVENTS.splice(0, 15);
  void (async () => {
    try {
      for (const item of batch) {
        const res = await sidecarRecordTelemetryEvent(item);
        if (!res.ok && PENDING_SIDECAR_EVENTS.length < MAX_PENDING_QUEUE) {
          PENDING_SIDECAR_EVENTS.unshift(item);
          break;
        }
      }
    } finally {
      flushInFlight = false;
    }
  })();
}

export function recordClientTelemetry(
  subsystem: string,
  eventName: string,
  opts?: {
    ok?: boolean;
    durationMs?: number | null;
    errorCode?: string;
    metrics?: Record<string, unknown>;
    forwardToSidecar?: boolean;
  }
): void {
  const ok = opts?.ok ?? true;
  const cleanErr = opts?.errorCode ? scrubTelemetryText(opts.errorCode, 96) : "";
  const cleanMetrics = scrubTelemetryMetrics(opts?.metrics);
  const crumb: ClientBreadcrumb = {
    tsMs: Date.now(),
    subsystem: String(subsystem || "frontend").slice(0, 40),
    eventName: String(eventName || "event").slice(0, 56),
    ok,
    durationMs: opts?.durationMs ?? null,
    errorCode: cleanErr || undefined,
    metrics: Object.keys(cleanMetrics).length > 0 ? cleanMetrics : undefined,
  };
  CLIENT_BREADCRUMBS.push(crumb);
  if (CLIENT_BREADCRUMBS.length > MAX_BREADCRUMBS) {
    CLIENT_BREADCRUMBS.splice(0, CLIENT_BREADCRUMBS.length - MAX_BREADCRUMBS);
  }

  if (opts?.forwardToSidecar === false) return;
  const payload = {
    subsystem: crumb.subsystem,
    event_name: crumb.eventName,
    ok,
    duration_ms: crumb.durationMs,
    error_code: cleanErr,
    metrics: cleanMetrics,
  };
  if (state.sidecar.online) {
    void sidecarRecordTelemetryEvent(payload).then((res) => {
      if (!res.ok && PENDING_SIDECAR_EVENTS.length < MAX_PENDING_QUEUE) {
        PENDING_SIDECAR_EVENTS.push(payload);
      }
    });
  } else if (PENDING_SIDECAR_EVENTS.length < MAX_PENDING_QUEUE) {
    PENDING_SIDECAR_EVENTS.push(payload);
  }
}

export function pushClientUiError(scope: string, message: string): void {
  const cleanMsg = scrubTelemetryText(message, 240) || "Unknown frontend error";
  state.uiErrors.push({
    ts: Math.floor(Date.now() / 1000),
    scope: String(scope || "ui").slice(0, 40),
    message: cleanMsg,
  });
  if (state.uiErrors.length > 80) {
    state.uiErrors.splice(0, state.uiErrors.length - 80);
  }
  recordClientTelemetry("frontend", scope || "ui_error", {
    ok: false,
    errorCode: cleanMsg.slice(0, 96),
    metrics: { message: cleanMsg },
  });
}

export function initClientTelemetryListeners(onErrorRecorded?: () => void): void {
  if (listenersInitialized || typeof window === "undefined") return;
  listenersInitialized = true;

  window.addEventListener("error", (ev: ErrorEvent) => {
    const loc = ev.filename ? ` (${scrubTelemetryText(ev.filename, 60)}:${ev.lineno || 0})` : "";
    const msg = `${ev.message || "Uncaught script error"}${loc}`;
    pushClientUiError("js_error", msg);
    onErrorRecorded?.();
  });

  window.addEventListener("unhandledrejection", (ev: PromiseRejectionEvent) => {
    const reason =
      ev.reason instanceof Error
        ? ev.reason.message || ev.reason.name
        : String(ev.reason ?? "Unhandled promise rejection");
    pushClientUiError("promise_rejection", reason);
    onErrorRecorded?.();
  });
}

export function getClientBreadcrumbs(): ClientBreadcrumb[] {
  return [...CLIENT_BREADCRUMBS];
}

export function getLocalDateString(date: Date = new Date()): string {
  const yr = date.getFullYear();
  const mo = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${yr}-${mo}-${day}`;
}

export function getLocalTzOffsetMinutes(): number {
  return new Date().getTimezoneOffset();
}

export function resolveFeedbackRecipient(ctx?: TelemetryBugContextResponse | null): string {
  const fromCtx = (ctx?.feedback_email ?? "").trim();
  return fromCtx || SATZ_FEEDBACK_EMAIL;
}

export function buildFeedbackEmailSubject(kind: FeedbackKind, rawSubject: string): string {
  const prefix =
    kind === "bug"
      ? "[Satz Bug]"
      : kind === "feature"
        ? "[Satz Feature]"
        : kind === "eval"
          ? "[Satz Evals]"
          : "[Satz Support]";
  const cleaned = rawSubject
    .trim()
    .replace(/^\[Satz\s+(?:Bug|Feature|Support|Evals)\]\s*/i, "");
  if (cleaned) {
    return `${prefix} ${cleaned}`;
  }
  const fallbackTitle =
    kind === "bug"
      ? "Bug report"
      : kind === "feature"
        ? "Feature request"
        : kind === "eval"
          ? "Model eval logs"
          : "Support request";
  return `${prefix} ${fallbackTitle}`;
}

function formatOffsetLabel(nowMs: number, tsMs: number): string {
  const delta = Math.max(0, Math.floor((nowMs - tsMs) / 1000));
  if (delta < 60) return `-${String(delta).padStart(2, "0")}s`;
  if (delta < 3600) {
    const mins = Math.floor(delta / 60);
    const secs = delta % 60;
    return `-${String(mins).padStart(2, "0")}m${String(secs).padStart(2, "0")}s`;
  }
  const hrs = Math.floor(delta / 3600);
  const mins = Math.floor((delta % 3600) / 60);
  return `-${hrs}h${String(mins).padStart(2, "0")}m`;
}

export function getActiveHttpTabDomain(): string {
  const detail = state.activeDetail;
  if (!detail) return "";
  const activeTab = detail.tabs.find((t) => t.id === state.activeTabId && t.is_open);
  if (!activeTab || !/^https?:/i.test(activeTab.url)) return "";
  return extractDomain(activeTab.url);
}

export function assembleTelemetryPreviewText(
  draft: FeedbackDraftState,
  opts?: { activeTabDomain?: string }
): string {
  const nowMs = Date.now();
  const appVer = state.appUpdateStatus.currentVersion || "0.5.3";
  const sidecarVer = state.sidecar.version || "unknown";
  const originNow = state.activeDetail?.conversation.origin ?? "home";
  const openTabsCount = (state.activeDetail?.tabs ?? []).filter((t) => t.is_open).length;
  const activeDom = (opts?.activeTabDomain ?? "").trim();

  const lines: string[] = [
    "=== Satz Browser Diagnostics (Scrubbed) ===",
    `App Version: ${appVer} | Sidecar: ${sidecarVer} (${state.sidecar.online ? "online" : "offline"})`,
    `UI Locale: ${getUiLocale()} | Theme: ${getUiThemePref()} | Layout: ${getUiLayoutPref()}`,
    `Active Surface: ${originNow} | Compare: ${state.compareMode ? "on" : "off"} | Open Tabs: ${openTabsCount} | Model: ${state.selectedModel}`,
  ];
  if (draft.includeCurrentDomain && activeDom) {
    lines.push(`Active Site Domain: ${activeDom}`);
  }

  if (state.uiErrors.length > 0) {
    lines.push("");
    lines.push(`--- Recent Frontend Errors (${Math.min(10, state.uiErrors.length)}) ---`);
    for (const err of state.uiErrors.slice(-10)) {
      const tm = new Date(err.ts * 1000).toISOString();
      lines.push(`${tm} [${err.scope}] ${scrubTelemetryText(err.message, 180)}`);
    }
  }

  const recentCrumbs = CLIENT_BREADCRUMBS.slice(-18);
  if (recentCrumbs.length > 0) {
    lines.push("");
    lines.push(`--- Client Breadcrumbs Leading Up To Report (${recentCrumbs.length}) ---`);
    for (const c of recentCrumbs) {
      const st = c.ok ? "OK" : "ERR";
      const dur = c.durationMs != null ? ` ${Math.round(c.durationMs)}ms` : "";
      const errPart = c.errorCode ? ` err=${c.errorCode}` : "";
      const mParts = c.metrics
        ? Object.entries(c.metrics)
            .slice(0, 4)
            .map(([k, v]) => `${k}=${String(v)}`)
            .join(", ")
        : "";
      const mStr = mParts ? ` [${mParts}]` : "";
      lines.push(`${formatOffsetLabel(nowMs, c.tsMs)} | ${c.subsystem}.${c.eventName} | ${st}${dur}${errPart}${mStr}`);
    }
  }

  lines.push("");
  if (draft.telemetryContext?.formatted_text) {
    lines.push(draft.telemetryContext.formatted_text);
  } else if (draft.telemetryLoading) {
    lines.push("(Loading sidecar telemetry context...)");
  } else {
    lines.push("(Sidecar telemetry context unavailable - sidecar may be offline or restarting)");
  }
  return lines.join("\n");
}

export function assembleFeedbackEmailBody(
  draft: FeedbackDraftState,
  opts?: { activeTabDomain?: string; includeInlineEvalContent?: boolean }
): string {
  if (draft.kind === "eval") {
    const appVer = state.appUpdateStatus.currentVersion || "0.6.1";
    const note = draft.description.trim();
    const parts: string[] = [];
    if (note) {
      parts.push(note);
      parts.push("");
    }
    if (draft.evalExport?.summary_text) {
      parts.push(draft.evalExport.summary_text);
    } else if (draft.evalSummary) {
      const s = draft.evalSummary;
      parts.push("=== Satz Eval Log Export (Plaintext) ===");
      parts.push(`Date range (local): ${s.start_date} to ${s.end_date} (tz_offset_min=${s.tz_offset_min})`);
      parts.push(`Exchanges: ${s.count} (~${Math.max(1, Math.round(s.estimated_bytes / 1024))} KB)`);
    } else {
      parts.push(`Date range (local): ${draft.evalStartDate || getLocalDateString()} to ${draft.evalEndDate || getLocalDateString()}`);
    }
    parts.push(`App Version: ${appVer} | Sidecar: ${state.sidecar.version || "unknown"}`);
    if (
      opts?.includeInlineEvalContent &&
      draft.evalExport?.content &&
      draft.evalExport.content.length <= 16000
    ) {
      parts.push("");
      parts.push(`--- ${draft.evalExport.filename} ---`);
      parts.push(draft.evalExport.content.trimEnd());
    } else if (draft.evalExport?.filename && opts?.includeInlineEvalContent) {
      parts.push("");
      parts.push(`(Use "Save .jsonl" to attach ${draft.evalExport.filename} to this email.)`);
    }
    return parts.join("\n");
  }

  const desc = draft.description.trim() || "(no description provided)";
  const parts: string[] = [desc];
  const activeDom = (opts?.activeTabDomain ?? "").trim();

  if (draft.includeTelemetry) {
    parts.push("");
    parts.push(assembleTelemetryPreviewText(draft, { activeTabDomain: activeDom }));
  } else {
    const appVer = state.appUpdateStatus.currentVersion || "0.6.1";
    const metaParts = [
      `Satz v${appVer}`,
      `Locale: ${getUiLocale()}`,
      `Model: ${state.selectedModel}`,
    ];
    if (draft.includeCurrentDomain && activeDom) {
      metaParts.push(`Domain: ${activeDom}`);
    }
    parts.push("");
    parts.push(`---`);
    parts.push(metaParts.join(" | "));
  }
  return parts.join("\n");
}

export function assembleCompleteExternalEmailText(
  to: string,
  subject: string,
  body: string
): string {
  return [`To: ${to}`, `Subject: ${subject}`, "", body].join("\n");
}

export function buildSafeMailtoUri(
  to: string,
  subject: string,
  body: string,
  pasteHint: string
): { uri: string; truncated: boolean } {
  const MAX_MAILTO_URI = 1800;
  const encodeParam = (val: string) => encodeURIComponent(val);
  const full = `mailto:${encodeURIComponent(to)}?subject=${encodeParam(subject)}&body=${encodeParam(body)}`;
  if (full.length <= MAX_MAILTO_URI) {
    return { uri: full, truncated: false };
  }
  const shortUri = `mailto:${encodeURIComponent(to)}?subject=${encodeParam(subject)}&body=${encodeParam(pasteHint)}`;
  return { uri: shortUri, truncated: true };
}

export function buildWebmailComposeUrl(
  provider: "gmail" | "outlook",
  to: string,
  subject: string,
  body: string,
  pasteHint: string
): { url: string; truncated: boolean } {
  const MAX_WEBMAIL_URL = 1650;
  const makeUrl = (bText: string) => {
    if (provider === "gmail") {
      const qs = new URLSearchParams({
        view: "cm",
        fs: "1",
        to,
        su: subject,
        body: bText,
      });
      return `https://mail.google.com/mail/?${qs.toString()}`;
    }
    const qs = new URLSearchParams({
      to,
      subject,
      body: bText,
    });
    return `https://outlook.live.com/mail/0/deeplink/compose?${qs.toString()}`;
  };
  const fullUrl = makeUrl(body);
  if (fullUrl.length <= MAX_WEBMAIL_URL) {
    return { url: fullUrl, truncated: false };
  }
  return { url: makeUrl(pasteHint), truncated: true };
}
