import {
  apiEnsureMailConversation,
  sidecarAddMailAccount,
  sidecarApplyContactsCleanup,
  sidecarBackfillContacts,
  sidecarConfirmMailSend,
  sidecarConnectGmailOAuth,
  sidecarDeleteContact,
  sidecarDraftMailReply,
  sidecarExportContacts,
  sidecarGetContactsCleanup,
  sidecarGetMailAccounts,
  sidecarGetMailEval,
  sidecarGetMailEvalReport,
  sidecarGetMailLane,
  sidecarGetMailMessage,
  sidecarGetMailMessageHtml,
  sidecarGetMailOutboxStatus,
  sidecarGetMailTriage,
  sidecarHideMailMessage,
  sidecarImportContacts,
  sidecarImportGoogleContacts,
  sidecarLabelMailEval,
  sidecarLabelMailMessage,
  sidecarListContacts,
  sidecarMergeContacts,
  sidecarOpenMailMessage,
  sidecarPrepareMailSend,
  sidecarRemoveMailAccount,
  sidecarSaveContact,
  sidecarSaveMailAttachment,
  sidecarSearchMail,
  sidecarSuggestContacts,
  sidecarSyncMail,
  sidecarTestMailAccount,
  sidecarUndoMailSend,
  sidecarUpdateMailSettings,
} from "./api";
import { icon } from "./design-system/icons";
import { t, tCount } from "./i18n";
import { shouldActivateOnClick } from "./keys";
import {
  bindInlineProfileGateEvents,
  renderInlineProfileGateHtml,
} from "./profile_prompt";
import {
  escapeHtml,
  formatRelativeTime,
  getComposeModelsForPicker,
  getDefaultComposeModelId,
  getModelPrivacySummary,
  getResolvedTheme,
  isAppLocked,
  isContentLanguageAllowed,
  MOD_LABEL,
  state,
  unlockProgressHoldsPrompt,
} from "./state";
import type {
  BrowserTab,
  ContactSuggestion,
  LocalModelId,
  MailComposeDraft,
  MailContact,
  MailPreset,
} from "./types";

const DEFAULT_PRESETS: MailPreset[] = [
  {
    id: "gmail",
    label: "Gmail",
    protocol: "imap",
    in_host: "imap.gmail.com",
    in_port: 993,
    in_security: "ssl",
    smtp_host: "smtp.gmail.com",
    smtp_port: 587,
    smtp_security: "starttls",
  },
  {
    id: "outlook",
    label: "Outlook / Hotmail",
    protocol: "imap",
    in_host: "outlook.office365.com",
    in_port: 993,
    in_security: "ssl",
    smtp_host: "smtp.office365.com",
    smtp_port: 587,
    smtp_security: "starttls",
  },
  {
    id: "icloud",
    label: "iCloud",
    protocol: "imap",
    in_host: "imap.mail.me.com",
    in_port: 993,
    in_security: "ssl",
    smtp_host: "smtp.mail.me.com",
    smtp_port: 587,
    smtp_security: "starttls",
  },
  {
    id: "gmx",
    label: "GMX",
    protocol: "imap",
    in_host: "imap.gmx.net",
    in_port: 993,
    in_security: "ssl",
    smtp_host: "mail.gmx.net",
    smtp_port: 587,
    smtp_security: "starttls",
  },
  {
    id: "webde",
    label: "WEB.DE",
    protocol: "imap",
    in_host: "imap.web.de",
    in_port: 993,
    in_security: "ssl",
    smtp_host: "smtp.web.de",
    smtp_port: 587,
    smtp_security: "starttls",
  },
  {
    id: "custom_imap",
    label: "Custom IMAP",
    protocol: "imap",
    in_host: "",
    in_port: 993,
    in_security: "ssl",
    smtp_host: "",
    smtp_port: 587,
    smtp_security: "starttls",
  },
  {
    id: "custom_pop3",
    label: "Custom POP3",
    protocol: "pop3",
    in_host: "",
    in_port: 995,
    in_security: "ssl",
    smtp_host: "",
    smtp_port: 587,
    smtp_security: "starttls",
  },
];

export interface MailViewActions {
  onOpenEmailMessage: (messageId: string, subject: string) => void;
  onOpenComposeTab: (seed?: {
    account_id?: string;
    to?: string;
    cc?: string;
    subject?: string;
    body?: string;
    in_reply_to?: string;
    references?: string;
    reply_to_message_id?: string;
  }) => void;
  onOpenSiteUrl: (url: string, title: string, activate?: boolean) => void;
  onSelectMailAccount?: (accountId: string | null) => void;
  onAddMailAccount?: () => void;
  onBindEmailReader?: (
    messageId: string,
    detailObj: Record<string, unknown> | undefined,
    scopeEl?: HTMLElement
  ) => void;
  onStartGoogleOAuth?: (payload?: {
    client_id?: string;
    client_secret?: string;
    client_secret_json?: string;
    scopes?: string[] | string;
    connect_gmail?: boolean;
    connect_drive?: boolean;
    connect_contacts?: boolean;
    redirect_port?: number;
  }) => Promise<void>;
  onToast?: (msg: string, variant?: "info" | "danger") => void;
  onExportContactsFile?: (
    filename: string,
    format: "vcard" | "csv",
    content: string
  ) => void | Promise<void>;
  onUnlockProfile?: (profileId: string, pin: string) => void | Promise<void>;
  onUnlockProfileKeychain?: (profileId: string) => void | Promise<void>;
  onCreateProfile?: (name: string, pin: string) => void | Promise<void>;
  onImportProfileFile?: (bundleB64: string, pin: string, localPin?: string) => void | Promise<void>;
  onRefreshState: () => Promise<void>;
}

const pendingPreviewIds = new Set<string>();

/** Normalize a web link extracted from email HTML/text; rejects unsafe schemes. */
export function normalizeEmailLinkUrl(rawHref: string, baseUri?: string): string | null {
  const s = (rawHref || "").replace(/[\r\n\t]+/g, "").trim();
  if (!s || s.startsWith("#")) return null;
  if (/^(javascript|data|vbscript|file|blob|about):/i.test(s)) return null;
  if (/^\/\/[a-z0-9.-]+/i.test(s)) {
    return `https:${s}`;
  }
  if (/^https?:\/\//i.test(s)) {
    return s;
  }
  if (baseUri && /^https?:\/\//i.test(baseUri)) {
    try {
      const resolved = new URL(s, baseUri).toString();
      if (/^https?:\/\//i.test(resolved)) return resolved;
    } catch {
      return null;
    }
  }
  return null;
}

/** Parse mailto: link into Compose draft seed. */
export function parseMailtoHref(rawHref: string): {
  to: string;
  cc?: string;
  subject?: string;
  body?: string;
} {
  const withoutScheme = rawHref.replace(/^mailto:/i, "");
  const qIdx = withoutScheme.indexOf("?");
  const rawTo = qIdx >= 0 ? withoutScheme.slice(0, qIdx) : withoutScheme;
  const query = qIdx >= 0 ? withoutScheme.slice(qIdx + 1) : "";
  const params = new URLSearchParams(query);
  const decode = (v: string | null) => (v ? v.trim() : "");
  return {
    to: decodeURIComponent(rawTo.trim()),
    cc: decode(params.get("cc")) || undefined,
    subject: decode(params.get("subject")) || undefined,
    body: decode(params.get("body")) || undefined,
  };
}

export type MailBodySourceKind = "translated" | "html" | "plain";

export interface MailExtractedLink {
  text: string;
  href: string;
}

export function resolveMailBodySource(opts: {
  showOriginal?: boolean;
  hasTranslatedHtml?: boolean;
  hasHtml?: boolean;
}): MailBodySourceKind {
  if (!opts.showOriginal && opts.hasTranslatedHtml) return "translated";
  if (opts.hasHtml) return "html";
  return "plain";
}

function normalizeEmailLinksList(rawLinks: unknown): MailExtractedLink[] {
  if (!Array.isArray(rawLinks)) return [];
  const out: MailExtractedLink[] = [];
  const seen = new Set<string>();
  for (const item of rawLinks) {
    if (!item || typeof item !== "object") continue;
    const rec = item as Record<string, unknown>;
    const normHref = normalizeEmailLinkUrl(String(rec.href ?? ""));
    if (!normHref || !/^(?:https?:|mailto:)/i.test(normHref)) continue;
    const cleanText = String(rec.text ?? "").replace(/\s+/g, " ").trim().slice(0, 200);
    const dedupeKey = `${cleanText.toLowerCase()}\u0000${normHref}`;
    if (seen.has(dedupeKey)) continue;
    seen.add(dedupeKey);
    out.push({ text: cleanText, href: normHref });
    if (out.length >= 50) break;
  }
  return out;
}

/** Escape plain text and convert http(s)/mailto URLs into safe clickable links. */
function linkifyPlainTextToHtml(text: string): string {
  const urlRe = /(https?:\/\/[^\s<>"')\]}]+|mailto:[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,})/gi;
  let out = "";
  let lastIdx = 0;
  for (const m of text.matchAll(urlRe)) {
    const start = m.index ?? 0;
    let rawUrl = m[0];
    let trailing = "";
    if (/^https?:/i.test(rawUrl)) {
      while (rawUrl.length > 8 && /[.,;:!?)]$/.test(rawUrl)) {
        trailing = rawUrl.slice(-1) + trailing;
        rawUrl = rawUrl.slice(0, -1);
      }
    }
    out += escapeHtml(text.slice(lastIdx, start));
    out += `<a href="${escapeHtml(rawUrl)}" rel="noopener noreferrer">${escapeHtml(rawUrl)}</a>${escapeHtml(trailing)}`;
    lastIdx = start + m[0].length;
  }
  out += escapeHtml(text.slice(lastIdx));
  return out;
}

function linkifyPlainAndAnchorsToHtml(
  text: string,
  links: MailExtractedLink[]
): { bodyHtml: string; unmatched: MailExtractedLink[] } {
  if (!links.length) {
    return { bodyHtml: linkifyPlainTextToHtml(text), unmatched: [] };
  }
  const urlRe = /(https?:\/\/[^\s<>"')\]}]+|mailto:[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,})/gi;
  const ranges: Array<{ start: number; end: number; href: string; label: string }> = [];
  const bareHrefs = new Set<string>();
  const occupied = (s: number, e: number) =>
    ranges.some((r) => !(e <= r.start || s >= r.end));

  for (const m of text.matchAll(urlRe)) {
    const start = m.index ?? 0;
    let rawUrl = m[0];
    if (/^https?:/i.test(rawUrl)) {
      while (rawUrl.length > 8 && /[.,;:!?)]$/.test(rawUrl)) {
        rawUrl = rawUrl.slice(0, -1);
      }
    }
    const end = start + rawUrl.length;
    ranges.push({ start, end, href: rawUrl, label: rawUrl });
    bareHrefs.add(rawUrl);
  }

  const lowerText = text.toLowerCase();
  const unmatched: MailExtractedLink[] = [];
  const seenUnmatchedHref = new Set<string>();
  for (const lk of links) {
    const label = lk.text;
    const isBareInLabel = Boolean(label && bareHrefs.has(label));
    if (isBareInLabel || (!label && bareHrefs.has(lk.href))) {
      continue;
    }
    let placed = false;
    if (label && label.length >= 2) {
      const needleLow = label.toLowerCase();
      let fromIdx = 0;
      while (fromIdx < lowerText.length) {
        const hit = lowerText.indexOf(needleLow, fromIdx);
        if (hit === -1) break;
        const end = hit + label.length;
        if (!occupied(hit, end)) {
          ranges.push({
            start: hit,
            end,
            href: lk.href,
            label: text.slice(hit, end),
          });
          placed = true;
          break;
        }
        fromIdx = hit + 1;
      }
    }
    if (!placed && !bareHrefs.has(lk.href) && !seenUnmatchedHref.has(lk.href)) {
      seenUnmatchedHref.add(lk.href);
      unmatched.push(lk);
    }
  }

  ranges.sort((a, b) => a.start - b.start);
  let bodyHtml = "";
  let cursor = 0;
  for (const r of ranges) {
    if (r.start > cursor) {
      bodyHtml += escapeHtml(text.slice(cursor, r.start));
    }
    bodyHtml += `<a href="${escapeHtml(r.href)}" rel="noopener noreferrer">${escapeHtml(r.label)}</a>`;
    cursor = Math.max(cursor, r.end);
  }
  if (cursor < text.length) {
    bodyHtml += escapeHtml(text.slice(cursor));
  }
  return { bodyHtml, unmatched };
}

const boundEmailDocs = new WeakSet<Document>();
const recentEmailLinkOpens = new Map<string, number>();

export function markEmailLinkOpenedRecently(url: string): void {
  const now = Date.now();
  for (const [k, ts] of recentEmailLinkOpens.entries()) {
    if (now - ts > 1000) recentEmailLinkOpens.delete(k);
  }
  recentEmailLinkOpens.set(url, now);
}

export function consumeRecentEmailLinkOpen(url: string): boolean {
  const ts = recentEmailLinkOpens.get(url);
  if (typeof ts !== "number") return false;
  recentEmailLinkOpens.delete(url);
  return Date.now() - ts < 600;
}

function extractEmailAnchorLabel(anchor: Element): string {
  return (
    anchor.textContent ||
    anchor.getAttribute("aria-label") ||
    anchor.getAttribute("title") ||
    anchor.getAttribute("alt") ||
    anchor.querySelector("img")?.getAttribute("alt") ||
    ""
  )
    .replace(/\s+/g, " ")
    .trim()
    .slice(0, 80);
}

export function findEmailIframeLinkLabel(targetUrl: string): string {
  if (typeof document === "undefined") return "";
  let fallback = "";
  const frames = document.querySelectorAll("iframe.email-frame");
  for (const el of frames) {
    let doc: Document | null = null;
    try {
      doc = (el as HTMLIFrameElement).contentDocument;
    } catch {
      doc = null;
    }
    if (!doc) continue;
    const safeBaseUri =
      doc.baseURI && /^https?:\/\//i.test(doc.baseURI) ? doc.baseURI : undefined;
    try {
      const hovered = doc.querySelector("a:hover[href], area:hover[href]");
      if (hovered) {
        const hUrl = normalizeEmailLinkUrl(readEmailAnchorRawHref(hovered), safeBaseUri);
        if (hUrl === targetUrl) {
          const lbl = extractEmailAnchorLabel(hovered);
          if (lbl) return lbl;
        }
      }
    } catch {
      // ignore :hover selector errors
    }
    if (!fallback) {
      for (const a of doc.querySelectorAll("a[href], area[href], a[xlink\\:href]")) {
        const u = normalizeEmailLinkUrl(readEmailAnchorRawHref(a), safeBaseUri);
        if (u === targetUrl) {
          const lbl = extractEmailAnchorLabel(a);
          if (lbl) {
            fallback = lbl;
            break;
          }
        }
      }
    }
  }
  return fallback;
}

function readEmailAnchorRawHref(anchor: Element): string {
  return (
    anchor.getAttribute("href") ??
    anchor.getAttribute("xlink:href") ??
    ""
  ).trim();
}

/** Intercept link clicks inside sandboxed (no-script, same-origin srcdoc) email frames so links always open as new tabs inside the mail client instead of navigating within the email frame. */
export function bindMailIframeInteractions(
  container: HTMLElement,
  opts: {
    onOpenUrl: (url: string, title: string, activate?: boolean) => void;
    onOpenMailto?: (seed: {
      to: string;
      cc?: string;
      subject?: string;
      body?: string;
    }) => void;
  }
): void {
  container.querySelectorAll("iframe.email-frame").forEach((el) => {
    const iframe = el as HTMLIFrameElement;
    const attach = () => {
      let doc: Document | null = null;
      try {
        doc = iframe.contentDocument;
      } catch {
        return;
      }
      if (!doc || !doc.documentElement) return;
      // Avoid poisoning boundEmailDocs with the transient pre-load about:blank Document before srcdoc parses.
      if (
        iframe.hasAttribute("srcdoc") &&
        (!doc.URL || doc.URL === "about:blank") &&
        (!doc.body || doc.body.childNodes.length === 0)
      ) {
        return;
      }
      if (boundEmailDocs.has(doc)) return;
      boundEmailDocs.add(doc);

      const safeBaseUri =
        doc.baseURI && /^https?:\/\//i.test(doc.baseURI) ? doc.baseURI : undefined;

      const annotateAnchors = () => {
        if (!doc) return;
        doc.querySelectorAll("a[href], area[href], a[xlink\\:href]").forEach((a) => {
          const href = readEmailAnchorRawHref(a);
          // Prevent sandbox="allow-same-origin" (without allow-popups) from dropping target="_blank" before navigation policy runs on WKWebView.
          if (a.hasAttribute("target")) {
            a.removeAttribute("target");
          }
          const webUrl = normalizeEmailLinkUrl(href, safeBaseUri);
          if (webUrl) {
            a.setAttribute("rel", "noopener noreferrer");
            if (!a.getAttribute("title")) {
              a.setAttribute("title", t("mail.open_conv_link", { url: webUrl }));
            }
            (a as HTMLElement).style.cursor = "pointer";
          }
        });
      };
      annotateAnchors();
      if (doc.readyState === "loading") {
        doc.addEventListener("DOMContentLoaded", annotateAnchors, { once: true });
      }

      const handleAnchorActivate = (ev: MouseEvent) => {
        if (ev.type === "auxclick" && ev.button !== 1) return;
        const rawTarget = ev.target as (Element & { nodeType?: number; parentElement?: Element | null }) | null;
        const target =
          rawTarget && (rawTarget.nodeType === 3 || typeof rawTarget.closest !== "function")
            ? (rawTarget.parentElement ?? null)
            : rawTarget;
        const anchor =
          target && typeof target.closest === "function"
            ? target.closest("a[href], area[href], a[xlink\\:href]")
            : null;
        if (!anchor) return;
        const rawHref = readEmailAnchorRawHref(anchor);
        ev.preventDefault();
        ev.stopPropagation();

        if (!rawHref) return;
        if (rawHref.startsWith("#")) {
          const targetId = rawHref.slice(1);
          if (targetId && doc) {
            const targetEl =
              doc.getElementById(targetId) ??
              doc.querySelector(`[name="${CSS.escape(targetId)}"]`);
            targetEl?.scrollIntoView({ block: "nearest" });
          }
          return;
        }

        if (/^mailto:/i.test(rawHref)) {
          opts.onOpenMailto?.(parseMailtoHref(rawHref));
          return;
        }

        const docBase =
          doc?.baseURI && /^https?:\/\//i.test(doc.baseURI) ? doc.baseURI : safeBaseUri;
        const webUrl = normalizeEmailLinkUrl(rawHref, docBase);
        if (webUrl) {
          const label = extractEmailAnchorLabel(anchor);
          markEmailLinkOpenedRecently(webUrl);
          opts.onOpenUrl(
            webUrl,
            label,
            ev.type === "auxclick" ? false : shouldActivateOnClick(ev)
          );
        }
      };

      doc.addEventListener(
        "mousedown",
        (ev) => {
          if (ev.button === 1) {
            const rawTarget = ev.target as (Element & { nodeType?: number; parentElement?: Element | null }) | null;
            const target =
              rawTarget && (rawTarget.nodeType === 3 || typeof rawTarget.closest !== "function")
                ? (rawTarget.parentElement ?? null)
                : rawTarget;
            if (target && typeof target.closest === "function" && target.closest("a[href], area[href], a[xlink\\:href]")) {
              ev.preventDefault();
            }
          }
        },
        true
      );
      doc.addEventListener("click", handleAnchorActivate, true);
      doc.addEventListener("auxclick", handleAnchorActivate, true);
      doc.addEventListener(
        "keydown",
        (ev) => {
          const mod = ev.ctrlKey || ev.metaKey;
          if (ev.key === "Escape" || (mod && !ev.altKey)) {
            const kLow = ev.key.toLowerCase();
            if (
              ev.key === "Escape" ||
              kLow === "w" ||
              ev.code === "KeyW" ||
              kLow === "t" ||
              kLow === "n" ||
              kLow === "k" ||
              kLow === "l" ||
              (ev.shiftKey && (kLow === "b" || ev.code === "KeyB")) ||
              kLow === "j" ||
              kLow === "m" ||
              kLow === "d" ||
              /^[1-9]$/.test(kLow)
            ) {
              ev.preventDefault();
              ev.stopPropagation();
              window.dispatchEvent(
                new KeyboardEvent("keydown", {
                  key: ev.key,
                  code: ev.code,
                  ctrlKey: ev.ctrlKey,
                  metaKey: ev.metaKey,
                  shiftKey: ev.shiftKey,
                  altKey: ev.altKey,
                  bubbles: true,
                  cancelable: true,
                })
              );
            }
          }
        },
        true
      );
      doc.addEventListener(
        "submit",
        (ev) => {
          ev.preventDefault();
          ev.stopPropagation();
        },
        true
      );
    };

    iframe.addEventListener("load", attach);
    iframe.contentDocument?.addEventListener("DOMContentLoaded", attach);
    attach();
  });
}

/** Build sandboxed HTML srcdoc synced with the resolved UI theme without inline hex tokens. */
export function buildMailIframeSrcdoc(
  rawHtml: string | undefined,
  plainFallback: string,
  csp: string,
  links?: MailExtractedLink[]
): string {
  const hasDom =
    typeof document !== "undefined" && typeof getComputedStyle === "function";
  const resolvedTheme = hasDom ? getResolvedTheme() : "light";
  const cs = hasDom ? getComputedStyle(document.documentElement) : null;
  const panelBg = cs?.getPropertyValue("--solid").trim() || "Canvas";
  const inkColor = cs?.getPropertyValue("--ink").trim() || "CanvasText";
  const mutedColor = cs?.getPropertyValue("--muted").trim() || "GrayText";
  const accentColor = cs?.getPropertyValue("--accent").trim() || "LinkText";
  const lineColor = cs?.getPropertyValue("--line").trim() || "GrayText";
  const themeMeta = `<meta name="color-scheme" content="${resolvedTheme}">`;
  const themeOverrideCss = `<style>
    html, body { background: ${panelBg} !important; color: ${inkColor} !important; font-family: 'Inter', system-ui, sans-serif !important; font-size: 14px; line-height: 1.55; margin: 0; padding: 16px; }
    body *, font, span, div, p, td, th, li, h1, h2, h3, h4, h5, h6, pre { color: ${inkColor} !important; -webkit-text-stroke-color: ${inkColor} !important; background-color: transparent !important; }
    a, a * { color: ${accentColor} !important; text-decoration: underline !important; cursor: pointer !important; }
    pre { white-space: pre-wrap; word-break: break-word; font-family: inherit !important; margin: 0; }
    code, kbd { font-family: 'JetBrains Mono', monospace; }
    blockquote { border-left: 2px solid ${lineColor} !important; margin: 8px 0; padding-left: 12px; color: ${mutedColor} !important; }
    .mail-plain-links { margin-top: 14px; padding-top: 12px; border-top: 1px solid ${lineColor} !important; }
    .mail-plain-links h3 { margin: 0 0 6px; font-size: 12px; text-transform: uppercase; letter-spacing: 0.06em; color: ${mutedColor} !important; }
    .mail-plain-links ul { margin: 0; padding-left: 18px; display: grid; gap: 4px; }
  </style>`;

  if (rawHtml) {
    const safeHtml = rawHtml
      .replace(/<meta[^>]*http-equiv\s*=\s*["']?refresh["']?[^>]*>/gi, "")
      .replace(/(<(?:a|area)\b[^>]*?)\s+target\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)/gi, "$1");
    return `<meta http-equiv="Content-Security-Policy" content="${escapeHtml(csp)}">${themeMeta}${safeHtml}${themeOverrideCss}`;
  }
  if (!plainFallback) return "";
  const safeLinks = normalizeEmailLinksList(links);
  const { bodyHtml, unmatched } = linkifyPlainAndAnchorsToHtml(plainFallback, safeLinks);
  const linksSection =
    unmatched.length > 0
      ? `<section class="mail-plain-links"><h3>${escapeHtml(t("mail.links_in_email"))}</h3><ul>${unmatched
          .map(
            (lk) =>
              `<li><a href="${escapeHtml(lk.href)}" rel="noopener noreferrer">${escapeHtml(lk.text || lk.href)}</a></li>`
          )
          .join("")}</ul></section>`
      : "";
  const fallbackDoc = `<!DOCTYPE html><html><head><meta charset="utf-8">${themeMeta}${themeOverrideCss}</head><body><pre>${bodyHtml}</pre>${linksSection}</body></html>`;
  return `<meta http-equiv="Content-Security-Policy" content="${escapeHtml(csp)}">${fallbackDoc}`;
}

function getInitials(nameOrEmail: string): string {
  const cleaned = nameOrEmail.trim();
  if (!cleaned) return "M";
  const parts = cleaned.split(/[\s.@_-]+/).filter(Boolean);
  if (parts.length >= 2) {
    return `${parts[0][0]}${parts[1][0]}`.toUpperCase();
  }
  return cleaned.slice(0, 2).toUpperCase();
}

function renderStatusBannerHtml(
  msg: string,
  explicitVariant?: "info" | "good" | "danger",
  bannerAttr?: string
): string {
  const low = msg.toLowerCase();
  const localizedErrPrefixes = [
    t("common.error_prefix"),
    t("mail.err_linking_gmail", { error: "" }).trim(),
    t("mail.err_test_failed", { error: "" }).trim(),
    t("mail.err_adding_acct", { error: "" }).trim(),
    t("mail.err_sync", { error: "" }).trim(),
    t("mail.err_sync_failed", { error: "" }).trim(),
    t("mail.err_remove_failed", { error: "" }).trim(),
    t("mail.err_draft", { error: "" }).trim(),
    t("mail.err_send_prepare", { error: "" }).trim(),
    t("mail.err_send_rejected", { error: "" }).trim(),
    t("mail.err_undo_failed", { error: "" }).trim(),
    t("mail.err_send_failed_detail", { error: "" }).trim(),
  ].filter((p) => p.length > 0);
  const inferredDanger =
    low.includes("error") ||
    low.includes("failed") ||
    low.includes("rejected") ||
    localizedErrPrefixes.some((p) => low.startsWith(p.toLowerCase()));
  const variant = explicitVariant ?? (inferredDanger ? "danger" : "info");
  const cls = variant === "danger" ? "banner danger" : variant === "good" ? "banner good" : "banner";
  const lead = variant === "good" ? `<i class="dot"></i>` : "";
  return `<div class="${cls}"${bannerAttr ? ` ${bannerAttr}` : ""}>${lead}<span>${escapeHtml(msg)}</span></div>`;
}

export async function refreshMailState(
  onProgress?: (detail: string, statusLine?: string) => void
): Promise<void> {
  onProgress?.(t("profile.detail_mail_accounts"), t("profile.status_loading_mail"));
  const acctRes = await sidecarGetMailAccounts();
  state.mailAccounts = acctRes.accounts ?? [];
  if (
    state.mailActiveAccountId &&
    !state.mailAccounts.some((a) => a.id === state.mailActiveAccountId)
  ) {
    state.mailActiveAccountId = null;
  }
  state.mailPresets =
    acctRes.presets && acctRes.presets.length > 0
      ? acctRes.presets
      : DEFAULT_PRESETS;
  // Reset cached site-tab promo codes so active merchant tabs re-query updated codes
  state.siteTabPromoCodes = {};

  if (acctRes.unlocked && state.mailAccounts.length > 0) {
    onProgress?.(t("profile.detail_mail_lanes"), t("profile.status_loading_mail"));
    await apiEnsureMailConversation();
    const laneRes = await sidecarGetMailLane(
      state.mailActiveLane,
      0,
      state.mailActiveAccountId
    );
    state.mailCounts = laneRes.counts ?? {
      inbox_unread: 0,
      pings: 0,
      orders: 0,
      promos: 0,
    };
    state.mailLaneRows = laneRes.rows ?? [];
    state.mailLaneGroups = laneRes.groups ?? [];
    if (laneRes.classifier) {
      state.mailClassifierInfo = laneRes.classifier;
    }
    state.mailOnboardingCandidates = laneRes.onboarding_candidates ?? [];
    if (state.mailActiveLane === "inbox") {
      state.mailInboxRows = laneRes.rows ?? [];
    }
    onProgress?.(t("profile.detail_mail_triage"), t("profile.status_loading_mail"));
    const [triageRes] = await Promise.all([
      sidecarGetMailTriage(state.mailActiveAccountId),
      refreshContactsCache(),
    ]);
    if (triageRes.ok) {
      state.mailTriageOverview = triageRes.overview ?? "";
      state.mailTriageSources = triageRes.sources ?? [];
    }
  } else {
    state.mailLaneRows = [];
    state.mailLaneGroups = [];
    state.mailCounts = { inbox_unread: 0, pings: 0, orders: 0, promos: 0 };
    state.mailOnboardingCandidates = [];
    state.mailTriageOverview = "";
    state.mailTriageSources = [];
    state.mailContactsOpen = false;
    state.mailContactsItems = [];
    state.mailContactsCounts = { active: 0, pinned: 0, suggested: 0, hidden: 0 };
    state.mailContactsCleanup = null;
    state.mailContactsSelectedId = null;
    state.mailContactsAddingNew = false;
    state.mailContactsByEmail = {};
    state.mailContactsNotice = "";
  }
}

function indexContactsByEmail(contacts: MailContact[], reset = false): void {
  if (reset) {
    state.mailContactsByEmail = {};
  }
  for (const ct of contacts) {
    for (const em of ct.emails ?? []) {
      const key = String(em.email || "").trim().toLowerCase();
      if (key) {
        state.mailContactsByEmail[key] = ct;
      }
    }
    const prim = String(ct.primary_email || "").trim().toLowerCase();
    if (prim) {
      state.mailContactsByEmail[prim] = ct;
    }
  }
}

export async function refreshContactsCache(): Promise<void> {
  if (!state.knowledge.profile?.unlocked) return;
  const tab = state.mailContactsTab;
  const statusFilter =
    tab === "suggested" ? "suggested" : tab === "pinned" || tab === "active" ? "active" : "all";
  const [viewRes, allRes] = await Promise.all([
    sidecarListContacts({
      q: state.mailContactsQuery.trim(),
      status: state.mailContactsOpen ? statusFilter : "active",
      pinned: state.mailContactsOpen && tab === "pinned" ? true : undefined,
      limit: 300,
    }),
    state.mailContactsOpen && tab !== "active"
      ? Promise.resolve(null)
      : sidecarListContacts({ status: "all", limit: 300 }),
  ]);
  if (allRes?.ok) {
    state.mailContactsCounts = allRes.counts;
    indexContactsByEmail(allRes.contacts, true);
  }
  if (viewRes.ok) {
    state.mailContactsItems = viewRes.contacts;
    state.mailContactsCounts = viewRes.counts;
    indexContactsByEmail(viewRes.contacts, false);
  }
  if (state.mailContactsOpen && tab === "cleanup") {
    const cleanRes = await sidecarGetContactsCleanup();
    if (cleanRes) {
      state.mailContactsCleanup = cleanRes;
    }
  }
}

export function renderMailAccountsSectionHtml(): string {
  const unlocked = Boolean(state.knowledge.profile?.unlocked);
  const presets =
    state.mailPresets.length > 0 ? state.mailPresets : DEFAULT_PRESETS;
  const accounts = state.mailAccounts ?? [];

  if (!unlocked) {
    return `
      <div class="section">
        <div class="label"><span>${escapeHtml(t("mail.accounts_title"))}</span><span class="end">${escapeHtml(t("mail.vault_locked"))}</span></div>
        <div class="muted">${escapeHtml(t("mail.vault_locked_desc"))}</div>
      </div>
    `;
  }

  return `
    <div class="section" id="mail-accounts-panel">
      <div class="label">
        <span>${escapeHtml(t("mail.accounts_title"))}</span>
        <span class="ct">${accounts.length}</span>
        <span class="end">
          <button
            id="mail-toggle-eval-btn"
            type="button"
            class="btn btn--ghost btn--s ${state.mailEvalOpen ?"on" : ""}"
          >${escapeHtml(t("mail.eval_mode_200"))}</button>
          <button id="mail-sync-all-btn" type="button" class="btn btn--ghost btn--s" ${state.mailSyncing ? 'disabled aria-busy="true"' : ""}>${escapeHtml(state.mailSyncing && !state.mailSyncingAccountId ? t("common.syncing") : t("mail.sync_now"))}</button>
        </span>
      </div>
      ${state.mailEvalOpen ? renderMailEvalPanelHtml() : ""}
      ${
        state.mailStatusMessage
          ? renderStatusBannerHtml(state.mailStatusMessage)
          : ""
      }
      ${
        accounts.length === 0
          ? `<div class="muted">${escapeHtml(t("mail.no_accounts"))}</div>`
          : `
          <div class="table-wrap">
            <table class="table">
              <thead>
                <tr>
                  <th>${escapeHtml(t("mail.col_account"))}</th>
                  <th>${escapeHtml(t("mail.col_incoming"))}</th>
                  <th>${escapeHtml(t("mail.col_outgoing"))}</th>
                  <th>${escapeHtml(t("mail.col_vault"))}</th>
                  <th class="num">${escapeHtml(t("mail.col_messages"))}</th>
                  <th>${escapeHtml(t("mail.col_status"))}</th>
                  <th>${escapeHtml(t("mail.col_actions"))}</th>
                </tr>
              </thead>
              <tbody>
                ${accounts
                  .map((a) => {
                    const statusDot = a.auth_failed
                      ? `<span class="dot danger"></span>`
                      : a.last_error
                        ? `<span class="dot warn"></span>`
                        : `<span class="dot"></span>`;
                    const statusText = a.auth_failed
                      ? escapeHtml(t("mail.auth_failed"))
                      : a.last_error
                        ? escapeHtml(a.last_error.slice(0, 48))
                        : a.last_sync_at > 0
                          ? escapeHtml(t("mail.synced_age", { age: formatRelativeTime(String(Math.floor(a.last_sync_at))) }))
                          : escapeHtml(t("mail.ready"));
                    return `
                  <tr>
                    <td><b>${escapeHtml(a.label)}</b> · ${escapeHtml(a.email)} ${a.auth_type === "oauth2" ? `<span class="badge good">${escapeHtml(t("mail.google_oauth_badge"))}</span>` : ""}</td>
                    <td>${escapeHtml(a.protocol.toUpperCase())} ${escapeHtml(a.in_host)}:${a.in_port} (${escapeHtml(a.in_security)})</td>
                    <td>SMTP ${escapeHtml(a.smtp_host)}:${a.smtp_port} (${escapeHtml(a.smtp_security)})</td>
                    <td class="muted">${escapeHtml(a.vault_prefix)}</td>
                    <td class="num">${a.message_count ?? 0}</td>
                    <td><span class="status">${statusDot}<span>${statusText}</span></span></td>
                    <td>
                      <button type="button" class="btn btn--ghost btn--s" data-mail-test-acct="${escapeHtml(a.id)}">${escapeHtml(t("mail.test_btn"))}</button>
                      <button type="button" class="btn btn--ghost btn--s" data-mail-sync-acct="${escapeHtml(a.id)}" ${state.mailSyncing ? 'disabled aria-busy="true"' : ""}>${escapeHtml(state.mailSyncing && state.mailSyncingAccountId === a.id ? t("common.syncing") : t("mail.sync_btn"))}</button>
                      <button type="button" class="btn btn--ghost btn--s" data-mail-remove-acct="${escapeHtml(a.id)}">${escapeHtml(t("mail.remove_btn"))}</button>
                    </td>
                  </tr>
                `;
                  })
                  .join("")}
              </tbody>
            </table>
          </div>
        `
      }

      <div class="card">
        <div class="card-h">
          <b>${escapeHtml(t("mail.add_account_title"))}</b>
          <span class="end muted">${escapeHtml(t("mail.vault_note"))}</span>
        </div>
        ${
          state.googleOAuthStatus?.signed_in
            ? `<div class="form-row">
                <span class="badge good">${escapeHtml(t("mail.google_signed_in", { email: state.googleOAuthStatus.email }))}</span>
                <button id="mail-google-connect-btn" type="button" class="btn btn--primary">${escapeHtml(t("mail.connect_gmail", { email: state.googleOAuthStatus.email }))}</button>
              </div>`
            : `<div class="form-row">
                <input id="mail-google-client-id" class="input" type="text" spellcheck="false" autocomplete="off" placeholder="${escapeHtml(state.googleOAuthStatus?.configured ? t("mail.google_cid_saved_ph", { masked: state.googleOAuthStatus.masked_client_id }) : t("mail.google_cid_ph"))}" />
                <input id="mail-google-client-secret" class="input" type="password" spellcheck="false" autocomplete="off" placeholder="${escapeHtml(state.googleOAuthStatus?.configured ? t("mail.google_csec_saved_ph") : t("mail.google_csec_ph"))}" />
                <button id="mail-google-oauth-btn" type="button" class="btn btn--primary">${escapeHtml(t("mail.google_signin_tab_btn"))}</button>
              </div>`
        }
        <div class="form-row">
          <select id="mail-preset-select" class="select">
            ${presets
              .map(
                (p) =>
                  `<option value="${escapeHtml(p.id)}">${escapeHtml(p.label)} (${p.protocol.toUpperCase()})</option>`
              )
              .join("")}
          </select>
          <input id="mail-acct-email" class="input" type="text" placeholder="${escapeHtml(t("mail.email_ph"))}" />
          <input id="mail-acct-label" class="input" type="text" placeholder="${escapeHtml(t("mail.label_ph"))}" value="" />
          <input id="mail-acct-password" class="input" type="password" placeholder="${escapeHtml(t("mail.password_ph"))}" />
        </div>
        <div class="form-row">
          <select id="mail-acct-protocol" class="select">
            <option value="imap">IMAP</option>
            <option value="pop3">${escapeHtml(t("mail.pop3_leave"))}</option>
          </select>
          <input id="mail-acct-in-host" class="input" type="text" placeholder="${escapeHtml(t("mail.in_host_ph"))}" value="imap.gmail.com" />
          <input id="mail-acct-in-port" class="input" type="number" placeholder="993" value="993" />
          <select id="mail-acct-in-sec" class="select">
            <option value="ssl">SSL</option>
            <option value="starttls">STARTTLS</option>
          </select>
        </div>
        <div class="form-row">
          <input id="mail-acct-smtp-host" class="input" type="text" placeholder="${escapeHtml(t("mail.smtp_host_ph"))}" value="smtp.gmail.com" />
          <input id="mail-acct-smtp-port" class="input" type="number" placeholder="587" value="587" />
          <select id="mail-acct-smtp-sec" class="select">
            <option value="starttls">STARTTLS</option>
            <option value="ssl">SSL</option>
          </select>
          <button id="mail-form-test-btn" type="button" class="btn">${escapeHtml(t("mail.test_btn"))}</button>
          <button id="mail-form-add-btn" type="button" class="btn btn--primary">${escapeHtml(t("mail.add_account_btn"))}</button>
        </div>
      </div>
    </div>
  `;
}

export function bindMailAccountsEvents(
  container: HTMLElement,
  onChanged: () => Promise<void>,
  onStartGoogleOAuth?: (payload?: {
    client_id?: string;
    client_secret?: string;
    client_secret_json?: string;
    scopes?: string[] | string;
    connect_gmail?: boolean;
    redirect_port?: number;
  }) => Promise<void>
): void {
  const presets =
    state.mailPresets.length > 0 ? state.mailPresets : DEFAULT_PRESETS;

  const presetSelect = container.querySelector(
    "#mail-preset-select"
  ) as HTMLSelectElement | null;
  const labelInput = container.querySelector(
    "#mail-acct-label"
  ) as HTMLInputElement | null;
  const emailInput = container.querySelector(
    "#mail-acct-email"
  ) as HTMLInputElement | null;
  const passwordInput = container.querySelector(
    "#mail-acct-password"
  ) as HTMLInputElement | null;
  const protocolSelect = container.querySelector(
    "#mail-acct-protocol"
  ) as HTMLSelectElement | null;
  const inHostInput = container.querySelector(
    "#mail-acct-in-host"
  ) as HTMLInputElement | null;
  const inPortInput = container.querySelector(
    "#mail-acct-in-port"
  ) as HTMLInputElement | null;
  const inSecSelect = container.querySelector(
    "#mail-acct-in-sec"
  ) as HTMLSelectElement | null;
  const smtpHostInput = container.querySelector(
    "#mail-acct-smtp-host"
  ) as HTMLInputElement | null;
  const smtpPortInput = container.querySelector(
    "#mail-acct-smtp-port"
  ) as HTMLInputElement | null;
  const smtpSecSelect = container.querySelector(
    "#mail-acct-smtp-sec"
  ) as HTMLSelectElement | null;

  presetSelect?.addEventListener("change", () => {
    const p = presets.find((x) => x.id === presetSelect.value);
    if (!p) return;
    if (protocolSelect) protocolSelect.value = p.protocol;
    if (inHostInput) inHostInput.value = p.in_host;
    if (inPortInput) inPortInput.value = String(p.in_port);
    if (inSecSelect) inSecSelect.value = p.in_security;
    if (smtpHostInput) smtpHostInput.value = p.smtp_host;
    if (smtpPortInput) smtpPortInput.value = String(p.smtp_port);
    if (smtpSecSelect) smtpSecSelect.value = p.smtp_security;
  });

  const collectFormPayload = (): Record<string, unknown> => {
    const emailVal = emailInput?.value.trim() ?? "";
    const customLabel = labelInput?.value.trim() ?? "";
    return {
      preset: presetSelect?.value ?? "gmail",
      label: customLabel || emailVal || "Mail",
      email: emailVal,
      password: passwordInput?.value ?? "",
      protocol: protocolSelect?.value ?? "imap",
      in_host: inHostInput?.value.trim() ?? "",
      in_port: Number(inPortInput?.value ?? 993),
      in_security: inSecSelect?.value ?? "ssl",
      smtp_host: smtpHostInput?.value.trim() ?? "",
      smtp_port: Number(smtpPortInput?.value ?? 587),
      smtp_security: smtpSecSelect?.value ?? "starttls",
    };
  };

  container
    .querySelector("#mail-google-oauth-btn")
    ?.addEventListener("click", () => {
      if (!onStartGoogleOAuth) return;
      const cid = (container.querySelector("#mail-google-client-id") as HTMLInputElement | null)?.value.trim() ?? "";
      const csec = (container.querySelector("#mail-google-client-secret") as HTMLInputElement | null)?.value.trim() ?? "";
      void onStartGoogleOAuth({
        client_id: cid || undefined,
        client_secret: csec || undefined,
        scopes: ["openid", "email", "profile", "https://mail.google.com/"],
        connect_gmail: true,
      });
    });

  container
    .querySelector("#mail-google-connect-btn")
    ?.addEventListener("click", async () => {
      state.mailStatusMessage = t("mail.status_linking_gmail");
      await onChanged();
      const res = await sidecarConnectGmailOAuth();
      if (res.ok) {
        await apiEnsureMailConversation();
        state.mailStatusMessage = t("mail.status_gmail_connected");
        await refreshMailState();
      } else {
        state.mailStatusMessage = t("mail.err_linking_gmail", {
          error: res.error ?? t("mail.err_failed"),
        });
      }
      await onChanged();
    });

  container
    .querySelector("#mail-form-test-btn")
    ?.addEventListener("click", async () => {
      state.mailStatusMessage = t("mail.status_testing_form");
      await onChanged();
      const res = await sidecarTestMailAccount(collectFormPayload());
      if (res.ok) {
        state.mailStatusMessage = t("mail.status_test_passed");
      } else {
        state.mailStatusMessage = t("mail.err_test_failed", {
          error: res.error ?? t("mail.err_unknown"),
        });
      }
      await onChanged();
    });

  container
    .querySelector("#mail-form-add-btn")
    ?.addEventListener("click", async () => {
      const payload = collectFormPayload();
      state.mailStatusMessage = t("mail.status_adding_acct");
      await onChanged();
      const res = await sidecarAddMailAccount(payload);
      if (res.ok) {
        await apiEnsureMailConversation();
        state.mailStatusMessage = t("mail.status_added_acct", {
          vault: res.vault_prefix ?? "vault",
        });
        await refreshMailState();
      } else {
        state.mailStatusMessage = t("mail.err_adding_acct", {
          error: res.error ?? t("mail.err_failed"),
        });
      }
      await onChanged();
    });

  const runPanelMailSync = async (accountId?: string): Promise<void> => {
    if (state.mailSyncing) return;
    state.mailSyncing = true;
    state.mailSyncingAccountId = accountId ?? null;
    state.mailStatusMessage = accountId
      ? t("mail.status_syncing_acct", { id: accountId })
      : t("mail.status_syncing_all");
    await onChanged();
    try {
      const res = await sidecarSyncMail(accountId);
      await refreshMailState();
      if (accountId) {
        state.mailStatusMessage = res.ok
          ? tCount("mail.status_synced_n", res.synced_count ?? 0)
          : t("mail.err_sync_failed", { error: res.error ?? t("mail.err_failed") });
      } else {
        state.mailStatusMessage = res.ok
          ? t("mail.status_sync_complete")
          : t("mail.err_sync", { error: res.error ?? t("mail.err_failed") });
      }
    } catch (err) {
      state.mailStatusMessage = accountId
        ? t("mail.err_sync_failed", { error: String(err) })
        : t("mail.err_sync", { error: String(err) });
    } finally {
      state.mailSyncing = false;
      state.mailSyncingAccountId = null;
      await onChanged();
    }
  };

  container
    .querySelector("#mail-sync-all-btn")
    ?.addEventListener("click", () => {
      void runPanelMailSync();
    });

  container.querySelectorAll("[data-mail-test-acct]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = (btn as HTMLElement).getAttribute("data-mail-test-acct");
      if (!id) return;
      state.mailStatusMessage = t("mail.status_testing_acct", { id });
      await onChanged();
      const res = await sidecarTestMailAccount({ account_id: id });
      state.mailStatusMessage = res.ok
        ? t("mail.status_acct_verified", { id })
        : t("mail.err_acct_test", { id, error: res.error ?? t("mail.err_failed") });
      await onChanged();
    });
  });

  container.querySelectorAll("[data-mail-sync-acct]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const id = (btn as HTMLElement).getAttribute("data-mail-sync-acct");
      if (!id) return;
      void runPanelMailSync(id);
    });
  });

  container.querySelectorAll("[data-mail-remove-acct]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = (btn as HTMLElement).getAttribute("data-mail-remove-acct");
      if (!id) return;
      const res = await sidecarRemoveMailAccount(id);
      await refreshMailState();
      state.mailStatusMessage = res.ok
        ? t("mail.status_removed_acct", { id })
        : t("mail.err_remove_failed", { error: res.error ?? t("mail.err_failed") });
      await onChanged();
    });
  });

  container
    .querySelector("#mail-toggle-eval-btn")
    ?.addEventListener("click", async () => {
      state.mailEvalOpen = !state.mailEvalOpen;
      if (state.mailEvalOpen) {
        const sample = await sidecarGetMailEval(200);
        state.mailEvalItems = sample.items ?? [];
        state.mailEvalIdx = 0;
        state.mailEvalReport = await sidecarGetMailEvalReport();
      }
      await onChanged();
    });

  container.querySelectorAll("[data-eval-nav]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const dir = (btn as HTMLElement).getAttribute("data-eval-nav");
      if (dir === "prev") {
        state.mailEvalIdx = Math.max(0, state.mailEvalIdx - 1);
      } else {
        state.mailEvalIdx = Math.min(
          Math.max(0, state.mailEvalItems.length - 1),
          state.mailEvalIdx + 1
        );
      }
      await onChanged();
    });
  });

  container.querySelectorAll("[data-eval-label]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const item = state.mailEvalItems[state.mailEvalIdx];
      if (!item) return;
      const lbl = (btn as HTMLElement).getAttribute("data-eval-label") as
        | "email"
        | "ping"
        | "information"
        | "promotion"
        | null;
      if (!lbl) return;
      const mid = String(item.id ?? "");
      const curExtOk =
        typeof item.human_extract_ok === "number"
          ? item.human_extract_ok === 1
          : undefined;
      await sidecarLabelMailEval(mid, lbl, curExtOk);
      item.human_label = lbl;
      state.mailEvalReport = await sidecarGetMailEvalReport();
      if (
        lbl !== "information" &&
        lbl !== "promotion" &&
        state.mailEvalIdx < state.mailEvalItems.length - 1
      ) {
        state.mailEvalIdx += 1;
      }
      await onChanged();
    });
  });

  container.querySelectorAll("[data-eval-extract]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const item = state.mailEvalItems[state.mailEvalIdx];
      if (!item) return;
      const okStr = (btn as HTMLElement).getAttribute("data-eval-extract");
      const extOk = okStr === "y";
      const mid = String(item.id ?? "");
      const lbl = (String(item.human_label || item.pred_label || "email") as
        | "email"
        | "ping"
        | "information"
        | "promotion");
      await sidecarLabelMailEval(mid, lbl, extOk);
      item.human_label = lbl;
      item.human_extract_ok = extOk ? 1 : 0;
      state.mailEvalReport = await sidecarGetMailEvalReport();
      if (state.mailEvalIdx < state.mailEvalItems.length - 1) {
        state.mailEvalIdx += 1;
      }
      await onChanged();
    });
  });
}

function evalLabelText(lbl: string): string {
  switch (lbl) {
    case "email":
      return t("mail.eval_col_email");
    case "ping":
      return t("mail.eval_col_ping");
    case "information":
      return t("mail.eval_col_info");
    case "promotion":
      return t("mail.eval_col_promo");
    default:
      return lbl;
  }
}

function renderMailEvalPanelHtml(): string {
  const items = state.mailEvalItems;
  const idx = Math.min(state.mailEvalIdx, Math.max(0, items.length - 1));
  const item = items[idx];
  const rep = (state.mailEvalReport ?? {}) as Record<string, unknown>;
  const matrix = (rep.confusion_matrix ?? {}) as Record<
    string,
    Record<string, number>
  >;
  const labels = ["email", "ping", "information", "promotion"];

  if (!item) {
    return `
      <div class="card">
        <div class="card-h">
          <b>${escapeHtml(t("mail.eval_title"))}</b>
          <span class="end muted">${escapeHtml(t("mail.eval_sub"))}</span>
        </div>
        <div class="muted">${escapeHtml(t("mail.eval_empty"))}</div>
      </div>
    `;
  }

  const extracts = (item.extracts ?? {}) as Record<string, string>;
  const extEntries = Object.entries(extracts);
  const humanLabel = String(item.human_label || "");
  const predLabel = String(item.pred_label || "email");
  const showExtractCheck =
    humanLabel === "information" ||
    humanLabel === "promotion" ||
    predLabel === "information" ||
    predLabel === "promotion";
  const extSummary =
    extEntries.length > 0
      ? extEntries.map(([k, v]) => `${k}=${v}`).join(" · ")
      : t("mail.eval_extracts_none");

  return `
    <div class="card" id="mail-eval-card">
      <div class="card-h">
        <b>${escapeHtml(t("mail.eval_title"))}</b>
        <span class="badge soft">${idx + 1} / ${items.length}</span>
        <span class="muted">${escapeHtml(t("mail.eval_labelled", { count: Number(rep.total_evaluated ?? 0) }))}</span>
        <span class="end">
          <button type="button" class="btn" data-eval-nav="prev">${escapeHtml(t("mail.eval_prev"))}</button>
          <button type="button" class="btn" data-eval-nav="next">${escapeHtml(t("mail.eval_next"))}</button>
        </span>
      </div>
      <div class="mail-read-actions">
        <span><b>${escapeHtml(String(item.from_name || item.from_addr || ""))}</b> · ${escapeHtml(String(item.subject || ""))}</span>
        <span class="end muted">${escapeHtml(t("mail.eval_pred", { pred: evalLabelText(predLabel), conf: Number(item.pred_confidence ?? 0).toFixed(2) }))}${humanLabel ? escapeHtml(t("mail.eval_label_suffix", { label: evalLabelText(humanLabel) })) : ""}</span>
      </div>
      <div class="eval-excerpt">${escapeHtml(String(item.new_text || item.snippet || "").slice(0, 360))}</div>
      <div class="mail-read-actions">
        <span class="muted">${escapeHtml(t("mail.eval_label_keys"))}</span>
        <div class="seg" role="group" aria-label="${escapeHtml(t("mail.eval_label_group_aria"))}">
          <button type="button" data-eval-label="email" aria-pressed="${humanLabel === "email" ? "true" : "false"}">${escapeHtml(t("mail.eval_key_email"))}</button>
          <button type="button" data-eval-label="ping" aria-pressed="${humanLabel === "ping" ? "true" : "false"}">${escapeHtml(t("mail.eval_key_ping"))}</button>
          <button type="button" data-eval-label="information" aria-pressed="${humanLabel === "information" ? "true" : "false"}">${escapeHtml(t("mail.eval_key_info"))}</button>
          <button type="button" data-eval-label="promotion" aria-pressed="${humanLabel === "promotion" ? "true" : "false"}">${escapeHtml(t("mail.eval_key_promo"))}</button>
        </div>
      </div>
      ${
        showExtractCheck
          ? `<div class="mail-read-actions">
              <span class="muted">${escapeHtml(t("mail.eval_extracts", { summary: extSummary }))}</span>
              <span class="end">
                <span class="muted">${escapeHtml(t("mail.eval_correct_q"))}</span>
                <div class="seg" role="group" aria-label="${escapeHtml(t("mail.eval_extract_group_aria"))}">
                  <button type="button" data-eval-extract="y" aria-pressed="${item.human_extract_ok === 1 ? "true" : "false"}">${escapeHtml(t("mail.eval_yes_y"))}</button>
                  <button type="button" data-eval-extract="n" aria-pressed="${item.human_extract_ok === 0 ? "true" : "false"}">${escapeHtml(t("mail.eval_no_n"))}</button>
                </div>
              </span>
            </div>`
          : ""
      }
      <div class="mail-read-actions">
        <span class="muted">
          ${escapeHtml(
            t("mail.eval_gates_line", {
              misfiled: Number(rep.real_email_misfiled_as_promotion_pct ?? 0).toFixed(2),
              recall: Number(rep.promotion_recall_pct ?? 100).toFixed(2),
              extract: Number(rep.extraction_accuracy_pct ?? 100).toFixed(2),
            })
          )}
        </span>
        <span class="badge ${rep.gates_passed ?"" : "soft"}">${escapeHtml(rep.gates_passed ? t("mail.eval_gates_pass") : t("common.pending"))}</span>
      </div>
      <div class="table-wrap">
        <table class="table">
          <thead>
            <tr>
              <th>${escapeHtml(t("mail.eval_col_true_pred"))}</th>
              <th class="num">${escapeHtml(t("mail.eval_col_email"))}</th>
              <th class="num">${escapeHtml(t("mail.eval_col_ping"))}</th>
              <th class="num">${escapeHtml(t("mail.eval_col_info"))}</th>
              <th class="num">${escapeHtml(t("mail.eval_col_promo"))}</th>
            </tr>
          </thead>
          <tbody>
            ${labels
              .map(
                (lbl) => `
              <tr>
                <td>${escapeHtml(evalLabelText(lbl))}</td>
                ${labels
                  .map((p) => `<td class="num">${Number(matrix[lbl]?.[p] ?? 0)}</td>`)
                  .join("")}
              </tr>
            `
              )
              .join("")}
          </tbody>
        </table>
      </div>
    </div>
  `;
}

function renderAcctBarHtml(
  showOnboardingBtn: boolean
): string {
  const accounts = state.mailAccounts ?? [];
  const totalUnreadAll =
    accounts.length > 0
      ? accounts.reduce((acc, a) => acc + (a.inbox_unread ?? 0), 0) ||
        state.mailCounts.inbox_unread
      : state.mailCounts.inbox_unread;

  const latestSync = accounts.reduce(
    (maxTs, a) => Math.max(maxTs, Number(a.last_sync_at || 0)),
    0
  );
  const syncLabel =
    latestSync > 0
      ? t("mail.synced_lower", { age: formatRelativeTime(String(Math.floor(latestSync))) })
      : t("mail.ready_lower");

  return `
    <div class="acct-bar">
      <button
        type="button"
        class="chip ${state.mailActiveAccountId === null ?"on" : ""}"
        data-mail-acct-tab="all"
        aria-pressed="${state.mailActiveAccountId === null ? "true" : "false"}"
        title="${escapeHtml(t("mail.all_mail_title"))}"
      >
        <span>${escapeHtml(t("rail.all_mail"))}</span>
        ${totalUnreadAll > 0 ? `<span class="count">${totalUnreadAll}</span>` : ""}
      </button>
      ${accounts
        .map((acct) => {
          const isAcctSelected = state.mailActiveAccountId === acct.id;
          const acctName = acct.label || acct.email;
          const acctUnread = acct.inbox_unread ?? 0;
          return `
            <button
              type="button"
              class="chip ${isAcctSelected ?"on" : ""}"
              data-mail-acct-tab="${escapeHtml(acct.id)}"
              aria-pressed="${isAcctSelected ? "true" : "false"}"
              title="${escapeHtml(t("mail.filter_acct_title", { target: acct.email || acctName }))}"
            >
              <span>${escapeHtml(acctName)}</span>
              ${acctUnread > 0 ? `<span class="count">${acctUnread}</span>` : ""}
            </button>
          `;
        })
        .join("")}
      <button
        id="mail-add-account-btn"
        class="chip"
        type="button"
        title="${escapeHtml(t("mail.add_acct_bar_title"))}"
      >
        ${icon("plus", "ico-sm")}
        <span>${escapeHtml(t("mail.add_account_btn"))}</span>
      </button>
      <div class="end">
        <span>${escapeHtml(syncLabel)}</span>
        ${
          showOnboardingBtn
            ? `<button id="mail-onboarding-toggle-btn" type="button" class="btn ${state.mailOnboardingOpen ?"btn--primary" : ""}">${escapeHtml(t("mail.sort_10"))}</button>`
            : ""
        }
        <button id="mail-contacts-toggle-btn" type="button" class="btn ${state.mailContactsOpen ?"btn--primary" : ""}" title="${escapeHtml(t("mail.contacts_title"))}">
          ${icon("users", "ico-sm")}
          <span>${escapeHtml(t("mail.contacts_btn"))}</span>
          ${state.mailContactsCounts.suggested > 0 ? `<span class="badge soft">${state.mailContactsCounts.suggested}</span>` : ""}
        </button>
        <button id="mail-compose-btn" type="button" class="btn" title="${escapeHtml(t("mail.compose_title"))}">
          ${icon("compose", "ico-sm")}
          <span>${escapeHtml(t("mail.compose_btn"))}</span>
        </button>
        <button id="mail-lane-refresh-btn" type="button" class="btn${state.mailSyncing ?" is-syncing" : ""}" title="${escapeHtml(state.mailSyncing ? t("common.syncing") : t("mail.sync_all_title"))}" ${state.mailSyncing ? 'disabled aria-busy="true"' : ""}>
          ${state.mailSyncing ? '<span class="satz-spinner" aria-hidden="true"></span>' : icon("reload", "ico-sm")}
          <span>${escapeHtml(state.mailSyncing ? t("common.syncing") : t("mail.sync_now"))}</span>
        </button>
      </div>
    </div>
  `;
}

export interface EmailAccordionItem {
  message_id: string;
  source_id?: string;
  thread_id?: string;
  account_id?: string;
  subject?: string;
  from_name?: string;
  from_addr?: string;
  date?: number;
  label?: string;
  snippet?: string;
  body_text?: string;
  quoted_text?: string;
  reason?: string;
  needs_reply?: boolean | number;
  due_date?: string | null;
  ask?: string;
  has_html?: boolean;
  allow_remote_images?: boolean;
  attachments?: Array<{
    part_id: string;
    filename: string;
    mime: string;
    size: number;
  }>;
  can_unsubscribe?: boolean;
  unsubscribe_method?: string;
  seen?: number;
  to?: Array<Record<string, string>>;
  cc?: Array<Record<string, string>>;
  extracts?: Record<string, unknown>;
}

export interface EmailAccordionOptions {
  initiallyExpanded: number;
  namespace?: string;
  includeOpenTabBtn?: boolean;
  openTabLabel?: string;
  emptyText?: string;
  showMoreButton?: boolean;
}

const pendingAccordionHtmlIds = new Set<string>();
const DEFAULT_EMAIL_CSP =
  "default-src 'none'; img-src data: cid:; style-src 'unsafe-inline'; font-src data:";

function normalizeAccordionItem(
  raw: EmailAccordionItem | Record<string, unknown>
): EmailAccordionItem {
  const rec = raw as Record<string, unknown>;
  const parts = (rec.parts ?? {}) as Record<string, string>;
  const act = (rec.action ?? {}) as Record<string, unknown>;
  const unsub = (rec.unsubscribe ?? {}) as Record<string, unknown>;
  return {
    message_id: String(rec.message_id ?? rec.id ?? rec.latest_message_id ?? ""),
    source_id: rec.source_id ? String(rec.source_id) : undefined,
    thread_id: rec.thread_id ? String(rec.thread_id) : undefined,
    account_id: rec.account_id ? String(rec.account_id) : undefined,
    subject: rec.subject !== undefined ? String(rec.subject) : undefined,
    from_name: rec.from_name !== undefined ? String(rec.from_name) : undefined,
    from_addr: rec.from_addr !== undefined ? String(rec.from_addr) : undefined,
    date: rec.date !== undefined ? Number(rec.date) : undefined,
    label: rec.label !== undefined ? String(rec.label) : undefined,
    snippet: rec.snippet !== undefined ? String(rec.snippet) : undefined,
    body_text:
      rec.body_text !== undefined
        ? String(rec.body_text)
        : parts.new !== undefined
          ? String(parts.new)
          : undefined,
    quoted_text:
      rec.quoted_text !== undefined
        ? String(rec.quoted_text)
        : parts.quote !== undefined
          ? String(parts.quote)
          : undefined,
    reason: rec.reason ? String(rec.reason) : undefined,
    needs_reply:
      rec.needs_reply !== undefined
        ? (rec.needs_reply as boolean | number)
        : (act.needs_reply as boolean | number | undefined),
    due_date:
      rec.due_date !== undefined
        ? (rec.due_date as string | null)
        : (act.due_date as string | null | undefined),
    ask: rec.ask !== undefined ? String(rec.ask) : act.ask ? String(act.ask) : undefined,
    has_html: Boolean(rec.has_html),
    allow_remote_images: Boolean(rec.allow_remote_images),
    attachments: (rec.attachments ?? []) as EmailAccordionItem["attachments"],
    can_unsubscribe: Boolean(rec.can_unsubscribe ?? unsub.available),
    unsubscribe_method: rec.unsubscribe_method
      ? String(rec.unsubscribe_method)
      : undefined,
    seen: rec.seen !== undefined ? Number(rec.seen) : undefined,
    to: (rec.to as Array<Record<string, string>> | undefined) ?? undefined,
    cc: (rec.cc as Array<Record<string, string>> | undefined) ?? undefined,
    extracts: (rec.extracts as Record<string, unknown> | undefined) ?? undefined,
  };
}

function buildAccordionDetailObj(
  item: EmailAccordionItem,
  cachedDetail: Record<string, unknown> | undefined
): Record<string, unknown> {
  if (cachedDetail && (cachedDetail.message || cachedDetail.id)) {
    return cachedDetail;
  }
  return {
    id: item.message_id,
    subject: item.subject ?? t("brain.no_subject"),
    from_name: item.from_name ?? "",
    from_addr: item.from_addr ?? "",
    date: item.date ?? 0,
    label: item.label ?? "email",
    to: item.to ?? [],
    cc: item.cc ?? [],
    parts: {
      new: item.body_text ?? item.snippet ?? "",
      quote: item.quoted_text ?? "",
    },
    attachments: item.attachments ?? [],
    allow_remote_images: Boolean(item.allow_remote_images),
    unsubscribe: { available: Boolean(item.can_unsubscribe) },
    extracts: item.extracts ?? {},
    action: {
      needs_reply: Number(Boolean(item.needs_reply)),
      due_date: item.due_date ?? null,
      ask: item.ask ?? "",
    },
  };
}

function deriveAccordionReason(
  item: EmailAccordionItem,
  msg: Record<string, unknown>
): string {
  if (item.reason && item.reason.trim()) return item.reason.trim();
  const act = (msg.action ?? {}) as Record<string, unknown>;
  const needsReply = Number(item.needs_reply ?? act.needs_reply ?? 0) === 1;
  if (needsReply) return t("mail.reason_reply_needed");
  const dueDate = String(item.due_date ?? act.due_date ?? "").trim();
  if (dueDate) return t("mail.reason_deadline", { date: dueDate.slice(0, 10) });
  const label = String(msg.label ?? item.label ?? "email").toLowerCase();
  if (label === "ping") return t("mail.reason_ping");
  if (label === "information") return t("mail.reason_order_info");
  return "";
}

/** Shared accessible email accordion rendered identically by Inbox reading pane and Mail chat surfaces. */
export function renderEmailAccordionHtml(
  rawItems: Array<EmailAccordionItem | Record<string, unknown>>,
  opts: EmailAccordionOptions
): string {
  const items = rawItems.map(normalizeAccordionItem);
  if (items.length === 0) {
    return opts.emptyText
      ? `<div class="mail-empty">${escapeHtml(opts.emptyText)}</div>`
      : "";
  }

  const ns = opts.namespace ?? "mail";
  const includeOpenTabBtn = opts.includeOpenTabBtn ?? true;
  const openTabLabel = opts.openTabLabel ?? t("mail.open_in_mail");
  const collapsedTailIds: string[] = [];

  const rowsHtml = items
    .map((item, idx) => {
      const mid = item.message_id || `idx-${idx}`;
      const detailObj = mid ? state.mailMessageDetails[mid] : undefined;
      const mergedDetail = buildAccordionDetailObj(item, detailObj);
      const msg = (mergedDetail.message ?? mergedDetail) as Record<
        string,
        unknown
      >;
      const cachedHtml = mid ? state.mailMessageHtml[mid] : undefined;

      const fromName = String(msg.from_name || item.from_name || "");
      const fromAddr = String(msg.from_addr || item.from_addr || "");
      const fromPrimary = fromName || fromAddr || t("mail.sender_fallback");
      const subj = String(
        msg.subject || item.subject || t("brain.no_subject")
      );
      const trObj =
        (msg.translation as Record<string, unknown> | undefined) ?? undefined;
      const showOrig = Boolean(mid && state.mailMessageShowOriginal[mid]);
      const trSubj = String(
        trObj?.subject || msg.translated_subject || ""
      ).trim();
      const dispSubj = !showOrig && trSubj ? trSubj : subj;
      const rawSnip =
        !showOrig && trObj?.snippet
          ? String(trObj.snippet)
          : String(item.snippet || msg.snippet || "");
      const snip = rawSnip.replace(/\s+/g, " ").trim();

      const ts = Number(msg.date ?? item.date ?? 0);
      const dateLabel =
        ts > 0 ? formatRelativeTime(String(Math.floor(ts))) : "";
      const reasonLabel = deriveAccordionReason(item, msg);

      const expandKey = `${ns}:${mid}`;
      const explicit = state.expandedChatEmails[expandKey];
      const isExpanded =
        explicit !== undefined ? explicit : idx < opts.initiallyExpanded;
      if (!isExpanded && idx >= opts.initiallyExpanded && item.message_id) {
        collapsedTailIds.push(item.message_id);
      }

      const safeDomId = `${ns}-${mid}-${idx}`.replace(/[^a-zA-Z0-9_-]/g, "_");
      const btnId = `mail-acc-btn-${safeDomId}`;
      const panelId = `mail-acc-panel-${safeDomId}`;

      let panelInnerHtml = "";
      if (isExpanded) {
        const partsObj = (msg.parts ?? {}) as Record<string, string>;
        const plainText = String(
          partsObj.new || msg.body_text || item.body_text || item.snippet || ""
        );
        const quotedText = String(
          partsObj.quote || item.quoted_text || ""
        ).trim();
        const trPlain = String(trObj?.new_text || trObj?.snippet || "").trim();
        const displayPlain = !showOrig && trPlain ? trPlain : plainText;
        const rawHtml =
          !showOrig && cachedHtml?.translated_html
            ? cachedHtml.translated_html
            : cachedHtml?.html;
        const bodySource = resolveMailBodySource({
          showOriginal: showOrig,
          hasTranslatedHtml: Boolean(cachedHtml?.translated_html),
          hasHtml: Boolean(cachedHtml?.html),
        });
        const msgLinks = normalizeEmailLinksList(msg.links);
        const effectiveCsp = cachedHtml?.csp || DEFAULT_EMAIL_CSP;
        const iframeSrcdoc =
          rawHtml || displayPlain
            ? buildMailIframeSrcdoc(rawHtml, displayPlain, effectiveCsp, msgLinks)
            : "";

        const dueDate = String(
          msg.due_date ||
            item.due_date ||
            (msg.action as Record<string, unknown> | undefined)?.due_date ||
            ""
        );
        const extracts = (msg.extracts ?? item.extracts ?? {}) as Record<
          string,
          unknown
        >;
        const trackingNo = String(extracts.tracking_number ?? "");
        const trackingUrl = String(extracts.tracking_url ?? "");

        const fakeTab: BrowserTab = {
          id: `acc-${safeDomId}`,
          conversation_id:
            state.activeDetail?.conversation.id ?? "conv-mail",
          url: `satzmail://message/${mid}`,
          title: dispSubj,
          kind: "mail",
          position: 0,
          is_open: true,
          created_at: "",
        };

        const quoteKey = expandKey;
        const quoteOpen = Boolean(state.expandedMailQuotes[quoteKey]);

        panelInnerHtml = `
          ${renderEmailTabHeaderHtml(fakeTab, mergedDetail, includeOpenTabBtn, openTabLabel)}
          ${
            dueDate
              ? `<div class="extract">
                  ${icon("cal", "ico-sm")}
                  <div><b>${escapeHtml(t("mail.action_date"))}</b> · ${escapeHtml(dueDate)}</div>
                  <button
                    type="button"
                    class="btn btn--primary"
                    data-email-rail-ask="extract dates and action items from this email: ${escapeHtml(subj)}"
                  >${escapeHtml(t("mail.add_to_calendar"))}</button>
                </div>`
              : ""
          }
          ${
            trackingNo || trackingUrl
              ? `<div class="extract">
                  ${icon("box", "ico-sm")}
                  <div><b>${escapeHtml(t("mail.tracking"))}</b> · ${escapeHtml(trackingNo || t("mail.shipment_link"))}</div>
                  ${
                    trackingUrl
                      ? `<button type="button" class="btn btn--primary" data-open-site-url="${escapeHtml(trackingUrl)}" data-open-site-title="${escapeHtml(t("mail.track_package"))}">${escapeHtml(t("mail.track_btn"))}</button>`
                      : ""
                  }
                </div>`
              : ""
          }
          <div class="mail-acc-body">
            ${
              iframeSrcdoc
                ? `<iframe
                    class="email-frame"
                    sandbox="allow-same-origin"
                    referrerpolicy="no-referrer"
                    data-mail-acc-frame="${escapeHtml(mid)}"
                    data-body-source="${escapeHtml(bodySource)}"
                    srcdoc="${escapeHtml(iframeSrcdoc)}"
                  ></iframe>`
                : `<div class="mail-body"><p class="muted">${escapeHtml(t("mail.loading_from", { sender: fromPrimary }))}</p></div>`
            }
          </div>
          ${
            quotedText
              ? `<div class="mail-acc-quote-wrap">
                  <button
                    type="button"
                    class="btn btn--ghost btn--s mail-acc-quote-btn"
                    data-mail-acc-quote="${escapeHtml(quoteKey)}"
                    aria-expanded="${quoteOpen ? "true" : "false"}"
                  >${escapeHtml(quoteOpen ? t("mail.acc_hide_quoted") : t("mail.acc_show_quoted"))}</button>
                  ${quoteOpen ? `<blockquote class="mail-acc-quote">${linkifyPlainTextToHtml(quotedText)}</blockquote>` : ""}
                </div>`
              : ""
          }
        `;
      }

      return `
        <div
          class="mail-acc-item ${isExpanded ?"is-open" : ""}"
          data-mail-acc-item="${escapeHtml(mid)}"
          data-mail-acc-key="${escapeHtml(expandKey)}"
          data-mail-acc-has-html="${item.has_html ? "1" : "0"}"
        >
          <button
            type="button"
            class="mail-acc-btn"
            id="${escapeHtml(btnId)}"
            aria-expanded="${isExpanded ? "true" : "false"}"
            aria-controls="${escapeHtml(panelId)}"
            aria-label="${escapeHtml(t("mail.acc_toggle_aria", { subject: dispSubj, sender: fromPrimary }))}"
            data-mail-acc-toggle="${escapeHtml(expandKey)}"
            data-mail-acc-mid="${escapeHtml(mid)}"
            data-mail-acc-open-label="${escapeHtml(openTabLabel)}"
          >
            <div class="mail-acc-row-top">
              <span class="mail-acc-sender">${escapeHtml(fromPrimary)}</span>
              ${reasonLabel ? `<span class="badge soft mail-acc-reason">${escapeHtml(reasonLabel)}</span>` : ""}
              <span class="mail-acc-meta-end">
                ${dateLabel ? `<span class="mail-acc-date">${escapeHtml(dateLabel)}</span>` : ""}
                <span class="mail-acc-chev" aria-hidden="true">${icon("chev", "ico-sm")}</span>
              </span>
            </div>
            <div class="mail-acc-subj">${escapeHtml(dispSubj)}</div>
            ${snip ? `<div class="mail-acc-snip">${escapeHtml(snip)}</div>` : ""}
          </button>
          <div
            class="mail-acc-panel"
            id="${escapeHtml(panelId)}"
            role="region"
            aria-labelledby="${escapeHtml(btnId)}"
            ${isExpanded ? "" : "hidden"}
          >
            <div class="mail-acc-panel-inner">
              ${panelInnerHtml}
            </div>
          </div>
        </div>
      `;
    })
    .join("");

  const showMoreRow =
    (opts.showMoreButton ?? opts.initiallyExpanded > 0) &&
    collapsedTailIds.length > 0
      ? `<div class="mail-acc-more-row">
          <button
            type="button"
            class="btn mail-acc-more-btn"
            data-mail-acc-expand-rest="${escapeHtml(ns)}"
            data-mail-acc-mids="${escapeHtml(collapsedTailIds.join(","))}"
          >${escapeHtml(tCount("mail.acc_show_more", collapsedTailIds.length))}</button>
        </div>`
      : "";

  return `
    <div class="mail-acc-list" data-mail-acc-ns="${escapeHtml(ns)}">
      ${rowsHtml}
      ${showMoreRow}
    </div>
  `;
}

function bindMailOpenSiteUrlButton(
  btn: Element,
  onOpenSiteUrl: (url: string, title: string, activate?: boolean) => void,
  fallbackTitle = ""
): void {
  const openSite = (e: Event, activate: boolean) => {
    e.stopPropagation();
    const el = btn as HTMLElement;
    const url = el.getAttribute("data-open-site-url") ?? "";
    const title = el.getAttribute("data-open-site-title") || fallbackTitle;
    if (url) {
      onOpenSiteUrl(url, title, activate);
    }
  };
  btn.addEventListener("click", (e) => {
    openSite(e, shouldActivateOnClick(e as MouseEvent));
  });
  btn.addEventListener("mousedown", (e) => {
    if ((e as MouseEvent).button === 1) e.preventDefault();
  });
  btn.addEventListener("auxclick", (e) => {
    if ((e as MouseEvent).button !== 1) return;
    e.preventDefault();
    openSite(e, false);
  });
}

export function bindEmailAccordionEvents(
  container: HTMLElement,
  opts: {
    onRerender: () => void;
    onOpenEmailTab: (messageId: string, subject: string) => void;
    onOpenSiteUrl: (url: string, title: string, activate?: boolean) => void;
    onOpenComposeTab?: (seed?: {
      to: string;
      cc?: string;
      subject?: string;
      body?: string;
    }) => void;
    onBindEmailReader?: (
      messageId: string,
      detailObj: Record<string, unknown> | undefined,
      scopeEl?: HTMLElement
    ) => void;
  }
): void {
  const failedHtmlAttemptIds = new Set<string>();
  const hydrateAccordionMessage = (mid: string, forceHtml: boolean) => {
    if (!mid || pendingAccordionHtmlIds.has(mid) || !state.knowledge.profile?.unlocked) {
      return;
    }
    const needDetail = !state.mailMessageDetails[mid];
    const hasHtmlCached = Boolean(state.mailMessageHtml[mid]?.html?.trim());
    const needHtml = !hasHtmlCached && !failedHtmlAttemptIds.has(mid) && (forceHtml || needDetail || Boolean(state.mailMessageDetails[mid]));
    if (!needDetail && !needHtml) return;
    pendingAccordionHtmlIds.add(mid);
    void (async () => {
      let updatedAny = false;
      try {
        const [detRes, htmlRes] = await Promise.all([
          needDetail ? sidecarGetMailMessage(mid) : Promise.resolve(null),
          needHtml ? sidecarGetMailMessageHtml(mid) : Promise.resolve(null),
        ]);
        if (detRes && detRes.ok) {
          state.mailMessageDetails[mid] = detRes;
          updatedAny = true;
        }
        if (htmlRes) {
          if (htmlRes.ok && htmlRes.html && htmlRes.html.trim()) {
            failedHtmlAttemptIds.delete(mid);
            state.mailMessageHtml[mid] = {
              html: htmlRes.html,
              csp: htmlRes.csp || DEFAULT_EMAIL_CSP,
              translated_html: htmlRes.translated_html || undefined,
              translation_source_lang: htmlRes.translation_source_lang || undefined,
              translation_target_lang: htmlRes.translation_target_lang || undefined,
            };
            updatedAny = true;
          } else {
            // Never cache a failed or empty HTML result so the next open retries cleanly once
            delete state.mailMessageHtml[mid];
            failedHtmlAttemptIds.add(mid);
          }
        }
      } finally {
        pendingAccordionHtmlIds.delete(mid);
      }
      if (updatedAny && container.isConnected) {
        opts.onRerender();
      }
    })();
  };

  container.querySelectorAll("[data-mail-acc-toggle]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const el = btn as HTMLElement;
      const key = el.getAttribute("data-mail-acc-toggle") ?? "";
      const mid = el.getAttribute("data-mail-acc-mid") ?? "";
      if (!key) return;
      const wasOpen = el.getAttribute("aria-expanded") === "true";
      state.expandedChatEmails[key] = !wasOpen;
      if (!wasOpen && mid) {
        failedHtmlAttemptIds.delete(mid);
        hydrateAccordionMessage(mid, true);
      }
      opts.onRerender();
    });
  });

  container.querySelectorAll("[data-mail-acc-expand-rest]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const el = btn as HTMLElement;
      const ns = el.getAttribute("data-mail-acc-expand-rest") ?? "";
      const mids = (el.getAttribute("data-mail-acc-mids") ?? "")
        .split(",")
        .map((x) => x.trim())
        .filter(Boolean);
      for (const mid of mids) {
        state.expandedChatEmails[`${ns}:${mid}`] = true;
        hydrateAccordionMessage(mid, true);
      }
      opts.onRerender();
    });
  });

  container.querySelectorAll("[data-mail-acc-quote]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const key = (btn as HTMLElement).getAttribute("data-mail-acc-quote") ?? "";
      if (!key) return;
      state.expandedMailQuotes[key] = !state.expandedMailQuotes[key];
      opts.onRerender();
    });
  });

  container.querySelectorAll(".mail-acc-item.is-open").forEach((itemNode) => {
    const itemEl = itemNode as HTMLElement;
    const mid = itemEl.getAttribute("data-mail-acc-item") ?? "";
    const hasHtmlFlag = itemEl.getAttribute("data-mail-acc-has-html") === "1";
    if (mid) {
      hydrateAccordionMessage(mid, hasHtmlFlag);
      opts.onBindEmailReader?.(mid, state.mailMessageDetails[mid], itemEl);
    }

    itemEl.querySelectorAll("[data-mail-open-tab]").forEach((openBtn) => {
      openBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        const b = openBtn as HTMLElement;
        const targetMid = b.getAttribute("data-mail-open-tab") || mid;
        const subj = b.getAttribute("data-mail-open-subject") || t("common.mail");
        if (targetMid) {
          opts.onOpenEmailTab(targetMid, subj);
        }
      });
    });

    itemEl.querySelectorAll("[data-open-site-url]").forEach((siteBtn) => {
      bindMailOpenSiteUrlButton(siteBtn, opts.onOpenSiteUrl);
    });

    const iframe = itemEl.querySelector("iframe.email-frame") as HTMLIFrameElement | null;
    if (iframe) {
      const resizeFrame = () => {
        try {
          const doc = iframe.contentDocument;
          if (!doc || !doc.documentElement) return;
          const bodyH = doc.body ? doc.body.scrollHeight : 0;
          const docH = doc.documentElement.scrollHeight || 0;
          const contentH = Math.max(bodyH, docH);
          if (contentH > 0) {
            const clampedH = Math.min(Math.max(contentH, 80), 480);
            iframe.style.height = `${clampedH}px`;
          }
        } catch {
          // ignore sandbox frame measurement errors
        }
      };
      iframe.addEventListener("load", resizeFrame);
      resizeFrame();
    }
  });

  bindMailIframeInteractions(container, {
    onOpenUrl: opts.onOpenSiteUrl,
    onOpenMailto: opts.onOpenComposeTab,
  });
}

function renderSplitReadingPaneHtml(
  selectedRow: Record<string, unknown> | undefined
): string {
  if (!selectedRow) {
    return `
      <div class="mail-read">
        <div class="mail-empty">${escapeHtml(t("mail.select_message"))}</div>
      </div>
    `;
  }
  const mid = String(
    selectedRow.id ?? selectedRow.latest_message_id ?? ""
  );
  const detailObj = mid ? state.mailMessageDetails[mid] : undefined;
  const threadMsgs = Array.isArray(detailObj?.thread_messages)
    ? (detailObj.thread_messages as Array<Record<string, unknown>>)
    : [];
  const items: Array<Record<string, unknown>> =
    threadMsgs.length > 1
      ? threadMsgs
      : [
          detailObj && (detailObj.message || detailObj.id)
            ? ((detailObj.message ?? detailObj) as Record<string, unknown>)
            : selectedRow,
        ];
  return `
    <div class="mail-read">
      ${renderEmailAccordionHtml(items, {
        initiallyExpanded: 1,
        namespace: "inbox-pane",
        includeOpenTabBtn: true,
        openTabLabel: t("mail.open_tab"),
        showMoreButton: false,
      })}
    </div>
  `;
}

function formatContactRecipient(name: string, email: string): string {
  const cleanEmail = (email || "").trim();
  const cleanName = (name || "").trim();
  if (!cleanEmail) return "";
  if (!cleanName || cleanName.toLowerCase() === cleanEmail.toLowerCase()) {
    return cleanEmail;
  }
  const safeName = /[,<>"]/.test(cleanName)
    ? `"${cleanName.replace(/"/g, '\\"')}"`
    : cleanName;
  return `${safeName} <${cleanEmail}>`;
}

function renderMailContactsViewHtml(): string {
  const counts = state.mailContactsCounts;
  const tab = state.mailContactsTab;
  const items = state.mailContactsItems ?? [];
  const cleanup = state.mailContactsCleanup;
  const googleConfigured = Boolean(state.googleOAuthStatus?.configured);
  const accounts = state.mailAccounts ?? [];
  let selectedContact = state.mailContactsAddingNew
    ? null
    : items.find((c) => c.id === state.mailContactsSelectedId) ?? items[0] ?? null;
  if (!state.mailContactsAddingNew && selectedContact && !state.mailContactsSelectedId) {
    state.mailContactsSelectedId = selectedContact.id;
  }

  const tabsHtml = `
    <div class="contacts-tabs">
      <button type="button" class="chip ${tab ==="active" ? "on" : ""}" data-contacts-tab="active">${escapeHtml(t("mail.contacts_tab_active", { count: counts.active }))}</button>
      <button type="button" class="chip ${tab ==="pinned" ? "on" : ""}" data-contacts-tab="pinned">${escapeHtml(t("mail.contacts_tab_pinned", { count: counts.pinned }))}</button>
      <button type="button" class="chip ${tab ==="suggested" ? "on" : ""}" data-contacts-tab="suggested">${escapeHtml(t("mail.contacts_tab_suggested", { count: counts.suggested }))}</button>
      <button type="button" class="chip ${tab ==="cleanup" ? "on" : ""}" data-contacts-tab="cleanup">${escapeHtml(t("mail.contacts_tab_cleanup", { count: cleanup ? cleanup.total_issues : 0 }))}</button>
    </div>
  `;

  const renderEmailEditorRow = (
    idx: number,
    emailVal: string,
    labelVal: string,
    isPrimary: boolean,
    bouncedAt: number
  ) => `
    <div class="contacts-email-row" data-contact-email-row="${idx}">
      <input class="input" type="email" data-contact-email-addr value="${escapeHtml(emailVal)}" placeholder="alice@example.com" />
      <select class="select" data-contact-email-label>
        <option value="work" ${labelVal === "work" ? "selected" : ""}>work</option>
        <option value="personal" ${labelVal === "personal" ? "selected" : ""}>personal</option>
        <option value="other" ${labelVal === "other" ? "selected" : ""}>other</option>
      </select>
      <label class="chip">
        <input type="radio" name="contact_primary_email" data-contact-email-primary ${isPrimary ? "checked" : ""} />
        <span>${escapeHtml(t("mail.contacts_primary_label"))}</span>
      </label>
      ${bouncedAt > 0 ? `<span class="badge bad">${escapeHtml(t("mail.contacts_bounced_badge"))}</span>` : ""}
      <button type="button" class="ibtn" data-contact-remove-email-row title="${escapeHtml(t("mail.contacts_remove_email_title"))}">${icon("x", "ico-sm")}</button>
    </div>
  `;

  const renderDetailEditor = (ct: MailContact | null, isNew: boolean) => {
    if (!ct && !isNew) {
      return `<div class="contacts-detail"><div class="mail-empty">${escapeHtml(t("mail.contacts_select_prompt"))}</div></div>`;
    }
    const emailRows =
      ct && ct.emails && ct.emails.length > 0
        ? ct.emails
        : [
            {
              id: "",
              contact_id: ct?.id ?? "",
              email: ct?.primary_email ?? "",
              raw_display_name: "",
              label: "other",
              is_primary: true,
              verified_human: true,
              sent_count: 0,
              received_count: 0,
              last_used_at: 0,
              bounced_at: 0,
              created_at: 0,
            },
          ];
    const otherMergeTargets = ct
      ? items.filter((other) => other.id !== ct.id && other.status !== "hidden")
      : [];

    return `
      <form id="contact-edit-form" class="contacts-detail" data-contact-edit-id="${escapeHtml(ct?.id ?? "")}">
        <div class="card-h">
          <b>${escapeHtml(isNew ? t("mail.contacts_new_heading") : ct?.display_name || ct?.primary_email || "")}</b>
          ${ct?.status === "suggested" ? `<span class="badge soft">${escapeHtml(t("mail.contacts_suggested_badge"))}</span>` : ""}
          ${ct?.pinned ? `<span class="badge">${icon("star", "ico-sm")}</span>` : ""}
          <span class="end mail-chip-row">
            ${
              ct && ct.primary_email
                ? `<button type="button" class="btn btn--primary" data-contact-quick-email="${escapeHtml(ct.id)}" data-contact-to="${escapeHtml(formatContactRecipient(ct.display_name, ct.primary_email))}" data-contact-acct="${escapeHtml(ct.preferred_account_id || "")}">${icon("send", "ico-sm")}<span>${escapeHtml(t("mail.contacts_email_btn"))}</span></button>`
                : ""
            }
            ${
              ct
                ? `<button type="button" class="btn" data-contact-pin-toggle="${escapeHtml(ct.id)}" data-contact-pinned="${ct.pinned ? "1" : "0"}">${escapeHtml(ct.pinned ? t("mail.contacts_unpin_btn") : t("mail.contacts_pin_btn"))}</button>
                   <button type="button" class="btn" data-contact-hide-action="${escapeHtml(ct.id)}">${escapeHtml(t("mail.contacts_hide_btn"))}</button>
                   <button type="button" class="btn btn--danger" data-contact-delete-action="${escapeHtml(ct.id)}">${escapeHtml(t("mail.contacts_delete_btn"))}</button>`
                : ""
            }
          </span>
        </div>

        ${
          ct && ct.locked_fields && ct.locked_fields.length > 0
            ? `<div class="muted">${escapeHtml(t("mail.contacts_locked_hint", { fields: ct.locked_fields.join(", ") }))}</div>`
            : ""
        }

        <div class="contacts-form-grid">
          <div class="contacts-field">
            <label>${escapeHtml(t("mail.contacts_field_name"))}</label>
            <input class="input" type="text" id="contact-f-display-name" value="${escapeHtml(ct?.display_name ?? "")}" />
          </div>
          <div class="contacts-field">
            <label>${escapeHtml(t("mail.contacts_field_nickname"))}</label>
            <input class="input" type="text" id="contact-f-nickname" value="${escapeHtml(ct?.nickname ?? "")}" />
          </div>
          <div class="contacts-field">
            <label>${escapeHtml(t("mail.contacts_field_given"))}</label>
            <input class="input" type="text" id="contact-f-given-name" value="${escapeHtml(ct?.given_name ?? "")}" />
          </div>
          <div class="contacts-field">
            <label>${escapeHtml(t("mail.contacts_field_family"))}</label>
            <input class="input" type="text" id="contact-f-family-name" value="${escapeHtml(ct?.family_name ?? "")}" />
          </div>
          <div class="contacts-field">
            <label>${escapeHtml(t("mail.contacts_field_company"))}</label>
            <input class="input" type="text" id="contact-f-company" value="${escapeHtml(ct?.company ?? "")}" />
          </div>
          <div class="contacts-field">
            <label>${escapeHtml(t("mail.contacts_field_role"))}</label>
            <input class="input" type="text" id="contact-f-role" value="${escapeHtml(ct?.role ?? "")}" />
          </div>
          <div class="contacts-field">
            <label>${escapeHtml(t("mail.contacts_field_phone"))}</label>
            <input class="input" type="text" id="contact-f-phone" value="${escapeHtml(ct?.phone ?? "")}" />
          </div>
          <div class="contacts-field">
            <label>${escapeHtml(t("mail.contacts_field_pref_acct"))}</label>
            <select class="select" id="contact-f-pref-acct">
              <option value="">${escapeHtml(t("mail.contacts_pref_acct_auto"))}</option>
              ${accounts
                .map(
                  (a) =>
                    `<option value="${escapeHtml(a.id)}" ${(ct?.preferred_account_id ?? "") === a.id ? "selected" : ""}>${escapeHtml(a.label)} &lt;${escapeHtml(a.email)}&gt;</option>`
                )
                .join("")}
            </select>
          </div>
        </div>

        <div class="contacts-field">
          <div class="card-h">
            <label>${escapeHtml(t("mail.contacts_field_emails"))}</label>
            <button type="button" id="contact-add-email-row-btn" class="btn btn--ghost btn--s end">${escapeHtml(t("mail.contacts_add_email_btn"))}</button>
          </div>
          <div id="contact-emails-container" class="contacts-email-rows">
            ${emailRows
              .map((em, idx) =>
                renderEmailEditorRow(
                  idx,
                  em.email ?? "",
                  em.label || "other",
                  Boolean(em.is_primary) || idx === 0,
                  Number(em.bounced_at || 0)
                )
              )
              .join("")}
          </div>
        </div>

        <div class="contacts-field">
          <label>${escapeHtml(t("mail.contacts_field_aliases"))}</label>
          <input class="input" type="text" id="contact-f-aliases" value="${escapeHtml((ct?.aliases ?? []).join(", "))}" />
        </div>

        <div class="contacts-field">
          <label>${escapeHtml(t("mail.contacts_field_notes"))}</label>
          <textarea class="textarea" rows="3" id="contact-f-notes">${escapeHtml(ct?.notes ?? "")}</textarea>
        </div>

        <div class="acts">
          <button type="submit" class="btn btn--primary">${escapeHtml(ct?.status === "suggested" ? t("mail.contacts_save_btn") : t("mail.contacts_save_changes_btn"))}</button>
          ${
            ct && otherMergeTargets.length > 0
              ? `<select class="select" id="contact-merge-source-select">
                  <option value="">${escapeHtml(t("mail.contacts_merge_btn"))}</option>
                  ${otherMergeTargets
                    .map(
                      (o) =>
                        `<option value="${escapeHtml(o.id)}">${escapeHtml(o.display_name || o.primary_email)} &lt;${escapeHtml(o.primary_email)}&gt;</option>`
                    )
                    .join("")}
                </select>
                <button type="button" id="contact-merge-apply-btn" class="btn">${escapeHtml(t("mail.contacts_merge_confirm"))}</button>`
              : ""
          }
        </div>
      </form>
    `;
  };

  let contentHtml = "";
  if (tab === "cleanup") {
    const rep = cleanup;
    if (!rep || rep.total_issues === 0) {
      contentHtml = `<div class="card"><div class="mail-empty">${escapeHtml(t("mail.contacts_cleanup_none"))}</div></div>`;
    } else {
      const renderItem = (key: string, actionObj: Record<string, unknown>, title: string, desc: string) => `
        <label class="contacts-cleanup-item">
          <input type="checkbox" class="cleanup-action-chk" checked data-cleanup-action="${escapeHtml(JSON.stringify(actionObj))}" data-cleanup-key="${escapeHtml(key)}" />
          <div class="contacts-row-meta">
            <b>${escapeHtml(title)}</b>
            <small>${escapeHtml(desc)}</small>
          </div>
        </label>
      `;

      const blocks: string[] = [];
      if (rep.duplicate_groups.length > 0) {
        blocks.push(`
          <div class="card contacts-cleanup-group">
            <div class="card-h"><b>${escapeHtml(t("mail.contacts_cleanup_dupes", { count: rep.duplicate_groups.length }))}</b></div>
            ${rep.duplicate_groups
              .map((g) => {
                const targetId = g.suggested_target_id || g.contacts[0]?.id || "";
                const sourceIds = g.contacts.map((c) => c.id).filter((id) => id && id !== targetId);
                const labels = g.contacts
                  .map((c) => `${c.display_name || c.primary_email} <${c.primary_email}>`)
                  .join(" + ");
                return renderItem(
                  `dup:${g.group_key}`,
                  { action: "merge", target_id: targetId, source_ids: sourceIds },
                  labels,
                  g.reason
                );
              })
              .join("")}
          </div>
        `);
      }
      if (rep.automated_contacts.length > 0) {
        blocks.push(`
          <div class="card contacts-cleanup-group">
            <div class="card-h"><b>${escapeHtml(t("mail.contacts_cleanup_auto", { count: rep.automated_contacts.length }))}</b></div>
            ${rep.automated_contacts
              .map((a) =>
                renderItem(
                  `auto:${a.contact_id}`,
                  { action: "hide_contact", contact_id: a.contact_id },
                  `${a.display_name || a.primary_email} <${a.primary_email}>`,
                  a.reason
                )
              )
              .join("")}
          </div>
        `);
      }
      if (rep.legacy_brain_noise.length > 0) {
        blocks.push(`
          <div class="card contacts-cleanup-group">
            <div class="card-h"><b>${escapeHtml(t("mail.contacts_cleanup_brain", { count: rep.legacy_brain_noise.length }))}</b></div>
            ${rep.legacy_brain_noise
              .map((b) =>
                renderItem(
                  `brain:${b.slug}`,
                  { action: "delete_brain", slug: b.slug },
                  `${b.name}${b.email ? ` <${b.email}>` : ""}`,
                  b.reason
                )
              )
              .join("")}
          </div>
        `);
      }
      if (rep.bounced_emails.length > 0) {
        blocks.push(`
          <div class="card contacts-cleanup-group">
            <div class="card-h"><b>${escapeHtml(t("mail.contacts_cleanup_bounced", { count: rep.bounced_emails.length }))}</b></div>
            ${rep.bounced_emails
              .map((b) =>
                renderItem(
                  `bounce:${b.email}`,
                  { action: "remove_email", email: b.email },
                  b.email,
                  `${b.display_name} · ${t("mail.contacts_bounced_badge")}`
                )
              )
              .join("")}
          </div>
        `);
      }
      if (rep.stale_suggestions.length > 0) {
        blocks.push(`
          <div class="card contacts-cleanup-group">
            <div class="card-h"><b>${escapeHtml(t("mail.contacts_cleanup_stale", { count: rep.stale_suggestions.length }))}</b></div>
            ${rep.stale_suggestions
              .map((s) =>
                renderItem(
                  `stale:${s.contact_id}`,
                  { action: "hide_contact", contact_id: s.contact_id },
                  `${s.display_name || s.primary_email} <${s.primary_email}>`,
                  `${s.received_count}`
                )
              )
              .join("")}
          </div>
        `);
      }
      if (rep.missing_names.length > 0) {
        blocks.push(`
          <div class="card contacts-cleanup-group">
            <div class="card-h"><b>${escapeHtml(t("mail.contacts_cleanup_names", { count: rep.missing_names.length }))}</b></div>
            ${rep.missing_names
              .map((m) =>
                renderItem(
                  `name:${m.contact_id}`,
                  { action: "apply_name", contact_id: m.contact_id, display_name: m.inferred_name },
                  `${m.primary_email} -> ${m.inferred_name}`,
                  t("mail.contacts_field_name")
                )
              )
              .join("")}
          </div>
        `);
      }

      contentHtml = `
        <div class="acts">
          <button type="button" id="contacts-cleanup-apply-btn" class="btn btn--primary">${escapeHtml(t("mail.contacts_cleanup_apply_btn", { count: rep.total_issues }))}</button>
        </div>
        <div class="mail-cards-stack">
          ${blocks.join("")}
        </div>
      `;
    }
  } else {
    const listHtml =
      items.length === 0
        ? `<div class="mail-empty">${escapeHtml(t("mail.contacts_empty"))}</div>`
        : items
            .map((ct) => {
              const isSel = !state.mailContactsAddingNew && selectedContact?.id === ct.id;
              const hasBounced = (ct.emails ?? []).some((e) => Number(e.bounced_at || 0) > 0);
              const subLine = [ct.primary_email, ct.company || ct.role].filter(Boolean).join(" · ");
              return `
                <div class="contacts-row ${isSel ?"on" : ""}" data-contact-select="${escapeHtml(ct.id)}">
                  <span class="mail-avatar">${escapeHtml(getInitials(ct.display_name || ct.primary_email))}</span>
                  <div class="contacts-row-meta">
                    <b>${escapeHtml(ct.display_name || ct.primary_email)}</b>
                    <small>${escapeHtml(subLine)}</small>
                  </div>
                  ${ct.pinned ? icon("star", "ico-sm") : ""}
                  ${hasBounced ? `<span class="badge bad">${escapeHtml(t("mail.contacts_bounced_badge"))}</span>` : ""}
                  ${
                    ct.status === "suggested"
                      ? `<button type="button" class="btn" data-contact-quick-save="${escapeHtml(ct.id)}">${escapeHtml(t("common.save"))}</button>
                         <button type="button" class="btn btn--ghost btn--s" data-contact-quick-hide="${escapeHtml(ct.id)}">${escapeHtml(t("mail.contacts_hide_btn"))}</button>`
                      : ct.primary_email
                        ? `<button type="button" class="btn btn--ghost btn--s" data-contact-quick-email="${escapeHtml(ct.id)}" data-contact-to="${escapeHtml(formatContactRecipient(ct.display_name, ct.primary_email))}" data-contact-acct="${escapeHtml(ct.preferred_account_id || "")}">${escapeHtml(t("mail.contacts_email_btn"))}</button>`
                        : ""
                  }
                </div>
              `;
            })
            .join("");

    contentHtml = `
      <div class="contacts-split">
        <div class="contacts-list">${listHtml}</div>
        ${renderDetailEditor(selectedContact, state.mailContactsAddingNew)}
      </div>
    `;
  }

  return `
    <div class="contacts-shell">
      ${state.mailContactsNotice ? renderStatusBannerHtml(state.mailContactsNotice) : ""}
      <div class="contacts-toolbar">
        <button type="button" id="contacts-back-mail-btn" class="btn">${icon("back", "ico-sm")}<span>${escapeHtml(t("mail.contacts_back_btn"))}</span></button>
        <div class="input-wrap mail-search-wrap">
          ${icon("search", "ico-sm")}
          <input
            id="contacts-search-input"
            class="input"
            type="text"
            spellcheck="false"
            autocomplete="off"
            placeholder="${escapeHtml(t("mail.contacts_search_ph"))}"
            value="${escapeHtml(state.mailContactsQuery)}"
          />
        </div>
        <div class="contacts-toolbar-actions">
          <button type="button" id="contacts-add-btn" class="btn btn--primary">${escapeHtml(t("mail.contacts_add_btn"))}</button>
          <button type="button" id="contacts-import-btn" class="btn">${escapeHtml(t("mail.contacts_import_btn"))}</button>
          <input type="file" id="contacts-import-file" accept=".vcf,.vcard,.csv,text/vcard,text/csv" class="sr-only-copy" />
          <button type="button" id="contacts-export-btn" class="btn">${escapeHtml(t("mail.contacts_export_btn"))}</button>
          <button type="button" id="contacts-sync-btn" class="btn">${escapeHtml(t("mail.contacts_sync_btn"))}</button>
          ${
            googleConfigured
              ? `<button type="button" id="contacts-google-btn" class="btn">${escapeHtml(t("mail.contacts_google_btn"))}</button>`
              : ""
          }
        </div>
      </div>
      ${tabsHtml}
      ${contentHtml}
    </div>
  `;
}

function bindMailContactsEvents(
  container: HTMLElement,
  actions: MailViewActions
): void {
  const rerender = async () => {
    await refreshContactsCache();
    renderMailLaneView(container, actions);
  };

  container
    .querySelector("#contacts-back-mail-btn")
    ?.addEventListener("click", () => {
      state.mailContactsOpen = false;
      renderMailLaneView(container, actions);
    });

  const searchEl = container.querySelector(
    "#contacts-search-input"
  ) as HTMLInputElement | null;
  let cSearchTimer: number | null = null;
  searchEl?.addEventListener("input", () => {
    if (cSearchTimer !== null) window.clearTimeout(cSearchTimer);
    cSearchTimer = window.setTimeout(async () => {
      state.mailContactsQuery = searchEl.value;
      await rerender();
      const ref = document.getElementById(
        "contacts-search-input"
      ) as HTMLInputElement | null;
      if (ref) {
        ref.focus();
        const len = ref.value.length;
        ref.setSelectionRange(len, len);
      }
    }, 150);
  });

  container.querySelectorAll("[data-contacts-tab]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const nextTab = (btn as HTMLElement).getAttribute("data-contacts-tab") as
        | "active"
        | "pinned"
        | "suggested"
        | "cleanup"
        | null;
      if (!nextTab) return;
      state.mailContactsTab = nextTab;
      state.mailContactsAddingNew = false;
      state.mailContactsSelectedId = null;
      await rerender();
    });
  });

  container.querySelector("#contacts-add-btn")?.addEventListener("click", () => {
    state.mailContactsAddingNew = true;
    state.mailContactsSelectedId = null;
    if (state.mailContactsTab === "cleanup") {
      state.mailContactsTab = "active";
    }
    renderMailLaneView(container, actions);
    (document.getElementById("contact-f-display-name") as HTMLInputElement | null)?.focus();
  });

  container.querySelectorAll("[data-contact-select]").forEach((rowEl) => {
    rowEl.addEventListener("click", (e) => {
      const target = e.target as HTMLElement | null;
      if (target?.closest("button")) return;
      const cid = (rowEl as HTMLElement).getAttribute("data-contact-select");
      if (!cid) return;
      state.mailContactsAddingNew = false;
      state.mailContactsSelectedId = cid;
      renderMailLaneView(container, actions);
    });
  });

  container.querySelectorAll("[data-contact-quick-email]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const el = btn as HTMLElement;
      const to = el.getAttribute("data-contact-to") || "";
      const acct = el.getAttribute("data-contact-acct") || "";
      actions.onOpenComposeTab({
        to,
        account_id: acct || undefined,
      });
    });
  });

  container.querySelectorAll("[data-contact-quick-save]").forEach((btn) => {
    btn.addEventListener("click", async (e) => {
      e.stopPropagation();
      const cid = (btn as HTMLElement).getAttribute("data-contact-quick-save") || "";
      const ct = state.mailContactsItems.find((x) => x.id === cid);
      if (!ct) return;
      const res = await sidecarSaveContact({
        id: ct.id,
        status: "active",
      });
      if (res.ok) {
        const msg = t("mail.contacts_status_saved", {
          name: res.contact?.display_name || ct.primary_email,
        });
        state.mailContactsNotice = msg;
        actions.onToast?.(msg, "info");
        await rerender();
      }
    });
  });

  container.querySelectorAll("[data-contact-quick-hide]").forEach((btn) => {
    btn.addEventListener("click", async (e) => {
      e.stopPropagation();
      const cid = (btn as HTMLElement).getAttribute("data-contact-quick-hide") || "";
      if (!cid) return;
      const res = await sidecarDeleteContact(cid, "hide");
      if (res.ok) {
        state.mailContactsNotice = t("mail.contacts_status_hidden");
        actions.onToast?.(state.mailContactsNotice, "info");
        await rerender();
      }
    });
  });

  const emailsContainer = container.querySelector("#contact-emails-container");
  const bindEmailRowRemove = (rowEl: Element) => {
    rowEl
      .querySelector("[data-contact-remove-email-row]")
      ?.addEventListener("click", () => {
        if (!emailsContainer) return;
        const rows = emailsContainer.querySelectorAll("[data-contact-email-row]");
        if (rows.length <= 1) {
          const inp = rowEl.querySelector("[data-contact-email-addr]") as HTMLInputElement | null;
          if (inp) inp.value = "";
          return;
        }
        rowEl.remove();
        const checked = emailsContainer.querySelector("[data-contact-email-primary]:checked");
        if (!checked) {
          const firstRadio = emailsContainer.querySelector(
            "[data-contact-email-primary]"
          ) as HTMLInputElement | null;
          if (firstRadio) firstRadio.checked = true;
        }
      });
  };
  emailsContainer?.querySelectorAll("[data-contact-email-row]").forEach(bindEmailRowRemove);

  container
    .querySelector("#contact-add-email-row-btn")
    ?.addEventListener("click", () => {
      if (!emailsContainer) return;
      const div = document.createElement("div");
      div.className = "contacts-email-row";
      div.setAttribute("data-contact-email-row", String(Date.now()));
      div.innerHTML = `
        <input class="input" type="email" data-contact-email-addr value="" placeholder="alice@example.com" />
        <select class="select" data-contact-email-label>
          <option value="work">work</option>
          <option value="personal">personal</option>
          <option value="other" selected>other</option>
        </select>
        <label class="chip">
          <input type="radio" name="contact_primary_email" data-contact-email-primary />
          <span>${escapeHtml(t("mail.contacts_primary_label"))}</span>
        </label>
        <button type="button" class="ibtn" data-contact-remove-email-row title="${escapeHtml(t("mail.contacts_remove_email_title"))}">${icon("x", "ico-sm")}</button>
      `;
      emailsContainer.appendChild(div);
      bindEmailRowRemove(div);
      (div.querySelector("[data-contact-email-addr]") as HTMLInputElement | null)?.focus();
    });

  const editForm = container.querySelector("#contact-edit-form") as HTMLFormElement | null;
  editForm?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const editId = editForm.getAttribute("data-contact-edit-id") || undefined;
    const disp = (container.querySelector("#contact-f-display-name") as HTMLInputElement | null)?.value.trim() || "";
    const given = (container.querySelector("#contact-f-given-name") as HTMLInputElement | null)?.value.trim() || "";
    const family = (container.querySelector("#contact-f-family-name") as HTMLInputElement | null)?.value.trim() || "";
    const nick = (container.querySelector("#contact-f-nickname") as HTMLInputElement | null)?.value.trim() || "";
    const company = (container.querySelector("#contact-f-company") as HTMLInputElement | null)?.value.trim() || "";
    const role = (container.querySelector("#contact-f-role") as HTMLInputElement | null)?.value.trim() || "";
    const phone = (container.querySelector("#contact-f-phone") as HTMLInputElement | null)?.value.trim() || "";
    const prefAcct = (container.querySelector("#contact-f-pref-acct") as HTMLSelectElement | null)?.value || "";
    const notes = (container.querySelector("#contact-f-notes") as HTMLTextAreaElement | null)?.value || "";
    const aliasesRaw = (container.querySelector("#contact-f-aliases") as HTMLInputElement | null)?.value || "";
    const aliases = aliasesRaw
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);

    const collectedEmails: Array<{ email: string; label: string; is_primary: boolean }> = [];
    container.querySelectorAll("[data-contact-email-row]").forEach((r) => {
      const addr = ((r.querySelector("[data-contact-email-addr]") as HTMLInputElement | null)?.value || "").trim().toLowerCase();
      if (!addr) return;
      const lbl = (r.querySelector("[data-contact-email-label]") as HTMLSelectElement | null)?.value || "other";
      const isPrim = Boolean((r.querySelector("[data-contact-email-primary]") as HTMLInputElement | null)?.checked);
      collectedEmails.push({ email: addr, label: lbl, is_primary: isPrim });
    });
    if (!disp && collectedEmails.length === 0) {
      state.mailContactsNotice = t("mail.contacts_err_name_or_email");
      renderMailLaneView(container, actions);
      return;
    }

    const res = await sidecarSaveContact({
      id: editId,
      display_name: disp,
      given_name: given,
      family_name: family,
      nickname: nick,
      company,
      role,
      phone,
      preferred_account_id: prefAcct,
      notes,
      aliases,
      emails: collectedEmails,
      replace_emails: Boolean(editId),
      status: "active",
    });
    if (res.ok && res.contact) {
      state.mailContactsAddingNew = false;
      state.mailContactsSelectedId = res.contact.id;
      const msg = t("mail.contacts_status_saved", {
        name: res.contact.display_name || res.contact.primary_email,
      });
      state.mailContactsNotice = msg;
      actions.onToast?.(msg, "info");
      await rerender();
    } else {
      state.mailContactsNotice = res.error ?? t("mail.err_failed");
      actions.onToast?.(state.mailContactsNotice, "danger");
      renderMailLaneView(container, actions);
    }
  });

  container.querySelectorAll("[data-contact-pin-toggle]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const el = btn as HTMLElement;
      const cid = el.getAttribute("data-contact-pin-toggle") || "";
      const isPinned = el.getAttribute("data-contact-pinned") === "1";
      if (!cid) return;
      const res = await sidecarSaveContact({ id: cid, pinned: !isPinned });
      if (res.ok) {
        await rerender();
      }
    });
  });

  container.querySelectorAll("[data-contact-hide-action]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const cid = (btn as HTMLElement).getAttribute("data-contact-hide-action") || "";
      if (!cid) return;
      const res = await sidecarDeleteContact(cid, "hide");
      if (res.ok) {
        state.mailContactsSelectedId = null;
        state.mailContactsNotice = t("mail.contacts_status_hidden");
        actions.onToast?.(state.mailContactsNotice, "info");
        await rerender();
      }
    });
  });

  container.querySelectorAll("[data-contact-delete-action]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const cid = (btn as HTMLElement).getAttribute("data-contact-delete-action") || "";
      if (!cid) return;
      const res = await sidecarDeleteContact(cid, "delete");
      if (res.ok) {
        state.mailContactsSelectedId = null;
        state.mailContactsNotice = t("mail.contacts_status_deleted");
        actions.onToast?.(state.mailContactsNotice, "info");
        await rerender();
      }
    });
  });

  container
    .querySelector("#contact-merge-apply-btn")
    ?.addEventListener("click", async () => {
      const targetId = editForm?.getAttribute("data-contact-edit-id") || "";
      const sourceSel = container.querySelector(
        "#contact-merge-source-select"
      ) as HTMLSelectElement | null;
      const sourceId = sourceSel?.value || "";
      if (!targetId || !sourceId) return;
      const res = await sidecarMergeContacts(targetId, [sourceId]);
      if (res.ok) {
        state.mailContactsNotice = t("mail.contacts_status_merged", {
          count: res.merged_count ?? 1,
        });
        actions.onToast?.(state.mailContactsNotice, "info");
        await rerender();
      }
    });

  const importFileInput = container.querySelector(
    "#contacts-import-file"
  ) as HTMLInputElement | null;
  container.querySelector("#contacts-import-btn")?.addEventListener("click", () => {
    importFileInput?.click();
  });
  importFileInput?.addEventListener("change", async () => {
    const file = importFileInput.files?.[0];
    if (!file) return;
    const text = await file.text();
    const fmt = file.name.toLowerCase().endsWith(".csv") ? "csv" : "vcard";
    const res = await sidecarImportContacts(text, fmt);
    importFileInput.value = "";
    if (res.ok) {
      state.mailContactsNotice = t("mail.contacts_status_imported", {
        imported: res.imported ?? 0,
        updated: res.updated ?? 0,
        merged: res.merged ?? 0,
      });
      actions.onToast?.(state.mailContactsNotice, "info");
      await rerender();
    } else {
      state.mailContactsNotice = res.error ?? t("mail.err_failed");
      actions.onToast?.(state.mailContactsNotice, "danger");
      renderMailLaneView(container, actions);
    }
  });

  container.querySelector("#contacts-export-btn")?.addEventListener("click", async () => {
    const res = await sidecarExportContacts("vcard");
    if (res.ok && res.content !== undefined) {
      const fname = res.filename || "satz-contacts.vcf";
      if (actions.onExportContactsFile) {
        await actions.onExportContactsFile(fname, "vcard", res.content);
      } else {
        const blob = new Blob([res.content], { type: "text/vcard" });
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = fname;
        a.click();
        URL.revokeObjectURL(url);
      }
    }
  });

  container.querySelector("#contacts-sync-btn")?.addEventListener("click", async () => {
    const res = await sidecarBackfillContacts(true);
    if (res.ok) {
      state.mailContactsNotice = t("mail.contacts_status_backfilled", {
        count: res.created_or_updated ?? 0,
      });
      actions.onToast?.(state.mailContactsNotice, "info");
      await rerender();
    }
  });

  container.querySelector("#contacts-google-btn")?.addEventListener("click", async () => {
    const res = await sidecarImportGoogleContacts();
    if (res.ok) {
      state.mailContactsNotice = t("mail.contacts_status_imported", {
        imported: res.imported ?? 0,
        updated: res.updated ?? 0,
        merged: res.merged ?? 0,
      });
      actions.onToast?.(state.mailContactsNotice, "info");
      await rerender();
    } else if (res.needs_scope) {
      state.mailContactsNotice = t("mail.contacts_status_google_scope");
      actions.onToast?.(state.mailContactsNotice, "info");
      await actions.onStartGoogleOAuth?.({
        scopes: res.suggested_scopes,
        connect_gmail: true,
        connect_contacts: true,
      });
      renderMailLaneView(container, actions);
    } else {
      state.mailContactsNotice = res.error ?? t("mail.err_failed");
      actions.onToast?.(state.mailContactsNotice, "danger");
      renderMailLaneView(container, actions);
    }
  });

  container
    .querySelector("#contacts-cleanup-apply-btn")
    ?.addEventListener("click", async () => {
      const selected: Array<Record<string, unknown>> = [];
      container.querySelectorAll(".cleanup-action-chk").forEach((chk) => {
        const inp = chk as HTMLInputElement;
        if (!inp.checked) return;
        const raw = inp.getAttribute("data-cleanup-action");
        if (!raw) return;
        try {
          selected.push(JSON.parse(raw) as Record<string, unknown>);
        } catch {
          // Ignore malformed action payload
        }
      });
      if (selected.length === 0) return;
      const res = await sidecarApplyContactsCleanup(selected);
      if (res.ok) {
        state.mailContactsNotice = t("mail.contacts_status_cleaned", {
          count: res.applied ?? selected.length,
        });
        actions.onToast?.(state.mailContactsNotice, "info");
        await rerender();
      }
    });
}

async function runToolbarMailSync(
  container: HTMLElement,
  actions: MailViewActions
): Promise<void> {
  if (state.mailSyncing) return;
  state.mailSyncing = true;
  state.mailSyncingAccountId = null;
  renderMailLaneView(container, actions);
  try {
    await sidecarSyncMail();
    await refreshMailState();
  } finally {
    state.mailSyncing = false;
    state.mailSyncingAccountId = null;
    renderMailLaneView(container, actions);
  }
  await actions.onRefreshState();
}

export function renderMailLaneView(
  container: HTMLElement,
  actions: MailViewActions
): void {
  const lane = state.mailActiveLane;
  const rows = state.mailSearchRows ?? state.mailLaneRows;
  const groups = state.mailLaneGroups ?? [];
  // v0.45: the gate keeps streaming the unlock rows until the hand-off rule fires.
  const unlocked = Boolean(state.knowledge.profile?.unlocked) && !unlockProgressHoldsPrompt();

  const prof = state.knowledge.profile;
  const hasProfiles = (prof?.profiles.length ?? 0) > 0;
  if (!unlocked || !hasProfiles) {
    container.innerHTML = `
      <div class="mail-view">
        ${renderInlineProfileGateHtml({
          iconName: "mail",
          subtitle: t("mail.locked_sub"),
        })}
      </div>
    `;
    bindInlineProfileGateEvents(container, {
      onUnlockProfile: actions.onUnlockProfile,
      onUnlockProfileKeychain: actions.onUnlockProfileKeychain,
      onCreateProfile: actions.onCreateProfile,
      onImportProfileFile: actions.onImportProfileFile,
    });
    return;
  }

  const isSplitView = state.mailSearchRows !== null || lane === "inbox";
  if (rows.length > 0 && state.mailSelectedRowIdx >= rows.length) {
    state.mailSelectedRowIdx = rows.length - 1;
  } else if (state.mailSelectedRowIdx < 0) {
    state.mailSelectedRowIdx = 0;
  }

  let bodyHtml = "";
  const selectedRow = rows[state.mailSelectedRowIdx] ?? rows[0];
  const selectedMsgId = selectedRow
    ? String(selectedRow.id ?? selectedRow.latest_message_id ?? "")
    : "";

  if (isSplitView) {
    const listContent =
      rows.length === 0
        ? `<div class="mail-empty">${escapeHtml(
            state.mailSearchRows !== null
              ? t("mail.search_empty", { query: state.mailSearchQuery })
              : t("mail.inbox_empty")
          )}</div>`
        : renderInboxRowsHtml(rows);
    bodyHtml = `
      <div class="mail-split">
        <div class="mail-list">${listContent}</div>
        ${renderSplitReadingPaneHtml(selectedRow)}
      </div>
    `;
  } else if (lane === "pings") {
    bodyHtml =
      groups.length === 0
        ? `<div class="mail-empty">${escapeHtml(t("mail.pings_empty"))}</div>`
        : `<div class="mail-cards-stack">
            ${groups
              .map((g) => {
                const plat = String(g.platform ?? t("mail.other_platform"));
                const cnt = Number(g.count ?? 0);
                const authorsObj = (g.authors ?? {}) as Record<string, number>;
                const authorSummary = Object.entries(authorsObj)
                  .slice(0, 4)
                  .map(([a, n]) => `${escapeHtml(a)} (${n})`)
                  .join(", ");
                const items = (g.items ?? []) as Array<Record<string, unknown>>;
                return `
                  <div class="card">
                    <div class="card-h">
                      <b>${escapeHtml(plat)}</b>
                      <span class="badge soft">${escapeHtml(tCount("mail.pings_count", cnt))}</span>
                      <span class="end muted">${authorSummary}</span>
                    </div>
                    <div class="mail-card-rows">
                      ${renderInboxRowsHtml(items)}
                    </div>
                  </div>
                `;
              })
              .join("")}
          </div>`;
  } else if (lane === "orders") {
    bodyHtml =
      rows.length === 0
        ? `<div class="mail-empty">${escapeHtml(t("mail.orders_empty"))}</div>`
        : `<div class="mail-cards-stack">
            ${rows
              .map((card, idx) => {
                const merchant = String(card.merchant ?? t("mail.merchant_fallback"));
                const orderNo = String(card.order_number ?? "");
                const status = String(card.status ?? t("mail.ordered_fallback"));
                const trackingNo = String(card.tracking_number ?? "");
                const trackingUrl = String(card.tracking_url ?? "");
                const total = String(card.total ?? "");
                const latestId = String(card.latest_message_id ?? "");
                const emails = (card.emails ?? []) as Array<
                  Record<string, unknown>
                >;
                const isSelected = idx === state.mailSelectedRowIdx;
                return `
                  <div
                    class="card ${isSelected ?"selected" : ""}"
                    data-mail-msg-id="${escapeHtml(latestId)}"
                    data-mail-msg-subject="${escapeHtml(`${merchant} ${orderNo}`)}"
                  >
                    <div class="card-h">
                      <b>${escapeHtml(merchant)}${orderNo ? ` · #${escapeHtml(orderNo)}` : ""}</b>
                      <span class="status"><span class="dot"></span><span>${escapeHtml(status)}</span></span>
                      ${total ? `<span class="end">${escapeHtml(total)}</span>` : ""}
                    </div>
                    ${
                      trackingNo || trackingUrl
                        ? `<div class="extract">
                            ${icon("box", "ico-sm")}
                            <div><b>${escapeHtml(t("mail.tracking"))}</b> · ${escapeHtml(trackingNo || t("mail.shipment_link"))}</div>
                            ${
                              trackingUrl
                                ? `<button type="button" class="btn btn--primary" data-open-site-url="${escapeHtml(trackingUrl)}">${escapeHtml(t("mail.track_btn"))}</button>`
                                : ""
                            }
                          </div>`
                        : ""
                    }
                    <div class="mail-card-rows">
                      ${emails
                        .map((em) => {
                          const eid = String(em.id ?? "");
                          const esubj = String(em.subject ?? "");
                          const ets = Number(em.date ?? 0);
                          return `
                            <div
                              class="mail-row"
                              data-mail-msg-id="${escapeHtml(eid)}"
                              data-mail-msg-subject="${escapeHtml(esubj)}"
                            >
                              <div class="h">
                                <b>${escapeHtml(String(em.status || status))}</b>
                                <span class="time">${ets > 0 ? escapeHtml(formatRelativeTime(String(Math.floor(ets)))) : ""}</span>
                              </div>
                              <div class="s">${escapeHtml(esubj)}</div>
                            </div>
                          `;
                        })
                        .join("")}
                    </div>
                  </div>
                `;
              })
              .join("")}
          </div>`;
  } else if (lane === "promos") {
    bodyHtml =
      rows.length === 0
        ? `<div class="mail-empty">${escapeHtml(t("mail.promos_empty"))}</div>`
        : `<div class="mail-cards-stack">
            ${rows
              .map((comp) => {
                const company = String(comp.company ?? t("mail.company_fallback"));
                const domain = String(comp.domain ?? "");
                const activeCodes = (comp.active_codes ?? []) as Array<
                  Record<string, unknown>
                >;
                const expiredCodes = (comp.expired_codes ?? []) as Array<
                  Record<string, unknown>
                >;
                const emails = (comp.emails ?? []) as Array<
                  Record<string, unknown>
                >;
                return `
                  <div class="card">
                    <div class="card-h">
                      <b>${escapeHtml(company)}</b>
                      <span class="muted">${escapeHtml(domain)}</span>
                      <span class="end muted">${escapeHtml(tCount("mail.active_codes_count", activeCodes.length))}</span>
                    </div>
                    ${
                      activeCodes.length > 0
                        ? `<div class="mail-chip-row">
                            ${activeCodes
                              .map((c) => {
                                const codeStr = String(c.code ?? "");
                                const valStr = String(c.discount_value ?? "");
                                const expStr = String(c.expiry ?? "");
                                return `
                                  <button type="button" class="chip" data-copy-promo-code="${escapeHtml(codeStr)}" title="${escapeHtml(t("mail.copy_code_title"))}">
                                    <strong>${escapeHtml(codeStr)}</strong>
                                    ${valStr ? `<span>${escapeHtml(valStr)}</span>` : ""}
                                    ${expStr ? `<span class="muted">${escapeHtml(t("top.promo_exp", { expiry: expStr }))}</span>` : ""}
                                  </button>
                                `;
                              })
                              .join("")}
                          </div>`
                        : ""
                    }
                    ${
                      expiredCodes.length > 0
                        ? `<div class="muted">${escapeHtml(
                            t("mail.expired_list", {
                              codes: expiredCodes.map((c) => String(c.code ?? "")).join(", "),
                            })
                          )}</div>`
                        : ""
                    }
                    <div class="mail-card-rows">
                      ${emails
                        .map((em) => {
                          const eid = String(em.id ?? "");
                          const esubj = String(em.subject ?? "");
                          const ets = Number(em.date ?? 0);
                          return `
                            <div
                              class="mail-row"
                              data-mail-msg-id="${escapeHtml(eid)}"
                              data-mail-msg-subject="${escapeHtml(esubj)}"
                            >
                              <div class="h">
                                <b>${escapeHtml(company)}</b>
                                <span class="time">${ets > 0 ? escapeHtml(formatRelativeTime(String(Math.floor(ets)))) : ""}</span>
                              </div>
                              <div class="s">${escapeHtml(esubj)}</div>
                            </div>
                          `;
                        })
                        .join("")}
                    </div>
                  </div>
                `;
              })
              .join("")}
          </div>`;
  }

  const clf = state.mailClassifierInfo;
  const isCold = clf.model_version === "cold";
  const onboardingCands = state.mailOnboardingCandidates ?? [];
  const showOnboardingBtn = isCold && onboardingCands.length > 0;
  const onboardingHtml =
    state.mailOnboardingOpen && onboardingCands.length > 0
      ? `
      <div class="card" id="mail-onboarding-panel">
        <div class="card-h">
          <b>${escapeHtml(tCount("mail.help_sort_count", onboardingCands.length))}</b>
          <span class="muted">${escapeHtml(clf.status_text)}</span>
          <span class="end">
            <button id="mail-onboarding-close-btn" type="button" class="btn btn--ghost btn--s">${escapeHtml(t("common.close"))}</button>
          </span>
        </div>
        <div class="mail-cards-stack">
          ${onboardingCands
            .map((cand) => {
              const cid = String(cand.id ?? "");
              const cfrom = String(cand.from_name || cand.from_addr || t("mail.unknown_sender"));
              const csubj = String(cand.subject || t("brain.no_subject"));
              const csnip = String(cand.snippet || "").slice(0, 140);
              const cpred = String(cand.pred_label || "email");
              return `
                <div class="card inset" data-onboarding-card="${escapeHtml(cid)}">
                  <div class="card-h">
                    <b>${escapeHtml(cfrom)}</b>
                    <span class="muted truncate">${escapeHtml(csubj)}</span>
                    <span class="end badge soft">${escapeHtml(evalLabelText(cpred))}</span>
                  </div>
                  <div class="muted">${escapeHtml(csnip)}</div>
                  <div class="mail-read-actions">
                    <span class="muted">${escapeHtml(t("mail.is_promo_q"))}</span>
                    <span class="end">
                      <button type="button" class="btn" data-onboard-msg="${escapeHtml(cid)}" data-onboard-label="promotion">${escapeHtml(t("mail.onboard_promo"))}</button>
                      <button type="button" class="btn" data-onboard-msg="${escapeHtml(cid)}" data-onboard-label="email">${escapeHtml(t("mail.onboard_inbox"))}</button>
                      <button type="button" class="btn" data-onboard-msg="${escapeHtml(cid)}" data-onboard-label="ping">${escapeHtml(t("mail.onboard_ping"))}</button>
                      <button type="button" class="btn" data-onboard-msg="${escapeHtml(cid)}" data-onboard-label="information">${escapeHtml(t("mail.onboard_order"))}</button>
                    </span>
                  </div>
                </div>
              `;
            })
            .join("")}
        </div>
      </div>
    `
      : "";

  const activeAccountObj = state.mailAccounts.find(
    (a) => a.id === state.mailActiveAccountId
  );
  const activeScopeLabel = activeAccountObj
    ? activeAccountObj.label || activeAccountObj.email
    : t("rail.all_mail");
  const laneLabel =
    lane === "inbox"
      ? t("top.mail_inbox")
      : lane === "pings"
        ? t("top.mail_pings")
        : lane === "orders"
          ? t("top.mail_orders")
          : t("top.mail_promos");

  const showEmptyAccountsSetupOnly =
    !state.mailContactsOpen &&
    state.mailAccounts.length === 0 &&
    rows.length === 0 &&
    groups.length === 0 &&
    state.mailSearchRows === null;

  container.innerHTML = `
    <div class="mail-view ${isSplitView && !showEmptyAccountsSetupOnly && !state.mailContactsOpen ?"mail-view-split" : ""}">
      ${renderAcctBarHtml(showOnboardingBtn)}
      ${
        state.mailContactsOpen
          ? renderMailContactsViewHtml()
          : showEmptyAccountsSetupOnly
            ? `
            <div class="banner">
              ${icon("mail", "ico-sm")}
              <span><b>${escapeHtml(t("mail.empty_setup_title"))}</b> - ${escapeHtml(t("mail.empty_setup_subtitle"))}</span>
            </div>
            ${onboardingHtml}
            ${renderMailAccountsSectionHtml()}
          `
            : `
            <div class="mail-toolbar">
              <div class="input-wrap mail-search-wrap">
                ${icon("search", "ico-sm")}
                <input
                  id="mail-search-input"
                  class="input"
                  type="text"
                  spellcheck="false"
                  autocorrect="off"
                  autocapitalize="off"
                  placeholder="${escapeHtml(t("mail.search_ph"))}"
                  value="${escapeHtml(state.mailSearchQuery)}"
                />
              </div>
              ${
                state.mailSearchRows !== null
                  ? `<button id="mail-search-clear-btn" type="button" class="btn">${escapeHtml(t("common.clear"))}</button>`
                  : ""
              }
              <span class="mail-toolbar-meta">${escapeHtml(t("mail.toolbar_meta", { scope: activeScopeLabel, lane: laneLabel, count: rows.length, classifier: clf.status_text }))}</span>
            </div>
            ${onboardingHtml}
            ${bodyHtml}
            ${state.mailAccounts.length === 0 ? renderMailAccountsSectionHtml() : ""}
          `
      }
    </div>
  `;

  if (state.mailContactsOpen) {
    container.querySelectorAll("[data-mail-acct-tab]").forEach((el) => {
      el.addEventListener("click", () => {
        const acctVal = (el as HTMLElement).getAttribute("data-mail-acct-tab") ?? "all";
        state.mailContactsOpen = false;
        actions.onSelectMailAccount?.(acctVal === "all" ? null : acctVal);
      });
    });
    container
      .querySelector("#mail-add-account-btn")
      ?.addEventListener("click", () => {
        actions.onAddMailAccount?.();
      });
    container
      .querySelector("#mail-contacts-toggle-btn")
      ?.addEventListener("click", () => {
        state.mailContactsOpen = false;
        renderMailLaneView(container, actions);
      });
    container
      .querySelector("#mail-compose-btn")
      ?.addEventListener("click", () => {
        actions.onOpenComposeTab();
      });
    container
      .querySelector("#mail-lane-refresh-btn")
      ?.addEventListener("click", () => {
        void runToolbarMailSync(container, actions);
      });
    bindMailContactsEvents(container, actions);
    return;
  }

  const needSelectedDetail = !state.mailMessageDetails[selectedMsgId];
  const needSelectedHtml = !state.mailMessageHtml[selectedMsgId]?.html?.trim();
  if (
    isSplitView &&
    selectedMsgId &&
    (needSelectedDetail || needSelectedHtml) &&
    !pendingPreviewIds.has(selectedMsgId)
  ) {
    pendingPreviewIds.add(selectedMsgId);
    void (async () => {
      let hydratedAny = false;
      try {
        const [detailRes, htmlRes] = await Promise.all([
          needSelectedDetail ? sidecarGetMailMessage(selectedMsgId) : Promise.resolve(null),
          needSelectedHtml ? sidecarGetMailMessageHtml(selectedMsgId) : Promise.resolve(null),
        ]);
        if (detailRes && detailRes.ok) {
          state.mailMessageDetails[selectedMsgId] = detailRes;
          hydratedAny = true;
        }
        if (htmlRes && htmlRes.ok && htmlRes.html && htmlRes.html.trim()) {
          state.mailMessageHtml[selectedMsgId] = {
            html: htmlRes.html,
            csp:
              htmlRes.csp ||
              "default-src 'none'; img-src data: cid:; style-src 'unsafe-inline'; font-src data:",
            translated_html: htmlRes.translated_html || undefined,
            translation_source_lang: htmlRes.translation_source_lang || undefined,
            translation_target_lang: htmlRes.translation_target_lang || undefined,
          };
          hydratedAny = true;
        }
      } finally {
        pendingPreviewIds.delete(selectedMsgId);
      }
      if (!hydratedAny || !container.isConnected || !state.activeTabId.startsWith("lane:")) {
        return;
      }
      const curRows = state.mailSearchRows ?? state.mailLaneRows;
      const curSelected = curRows[state.mailSelectedRowIdx] ?? curRows[0];
      const curId = curSelected
        ? String(curSelected.id ?? curSelected.latest_message_id ?? "")
        : "";
      if (curId === selectedMsgId) {
        renderMailLaneView(container, actions);
      }
    })();
  }

  container.querySelectorAll("[data-mail-acct-tab]").forEach((el) => {
    el.addEventListener("click", () => {
      const acctVal = (el as HTMLElement).getAttribute("data-mail-acct-tab") ?? "all";
      actions.onSelectMailAccount?.(acctVal === "all" ? null : acctVal);
    });
  });

  container
    .querySelector("#mail-add-account-btn")
    ?.addEventListener("click", () => {
      actions.onAddMailAccount?.();
    });

  container
    .querySelector("#mail-onboarding-toggle-btn")
    ?.addEventListener("click", async () => {
      state.mailOnboardingOpen = !state.mailOnboardingOpen;
      await actions.onRefreshState();
    });

  container
    .querySelector("#mail-onboarding-close-btn")
    ?.addEventListener("click", async () => {
      state.mailOnboardingOpen = false;
      await actions.onRefreshState();
    });

  container.querySelectorAll("[data-onboard-msg]").forEach((btn) => {
    btn.addEventListener("click", async (e) => {
      e.stopPropagation();
      const el = btn as HTMLElement;
      const mid = el.getAttribute("data-onboard-msg");
      const targetLbl = el.getAttribute("data-onboard-label") as
        | "email"
        | "ping"
        | "information"
        | "promotion"
        | null;
      if (!mid || !targetLbl) return;
      await sidecarLabelMailMessage(mid, targetLbl);
      await refreshMailState();
      await actions.onRefreshState();
    });
  });

  const searchInput = container.querySelector(
    "#mail-search-input"
  ) as HTMLInputElement | null;
  let searchDebounceTimer: number | null = null;
  searchInput?.addEventListener("input", () => {
    if (searchDebounceTimer !== null) {
      window.clearTimeout(searchDebounceTimer);
    }
    searchDebounceTimer = window.setTimeout(async () => {
      const q = searchInput.value.trim();
      state.mailSearchQuery = q;
      state.mailSelectedRowIdx = 0;
      if (!q) {
        state.mailSearchRows = null;
      } else {
        const res = await sidecarSearchMail(q, state.mailActiveAccountId);
        state.mailSearchRows = res.rows ?? [];
      }
      await actions.onRefreshState();
      const refocused = document.getElementById(
        "mail-search-input"
      ) as HTMLInputElement | null;
      if (refocused) {
        refocused.focus();
        const len = refocused.value.length;
        refocused.setSelectionRange(len, len);
      }
    }, 220);
  });
  searchInput?.addEventListener("keydown", async (e) => {
    if (e.key === "Enter") {
      if (searchDebounceTimer !== null) {
        window.clearTimeout(searchDebounceTimer);
      }
      const q = searchInput.value.trim();
      state.mailSearchQuery = q;
      state.mailSelectedRowIdx = 0;
      if (!q) {
        state.mailSearchRows = null;
      } else {
        const res = await sidecarSearchMail(q, state.mailActiveAccountId);
        state.mailSearchRows = res.rows ?? [];
      }
      await actions.onRefreshState();
    } else if (e.key === "Escape") {
      if (searchDebounceTimer !== null) {
        window.clearTimeout(searchDebounceTimer);
      }
      state.mailSearchQuery = "";
      state.mailSearchRows = null;
      await actions.onRefreshState();
    }
  });

  container
    .querySelector("#mail-search-clear-btn")
    ?.addEventListener("click", async () => {
      state.mailSearchQuery = "";
      state.mailSearchRows = null;
      state.mailSelectedRowIdx = 0;
      await actions.onRefreshState();
    });

  container
    .querySelector("#mail-contacts-toggle-btn")
    ?.addEventListener("click", async () => {
      state.mailContactsOpen = !state.mailContactsOpen;
      state.mailContactsAddingNew = false;
      if (state.mailContactsOpen) {
        await refreshContactsCache();
      }
      renderMailLaneView(container, actions);
    });

  container
    .querySelector("#mail-compose-btn")
    ?.addEventListener("click", () => {
      actions.onOpenComposeTab();
    });

  container
    .querySelector("#mail-lane-refresh-btn")
    ?.addEventListener("click", () => {
      void runToolbarMailSync(container, actions);
    });

  if (isSplitView) {
    container.querySelectorAll(".mail-list [data-mail-msg-id]").forEach((el) => {
      el.addEventListener("click", (e) => {
        e.stopPropagation();
        const idxAttr = (el as HTMLElement).getAttribute("data-mail-row-idx");
        const nextIdx = idxAttr !== null ? Number(idxAttr) : -1;
        if (nextIdx >= 0 && nextIdx !== state.mailSelectedRowIdx) {
          state.mailSelectedRowIdx = nextIdx;
          renderMailLaneView(container, actions);
        }
      });
      el.addEventListener("dblclick", (e) => {
        e.stopPropagation();
        const mid = (el as HTMLElement).getAttribute("data-mail-msg-id");
        const subj =
          (el as HTMLElement).getAttribute("data-mail-msg-subject") || t("common.mail");
        if (mid) {
          actions.onOpenEmailMessage(mid, subj);
        }
      });
    });

    container
      .querySelector(".mail-list .mail-row.on")
      ?.scrollIntoView({ block: "nearest" });

    const readPane = (container.querySelector(".mail-read") as HTMLElement | null) ?? container;
    bindEmailAccordionEvents(readPane, {
      onRerender: () => {
        renderMailLaneView(container, actions);
      },
      onOpenEmailTab: (mid, subj) => {
        actions.onOpenEmailMessage(mid, subj);
      },
      onOpenSiteUrl: (url, title, activate) => {
        actions.onOpenSiteUrl(url, title, activate);
      },
      onOpenComposeTab: (seed) => {
        actions.onOpenComposeTab(seed);
      },
      onBindEmailReader: actions.onBindEmailReader,
    });
  } else {
    container.querySelectorAll("[data-mail-msg-id]").forEach((el) => {
      el.addEventListener("click", (e) => {
        e.stopPropagation();
        const mid = (el as HTMLElement).getAttribute("data-mail-msg-id");
        const subj =
          (el as HTMLElement).getAttribute("data-mail-msg-subject") || t("common.mail");
        if (mid) {
          actions.onOpenEmailMessage(mid, subj);
        }
      });
    });
  }

  container.querySelectorAll("[data-open-site-url]").forEach((btn) => {
    if ((btn as HTMLElement).closest(".mail-acc-panel")) return;
    bindMailOpenSiteUrlButton(btn, actions.onOpenSiteUrl, t("mail.track_package"));
  });

  bindMailIframeInteractions(container, {
    onOpenUrl: actions.onOpenSiteUrl,
    onOpenMailto: (seed) => actions.onOpenComposeTab(seed),
  });

  container.querySelectorAll(".mail-body a[href]").forEach((a) => {
    const openMailBodyAnchor = (e: Event, activate: boolean) => {
      e.preventDefault();
      e.stopPropagation();
      const rawHref = (a as HTMLAnchorElement).getAttribute("href") ?? "";
      if (/^mailto:/i.test(rawHref)) {
        actions.onOpenComposeTab(parseMailtoHref(rawHref));
        return;
      }
      const webUrl = normalizeEmailLinkUrl(rawHref);
      if (webUrl) {
        const label = ((a as HTMLElement).textContent || "")
          .replace(/\s+/g, " ")
          .trim()
          .slice(0, 80);
        actions.onOpenSiteUrl(webUrl, label, activate);
      }
    };
    a.addEventListener("click", (e) => {
      openMailBodyAnchor(e, shouldActivateOnClick(e as MouseEvent));
    });
    a.addEventListener("mousedown", (e) => {
      if ((e as MouseEvent).button === 1) e.preventDefault();
    });
    a.addEventListener("auxclick", (e) => {
      if ((e as MouseEvent).button === 1) openMailBodyAnchor(e, false);
    });
  });

  container.querySelectorAll("[data-copy-promo-code]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const code = (btn as HTMLElement).getAttribute("data-copy-promo-code");
      if (code && navigator.clipboard) {
        void navigator.clipboard.writeText(code);
        (btn as HTMLElement).innerHTML = `<strong>${escapeHtml(t("top.promo_copied"))}</strong>`;
      }
    });
  });

  if (state.mailAccounts.length === 0) {
    bindMailAccountsEvents(container, actions.onRefreshState, actions.onStartGoogleOAuth);
  }
}

function renderInboxRowsHtml(rows: Array<Record<string, unknown>>): string {
  const showAccountBadge =
    state.mailActiveAccountId === null && state.mailAccounts.length > 0;
  return rows
    .map((r, idx) => {
      const id = String(r.id ?? r.latest_message_id ?? "");
      const fromStr = String(
        r.from_name || r.from_addr || r.merchant || r.company || t("mail.unknown_sender")
      );
      const acctEmail = String(r.account_email ?? "");
      const subj = String(
        r.subject || r.order_number || r.domain || t("brain.no_subject")
      );
      const snip = String(r.snippet || r.status || "");
      const showOrig = Boolean(id && state.mailMessageShowOriginal[id]);
      const trSubj = String(r.translated_subject || "").trim();
      const trSnip = String(r.translated_snippet || "").trim();
      const trSrc = String(r.translation_source_lang || "").trim();
      const trTgt = String(
        r.translation_target_lang ||
          state.contentTranslationConfig?.primary_language ||
          "en"
      ).trim();
      const dispSubj = !showOrig && trSubj ? trSubj : subj;
      const dispSnip = !showOrig && trSnip ? trSnip : snip;
      const hasTrBadge = Boolean(!showOrig && (trSubj || trSnip) && trSrc);
      const ts = Number(r.date ?? r.last_update ?? 0);
      const timeLabel =
        ts > 0 ? formatRelativeTime(String(Math.floor(ts))) : "";
      const unseen = Number(r.seen ?? 1) === 0;
      const needsReply = Number(r.needs_reply ?? 0) === 1;
      const dueDate = r.due_date ? String(r.due_date) : "";
      const isSelected = idx === state.mailSelectedRowIdx;

      return `
        <div
          class="mail-row ${unseen ?"unread" : "read"} ${isSelected ? "on selected" : ""}"
          data-mail-msg-id="${escapeHtml(id)}"
          data-mail-row-idx="${idx}"
          data-mail-msg-subject="${escapeHtml(dispSubj)}"
        >
          <div class="h">
            ${unseen ? `<span class="dot accent" title="${escapeHtml(t("mail.unread"))}"></span>` : ""}
            <b>${escapeHtml(fromStr)}</b>
            ${showAccountBadge && acctEmail ? `<span class="badge soft" title="${escapeHtml(t("mail.account_email_title", { email: acctEmail }))}">${escapeHtml(acctEmail.split("@")[0] || acctEmail)}</span>` : ""}
            ${hasTrBadge ? `<span class="badge soft">${escapeHtml(t("mail.tr_pill", { src: trSrc, tgt: trTgt }))}</span>` : ""}
            ${needsReply ? `<span class="badge">${escapeHtml(t("mail.reply_badge"))}</span>` : ""}
            ${dueDate ? `<span class="badge soft">${escapeHtml(t("mail.due_date", { date: dueDate.slice(5) }))}</span>` : ""}
            <span class="time">${escapeHtml(timeLabel)}</span>
          </div>
          <div class="s">${escapeHtml(dispSubj)}</div>
          <div class="p">${escapeHtml(dispSnip)}</div>
        </div>
      `;
    })
    .join("");
}

export function renderEmailTabHeaderHtml(
  tab: BrowserTab,
  detailObj: Record<string, unknown> | undefined,
  includeOpenTabBtn = false,
  openTabLabel?: string
): string {
  const msg = (detailObj?.message ?? detailObj ?? {}) as Record<string, unknown>;
  const mid = String(
    msg.id || tab.url.replace("satzmail://message/", "").split("/")[0]
  );
  const fromName = String(msg.from_name || "");
  const fromAddr = String(msg.from_addr || "");
  const fromDisp = fromName ? `${fromName} <${fromAddr}>` : fromAddr || t("mail.loading");
  const toList = ((msg.to ?? []) as Array<Record<string, string>>)
    .map((x) => x.email || x.name)
    .join(", ");
  const ccList = ((msg.cc ?? []) as Array<Record<string, string>>)
    .map((x) => x.email || x.name)
    .join(", ");
  const subj = String(msg.subject || tab.title || t("brain.no_subject"));
  const trObj = (msg.translation as Record<string, unknown> | undefined) ?? undefined;
  const cachedHtml = mid ? state.mailMessageHtml[mid] : undefined;
  const srcLang = String(
    trObj?.source_lang ||
      msg.translation_source_lang ||
      msg.detected_language ||
      cachedHtml?.translation_source_lang ||
      ""
  );
  const primaryLang = state.contentTranslationConfig?.primary_language || "en";
  const tgtLang = String(
    trObj?.target_lang ||
      msg.translation_target_lang ||
      cachedHtml?.translation_target_lang ||
      primaryLang
  );
  const hasTranslation = Boolean(trObj || cachedHtml?.translated_html);
  const showOrig = Boolean(mid && state.mailMessageShowOriginal[mid]);
  const trSubj = String(trObj?.subject || msg.translated_subject || "").trim();
  const dispSubj = !showOrig && trSubj ? trSubj : subj;
  const needsTranslateOffer = Boolean(
    mid && !hasTranslation && srcLang && !isContentLanguageAllowed(srcLang)
  );
  const label = String(msg.label || "email");
  const ts = Number(msg.date ?? 0);
  const whenLabel = ts > 0 ? formatRelativeTime(String(Math.floor(ts))) : "";
  const allowRemote = Boolean(msg.allow_remote_images);
  const attachments = (msg.attachments ?? []) as Array<Record<string, unknown>>;
  const unsubInfo = (msg.unsubscribe ?? {}) as Record<string, unknown>;
  const canUnsub = Boolean(unsubInfo.available);

  return `
    <div class="section" id="email-tab-header-${escapeHtml(tab.id)}">
      <h2 class="mail-subject">${escapeHtml(dispSubj)}</h2>
      <div class="mail-from">
        <span class="mail-avatar">${escapeHtml(getInitials(fromName || fromAddr))}</span>
        <div class="mail-from-meta">
          <b>${escapeHtml(fromDisp)}</b>
          ${toList || ccList ? `<small>${toList ? escapeHtml(t("mail.to_list", { to: toList })) : ""}${toList && ccList ? " · " : ""}${ccList ? escapeHtml(t("mail.cc_list", { cc: ccList })) : ""}</small>` : ""}
        </div>
        ${whenLabel ? `<span class="when">${escapeHtml(whenLabel)}</span>` : ""}
      </div>
      <div class="mail-read-actions">
        <button type="button" class="btn btn--primary" data-email-reply="${escapeHtml(mid)}">${icon("reply", "ico-sm")}<span>${escapeHtml(t("mail.reply_badge"))}</span></button>
        <button type="button" class="btn" data-email-reply-all="${escapeHtml(mid)}">${escapeHtml(t("mail.reply_all"))}</button>
        <button type="button" class="btn" data-email-forward="${escapeHtml(mid)}">${escapeHtml(t("mail.forward"))}</button>
        ${
          fromAddr
            ? (() => {
                const knownCt = state.mailContactsByEmail[fromAddr.trim().toLowerCase()];
                if (knownCt && knownCt.status === "active") {
                  return `<button type="button" class="btn" data-email-view-contact="${escapeHtml(knownCt.id)}">${icon("users", "ico-sm")}<span>${escapeHtml(t("mail.contacts_view_btn"))}</span></button>`;
                }
                return `<button type="button" class="btn" data-email-save-contact="${escapeHtml(mid)}" data-contact-email="${escapeHtml(fromAddr)}" data-contact-name="${escapeHtml(fromName)}">${icon("users", "ico-sm")}<span>${escapeHtml(t("mail.contacts_save_btn"))}</span></button>`;
              })()
            : ""
        }
        <button type="button" class="btn" data-email-hide="${escapeHtml(mid)}">${icon("archive", "ico-sm")}<span>${escapeHtml(t("common.archive"))}</span></button>
        ${
          canUnsub
            ? `<button type="button" class="btn" data-email-unsubscribe="${escapeHtml(mid)}" data-email-sender="${escapeHtml(fromName || fromAddr)}">${escapeHtml(t("mail.unsubscribe"))}</button>`
            : ""
        }
        ${
          mid
            ? hasTranslation
              ? `<button type="button" class="btn" data-email-toggle-orig="${escapeHtml(mid)}">${escapeHtml(
                  showOrig
                    ? t("mail.tr_show_translated", { src: srcLang || "?", tgt: tgtLang })
                    : t("mail.tr_show_orig", { src: srcLang || "?" })
                )}</button>`
              : `<button type="button" class="${needsTranslateOffer ?"btn btn--primary" : "btn"}" data-email-translate="${escapeHtml(mid)}">${escapeHtml(
                  t("mail.tr_translate_btn", { tgt: primaryLang })
                )}</button>`
            : ""
        }
        ${
          hasTranslation && !showOrig
            ? `<span class="badge soft">${escapeHtml(t("mail.tr_pill", { src: srcLang || "?", tgt: tgtLang }))}</span>`
            : ""
        }
        ${
          includeOpenTabBtn
            ? `<button type="button" class="btn btn--ghost btn--s" data-mail-open-tab="${escapeHtml(mid)}" data-mail-open-subject="${escapeHtml(dispSubj)}">${icon("external", "ico-sm")}<span>${escapeHtml(openTabLabel || t("mail.open_tab"))}</span></button>`
            : ""
        }
        <div class="end">
          <label class="mail-move-wrap">
            <span class="muted">${escapeHtml(t("mail.move_to_label"))}</span>
            <select
              class="select mail-move-select"
              data-email-move="${escapeHtml(mid)}"
              aria-label="${escapeHtml(t("mail.move_lane_aria"))}"
            >
              <option value="email" ${label === "email" ? "selected" : ""}>${escapeHtml(t("top.mail_inbox"))}</option>
              <option value="ping" ${label === "ping" ? "selected" : ""}>${escapeHtml(t("top.mail_pings"))}</option>
              <option value="information" ${label === "information" ? "selected" : ""}>${escapeHtml(t("top.mail_orders"))}</option>
              <option value="promotion" ${label === "promotion" ? "selected" : ""}>${escapeHtml(t("top.mail_promos"))}</option>
            </select>
          </label>
          ${
            !allowRemote && fromAddr
              ? `<button type="button" class="btn" data-email-allow-remote="${escapeHtml(fromAddr)}">${escapeHtml(t("mail.load_images"))}</button>`
              : ""
          }
        </div>
      </div>
      ${
        attachments.length > 0
          ? `<div class="mail-atts-row">
              <span class="muted">${escapeHtml(t("mail.attachments_n", { count: attachments.length }))}</span>
              ${attachments
                .map((a) => {
                  const partId = String(a.part_id ?? "");
                  const fname = String(a.filename ?? "file");
                  const sizeKb = Math.max(1, Math.round(Number(a.size ?? 0) / 1024));
                  const attKey = `${mid}:${partId}`;
                  const isPrev = Boolean(state.previewedAttachments[attKey]);
                  return `
                    <span class="mail-att-group">
                      <button type="button" class="chip" data-email-preview-att="${escapeHtml(mid)}" data-part-id="${escapeHtml(partId)}">
                        ${icon("doc", "ico-sm")}
                        <span>${isPrev ? escapeHtml(t("mail.att_hide")) : escapeHtml(fname)} (${escapeHtml(t("mail.att_kb", { size: sizeKb }))})</span>
                      </button>
                      <button type="button" class="btn btn--ghost btn--s" data-email-save-att="${escapeHtml(mid)}" data-part-id="${escapeHtml(partId)}">${escapeHtml(t("common.save"))}</button>
                    </span>
                  `;
                })
                .join("")}
            </div>
            ${attachments
              .map((a) => {
                const partId = String(a.part_id ?? "");
                const attKey = `${mid}:${partId}`;
                const prev = state.previewedAttachments[attKey];
                if (!prev) return "";
                const mimeLow = String(prev.mime || "").split(";")[0].trim().toLowerCase();
                const isRasterImg =
                  mimeLow === "image/png" ||
                  mimeLow === "image/jpeg" ||
                  mimeLow === "image/gif" ||
                  mimeLow === "image/webp";
                if (prev.preview_allowed !== false && isRasterImg && prev.data_url.startsWith(`data:${mimeLow};base64,`)) {
                  return `<img class="attach-img" src="${escapeHtml(prev.data_url)}" alt="${escapeHtml(prev.filename)}" />`;
                }
                if (prev.preview_allowed !== false && mimeLow === "application/pdf" && prev.data_url.startsWith("data:application/pdf;base64,")) {
                  return `<embed class="attach-embed" type="application/pdf" src="${escapeHtml(prev.data_url)}" />`;
                }
                if (prev.preview_allowed !== false && mimeLow === "text/plain") {
                  return `<pre class="attach-text">${escapeHtml(prev.text_preview ?? "")}</pre>`;
                }
                return `<div class="attach-notice">${escapeHtml(t("mail.att_preview_unavailable", { mime: mimeLow || "binary" }))}</div>`;
              })
              .join("")}`
          : ""
      }
    </div>
  `;
}

export function renderEmailAgentRailCardsHtml(
  detailObj: Record<string, unknown> | undefined
): string {
  const msg = (detailObj?.message ?? detailObj ?? {}) as Record<string, unknown>;
  if (!msg || !msg.id) {
    return `
      <div class="section">
        <div class="muted">${escapeHtml(t("mail.loading_ctx"))}</div>
      </div>
    `;
  }

  const mid = String(msg.id ?? "");
  const senderCard = msg.sender_card as Record<string, unknown> | null;
  const extracts = (msg.extracts ?? {}) as Record<string, string>;
  const fromDisp = String(msg.from_name || msg.from_addr || t("mail.sender_fallback"));
  const subj = String(msg.subject || t("brain.no_subject"));
  const extractPairs = Object.entries(extracts).filter(
    ([, v]) => v !== undefined && v !== null && String(v).trim() !== ""
  );

  return `
    <div class="section" id="email-focused-rail-cards">
      <div class="card">
        <div class="card-h">
          <b>${escapeHtml(String(senderCard?.name ?? fromDisp))}</b>
          <span class="end badge soft">${escapeHtml(String(senderCard?.type ?? t("mail.contact_type")))}</span>
        </div>
        <div class="muted">${escapeHtml(String(senderCard?.summary ?? msg.from_addr ?? ""))}</div>
      </div>
      <div class="card">
        <div class="card-h">
          <b>${escapeHtml(t("mail.extracted_items"))}</b>
          <span class="end muted">${extractPairs.length}</span>
        </div>
        ${
          extractPairs.length === 0
            ? `<div class="muted">${escapeHtml(t("mail.no_extracts"))}</div>`
            : extractPairs
                .map(([k, v]) => {
                  const valStr = String(v);
                  const webUrl = normalizeEmailLinkUrl(valStr);
                  return webUrl
                    ? `<div class="rail-kv"><span>${escapeHtml(k)}</span><button type="button" class="link inline-page-link" data-open-site-url="${escapeHtml(webUrl)}" data-open-site-title="${escapeHtml(k)}" title="${escapeHtml(t("mail.open_conv_link", { url: webUrl }))}">${escapeHtml(webUrl)} ↗</button></div>`
                    : `<div class="rail-kv"><span>${escapeHtml(k)}</span><span>${escapeHtml(valStr)}</span></div>`;
                })
                .join("")
        }
      </div>
      <div class="mail-chip-row">
        <button type="button" class="chip" data-email-rail-save-brain="${escapeHtml(mid)}" data-email-rail-subj="${escapeHtml(subj)}">
          ${icon("brain", "ico-sm")}
          <span>${escapeHtml(t("mail.save_to_brain"))}</span>
        </button>
        <button type="button" class="chip" data-email-rail-ask="ask about this email: ${escapeHtml(subj)}">
          ${icon("chat", "ico-sm")}
          <span>${escapeHtml(t("mail.ask_about_email"))}</span>
        </button>
        <button type="button" class="chip" data-email-rail-ask="summarize this email">${escapeHtml(t("mail.summarize"))}</button>
        <button type="button" class="chip" data-email-rail-ask="draft a reply to this email">${escapeHtml(t("mail.draft_reply"))}</button>
        <button type="button" class="chip" data-email-rail-ask="extract dates and action items from this email">${escapeHtml(t("mail.extract_dates"))}</button>
      </div>
    </div>
  `;
}

export type MailOutboxStatusSnapshot = Awaited<
  ReturnType<typeof sidecarGetMailOutboxStatus>
>;

export interface OutboxStatusWatcher {
  cancel: () => void;
}

/**
 * Polls `sidecarGetMailOutboxStatus` on a single active timer until an outbox
 * send transitions out of `queued` (or disappears/times out).
 */
export function startOutboxStatusWatcher(
  outboxId: string,
  opts: {
    pollIntervalMs?: number;
    maxAttempts?: number;
    initialDelayMs?: number;
    isActive?: () => boolean;
    onQueuedTick?: (remainingSeconds: number, res: MailOutboxStatusSnapshot) => void;
    onSent: (res: MailOutboxStatusSnapshot) => void;
    onFailed: (detail: string, res: MailOutboxStatusSnapshot) => void;
    onUndone: (res: MailOutboxStatusSnapshot) => void;
    onMissing?: (res: MailOutboxStatusSnapshot) => void;
    onTimeout?: () => void;
  }
): OutboxStatusWatcher {
  const intervalMs = opts.pollIntervalMs ?? 1000;
  const maxAttempts = opts.maxAttempts ?? 40;
  const initialDelayMs = opts.initialDelayMs ?? intervalMs;
  let cancelled = false;
  let timerId: number | null = null;
  let attempts = 0;

  const cancel = () => {
    cancelled = true;
    if (timerId !== null) {
      window.clearTimeout(timerId);
      timerId = null;
    }
  };

  const poll = async () => {
    if (cancelled || (opts.isActive && !opts.isActive())) {
      cancel();
      return;
    }
    attempts += 1;
    const res = await sidecarGetMailOutboxStatus(outboxId);
    if (cancelled || (opts.isActive && !opts.isActive())) {
      cancel();
      return;
    }

    if (res.ok) {
      if (res.status === "sent") {
        cancel();
        opts.onSent(res);
        return;
      }
      if (res.status === "failed" || (res.status === "draft" && res.error)) {
        cancel();
        opts.onFailed(res.error || t("mail.err_failed"), res);
        return;
      }
      if (res.status === "draft") {
        cancel();
        opts.onUndone(res);
        return;
      }
      if (res.status === "queued") {
        const rem = Math.max(
          0,
          Math.ceil((res.send_after ?? 0) - Date.now() / 1000)
        );
        opts.onQueuedTick?.(rem, res);
      }
    } else if (res.error === "Outbox item not found.") {
      cancel();
      opts.onMissing?.(res);
      return;
    }

    if (attempts >= maxAttempts) {
      cancel();
      opts.onTimeout?.();
      return;
    }
    timerId = window.setTimeout(() => {
      void poll();
    }, intervalMs);
  };

  timerId = window.setTimeout(() => {
    void poll();
  }, initialDelayMs);

  return { cancel };
}

export interface ComposeEditorCallbacks {
  onChanged: () => void;
  onClose?: () => void;
  onPopout?: (draft: MailComposeDraft) => void;
  onToast?: (msg: string, variant?: "info" | "danger") => void;
  onSent?: (draft: MailComposeDraft) => void;
  onDraftUpdated?: (draft: MailComposeDraft) => void;
}

interface ActiveComposeOutboxEntry {
  draft: MailComposeDraft;
  callbacks: ComposeEditorCallbacks;
  scopes: Set<string>;
  watcher: OutboxStatusWatcher;
}

const activeComposeOutboxTrackers = new Map<string, ActiveComposeOutboxEntry>();

export function stopComposeOutboxTracking(outboxId?: string): void {
  if (outboxId) {
    const entry = activeComposeOutboxTrackers.get(outboxId);
    if (entry) {
      entry.watcher.cancel();
      activeComposeOutboxTrackers.delete(outboxId);
    }
    return;
  }
  for (const entry of activeComposeOutboxTrackers.values()) {
    entry.watcher.cancel();
  }
  activeComposeOutboxTrackers.clear();
}

export function resetComposeOutboxTrackers(): void {
  stopComposeOutboxTracking();
}

function resolveSentRecipientLabel(
  draft: MailComposeDraft,
  res?: MailOutboxStatusSnapshot
): string {
  return (
    draft.to.trim() ||
    draft.cc.trim() ||
    draft.bcc.trim() ||
    res?.from_email?.trim() ||
    t("common.mail")
  );
}

function markComposeDraftSent(
  draft: MailComposeDraft,
  res?: MailOutboxStatusSnapshot
): string {
  const recip = resolveSentRecipientLabel(draft, res);
  draft.queued_outbox_id = undefined;
  draft.undo_until = undefined;
  draft.confirm_outbox_id = undefined;
  draft.confirm_token = undefined;
  draft.confirm_line = undefined;
  draft.sent_at = res?.sent_at || Date.now() / 1000;
  draft.sent_to = recip;
  draft.status_variant = "good";
  draft.status_msg = t("mail.status_sent_to", { to: recip });
  return draft.status_msg;
}

function updateQueuedCountdownDom(scopes: Set<string>, remSeconds: number): void {
  if (typeof document === "undefined") return;
  const msg =
    remSeconds > 0
      ? t("mail.sending_countdown", { seconds: remSeconds })
      : t("mail.delivering_now");
  for (const sc of scopes) {
    const el = document.querySelector(
      `[data-compose-countdown="${CSS.escape(sc)}"]`
    );
    if (el) {
      el.textContent = msg;
    }
  }
}

function ensureComposeOutboxTracking(
  draft: MailComposeDraft,
  scopeId: string,
  callbacks: ComposeEditorCallbacks
): void {
  const outboxId = (draft.queued_outbox_id || "").trim();
  if (!outboxId || draft.sent_at) return;

  const existing = activeComposeOutboxTrackers.get(outboxId);
  if (existing) {
    existing.draft = draft;
    existing.callbacks = callbacks;
    existing.scopes.add(scopeId);
    return;
  }

  const dueSoon =
    typeof draft.undo_until === "number" &&
    draft.undo_until > 0 &&
    draft.undo_until * 1000 <= Date.now() + 250;

  const entry: ActiveComposeOutboxEntry = {
    draft,
    callbacks,
    scopes: new Set([scopeId]),
    watcher: { cancel: () => undefined },
  };

  entry.watcher = startOutboxStatusWatcher(outboxId, {
    initialDelayMs: dueSoon ? 150 : 750,
    maxAttempts: 45,
    onQueuedTick: (rem, res) => {
      if (typeof res.send_after === "number" && res.send_after > 0) {
        entry.draft.undo_until = res.send_after;
      }
      updateQueuedCountdownDom(entry.scopes, rem);
    },
    onSent: (res) => {
      activeComposeOutboxTrackers.delete(outboxId);
      const sentMsg = markComposeDraftSent(entry.draft, res);
      entry.callbacks.onDraftUpdated?.(entry.draft);
      entry.callbacks.onSent?.(entry.draft);
      entry.callbacks.onToast?.(sentMsg, "info");
      entry.callbacks.onChanged();
    },
    onFailed: (detail) => {
      activeComposeOutboxTrackers.delete(outboxId);
      entry.draft.queued_outbox_id = undefined;
      entry.draft.undo_until = undefined;
      entry.draft.sent_at = undefined;
      entry.draft.sent_to = undefined;
      entry.draft.status_variant = "danger";
      entry.draft.status_msg = t("mail.err_send_failed_detail", { error: detail });
      entry.callbacks.onDraftUpdated?.(entry.draft);
      entry.callbacks.onToast?.(entry.draft.status_msg, "danger");
      entry.callbacks.onChanged();
    },
    onUndone: () => {
      activeComposeOutboxTrackers.delete(outboxId);
      entry.draft.queued_outbox_id = undefined;
      entry.draft.undo_until = undefined;
      entry.draft.sent_at = undefined;
      entry.draft.sent_to = undefined;
      entry.draft.status_variant = "info";
      entry.draft.status_msg = t("mail.status_send_undone");
      entry.callbacks.onDraftUpdated?.(entry.draft);
      entry.callbacks.onToast?.(entry.draft.status_msg, "info");
      entry.callbacks.onChanged();
    },
    onMissing: () => {
      activeComposeOutboxTrackers.delete(outboxId);
      if (entry.draft.queued_outbox_id === outboxId) {
        entry.draft.queued_outbox_id = undefined;
        entry.draft.undo_until = undefined;
        entry.callbacks.onDraftUpdated?.(entry.draft);
        entry.callbacks.onChanged();
      }
    },
  });

  activeComposeOutboxTrackers.set(outboxId, entry);
}

interface ParsedRecipientChip {
  raw: string;
  display: string;
  email: string;
  bounced: boolean;
}

function splitRecipientRawTokens(raw: string): string[] {
  const out: string[] = [];
  let buf = "";
  let inQuotes = false;
  let angleDepth = 0;
  for (let i = 0; i < raw.length; i += 1) {
    const ch = raw[i];
    if (ch === '"' && raw[i - 1] !== "\\") {
      inQuotes = !inQuotes;
      buf += ch;
    } else if (!inQuotes && ch === "<") {
      angleDepth += 1;
      buf += ch;
    } else if (!inQuotes && ch === ">") {
      angleDepth = Math.max(0, angleDepth - 1);
      buf += ch;
    } else if (!inQuotes && angleDepth === 0 && (ch === "," || ch === ";")) {
      const tkn = buf.trim();
      if (tkn) out.push(tkn);
      buf = "";
    } else {
      buf += ch;
    }
  }
  const tail = buf.trim();
  if (tail) out.push(tail);
  return out;
}

function parseRecipientEntries(raw: string): ParsedRecipientChip[] {
  const out: ParsedRecipientChip[] = [];
  const seen = new Set<string>();
  for (const tok of splitRecipientRawTokens(raw || "")) {
    const angleM = tok.match(/^(.*?)\s*<([^<>@\s]+@[^<>@\s]+\.[^<>@\s]+)>\s*$/);
    let display = tok;
    let email = "";
    if (angleM) {
      display = angleM[1].trim().replace(/^["']|["']$/g, "");
      email = angleM[2].trim().toLowerCase();
    } else if (/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(tok)) {
      email = tok.trim().toLowerCase();
      display = email;
    }
    const dedupeKey = (email || tok).toLowerCase();
    if (!dedupeKey || seen.has(dedupeKey)) continue;
    seen.add(dedupeKey);
    let bounced = false;
    if (email) {
      const ct = state.mailContactsByEmail[email];
      if (ct) {
        bounced = (ct.emails ?? []).some(
          (e) => e.email.toLowerCase() === email && Number(e.bounced_at || 0) > 0
        );
      }
    }
    out.push({
      raw: email ? formatContactRecipient(display === email ? "" : display, email) : tok,
      display: display || email || tok,
      email,
      bounced,
    });
  }
  return out;
}

function renderComposeChipHtml(chip: ParsedRecipientChip, scopeId: string, field: string): string {
  const bouncedCls = chip.bounced ? " bounced" : "";
  const titleText = chip.bounced
    ? `${chip.raw} · ${t("mail.contacts_suggest_bounced")}`
    : chip.raw;
  return `
    <span class="compose-chip${bouncedCls}" data-chip-raw="${escapeHtml(chip.raw)}" title="${escapeHtml(titleText)}">
      <span class="compose-chip-label">${escapeHtml(chip.display)}</span>
      <button type="button" class="compose-chip-x" data-chip-remove="${escapeHtml(field)}" data-compose-scope="${escapeHtml(scopeId)}" data-chip-val="${escapeHtml(chip.raw)}" title="${escapeHtml(t("mail.contacts_chip_remove_title"))}">×</button>
    </span>
  `;
}

function renderComposeChipFieldHtml(
  field: "to" | "cc" | "bcc",
  rawVal: string,
  scopeId: string,
  labelText: string,
  placeholderText: string
): string {
  const sc = escapeHtml(scopeId);
  const chips = parseRecipientEntries(rawVal);
  return `
    <div class="compose-chip-field" data-chip-field="${field}" data-compose-scope="${sc}">
      <span class="compose-chip-field-label">${escapeHtml(labelText)}</span>
      <div class="compose-chip-list" data-chip-list="${field}" data-compose-scope="${sc}">
        ${chips.map((ch) => renderComposeChipHtml(ch, scopeId, field)).join("")}
        <input
          class="compose-chip-input"
          type="text"
          autocomplete="off"
          spellcheck="false"
          data-compose-chip-input="${field}"
          data-compose-scope="${sc}"
          placeholder="${chips.length === 0 ? escapeHtml(placeholderText) : ""}"
        />
      </div>
      <input type="hidden" data-compose-field="${field}" data-compose-scope="${sc}" value="${escapeHtml(rawVal)}" />
      <div class="compose-suggest-menu hidden" data-compose-suggest="${field}" data-compose-scope="${sc}" role="listbox"></div>
    </div>
  `;
}

export function renderComposeEditorHtml(
  draft: MailComposeDraft,
  scopeId: string,
  opts?: { mode?: "modal" | "tab" | "inline"; title?: string }
): string {
  const mode = opts?.mode ?? "modal";
  const accounts = state.mailAccounts ?? [];
  const defaultAcct = accounts[0]?.id ?? "";
  if (!draft.account_id && defaultAcct) {
    draft.account_id = defaultAcct;
  }
  const models = getComposeModelsForPicker();
  const activeAiModel =
    draft.ai_model && models.some((m) => m.id === draft.ai_model)
      ? draft.ai_model
      : getDefaultComposeModelId();
  draft.ai_model = activeAiModel;
  const sc = escapeHtml(scopeId);
  const heading =
    opts?.title || (draft.reply_to_message_id ? t("mail.reply_badge") : t("mail.compose_heading"));
  const showCcBcc = mode !== "inline" || Boolean(draft.cc || draft.bcc);
  const isQueued = Boolean(draft.queued_outbox_id && !draft.sent_at);
  const isSent = Boolean(draft.sent_at && !draft.queued_outbox_id);
  const remSec =
    isQueued && typeof draft.undo_until === "number" && draft.undo_until > 0
      ? Math.max(0, Math.ceil(draft.undo_until - Date.now() / 1000))
      : null;
  const countdownText =
    remSec !== null
      ? remSec > 0
        ? t("mail.sending_countdown", { seconds: remSec })
        : t("mail.delivering_now")
      : t("mail.queued_undo");

  return `
    <div class="compose-editor compose-mode-${mode}" data-compose-scope="${sc}">
      <div class="card-h">
        ${icon("compose", "ico-sm")}
        <b>${escapeHtml(heading)}</b>
        <span class="muted">${escapeHtml(t("mail.compose_sub"))}</span>
        ${
          isSent
            ? `<span class="badge good" data-compose-sent-badge="${sc}">${escapeHtml(t("mail.sent_badge"))}</span>`
            : isQueued
              ? `<span class="badge soft">${escapeHtml(t("mail.queued_badge"))}</span>`
              : ""
        }
        <span class="end">
          <button
            type="button"
            class="btn btn--primary"
            data-compose-send="${sc}"
            ${draft.ai_loading || isQueued ? "disabled" : ""}
            title="${escapeHtml(t("mail.prepare_send_title", { mod: MOD_LABEL }))}"
          >${icon("send", "ico-sm")}<span>${escapeHtml(isSent ? t("mail.send_again_btn") : t("mail.send_btn"))}</span></button>
          ${
            mode === "inline"
              ? `<button type="button" class="btn" data-compose-popout="${sc}" title="${escapeHtml(t("mail.popout_title"))}">${icon("external", "ico-sm")}<span>${escapeHtml(t("mail.popout_btn"))}</span></button>`
              : mode === "modal"
                ? `<button type="button" class="ibtn ibtn--s" data-compose-close="${sc}" title="${escapeHtml(t("mail.close_esc_title"))}">${icon("x", "ico-sm")}</button>`
                : ""
          }
        </span>
      </div>

      ${
        draft.status_msg
          ? renderStatusBannerHtml(
              draft.status_msg,
              draft.status_variant,
              isSent ? `data-compose-sent-banner="${sc}"` : undefined
            )
          : ""
      }

      ${
        draft.confirm_token && draft.confirm_line
          ? `<div class="draft" data-compose-confirm-bar="${sc}">
              <div class="gate">${escapeHtml(t("mail.send_gate_note"))}</div>
              <div>${escapeHtml(draft.confirm_line).replace(/\[new\]/g, `<span class="badge soft">${escapeHtml(t("mail.new_recipient_badge"))}</span>`)}</div>
              <div class="acts">
                <button type="button" class="btn btn--primary" data-compose-confirm-send="${sc}">${escapeHtml(t("mail.confirm_send_btn"))}</button>
                <button type="button" class="btn" data-compose-cancel-send="${sc}">${escapeHtml(t("common.cancel"))}</button>
              </div>
            </div>`
          : ""
      }

      ${
        isQueued
          ? `<div class="banner" data-compose-undo-bar="${sc}">
              <span data-compose-countdown="${sc}">${escapeHtml(countdownText)}</span>
              <button type="button" class="btn" data-compose-undo-send="${sc}">${escapeHtml(t("mail.undo_btn"))}</button>
            </div>`
          : ""
      }

      <div class="compose-ai-row">
        <select
          class="select compose-ai-model"
          data-compose-field="ai_model"
          data-compose-scope="${sc}"
          title="${escapeHtml(getModelPrivacySummary(activeAiModel))}"
        >
          ${models
            .map(
              (m) =>
                `<option value="${escapeHtml(m.id)}" ${m.id === activeAiModel ? "selected" : ""}>${escapeHtml(m.label)}</option>`
            )
            .join("")}
        </select>
        <input
          class="input compose-ai-prompt"
          type="text"
          data-compose-field="ai_prompt"
          data-compose-scope="${sc}"
          placeholder="${escapeHtml(draft.body.trim() ? t("mail.ai_revise_ph") : t("mail.ai_generate_ph"))}"
          value="${escapeHtml(draft.ai_prompt ?? "")}"
        />
        <button
          type="button"
          class="btn"
          data-compose-generate="${sc}"
          ${draft.ai_loading ? "disabled" : ""}
        >
          ${icon("spark", "ico-sm")}
          <span>${escapeHtml(draft.ai_loading ? t("mail.generating") : draft.body.trim() ? t("mail.generate_revise") : t("mail.generate"))}</span>
        </button>
      </div>

      <div class="card inset compose-fields-card">
        <div class="form-row">
          <label class="muted">${escapeHtml(t("mail.from_label"))}</label>
          <select class="select" data-compose-field="account_id" data-compose-scope="${sc}">
            ${
              accounts.length === 0
                ? `<option value="">${escapeHtml(t("mail.no_acct_unlocked"))}</option>`
                : accounts
                    .map(
                      (a) =>
                        `<option value="${escapeHtml(a.id)}" ${a.id === draft.account_id ? "selected" : ""}>${escapeHtml(a.label)} &lt;${escapeHtml(a.email)}&gt;</option>`
                    )
                    .join("")
            }
          </select>
        </div>
        <div class="form-row">
          ${renderComposeChipFieldHtml("to", draft.to, scopeId, "To", t("mail.to_ph"))}
        </div>
        ${
          showCcBcc
            ? `
        <div class="form-row">
          ${renderComposeChipFieldHtml("cc", draft.cc, scopeId, t("mail.cc_ph"), t("mail.cc_ph"))}
          ${renderComposeChipFieldHtml("bcc", draft.bcc, scopeId, t("mail.bcc_ph"), t("mail.bcc_ph"))}
        </div>
        `
            : `
        <input type="hidden" data-compose-field="cc" data-compose-scope="${sc}" value="${escapeHtml(draft.cc)}" />
        <input type="hidden" data-compose-field="bcc" data-compose-scope="${sc}" value="${escapeHtml(draft.bcc)}" />
        `
        }
        <div class="form-row">
          <input
            class="input"
            type="text"
            data-compose-field="subject"
            data-compose-scope="${sc}"
            placeholder="${escapeHtml(t("mail.subject_ph"))}"
            value="${escapeHtml(draft.subject)}"
          />
        </div>
        <textarea
          class="textarea ${mode ==="inline" ? "compose-textarea-inline" : "compose-textarea"}"
          data-compose-field="body"
          data-compose-scope="${sc}"
          rows="${mode === "inline" ? 7 : 12}"
          placeholder="${escapeHtml(t("mail.body_ph"))}"
        >${escapeHtml(draft.body)}</textarea>
      </div>
    </div>
  `;
}

export function bindComposeEditorEvents(
  container: HTMLElement,
  draft: MailComposeDraft,
  scopeId: string,
  callbacks: ComposeEditorCallbacks
): void {
  const root = container.querySelector(
    `[data-compose-scope="${CSS.escape(scopeId)}"]`
  ) as HTMLElement | null;
  if (!root) return;

  ensureComposeOutboxTracking(draft, scopeId, callbacks);

  const getField = <T extends HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>(
    field: string
  ): T | null =>
    root.querySelector(`[data-compose-field="${field}"]`) as T | null;

  const getPendingFieldRaw = (field: "to" | "cc" | "bcc", currentHidden: string): string => {
    const inp = root.querySelector(
      `[data-compose-chip-input="${field}"]`
    ) as HTMLInputElement | null;
    const typed = inp?.value.trim() || "";
    if (!typed) return currentHidden;
    const existing = parseRecipientEntries(currentHidden).map((c) => c.raw);
    return existing.length > 0 ? `${existing.join(", ")}, ${typed}` : typed;
  };

  const syncFields = (includePendingChipInputs = false) => {
    const prevTo = draft.to;
    const prevCc = draft.cc;
    const prevBcc = draft.bcc;
    const prevSubj = draft.subject;
    const prevBody = draft.body;
    const acctEl = getField<HTMLSelectElement>("account_id");
    if (acctEl) draft.account_id = acctEl.value;
    const modelEl = getField<HTMLSelectElement>("ai_model");
    if (modelEl) draft.ai_model = modelEl.value as LocalModelId;
    const aiPromptEl = getField<HTMLInputElement>("ai_prompt");
    if (aiPromptEl) draft.ai_prompt = aiPromptEl.value;
    const toEl = getField<HTMLInputElement>("to");
    if (toEl) {
      draft.to = includePendingChipInputs ? getPendingFieldRaw("to", toEl.value) : toEl.value;
    }
    const ccEl = getField<HTMLInputElement>("cc");
    if (ccEl) {
      draft.cc = includePendingChipInputs ? getPendingFieldRaw("cc", ccEl.value) : ccEl.value;
    }
    const bccEl = getField<HTMLInputElement>("bcc");
    if (bccEl) {
      draft.bcc = includePendingChipInputs ? getPendingFieldRaw("bcc", bccEl.value) : bccEl.value;
    }
    const subjEl = getField<HTMLInputElement>("subject");
    if (subjEl) draft.subject = subjEl.value;
    const bodyEl = getField<HTMLTextAreaElement>("body");
    if (bodyEl) draft.body = bodyEl.value;

    if (
      draft.sent_at &&
      (draft.to !== prevTo ||
        draft.cc !== prevCc ||
        draft.bcc !== prevBcc ||
        draft.subject !== prevSubj ||
        draft.body !== prevBody)
    ) {
      draft.sent_at = undefined;
      draft.sent_to = undefined;
      draft.status_msg = undefined;
      draft.status_variant = undefined;
      root.querySelector(`[data-compose-sent-badge="${CSS.escape(scopeId)}"]`)?.remove();
      root.querySelector(`[data-compose-sent-banner="${CSS.escape(scopeId)}"]`)?.remove();
      const sendLabel = root.querySelector(
        `[data-compose-send="${CSS.escape(scopeId)}"] > span`
      );
      if (sendLabel) sendLabel.textContent = t("mail.send_btn");
      callbacks.onDraftUpdated?.(draft);
    }
  };

  root.querySelectorAll("[data-compose-field]").forEach((el) => {
    el.addEventListener("input", () => syncFields(false));
    el.addEventListener("change", () => syncFields(false));
  });

  const bindChipRecipientField = (field: "to" | "cc" | "bcc") => {
    const fieldWrap = root.querySelector(`[data-chip-field="${field}"]`) as HTMLElement | null;
    const chipList = root.querySelector(`[data-chip-list="${field}"]`) as HTMLElement | null;
    const chipInput = root.querySelector(
      `[data-compose-chip-input="${field}"]`
    ) as HTMLInputElement | null;
    const hiddenEl = getField<HTMLInputElement>(field);
    const suggestMenu = root.querySelector(
      `[data-compose-suggest="${field}"]`
    ) as HTMLElement | null;
    if (!fieldWrap || !chipList || !chipInput || !hiddenEl || !suggestMenu) return;

    let suggestions: ContactSuggestion[] = [];
    let activeIdx = 0;
    let debounceTimer: number | null = null;
    let abortCtrl: AbortController | null = null;
    let blurTimer: number | null = null;

    const refreshChipListDom = () => {
      const chips = parseRecipientEntries(hiddenEl.value);
      chipList.querySelectorAll(".compose-chip").forEach((node) => node.remove());
      for (const ch of chips) {
        const tmp = document.createElement("div");
        tmp.innerHTML = renderComposeChipHtml(ch, scopeId, field).trim();
        const chipEl = tmp.firstElementChild as HTMLElement | null;
        if (chipEl) {
          chipEl
            .querySelector("[data-chip-remove]")
            ?.addEventListener("click", (ev) => {
              ev.stopPropagation();
              const next = parseRecipientEntries(hiddenEl.value)
                .filter((x) => x.raw !== ch.raw)
                .map((x) => x.raw);
              hiddenEl.value = next.join(", ");
              syncFields(false);
              callbacks.onDraftUpdated?.(draft);
              refreshChipListDom();
              chipInput.focus();
            });
          chipList.insertBefore(chipEl, chipInput);
        }
      }
      chipInput.placeholder = chips.length === 0 ? t(field === "to" ? "mail.to_ph" : field === "cc" ? "mail.cc_ph" : "mail.bcc_ph") : "";
    };

    const bindExistingChipButtons = () => {
      chipList.querySelectorAll("[data-chip-remove]").forEach((btn) => {
        btn.addEventListener("click", (ev) => {
          ev.stopPropagation();
          const valToRm = (btn as HTMLElement).getAttribute("data-chip-val") || "";
          const next = parseRecipientEntries(hiddenEl.value)
            .filter((x) => x.raw !== valToRm)
            .map((x) => x.raw);
          hiddenEl.value = next.join(", ");
          syncFields(false);
          callbacks.onDraftUpdated?.(draft);
          refreshChipListDom();
          chipInput.focus();
        });
      });
    };
    bindExistingChipButtons();

    const closeSuggest = () => {
      suggestions = [];
      activeIdx = 0;
      suggestMenu.classList.add("hidden");
      suggestMenu.innerHTML = "";
    };

    const renderSuggestMenu = () => {
      if (suggestions.length === 0) {
        closeSuggest();
        return;
      }
      suggestMenu.classList.remove("hidden");
      suggestMenu.innerHTML = suggestions
        .map((s, idx) => {
          const isAct = idx === activeIdx;
          const isBounced = Number(s.bounced_at || 0) > 0;
          const subMeta = [s.email, s.company || s.role].filter(Boolean).join(" · ");
          return `
            <button
              type="button"
              class="compose-suggest-item ${isAct ?"active" : ""}"
              role="option"
              aria-selected="${isAct ? "true" : "false"}"
              data-suggest-idx="${idx}"
              title="${escapeHtml(isBounced ? `${s.email} · ${t("mail.contacts_suggest_bounced")}` : s.email)}"
            >
              <div class="compose-suggest-main">
                <div class="compose-suggest-name-row">
                  <span class="compose-suggest-name">${escapeHtml(s.display_name || s.email)}</span>
                  ${s.nickname ? `<span class="muted">(${escapeHtml(s.nickname)})</span>` : ""}
                </div>
                <span class="compose-suggest-email">${escapeHtml(subMeta)}</span>
              </div>
              <div class="compose-suggest-meta">
                ${s.pinned ? icon("star", "ico-sm") : ""}
                ${s.status === "suggested" ? `<span class="badge soft">${escapeHtml(t("mail.contacts_suggested_badge"))}</span>` : ""}
                ${isBounced ? `<span class="badge bad">${escapeHtml(t("mail.contacts_bounced_badge"))}</span>` : ""}
              </div>
            </button>
          `;
        })
        .join("");

      suggestMenu.querySelectorAll("[data-suggest-idx]").forEach((optBtn) => {
        optBtn.addEventListener("mousedown", (e) => {
          e.preventDefault();
          const i = Number((optBtn as HTMLElement).getAttribute("data-suggest-idx") || 0);
          const chosen = suggestions[i];
          if (chosen) {
            commitRecipientValue(
              formatContactRecipient(chosen.display_name, chosen.email),
              chosen.preferred_account_id
            );
          }
        });
      });
    };

    const commitRecipientValue = (rawCandidate: string, preferredAccountId?: string) => {
      const parsedNew = parseRecipientEntries(rawCandidate);
      if (parsedNew.length === 0) {
        const trimmed = rawCandidate.trim();
        if (!trimmed) return;
        parsedNew.push({ raw: trimmed, display: trimmed, email: "", bounced: false });
      }
      const existing = parseRecipientEntries(hiddenEl.value);
      const wasFirstTo = field === "to" && existing.length === 0 && !draft.reply_to_message_id;
      const seen = new Set(existing.map((c) => (c.email || c.raw).toLowerCase()));
      const merged = [...existing];
      for (const item of parsedNew) {
        const k = (item.email || item.raw).toLowerCase();
        if (!k || seen.has(k)) continue;
        seen.add(k);
        merged.push(item);
      }
      hiddenEl.value = merged.map((c) => c.raw).join(", ");
      chipInput.value = "";

      if (
        wasFirstTo &&
        preferredAccountId &&
        state.mailAccounts.some((a) => a.id === preferredAccountId)
      ) {
        draft.account_id = preferredAccountId;
        const acctSel = getField<HTMLSelectElement>("account_id");
        if (acctSel) acctSel.value = preferredAccountId;
      }

      syncFields(false);
      callbacks.onDraftUpdated?.(draft);
      refreshChipListDom();
      closeSuggest();
    };

    const triggerSuggestFetch = (query: string) => {
      if (debounceTimer !== null) window.clearTimeout(debounceTimer);
      debounceTimer = window.setTimeout(async () => {
        if (abortCtrl) abortCtrl.abort();
        abortCtrl = new AbortController();
        const existingEmails = new Set(
          parseRecipientEntries(hiddenEl.value)
            .map((c) => c.email.toLowerCase())
            .filter(Boolean)
        );
        const list = await sidecarSuggestContacts(query, {
          limit: 7,
          includeSuggested: true,
          accountId: draft.account_id,
          signal: abortCtrl.signal,
        });
        suggestions = list.filter((s) => !existingEmails.has(s.email.toLowerCase()));
        activeIdx = 0;
        renderSuggestMenu();
      }, 90);
    };

    fieldWrap.addEventListener("click", () => {
      chipInput.focus();
    });

    chipInput.addEventListener("focus", () => {
      if (blurTimer !== null) {
        window.clearTimeout(blurTimer);
        blurTimer = null;
      }
      if (chipInput.value.trim().length >= 1) {
        triggerSuggestFetch(chipInput.value.trim());
      }
    });

    chipInput.addEventListener("blur", () => {
      blurTimer = window.setTimeout(() => {
        const pending = chipInput.value.trim();
        if (pending && pending.includes("@")) {
          commitRecipientValue(pending);
        }
        closeSuggest();
      }, 140);
    });

    chipInput.addEventListener("input", () => {
      const val = chipInput.value;
      if (val.includes(",") && !val.includes("<")) {
        const parts = splitRecipientRawTokens(val);
        if (val.trim().endsWith(",")) {
          for (const p of parts) commitRecipientValue(p);
          return;
        }
      }
      const q = val.trim();
      if (!q) {
        closeSuggest();
        return;
      }
      triggerSuggestFetch(q);
    });

    chipInput.addEventListener("keydown", (e) => {
      const ke = e as KeyboardEvent;
      if (ke.key === "ArrowDown") {
        ke.preventDefault();
        if (suggestions.length === 0) {
          triggerSuggestFetch(chipInput.value.trim());
        } else {
          activeIdx = (activeIdx + 1) % suggestions.length;
          renderSuggestMenu();
          suggestMenu
            .querySelector(`[data-suggest-idx="${activeIdx}"]`)
            ?.scrollIntoView({ block: "nearest" });
        }
        return;
      }
      if (ke.key === "ArrowUp") {
        if (suggestions.length > 0) {
          ke.preventDefault();
          activeIdx = (activeIdx - 1 + suggestions.length) % suggestions.length;
          renderSuggestMenu();
          suggestMenu
            .querySelector(`[data-suggest-idx="${activeIdx}"]`)
            ?.scrollIntoView({ block: "nearest" });
        }
        return;
      }
      if (ke.key === "Enter") {
        if (suggestions.length > 0 && suggestions[activeIdx]) {
          ke.preventDefault();
          const chosen = suggestions[activeIdx];
          commitRecipientValue(
            formatContactRecipient(chosen.display_name, chosen.email),
            chosen.preferred_account_id
          );
          return;
        }
        const raw = chipInput.value.trim();
        if (raw) {
          ke.preventDefault();
          if (raw.includes("@")) {
            commitRecipientValue(raw);
          } else {
            triggerSuggestFetch(raw);
          }
        }
        return;
      }
      if (ke.key === "Tab") {
        if (suggestions.length > 0 && suggestions[activeIdx]) {
          ke.preventDefault();
          const chosen = suggestions[activeIdx];
          commitRecipientValue(
            formatContactRecipient(chosen.display_name, chosen.email),
            chosen.preferred_account_id
          );
          return;
        }
        const raw = chipInput.value.trim();
        if (raw && raw.includes("@")) {
          commitRecipientValue(raw);
        }
        return;
      }
      if (ke.key === ",") {
        const raw = chipInput.value.trim();
        if (raw && raw.includes("@")) {
          ke.preventDefault();
          commitRecipientValue(raw);
        }
        return;
      }
      if (ke.key === "Backspace" && chipInput.value === "") {
        const cur = parseRecipientEntries(hiddenEl.value);
        if (cur.length > 0) {
          ke.preventDefault();
          cur.pop();
          hiddenEl.value = cur.map((c) => c.raw).join(", ");
          syncFields(false);
          callbacks.onDraftUpdated?.(draft);
          refreshChipListDom();
        }
        return;
      }
      if (ke.key === "Escape") {
        if (!suggestMenu.classList.contains("hidden")) {
          ke.stopPropagation();
          closeSuggest();
        }
      }
    });
  };

  bindChipRecipientField("to");
  bindChipRecipientField("cc");
  bindChipRecipientField("bcc");

  const handleGenerate = async () => {
    syncFields(true);
    if (draft.ai_loading) return;
    const model = draft.ai_model || getDefaultComposeModelId();
    draft.ai_loading = true;
    draft.sent_at = undefined;
    draft.sent_to = undefined;
    draft.status_variant = "info";
    draft.status_msg = t("mail.status_generating_draft", { model });
    callbacks.onChanged();
    try {
      const res = await sidecarDraftMailReply({
        account_id: draft.account_id,
        message_id: draft.reply_to_message_id,
        to: draft.to,
        cc: draft.cc,
        subject: draft.subject,
        instructions: draft.ai_prompt || "",
        current_body: draft.body,
        model,
        structured: !draft.to.trim() || !draft.subject.trim(),
      });
      if (res.ok) {
        if (res.draft_id) draft.ai_draft_id = res.draft_id;
        if (res.to && !draft.to.trim()) draft.to = res.to;
        if (
          res.preferred_account_id &&
          !draft.reply_to_message_id &&
          state.mailAccounts.some((a) => a.id === res.preferred_account_id)
        ) {
          draft.account_id = res.preferred_account_id;
        }
        if (res.subject && !draft.subject.trim()) draft.subject = res.subject;
        if (res.body !== undefined) draft.body = res.body;
        if (res.ambiguous && Array.isArray(res.candidates) && res.candidates.length > 0) {
          const candStr = res.candidates
            .slice(0, 4)
            .map((c) => `${String(c.display_name || "")} <${String(c.email || "")}>`)
            .join(", ");
          draft.status_variant = "info";
          draft.status_msg = t("mail.contacts_ambiguous_prompt", { candidates: candStr });
        } else {
          const styleNote = res.style_applied ? t("mail.style_applied_suffix") : "";
          draft.status_variant = "info";
          draft.status_msg = t("mail.status_draft_ready", {
            model: res.model || model,
            style: styleNote,
          });
        }
      } else {
        draft.status_variant = "danger";
        draft.status_msg = t("mail.err_draft", {
          error: res.error ?? t("mail.err_failed"),
        });
      }
      callbacks.onDraftUpdated?.(draft);
    } finally {
      draft.ai_loading = false;
      callbacks.onChanged();
    }
  };

  const handlePrepare = async () => {
    syncFields(true);
    if (draft.queued_outbox_id && !draft.sent_at) return;
    const sendBtn = root.querySelector(
      `[data-compose-send="${CSS.escape(scopeId)}"]`
    ) as HTMLButtonElement | null;
    if (sendBtn) sendBtn.disabled = true;
    try {
      const res = await sidecarPrepareMailSend({
        account_id: draft.account_id,
        to: draft.to,
        cc: draft.cc,
        bcc: draft.bcc,
        subject: draft.subject,
        body: draft.body,
        in_reply_to: draft.in_reply_to,
        references: draft.references,
        reply_to_message_id: draft.reply_to_message_id,
        ai_draft_id: draft.ai_draft_id ?? "",
      });
      if (res.ok && res.confirm_token && res.outbox_id) {
        draft.confirm_outbox_id = res.outbox_id;
        draft.confirm_token = res.confirm_token;
        draft.confirm_line = res.confirm_line;
        draft.sent_at = undefined;
        draft.sent_to = undefined;
        draft.status_msg = "";
        draft.status_variant = undefined;
      } else {
        draft.status_variant = "danger";
        draft.status_msg = t("mail.err_send_prepare", {
          error: res.error ?? t("mail.err_failed"),
        });
        callbacks.onToast?.(draft.status_msg, "danger");
      }
      callbacks.onDraftUpdated?.(draft);
      callbacks.onChanged();
    } finally {
      if (sendBtn) sendBtn.disabled = false;
    }
  };

  getField<HTMLInputElement>("ai_prompt")?.addEventListener("keydown", (e) => {
    if ((e as KeyboardEvent).key === "Enter") {
      e.preventDefault();
      void handleGenerate();
    }
  });

  root
    .querySelector(`[data-compose-generate="${CSS.escape(scopeId)}"]`)
    ?.addEventListener("click", () => {
      void handleGenerate();
    });

  root
    .querySelector(`[data-compose-send="${CSS.escape(scopeId)}"]`)
    ?.addEventListener("click", () => {
      void handlePrepare();
    });

  getField<HTMLTextAreaElement>("body")?.addEventListener("keydown", (e) => {
    const ke = e as KeyboardEvent;
    if ((ke.ctrlKey || ke.metaKey) && ke.key === "Enter") {
      ke.preventDefault();
      void handlePrepare();
    }
  });

  root
    .querySelector(`[data-compose-confirm-send="${CSS.escape(scopeId)}"]`)
    ?.addEventListener("click", async (ev) => {
      if (!draft.confirm_outbox_id || !draft.confirm_token) return;
      const confirmBtn = ev.currentTarget as HTMLButtonElement | null;
      const cancelBtn = root.querySelector(
        `[data-compose-cancel-send="${CSS.escape(scopeId)}"]`
      ) as HTMLButtonElement | null;
      if (confirmBtn) confirmBtn.disabled = true;
      if (cancelBtn) cancelBtn.disabled = true;

      const outboxId = draft.confirm_outbox_id;
      const tok = draft.confirm_token;
      draft.confirm_outbox_id = undefined;
      draft.confirm_token = undefined;
      draft.confirm_line = undefined;
      const res = await sidecarConfirmMailSend(outboxId, tok);
      if (res.ok) {
        if (res.status === "sent") {
          const sentMsg = markComposeDraftSent(draft);
          callbacks.onDraftUpdated?.(draft);
          callbacks.onSent?.(draft);
          callbacks.onToast?.(sentMsg, "info");
        } else {
          draft.queued_outbox_id = outboxId;
          draft.undo_until =
            typeof res.send_after === "number" && res.send_after > 0
              ? res.send_after
              : Date.now() / 1000 + (res.undo_window_seconds ?? 10);
          draft.sent_at = undefined;
          draft.sent_to = undefined;
          draft.status_msg = undefined;
          draft.status_variant = undefined;
          callbacks.onDraftUpdated?.(draft);
        }
      } else {
        draft.status_variant = "danger";
        draft.status_msg = t("mail.err_send_rejected", {
          error: res.error ?? t("mail.err_failed"),
        });
        callbacks.onToast?.(draft.status_msg, "danger");
        callbacks.onDraftUpdated?.(draft);
      }
      callbacks.onChanged();
    });

  root
    .querySelector(`[data-compose-cancel-send="${CSS.escape(scopeId)}"]`)
    ?.addEventListener("click", () => {
      draft.confirm_outbox_id = undefined;
      draft.confirm_token = undefined;
      draft.confirm_line = undefined;
      draft.status_variant = "info";
      draft.status_msg = t("mail.status_send_cancelled");
      callbacks.onDraftUpdated?.(draft);
      callbacks.onChanged();
    });

  root
    .querySelector(`[data-compose-undo-send="${CSS.escape(scopeId)}"]`)
    ?.addEventListener("click", async (ev) => {
      if (!draft.queued_outbox_id) return;
      const undoBtn = ev.currentTarget as HTMLButtonElement | null;
      if (undoBtn) undoBtn.disabled = true;
      const outboxId = draft.queued_outbox_id;
      stopComposeOutboxTracking(outboxId);
      const res = await sidecarUndoMailSend(outboxId);
      if (res.ok) {
        draft.queued_outbox_id = undefined;
        draft.undo_until = undefined;
        draft.status_variant = "info";
        draft.status_msg = t("mail.status_send_undone");
        callbacks.onToast?.(draft.status_msg, "info");
      } else {
        const st = await sidecarGetMailOutboxStatus(outboxId);
        if (st.ok && st.status === "sent") {
          const sentMsg = markComposeDraftSent(draft, st);
          callbacks.onSent?.(draft);
          callbacks.onToast?.(sentMsg, "info");
        } else {
          draft.queued_outbox_id = undefined;
          draft.undo_until = undefined;
          draft.status_variant = "danger";
          draft.status_msg = t("mail.err_undo_failed", {
            error: (st.ok && st.error) || res.error || t("mail.err_already_sent"),
          });
          callbacks.onToast?.(draft.status_msg, "danger");
        }
      }
      callbacks.onDraftUpdated?.(draft);
      callbacks.onChanged();
    });

  root
    .querySelector(`[data-compose-close="${CSS.escape(scopeId)}"]`)
    ?.addEventListener("click", () => {
      syncFields();
      callbacks.onClose?.();
    });

  root
    .querySelector(`[data-compose-popout="${CSS.escape(scopeId)}"]`)
    ?.addEventListener("click", () => {
      syncFields();
      callbacks.onPopout?.(draft);
    });
}

export function renderMailComposeModalOverlay(actions: {
  onChanged: () => void;
  onClose: () => void;
  onToast?: (msg: string, variant?: "info" | "danger") => void;
  onSent?: (draft: MailComposeDraft) => void;
}): void {
  let overlay = document.getElementById("mail-compose-overlay");
  const draft = state.mailComposeModalDraft;
  if (isAppLocked() || !state.mailComposeModalOpen || !draft) {
    if (overlay) {
      overlay.remove();
    }
    return;
  }

  if (!overlay) {
    overlay = document.createElement("div");
    overlay.id = "mail-compose-overlay";
    overlay.className = "modal-backdrop compose-backdrop";
    document.body.appendChild(overlay);
  } else {
    overlay.className = "modal-backdrop compose-backdrop";
  }

  const scopeId = "modal-compose";
  overlay.innerHTML = `
    <div class="card compose-modal" role="dialog" aria-label="${escapeHtml(t("mail.compose_heading"))}">
      ${renderComposeEditorHtml(draft, scopeId, {
        mode: "modal",
        title: draft.reply_to_message_id ? t("mail.reply_badge") : t("mail.compose_heading"),
      })}
    </div>
  `;

  overlay.onclick = (e) => {
    if (
      e.target === overlay &&
      !draft.body.trim() &&
      !draft.to.trim() &&
      !draft.subject.trim()
    ) {
      actions.onClose();
    }
  };

  bindComposeEditorEvents(overlay, draft, scopeId, {
    onChanged: actions.onChanged,
    onClose: actions.onClose,
    onToast: actions.onToast,
    onSent: actions.onSent,
  });

  if (!draft.ai_loading && !draft.confirm_token) {
    const focusEl = (
      !draft.to.trim()
        ? overlay.querySelector('[data-compose-chip-input="to"]') ??
          overlay.querySelector('[data-compose-field="to"]')
        : overlay.querySelector('[data-compose-field="body"]')
    ) as HTMLElement | null;
    if (focusEl && !overlay.contains(document.activeElement)) {
      focusEl.focus();
    }
  }
}

export function renderComposeTabView(
  container: HTMLElement,
  tab: BrowserTab,
  onChanged: () => void,
  extraCallbacks?: {
    onToast?: (msg: string, variant?: "info" | "danger") => void;
    onSent?: (draft: MailComposeDraft) => void;
  }
): void {
  const accounts = state.mailAccounts;
  const defaultAcct = accounts[0]?.id ?? "";
  const draft = (state.mailComposeDrafts[tab.id] ??= {
    account_id: defaultAcct,
    to: "",
    cc: "",
    bcc: "",
    subject: tab.title && tab.title !== "compose" ? tab.title : "",
    body: "",
    in_reply_to: "",
    references: "",
    reply_to_message_id: "",
    ai_prompt: "",
    ai_model: getDefaultComposeModelId(),
  });

  container.innerHTML = `
    <div class="compose-view" id="compose-view-${escapeHtml(tab.id)}">
      ${renderComposeEditorHtml(draft, tab.id, { mode: "tab" })}
    </div>
  `;

  bindComposeEditorEvents(container, draft, tab.id, {
    onChanged,
    onToast: extraCallbacks?.onToast,
    onSent: extraCallbacks?.onSent,
  });
}

export {
  sidecarGetMailMessage,
  sidecarGetMailMessageHtml,
  sidecarHideMailMessage,
  sidecarLabelMailMessage,
  sidecarOpenMailMessage,
  sidecarSaveContact,
  sidecarSaveMailAttachment,
  sidecarUpdateMailSettings,
};
