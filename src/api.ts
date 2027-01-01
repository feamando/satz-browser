import { invoke } from "@tauri-apps/api/core";
import { extractDomain, isGuestSession, isHistoryV1Enabled, state } from "./state";
import { deviceAuthErrorMessage, deviceAuthRemove, devicePromptForPin } from "./device_unlock";
import type {
  AgentTaskCard,
  AudioCapabilities,
  AudioCaptureStartResult,
  AudioRecordingMode,
  AudioStatusResponse,
  AudioStreamEvent,
  BookmarkItem,
  BrainCitationItem,
  BrainProposalItem,
  BrainSearchResponse,
  BrowserTab,
  HistoryClearCounts,
  HistoryClearKind,
  HistoryClearRange,
  HistoryClosedTab,
  HistoryImportResult,
  HistoryImportSource,
  HistoryListResponse,
  HistoryQueryRoute,
  HistorySegment,
  HistorySettings,
  HistorySuggestItem,
  HistorySuggestResponse,
  NavSource,
  ChatEmailCard,
  ChatImageAttachment,
  ChatMessage,
  ChatResultShape,
  CitationCheckEntry,
  CitedSourcePreview,
  ContactSuggestion,
  ContactsCleanupReport,
  ContentTranslationConfig,
  Conversation,
  ConversationDetail,
  ConversationOrigin,
  ConversationStatus,
  DigestEntry,
  DoctorRoleEntry,
  DriveCreateTarget,
  DriveFileTypeFilter,
  DriveListResponse,
  DriveProviderFilter,
  DrivesStatusResponse,
  EvalCaseItem,
  EvalLogsConfigResponse,
  EvalLogsExportResponse,
  EvalLogsSummaryResponse,
  EvalSuiteRunSummary,
  FeedV2Response,
  FindingItem,
  GoogleOAuthStatus,
  HarnessSignalPayload,
  HfDownloadJob,
  HfRepoSearchEntry,
  I18nBundleEntry,
  I18nStatusResponse,
  MailContact,
  KnowledgeSummary,
  LocalModelId,
  LocalModelsSnapshot,
  LockMonitorConfig,
  LockReason,
  MailAccountItem,
  PowerIdleState,
  ProfilePersonalizationSettings,
  MailLaneResponse,
  MailPreset,
  MailStatusSummary,
  ModelManagementConfig,
  AnswerMeta,
  NewsCategoryEntry,
  NewsFollowedStory,
  NewsPerspectiveMatrix,
  NewsSourceEntry,
  NewsStoryCluster,
  NewsTopicItem,
  NoteAssetItem,
  NoteAssistPreview,
  NoteAssistResult,
  NoteBlock,
  NoteCaptureItem,
  NoteDetail,
  NoteExportResult,
  NoteKind,
  NoteLinkCard,
  NoteMode,
  NoteSearchResponse,
  NotesListResponse,
  NoteSummary,
  NoteVersionItem,
  NotificationActivateResult,
  NotificationItem,
  NotificationListResponse,
  NotificationSettings,
  SitePermissionItem,
  SitePermissionState,
  PageTranslationBlock,
  ProfileAutolockConfig,
  ProfileStatusSummary,
  ProviderRegistryState,
  RoutingDecisionInfo,
  RoutingPolicySummary,
  SidecarHealth,
  SettingsUiCard,
  SkillProposalItem,
  DomainRecipeItem,
  SourceItem,
  StagedSettingsFile,
  SourceStatEntry,
  TabBoundsSpec,
  TabKind,
  TelemetryBugContextResponse,
  TelemetryInstanceMeta,
  TelemetrySummaryResponse,
  TelemetrySyncResponse,
  WatchItem,
} from "./types";

let sidecarBaseUrl = "";
let sidecarAuthToken = "";
let sidecarConfigPromise: Promise<{ baseUrl: string; token: string }> | null = null;

async function ensureSidecarConfig(
  forceRefresh = false
): Promise<{ baseUrl: string; token: string }> {
  if (!forceRefresh && sidecarBaseUrl && sidecarAuthToken) {
    return { baseUrl: sidecarBaseUrl, token: sidecarAuthToken };
  }
  if (forceRefresh) {
    sidecarBaseUrl = "";
    sidecarAuthToken = "";
    sidecarConfigPromise = null;
  }
  if (!sidecarConfigPromise) {
    sidecarConfigPromise = (async () => {
      try {
        const cfg = await invoke<{
          base_url: string;
          token: string;
          verified?: boolean;
        }>("get_sidecar_config");
        if (cfg.verified && cfg.base_url && cfg.token) {
          sidecarBaseUrl = cfg.base_url;
          sidecarAuthToken = cfg.token;
        }
      } catch {
        // Leave sidecarBaseUrl/sidecarAuthToken empty if host verification fails
      }
      if (!sidecarBaseUrl || !sidecarAuthToken) {
        sidecarConfigPromise = null;
      }
      return { baseUrl: sidecarBaseUrl, token: sidecarAuthToken };
    })();
  }
  return await sidecarConfigPromise;
}

async function sidecarFetch(
  path: string,
  init: RequestInit = {},
  timeoutMs?: number
): Promise<Response> {
  const { baseUrl, token } = await ensureSidecarConfig();
  if (!baseUrl || !token) {
    throw new Error("Sidecar is not verified or ready.");
  }
  const headers = new Headers(init.headers ?? {});
  headers.set("X-Satz-Token", token);
  let ctrl: AbortController | null = null;
  let timerId: number | null = null;
  if (timeoutMs && timeoutMs > 0 && !init.signal) {
    ctrl = new AbortController();
    timerId = window.setTimeout(() => ctrl?.abort(), timeoutMs);
  }
  try {
    const resp = await fetch(`${baseUrl}${path}`, {
      ...init,
      headers,
      signal: init.signal ?? ctrl?.signal,
    });
    if (resp.status === 401) {
      sidecarBaseUrl = "";
      sidecarAuthToken = "";
      sidecarConfigPromise = null;
    }
    return resp;
  } catch (err) {
    const callerAborted =
      Boolean(init.signal?.aborted) ||
      (Boolean(init.signal) && err instanceof Error && err.name === "AbortError");
    if (!callerAborted) {
      sidecarBaseUrl = "";
      sidecarAuthToken = "";
      sidecarConfigPromise = null;
    }
    throw err;
  } finally {
    if (timerId !== null) {
      window.clearTimeout(timerId);
    }
  }
}

function mapConversationRow(raw: Record<string, unknown>): Conversation {
  // v1 -> v2 migration mapping: map legacy intent_title to title
  const mappedTitle = String(raw.title ?? raw.intent_title ?? "untitled");
  const rawOrigin = String(raw.origin ?? "chat");
  const origin: ConversationOrigin =
    rawOrigin === "mail" ||
    rawOrigin === "news" ||
    rawOrigin === "drives" ||
    rawOrigin === "notes" ||
    rawOrigin === "direct" ||
    rawOrigin === "settings" ||
    rawOrigin === "news_settings" ||
    rawOrigin === "news_perspectives"
      ? rawOrigin
      : "chat";
  return {
    id: String(raw.id ?? ""),
    title: mappedTitle,
    status: (raw.status === "archived" ? "archived" : "active") as ConversationStatus,
    pinned: Boolean(raw.pinned),
    origin,
    created_at: String(raw.created_at ?? ""),
    last_active_at: String(raw.last_active_at ?? raw.created_at ?? ""),
    source_count:
      typeof raw.source_count === "number" ? raw.source_count : undefined,
    summary: raw.summary ? String(raw.summary) : null,
    primary_url: raw.primary_url ? String(raw.primary_url) : null,
    ephemeral: Boolean(raw.ephemeral),
  };
}

export async function apiListConversations(
  scope: "saved" | "guest" = "saved"
): Promise<Conversation[]> {
  try {
    const rows = await invoke<Array<Record<string, unknown>>>("list_conversations", {
      scope,
    });
    return rows.map(mapConversationRow);
  } catch {
    return [];
  }
}

export async function apiGetConversation(
  conversationId: string
): Promise<ConversationDetail | null> {
  try {
    const raw = await invoke<Record<string, unknown>>("get_conversation", {
      conversationId,
    });
    return normalizeConversationDetail(raw);
  } catch {
    try {
      const legacy = await invoke<Record<string, unknown>>(
        "get_conversation_bundle",
        { conversationId }
      );
      return normalizeConversationDetail(legacy);
    } catch {
      return null;
    }
  }
}

function normalizeConversationDetail(
  raw: Record<string, unknown>
): ConversationDetail {
  const conv = mapConversationRow(
    (raw.conversation as Record<string, unknown>) ?? {}
  );
  const rawTabs = (raw.tabs ?? raw.attached_pages ?? []) as Array<
    Record<string, unknown>
  >;
  const tabs: BrowserTab[] = rawTabs.map((t, idx) => ({
    id: String(t.id ?? `tab-${idx}`),
    conversation_id: conv.id,
    position: typeof t.position === "number" ? t.position : Number(t.pane_index ?? idx),
    url: String(t.url ?? ""),
    title: String(t.title ?? t.url ?? ""),
    is_open: t.is_open !== undefined ? Boolean(t.is_open) : true,
    created_at: String(t.created_at ?? conv.created_at),
    kind: (t.kind === "mail" || t.kind === "compose" ? t.kind : "site") as TabKind,
  }));

  const rawSources = (raw.sources ?? []) as Array<Record<string, unknown>>;
  const sources: SourceItem[] =
    rawSources.length > 0
      ? rawSources.map((s) => ({
          id: String(s.id ?? ""),
          conversation_id: conv.id,
          tab_id: s.tab_id ? String(s.tab_id) : null,
          url: String(s.url ?? ""),
          title: String(s.title ?? s.url ?? ""),
          domain: String(s.domain ?? extractDomain(String(s.url ?? ""))),
          in_context: s.in_context !== undefined ? Boolean(s.in_context) : true,
          added_at: String(s.added_at ?? conv.created_at),
          captured_at: s.captured_at ? String(s.captured_at) : null,
          text_chars:
            typeof s.text_chars === "number" ? s.text_chars : null,
        }))
      : tabs.map((t) => ({
          id: `src-${t.id}`,
          conversation_id: conv.id,
          tab_id: t.id,
          url: t.url,
          title: t.title,
          domain: extractDomain(t.url),
          in_context: true,
          added_at: t.created_at,
          captured_at: null,
          text_chars: null,
        }));

  const rawMsgs = (raw.messages ?? raw.notes ?? []) as Array<
    Record<string, unknown>
  >;
  const messages: ChatMessage[] = rawMsgs.map((m) => {
    let parsedCheck: CitationCheckEntry[] | undefined;
    if (typeof m.citation_check_json === "string" && m.citation_check_json) {
      try {
        parsedCheck = JSON.parse(m.citation_check_json) as CitationCheckEntry[];
      } catch {
        parsedCheck = undefined;
      }
    }
    let parsedExtras: Record<string, unknown> | null = null;
    if (typeof m.extras_json === "string" && m.extras_json) {
      try {
        parsedExtras = JSON.parse(m.extras_json) as Record<string, unknown>;
      } catch {
        parsedExtras = null;
      }
    }
    return {
      id: String(m.id ?? ""),
      conversation_id: conv.id,
      role: (m.role ?? m.author ?? "user") as "user" | "assistant" | "system",
      content: String(m.content ?? ""),
      model: m.model ? String(m.model) : null,
      source_ids_json: m.source_ids_json ? String(m.source_ids_json) : null,
      created_at: String(m.created_at ?? ""),
      citations_ok:
        typeof m.citations_ok === "number" ? m.citations_ok : null,
      citations_flagged:
        typeof m.citations_flagged === "number" ? m.citations_flagged : null,
      citation_check_json:
        typeof m.citation_check_json === "string"
          ? m.citation_check_json
          : null,
      extras_json:
        typeof m.extras_json === "string" ? m.extras_json : null,
      citation_check: parsedCheck,
      cited_sources: parsedExtras?.cited_sources as ChatMessage["cited_sources"],
      findings: parsedExtras?.findings as ChatMessage["findings"],
      brain_sources: parsedExtras?.brain_sources as ChatMessage["brain_sources"],
      proposals: parsedExtras?.proposals as ChatMessage["proposals"],
      email_cards: parsedExtras?.email_cards as ChatMessage["email_cards"],
      result_shape: parsedExtras?.result_shape as ChatMessage["result_shape"],
      email_draft: parsedExtras?.email_draft as ChatMessage["email_draft"],
      answer_meta: parsedExtras?.answer_meta as ChatMessage["answer_meta"],
      cloud_private_disclosure:
        parsedExtras?.cloud_private_disclosure &&
        typeof parsedExtras.cloud_private_disclosure === "object"
          ? (parsedExtras.cloud_private_disclosure as ChatMessage["cloud_private_disclosure"])
          : undefined,
      search_rewrites: Array.isArray(parsedExtras?.search_rewrites)
        ? (parsedExtras.search_rewrites as ChatMessage["search_rewrites"])
        : undefined,
      search_backends: Array.isArray(parsedExtras?.search_backends)
        ? (parsedExtras.search_backends as unknown[]).map((x) => String(x)).slice(0, 4)
        : undefined,
      routing_suggestions: Array.isArray(parsedExtras?.routing_suggestions)
        ? (parsedExtras.routing_suggestions as ChatMessage["routing_suggestions"])
        : undefined,
      tools_used: Array.isArray(parsedExtras?.tools_used)
        ? (parsedExtras.tools_used as string[])
        : undefined,
      images: Array.isArray(parsedExtras?.images)
        ? (parsedExtras.images as ChatMessage["images"])
        : undefined,
      staged_files: Array.isArray(parsedExtras?.staged_files)
        ? (parsedExtras.staged_files as ChatMessage["staged_files"])
        : undefined,
      ui_cards: Array.isArray(parsedExtras?.ui_cards)
        ? (parsedExtras.ui_cards as ChatMessage["ui_cards"])
        : undefined,
      chat_artifacts: Array.isArray(parsedExtras?.chat_artifacts)
        ? (parsedExtras.chat_artifacts as ChatMessage["chat_artifacts"])
        : undefined,
    };
  });

  const rawHist = (raw.history ?? []) as Array<Record<string, unknown>>;
  const history = rawHist.map((h) => ({
    id: String(h.id ?? ""),
    conversation_id: conv.id,
    tab_id: h.tab_id ? String(h.tab_id) : null,
    url: String(h.url ?? ""),
    title: String(h.title ?? ""),
    visited_at: String(h.visited_at ?? ""),
  }));

  return {
    conversation: conv,
    tabs,
    sources,
    messages,
    history,
  };
}

export async function apiCreateConversation(
  title: string,
  origin: ConversationOrigin = "chat",
  ephemeral: boolean = isGuestSession()
): Promise<Conversation> {
  const row = await invoke<Record<string, unknown>>("create_conversation", {
    title,
    origin,
    ephemeral,
  });
  return mapConversationRow(row);
}

export async function apiDeleteEphemeralConversations(): Promise<number> {
  try {
    const n = await invoke<number>("delete_ephemeral_conversations");
    return Number(n ?? 0);
  } catch {
    return 0;
  }
}

export async function apiRenameConversation(
  conversationId: string,
  title: string
): Promise<Conversation> {
  const row = await invoke<Record<string, unknown>>("rename_conversation", {
    conversationId,
    title,
  });
  return mapConversationRow(row);
}

export async function apiPinConversation(
  conversationId: string
): Promise<Conversation> {
  try {
    const row = await invoke<Record<string, unknown>>("pin_conversation", {
      conversationId,
    });
    return mapConversationRow(row);
  } catch {
    const row = await invoke<Record<string, unknown>>(
      "toggle_pin_conversation",
      { conversationId }
    );
    return mapConversationRow(row);
  }
}

export async function apiArchiveConversation(
  conversationId: string,
  archived: boolean
): Promise<Conversation> {
  try {
    const row = await invoke<Record<string, unknown>>("archive_conversation", {
      conversationId,
      archived,
    });
    return mapConversationRow(row);
  } catch {
    const row = await invoke<Record<string, unknown>>(
      "update_conversation_status",
      {
        conversationId,
        status: archived ? "archived" : "active",
      }
    );
    return mapConversationRow(row);
  }
}

export async function apiDeleteConversation(
  conversationId: string
): Promise<void> {
  await invoke("delete_conversation", { conversationId });
  try {
    await sidecarFetch("/forget", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ conversation_id: conversationId }),
    });
  } catch {
    // Sidecar offline is fine
  }
}

export async function apiSetConversationSummary(
  conversationId: string,
  summary: string
): Promise<void> {
  try {
    await invoke("set_conversation_summary", { conversationId, summary });
  } catch {
    // Ignore if command unavailable
  }
}

export async function apiEnsureMailConversation(): Promise<Conversation> {
  const row = await invoke<Record<string, unknown>>("ensure_mail_conversation");
  const conv = mapConversationRow(row);
  try {
    state.conversations = await apiListConversations();
  } catch {
    if (!state.conversations.some((c) => c.id === conv.id)) {
      state.conversations = [conv, ...state.conversations];
    }
  }
  return conv;
}

export async function apiEnsureNewsConversation(): Promise<Conversation> {
  const row = await invoke<Record<string, unknown>>("ensure_news_conversation");
  const conv = mapConversationRow(row);
  try {
    state.conversations = await apiListConversations();
  } catch {
    if (!state.conversations.some((c) => c.id === conv.id)) {
      state.conversations = [conv, ...state.conversations];
    }
  }
  return conv;
}

export async function apiEnsureDrivesConversation(): Promise<Conversation> {
  return ensureSystemConversation("ensure_drives_conversation");
}

export async function apiEnsureNotesConversation(): Promise<Conversation> {
  return ensureSystemConversation("ensure_notes_conversation");
}

async function ensureSystemConversation(command: string): Promise<Conversation> {
  const row = await invoke<Record<string, unknown>>(command);
  const conv = mapConversationRow(row);
  try {
    state.conversations = await apiListConversations();
  } catch {
    if (!state.conversations.some((c) => c.id === conv.id)) {
      state.conversations = [conv, ...state.conversations];
    }
  }
  return conv;
}

export async function apiEnsureSettingsConversation(): Promise<Conversation> {
  return ensureSystemConversation("ensure_settings_conversation");
}

export async function apiEnsureNewsSettingsConversation(): Promise<Conversation> {
  return ensureSystemConversation("ensure_news_settings_conversation");
}

export async function apiEnsureNewsPerspectivesConversation(): Promise<Conversation> {
  return ensureSystemConversation("ensure_news_perspectives_conversation");
}

export async function apiOpenTab(
  conversationId: string,
  url: string,
  title?: string,
  kind?: TabKind,
  navSource?: NavSource
): Promise<BrowserTab> {
  return await invoke<BrowserTab>("open_tab", {
    conversationId,
    url,
    title: title ?? null,
    kind: kind ?? null,
    navSource: navSource ?? null,
  });
}

export async function apiCloseTab(tabId: string): Promise<void> {
  await invoke("close_tab", { tabId });
}

export async function apiNavigateTab(
  tabId: string,
  url: string,
  navSource?: NavSource
): Promise<BrowserTab> {
  return await invoke<BrowserTab>("navigate_tab", { tabId, url, navSource: navSource ?? null });
}

export async function apiNavigateAndCaptureTab(
  tabId: string,
  url: string,
  waitMs = 2400
): Promise<BrowserTab | null> {
  try {
    return await invoke<BrowserTab>("navigate_and_capture_tab", {
      tabId,
      url,
      waitMs,
    });
  } catch {
    try {
      return await invoke<BrowserTab>("navigate_tab", { tabId, url });
    } catch {
      return null;
    }
  }
}

export interface TabUnsubscribeActorResult {
  ok: boolean;
  status:
    | "clicked"
    | "already_unsubscribed"
    | "needs_user"
    | "manual_review"
    | "needs_confirmation"
    | "error"
    | "unavailable";
  reason?: string;
  clicked_label?: string;
  candidate_label?: string;
  matched_selector?: string;
  final_status?: string;
  url?: string;
  url_before?: string;
  title?: string;
  excerpt?: string;
}

export async function apiExecuteTabUnsubscribeActor(
  tabId: string,
  url: string,
  waitMs = 2600,
  hintSelector?: string
): Promise<TabUnsubscribeActorResult> {
  try {
    return await invoke<TabUnsubscribeActorResult>(
      "execute_tab_unsubscribe_actor",
      {
        tabId,
        url,
        waitMs,
        hintSelector: hintSelector ?? null,
      }
    );
  } catch (e) {
    return {
      ok: false,
      status: "unavailable",
      reason: String(e),
      url,
    };
  }
}

export interface TabActionResult {
  ok: boolean;
  error?: string;
  status?: string;
  action_kind?: string;
  eid?: string;
  label?: string;
  clicked_label?: string;
  matched_selector?: string;
  url?: string;
  title?: string;
  new_value?: string;
}

export async function apiExecuteTabAction(
  tabId: string,
  action: {
    expected_origin?: string;
    eid?: string;
    action_kind?: string;
    value?: string;
    element_label?: string;
    selector_hint?: unknown;
  }
): Promise<TabActionResult> {
  try {
    return await invoke<TabActionResult>("execute_tab_action", {
      tabId,
      action,
    });
  } catch (e) {
    return {
      ok: false,
      error: String(e),
      action_kind: action.action_kind,
      eid: action.eid,
    };
  }
}

export interface FindInTabResult {
  ok: boolean;
  total?: number;
  index?: number;
  capped?: boolean;
  skipped_frames?: number;
  status?: string;
  error?: string;
}

/** v0.24 F1: find-in-page in a site tab (op: search | next | prev | clear). Read-only on page content. */
export async function apiFindInTab(
  tabId: string,
  op: "search" | "next" | "prev" | "clear",
  query: string,
  matchCase: boolean
): Promise<FindInTabResult> {
  try {
    return await invoke<FindInTabResult>("find_in_tab", { tabId, op, query, matchCase });
  } catch (e) {
    return { ok: false, total: 0, index: 0, error: String(e) };
  }
}

export async function apiControlTab(
  tabId: string,
  action: "back" | "forward" | "reload",
  navSource?: NavSource
): Promise<void> {
  await invoke("control_tab", { tabId, action, navSource: navSource ?? null });
}

export async function apiFocusWebview(target?: string | null): Promise<void> {
  try {
    await invoke("focus_webview", { target: target ?? null });
  } catch {
    // Ignore when running outside Tauri shell
  }
}

export interface TabAudioStateEvent {
  audible_tab_ids: string[];
  audible_conversation_ids: string[];
}

export async function apiGetAudioState(): Promise<TabAudioStateEvent> {
  try {
    return await invoke<TabAudioStateEvent>("get_audio_state");
  } catch {
    return { audible_tab_ids: [], audible_conversation_ids: [] };
  }
}

export async function apiSyncTabWebviews(
  visible: TabBoundsSpec[]
): Promise<void> {
  try {
    await invoke("sync_tab_webviews", { visible });
  } catch {
    if (visible.length === 0) {
      try {
        await invoke("hide_all_child_panes");
      } catch {
        // Ignore if not registered
      }
    }
  }
}

export async function apiCaptureOpenTabs(
  conversationId: string
): Promise<number> {
  try {
    return await invoke<number>("capture_open_tabs", { conversationId });
  } catch {
    return 0;
  }
}

export async function apiAutofillTabCredentials(
  tabId: string,
  autoSubmit = false,
  loginId?: string
): Promise<boolean> {
  try {
    return await invoke<boolean>("autofill_tab_credentials", {
      tabId,
      autoSubmit,
      loginId: loginId ?? null,
    });
  } catch {
    return false;
  }
}

export async function apiFillGeneratedPasswordInTab(
  tabId: string
): Promise<boolean> {
  try {
    return await invoke<boolean>("fill_generated_password_in_tab", { tabId });
  } catch {
    return false;
  }
}

export async function apiCopySecretToClipboard(
  text: string,
  clearAfterSecs = 30
): Promise<number | null> {
  try {
    return await invoke<number>("copy_secret_to_clipboard", {
      text,
      clearAfterSecs,
    });
  } catch {
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(text);
        return clearAfterSecs;
      }
    } catch {
      // Ignore fallback error
    }
    return null;
  }
}

export async function apiPickPasswordImportCsvFile(): Promise<string | null> {
  try {
    return await invoke<string | null>("pick_password_import_csv_file");
  } catch {
    return null;
  }
}

export async function apiSetSourceInContext(
  sourceId: string,
  inContext: boolean
): Promise<void> {
  await invoke("set_source_in_context", { sourceId, inContext });
}

export async function apiAddMessage(
  conversationId: string,
  role: "user" | "assistant" | "system",
  content: string,
  model: string | null = null,
  sourceIdsJson: string | null = null,
  citationsOk: number | null = null,
  citationsFlagged: number | null = null,
  citationCheckJson: string | null = null,
  extrasJson: string | null = null
): Promise<ChatMessage> {
  return await invoke<ChatMessage>("add_message", {
    conversationId,
    role,
    content,
    model,
    sourceIdsJson,
    citationsOk,
    citationsFlagged,
    citationCheckJson,
    extrasJson,
  });
}

export async function apiUpdateMessageExtras(
  messageId: string,
  extrasJson: string | null
): Promise<void> {
  await invoke("update_message_extras", { messageId, extrasJson });
}

export async function apiListBookmarks(): Promise<BookmarkItem[]> {
  try {
    return await invoke<BookmarkItem[]>("list_bookmarks");
  } catch {
    return [];
  }
}

export async function apiAddBookmark(
  title: string,
  url: string,
  faviconUrl: string | null = null
): Promise<BookmarkItem> {
  return await invoke<BookmarkItem>("add_bookmark", {
    title,
    url,
    faviconUrl,
  });
}

export async function apiSetBookmarkFavicon(
  bookmarkId: string,
  faviconUrl: string
): Promise<void> {
  try {
    await invoke("set_bookmark_favicon", { bookmarkId, faviconUrl });
  } catch {
    // Non-fatal in browser-only Vite preview
  }
}

export async function apiRenameBookmark(
  bookmarkId: string,
  title: string
): Promise<BookmarkItem> {
  return await invoke<BookmarkItem>("rename_bookmark", { bookmarkId, title });
}

export async function apiRemoveBookmark(bookmarkId: string): Promise<void> {
  await invoke("remove_bookmark", { bookmarkId });
}

export async function apiReorderBookmarks(bookmarkIds: string[]): Promise<void> {
  await invoke("reorder_bookmarks", { bookmarkIds });
}

export async function sidecarResolveFavicons(
  items: Array<{ url: string; icon_url?: string | null }>,
  force = false
): Promise<{
  icons: Record<string, string>;
  by_origin: Record<string, string>;
}> {
  if (!items || items.length === 0) {
    return { icons: {}, by_origin: {} };
  }
  try {
    const res = await sidecarFetch("/favicons/resolve", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ items, force }),
    });
    if (!res.ok) return { icons: {}, by_origin: {} };
    const data = (await res.json()) as {
      icons?: Record<string, string>;
      by_origin?: Record<string, string>;
    };
    return {
      icons: data.icons ?? {},
      by_origin: data.by_origin ?? {},
    };
  } catch {
    return { icons: {}, by_origin: {} };
  }
}

export async function sidecarFetchHealth(timeoutMs?: number): Promise<SidecarHealth> {
  try {
    const res = await sidecarFetch("/health", {}, timeoutMs);
    if (!res.ok) throw new Error("sidecar error");
    const data = (await res.json()) as SidecarHealth;
    return {
      online: true,
      version: data.version,
      models: data.models ?? [
        { id: "gemma-4-e4b", state: "not_loaded" },
        { id: "planck3 (web)", state: "not_loaded" },
        { id: "hertz (reader)", state: "not_loaded" },
        { id: "planck (reader)", state: "not_loaded" },
      ],
      ingest_queue_len: data.ingest_queue_len ?? 0,
      pause_learning: Boolean(data.pause_learning),
      errors: Array.isArray(data.errors) ? data.errors : [],
      mail: data.mail ?? null,
      news: data.news ?? null,
      drives: data.drives ?? null,
      notes: data.notes ?? null,
      profile: data.profile ?? null,
      watch_badges: Array.isArray(data.watch_badges) ? data.watch_badges : [],
      model_config: data.model_config,
      digest_revision: data.digest_revision,
    };
  } catch {
    return {
      online: false,
      models: [
        { id: "gemma-4-e4b", state: "not_loaded" },
        { id: "planck3 (web)", state: "not_loaded" },
        { id: "hertz (reader)", state: "not_loaded" },
        { id: "planck (reader)", state: "not_loaded" },
      ],
      ingest_queue_len: 0,
      pause_learning: false,
      errors: [],
    };
  }
}

export async function sidecarFetchDoctor(): Promise<DoctorRoleEntry[]> {
  try {
    const res = await sidecarFetch("/doctor");
    if (!res.ok) return [];
    const data = (await res.json()) as { roles?: DoctorRoleEntry[] };
    return Array.isArray(data.roles) ? data.roles : [];
  } catch {
    return [];
  }
}

export async function sidecarClearErrors(): Promise<void> {
  try {
    await sidecarFetch("/errors/clear", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
  } catch {
    // Ignore when offline
  }
}

export async function sidecarFetchDigest(): Promise<DigestEntry[]> {
  try {
    const res = await sidecarFetch("/digest");
    if (!res.ok) return [];
    const data = (await res.json()) as { items?: DigestEntry[] };
    return data.items ?? [];
  } catch {
    return [];
  }
}

export async function sidecarFetchDigestV2(opts?: {
  cursor?: number;
  limit?: number;
  refreshBrief?: boolean;
  recordImpressions?: boolean;
}): Promise<FeedV2Response | null> {
  if (state.lock.locked || isGuestSession()) return null;
  try {
    const params = new URLSearchParams();
    params.set("v2", "1");
    params.set("cursor", String(Math.max(0, opts?.cursor ?? 0)));
    params.set("limit", String(Math.max(1, Math.min(48, opts?.limit ?? 8))));
    if (opts?.refreshBrief) params.set("refresh_brief", "1");
    if (opts?.recordImpressions) params.set("record_impressions", "1");
    const res = await sidecarFetch(`/digest?${params.toString()}`);
    if (!res.ok) return null;
    const data = (await res.json()) as FeedV2Response;
    if (!data || !data.sections) return null;
    return data;
  } catch {
    return null;
  }
}

/** v0.43: profile photo fields from a raw `list_profiles()` item (hidden photos read as "no photo"). */
function _avatarFields(p: Record<string, unknown> | null | undefined): {
  has_avatar: boolean;
  avatar_version: string | null;
  avatar_on_lock_screen: boolean;
} {
  const has = Boolean(p?.has_avatar) && typeof p?.avatar_version === "string" && Boolean(p.avatar_version);
  return {
    has_avatar: has,
    avatar_version: has ? String(p?.avatar_version) : null,
    avatar_on_lock_screen: p?.avatar_on_lock_screen !== false,
  };
}

// ---------- v0.43 profile photos (CONTRACT.md §2-3) ----------

export type ProfileAvatarFetchSize = 64 | 256;

export interface ProfileAvatarRead {
  profile_id: string;
  has_avatar: boolean;
  avatar_version: string | null;
  show_on_lock_screen: boolean;
  data_url: string | null;
}

export interface ProfileAvatarWriteResult extends Partial<ProfileAvatarRead> {
  ok: boolean;
  /** Sidecar refusal reason (`too_large`, `unsupported_format`, `locked`, `guest`, ...); `network` when unreachable. */
  reason?: string;
  error?: string;
  profile?: ProfileStatusSummary;
}

export interface ProfileAvatarCrop {
  x: number;
  y: number;
  size: number;
}

/** `GET /profile/avatar`: one photo (allowed while locked when its lock-screen option is on). */
export async function sidecarGetProfileAvatar(
  profileId: string,
  size: ProfileAvatarFetchSize
): Promise<ProfileAvatarRead | null> {
  try {
    const q = new URLSearchParams({ profile_id: profileId, size: String(size) });
    const res = await sidecarFetch(`/profile/avatar?${q.toString()}`, { method: "GET" }, 8000);
    if (!res.ok) return null;
    const body = (await res.json()) as Record<string, unknown>;
    if (body.ok === false) return null;
    const dataUrl = typeof body.data_url === "string" && body.data_url.startsWith("data:image/") ? body.data_url : null;
    return {
      profile_id: String(body.profile_id ?? profileId),
      has_avatar: Boolean(body.has_avatar) && Boolean(dataUrl),
      avatar_version: typeof body.avatar_version === "string" ? body.avatar_version : null,
      show_on_lock_screen: body.show_on_lock_screen !== false,
      data_url: dataUrl,
    };
  } catch {
    return null;
  }
}

/** `GET /profile/avatars`: every visible photo in one call (lock screen, switch lists). */
export async function sidecarGetProfileAvatars(
  size: ProfileAvatarFetchSize
): Promise<Record<string, { avatar_version: string; data_url: string }> | null> {
  try {
    const res = await sidecarFetch(`/profile/avatars?size=${size}`, { method: "GET" }, 8000);
    if (!res.ok) return null;
    const body = (await res.json()) as { ok?: boolean; avatars?: Record<string, { avatar_version?: unknown; data_url?: unknown }> };
    if (body.ok === false || !body.avatars || typeof body.avatars !== "object") return null;
    const out: Record<string, { avatar_version: string; data_url: string }> = {};
    for (const [pid, v] of Object.entries(body.avatars)) {
      if (typeof v?.avatar_version === "string" && typeof v?.data_url === "string" && v.data_url.startsWith("data:image/")) {
        out[pid] = { avatar_version: v.avatar_version, data_url: v.data_url };
      }
    }
    return out;
  } catch {
    return null;
  }
}

async function postProfileAvatar(path: string, payload: Record<string, unknown>): Promise<ProfileAvatarWriteResult> {
  try {
    const res = await sidecarFetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }, 60000);
    const body = (await res.json().catch(() => ({}))) as Record<string, unknown>;
    if (!res.ok || body.ok === false) {
      const reason = typeof body.reason === "string" && body.reason ? body.reason : res.status === 413 ? "too_large" : "";
      return { ok: false, reason, error: typeof body.error === "string" ? body.error : `HTTP ${res.status}` };
    }
    const dataUrl = typeof body.data_url === "string" && body.data_url.startsWith("data:image/") ? body.data_url : null;
    const rawProfiles = body.profiles as Parameters<typeof _normalizeProfileSummary>[0] | undefined;
    return {
      ok: true,
      profile_id: String(body.profile_id ?? ""),
      has_avatar: Boolean(body.has_avatar) && Boolean(dataUrl),
      avatar_version: typeof body.avatar_version === "string" ? body.avatar_version : null,
      show_on_lock_screen: body.show_on_lock_screen !== false,
      data_url: dataUrl,
      profile: rawProfiles && typeof rawProfiles === "object" ? _normalizeProfileSummary(rawProfiles) : undefined,
    };
  } catch (err) {
    return { ok: false, reason: "network", error: String(err) };
  }
}

/** `POST /profile/avatar`: the sidecar sniffs, crops, resizes and strips metadata. */
export function sidecarSetProfileAvatar(
  dataUrl: string,
  opts: { crop?: ProfileAvatarCrop | null; showOnLockScreen?: boolean } = {}
): Promise<ProfileAvatarWriteResult> {
  const payload: Record<string, unknown> = { data_url: dataUrl };
  if (opts.crop) payload.crop = opts.crop;
  if (typeof opts.showOnLockScreen === "boolean") payload.show_on_lock_screen = opts.showOnLockScreen;
  return postProfileAvatar("/profile/avatar", payload);
}

export function sidecarRemoveProfileAvatar(): Promise<ProfileAvatarWriteResult> {
  return postProfileAvatar("/profile/avatar/delete", {});
}

export function sidecarSetProfileAvatarLockScreen(show: boolean): Promise<ProfileAvatarWriteResult> {
  return postProfileAvatar("/profile/avatar/settings", { show_on_lock_screen: show });
}

export async function sidecarFetchKnowledge(timeoutMs?: number): Promise<KnowledgeSummary | null> {
  try {
    const res = await sidecarFetch("/knowledge", {}, timeoutMs);
    if (!res.ok) return null;
    const raw = (await res.json()) as Record<string, unknown>;
    const rawDomains = (raw.top_domains ?? []) as Array<Record<string, unknown>>;
    const rawTopics = (raw.top_topics ?? []) as Array<Record<string, unknown>>;
    const rawPassages = (raw.passages ?? []) as Array<Record<string, unknown>>;
    const rawThisWeek = (raw.this_week ?? []) as Array<Record<string, unknown>>;
    const rawBrain = (raw.brain ?? null) as Record<string, unknown> | null;
    const rawEntities = (rawBrain?.entities ?? []) as Array<Record<string, unknown>>;
    const rawBookmarks = (raw.bookmarks_indexed ?? []) as Array<Record<string, unknown>>;
    const rawProfile = (raw.profile ?? null) as Record<string, unknown> | null;
    const rawVault = (raw.vault ?? null) as Record<string, unknown> | null;

    return {
      pause_learning: Boolean(raw.pause_learning),
      queue_len: Number(raw.queue_len ?? 0),
      brain: rawBrain
        ? {
            brain_dir: String(rawBrain.brain_dir ?? ""),
            brain_md: String(rawBrain.brain_md ?? ""),
            entity_count: Number(rawBrain.entity_count ?? rawEntities.length),
            locked: Boolean(rawBrain.locked),
            message: rawBrain.message ? String(rawBrain.message) : undefined,
            brain_ranking: rawBrain.brain_ranking
              ? String(rawBrain.brain_ranking)
              : undefined,
            encoder: rawBrain.encoder
              ? {
                  mode: String(
                    (rawBrain.encoder as Record<string, unknown>).mode ?? ""
                  ),
                  state: String(
                    (rawBrain.encoder as Record<string, unknown>).state ?? ""
                  ),
                  label: String(
                    (rawBrain.encoder as Record<string, unknown>).label ?? ""
                  ),
                }
              : undefined,
            entities: rawEntities.map((e) => ({
              slug: String(e.slug ?? ""),
              type: String(e.type ?? "note"),
              name: String(e.name ?? ""),
              tier: Number(e.tier ?? 2),
              summary: String(e.summary ?? ""),
              path: String(e.path ?? ""),
              source_url: e.source_url ? String(e.source_url) : undefined,
              body: e.body ? String(e.body) : undefined,
              attributes: (e.attributes ?? {}) as Record<string, unknown>,
              updated: String(e.updated ?? ""),
            })),
          }
        : undefined,
      bookmarks_indexed: rawBookmarks.map((b) => ({
        id: String(b.id ?? ""),
        url: String(b.url ?? ""),
        domain: String(b.domain ?? ""),
        title: String(b.title ?? ""),
        last_indexed_at: Number(b.last_indexed_at ?? 0),
        text_chars: Number(b.text_chars ?? 0),
        status: String(b.status ?? "pending"),
      })),
      profile: rawProfile
        ? {
            profiles: ((rawProfile.profiles ?? []) as Array<Record<string, unknown>>).map(
              (p) => ({
                id: String(p.id ?? ""),
                name: String(p.name ?? ""),
                created_at: String(p.created_at ?? ""),
                last_active_at: String(p.last_active_at ?? ""),
                credential_services_count: Number(p.credential_services_count ?? 0),
                is_active: Boolean(p.is_active),
                failed_attempts: Number(p.failed_attempts ?? 0),
                retry_after_seconds: Number(p.retry_after_seconds ?? 0),
                ..._avatarFields(p),
              })
            ),
            active_profile_id: rawProfile.active_profile_id
              ? String(rawProfile.active_profile_id)
              : null,
            unlocked: Boolean(rawProfile.unlocked),
            active_profile: rawProfile.active_profile
              ? {
                  id: String((rawProfile.active_profile as Record<string, unknown>).id ?? ""),
                  name: String((rawProfile.active_profile as Record<string, unknown>).name ?? ""),
                  created_at: String(
                    (rawProfile.active_profile as Record<string, unknown>).created_at ?? ""
                  ),
                  last_active_at: String(
                    (rawProfile.active_profile as Record<string, unknown>).last_active_at ?? ""
                  ),
                  credential_services_count: Number(
                    (rawProfile.active_profile as Record<string, unknown>)
                      .credential_services_count ?? 0
                  ),
                  is_active: true,
                  ..._avatarFields(rawProfile.active_profile as Record<string, unknown>),
                }
              : null,
          }
        : undefined,
      vault: rawVault
        ? {
            unlocked: Boolean(rawVault.unlocked),
            profile_id: rawVault.profile_id ? String(rawVault.profile_id) : null,
            env_path: rawVault.env_path ? String(rawVault.env_path) : null,
            services: ((rawVault.services ?? []) as Array<Record<string, unknown>>).map((s) => ({
              service: String(s.service ?? ""),
              domain: String(s.domain ?? ""),
              username: String(s.username ?? ""),
              has_password: Boolean(s.has_password),
              has_token: Boolean(s.has_token),
              has_cookie: Boolean(s.has_cookie),
            keys: ((s.keys ?? []) as unknown[]).map((k) => String(k)),
          })),
          raw_env: "",
        }
      : undefined,
    top_domains: rawDomains.map((d) => {
      const trustVal = Number(d.effective ?? d.trust ?? d.score ?? 0);
      return {
        domain: String(d.domain ?? ""),
        visits: Number(d.visits ?? 0),
        dwell_seconds: Number(d.dwell_seconds ?? 0),
        trust: trustVal,
        score: trustVal,
        system: d.system !== undefined ? Number(d.system) : trustVal,
        personal:
          d.personal !== undefined && d.personal !== null
            ? Number(d.personal)
            : null,
        effective: trustVal,
        band: d.band ? String(d.band) : undefined,
        band_label: d.band_label ? String(d.band_label) : undefined,
        category: d.category ? String(d.category) : undefined,
        why: d.why ? String(d.why) : undefined,
        scored: d.scored !== undefined ? Boolean(d.scored) : false,
        conflict: d.conflict !== undefined ? Boolean(d.conflict) : false,
      };
    }),
    top_topics: rawTopics.map((t) => {
      const entName = String(t.entity ?? t.topic ?? "");
      const scoreVal = Number(t.score ?? t.weight ?? 0);
      return {
        entity: entName,
        score: scoreVal,
        topic: entName,
        weight: scoreVal,
      };
    }),
    passages: rawPassages.map((p) => ({
      id: String(p.id ?? ""),
      conversation_id: String(p.conversation_id ?? ""),
      entity: String(p.entity ?? p.title ?? p.domain ?? ""),
      url: String(p.url ?? ""),
      text: String(p.text ?? ""),
      added_at: String(p.added_at ?? p.ts ?? ""),
    })),
    this_week: rawThisWeek.map((w) => ({
      kind: (w.kind === "received" ? "received" : "read") as "read" | "received",
      title: String(w.title ?? ""),
      url: String(w.url ?? ""),
      domain: String(w.domain ?? ""),
      ts: Number(w.ts ?? 0),
      label: w.label ? String(w.label) : undefined,
      message_id: w.message_id ? String(w.message_id) : undefined,
    })),
    skill_proposals: (raw.skill_proposals ?? []) as SkillProposalItem[],
    domain_recipes_count: Number(raw.domain_recipes_count ?? 0),
    recipes: (raw.recipes ?? []) as DomainRecipeItem[],
    evals: (raw.evals ?? []) as EvalCaseItem[],
    evals_count: Number(raw.evals_count ?? 0),
  };
  } catch {
    return null;
  }
}

export async function sidecarSetPauseLearning(paused: boolean): Promise<boolean> {
  try {
    const res = await sidecarFetch("/knowledge/pause", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ pause_learning: paused }),
    });
    if (!res.ok) return paused;
    const data = (await res.json()) as { pause_learning: boolean };
    return Boolean(data.pause_learning);
  } catch {
    return paused;
  }
}

export async function sidecarDeletePassage(passageId: string): Promise<void> {
  try {
    await sidecarFetch("/knowledge/delete_passage", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ passage_id: passageId }),
    });
  } catch {
    // Ignore when offline
  }
}

export async function sidecarDeleteBrainEntity(slug: string): Promise<void> {
  try {
    await sidecarFetch("/knowledge/delete_entity", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ slug }),
    });
  } catch {
    // Ignore when offline
  }
}

/** v0.48: Brain entity privacy controls (private toggle, "Not sensitive" override). */
export async function sidecarSetBrainEntityPrivacy(
  slug: string,
  change: { private?: boolean; not_sensitive?: boolean }
): Promise<{ ok: boolean; error?: string }> {
  try {
    const res = await sidecarFetch("/brain/entity/privacy", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ slug, ...change }),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export interface BrainUpgradeStatus {
  ok: boolean;
  backend?: string;
  graph_store_enabled?: boolean;
  migration?: {
    state?: string;
    migrated_at?: number | null;
    last_outcome?: string;
    failed_check?: string;
    notice_pending?: boolean;
    backups?: number;
  };
  store?: Record<string, unknown>;
  error?: string;
}

export async function sidecarFetchBrainUpgradeStatus(): Promise<BrainUpgradeStatus> {
  try {
    const res = await sidecarFetch("/brain/upgrade/status");
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

async function postBrainUpgrade(path: string, body: Record<string, unknown> = {}): Promise<BrainUpgradeStatus & Record<string, unknown>> {
  try {
    const res = await sidecarFetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export const sidecarRetryBrainUpgrade = () => postBrainUpgrade("/brain/upgrade/retry");
export const sidecarRestorePreviousBrain = () => postBrainUpgrade("/brain/upgrade/restore", { confirm: true });
export const sidecarAckBrainNotice = () => postBrainUpgrade("/brain/notice/ack");

export async function sidecarSetDomainTrust(
  domain: string,
  personalScore: number | null
): Promise<Record<string, unknown> | null> {
  try {
    const res = await sidecarFetch("/knowledge/domain_trust", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ domain, personal_score: personalScore }),
    });
    if (!res.ok) return null;
    return (await res.json()) as Record<string, unknown>;
  } catch {
    return null;
  }
}

export async function sidecarSearchBrain(
  query: string,
  limit = 20
): Promise<BrainSearchResponse | null> {
  try {
    const res = await sidecarFetch(
      `/brain/search?q=${encodeURIComponent(query)}&limit=${limit}`
    );
    if (!res.ok) return null;
    return (await res.json()) as BrainSearchResponse;
  } catch {
    return null;
  }
}

export async function sidecarAcceptBrainProposal(
  proposalId: string
): Promise<{ ok: boolean; error?: string }> {
  try {
    const res = await sidecarFetch("/brain/accept", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ proposal_id: proposalId }),
    });
    const data = (await res.json()) as { ok?: boolean; error?: string };
    return { ok: Boolean(res.ok && data.ok), error: data.error };
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarUpsertBrainEntity(payload: {
  type: string;
  name: string;
  summary: string;
  attributes?: Record<string, unknown>;
  content?: string;
  source_url?: string;
}): Promise<{ ok: boolean }> {
  try {
    const res = await sidecarFetch("/knowledge/upsert_entity", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    return { ok: res.ok };
  } catch {
    return { ok: false };
  }
}

export async function sidecarRejectBrainProposal(
  proposalId: string
): Promise<boolean> {
  try {
    const res = await sidecarFetch("/brain/reject", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ proposal_id: proposalId }),
    });
    const data = (await res.json()) as { ok?: boolean };
    return Boolean(res.ok && data.ok);
  } catch {
    return false;
  }
}

export async function sidecarSyncBookmarks(
  bookmarks: BookmarkItem[]
): Promise<void> {
  try {
    await sidecarFetch("/bookmarks/sync", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        bookmarks: bookmarks.map((b) => ({
          id: b.id,
          title: b.title,
          url: b.url,
        })),
      }),
    });
  } catch {
    // Ignore when offline
  }
}

function _normalizeProfileSummary(data: {
  unlocked?: boolean;
  active_profile_id?: string | null;
  active_profile?: ProfileStatusSummary["active_profile"];
  profiles?: ProfileStatusSummary["profiles"];
}): ProfileStatusSummary {
  const profiles = data.profiles ?? [];
  const active = data.active_profile ?? profiles.find((p) => p.is_active) ?? null;
  return {
    unlocked: Boolean(data.unlocked ?? true),
    active_profile_id: data.active_profile_id ?? active?.id ?? null,
    active_profile: active,
    profiles,
  };
}

export interface UnlockStreamEvent {
  phase?: string;
  step?: string;
  status?: string;
  detail?: string;
  count?: number;
  total?: number;
  done?: boolean;
  ok?: boolean;
  error?: string;
  unlocked?: boolean;
  active_profile_id?: string | null;
  active_profile?: ProfileStatusSummary["active_profile"];
  profiles?: ProfileStatusSummary["profiles"];
  import_action?: "create" | "merge";
  imported_profile_id?: string;
  imported_profile_uuid?: string;
  imported_profile_name?: string;
  retry_after_seconds?: number;
  lockout_until?: number;
}

export interface ProfileAuthResult {
  ok: boolean;
  error?: string;
  cancelled?: boolean;
  retryAfterSeconds?: number;
  lockoutUntil?: number;
  profile?: ProfileStatusSummary;
  importAction?: "create" | "merge";
  importedProfileId?: string;
  importedProfileName?: string;
}

async function postProfileAuthWithProgress(
  path: "/profile/create" | "/profile/unlock" | "/profile/unlock_keychain" | "/profile/import",
  payload: Record<string, unknown>,
  onProgress?: (ev: UnlockStreamEvent) => void,
  timeoutMs: number = 25000
): Promise<ProfileAuthResult> {
  try {
    const res = await sidecarFetch(
      path,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(onProgress ? { ...payload, stream: true } : payload),
      },
      timeoutMs
    );
    const contentType = (res.headers.get("content-type") ?? "").toLowerCase();
    if (onProgress && contentType.includes("text/event-stream") && res.body) {
      let finalPayload = null as UnlockStreamEvent | null;
      await consumeSseStream<UnlockStreamEvent & Record<string, unknown>>(res, timeoutMs, (ev) => {
        if (ev.done) {
          finalPayload = ev;
        } else {
          onProgress(ev);
        }
      });
      const data: UnlockStreamEvent = finalPayload ?? {
        ok: false,
        error: `Stream from ${path} ended unexpectedly`,
      };
      const ok = Boolean(res.ok && data.ok);
      return {
        ok,
        error: data.error,
        retryAfterSeconds: typeof data.retry_after_seconds === "number" ? data.retry_after_seconds : undefined,
        lockoutUntil: typeof data.lockout_until === "number" ? data.lockout_until : undefined,
        profile: ok ? _normalizeProfileSummary(data) : undefined,
        importAction: data.import_action,
        importedProfileId: data.imported_profile_id,
        importedProfileName: data.imported_profile_name,
      };
    }

    const data = (await res.json()) as UnlockStreamEvent;
    const ok = Boolean(res.ok && data.ok);
    return {
      ok,
      error: data.error,
      retryAfterSeconds: typeof data.retry_after_seconds === "number" ? data.retry_after_seconds : undefined,
      lockoutUntil: typeof data.lockout_until === "number" ? data.lockout_until : undefined,
      profile: ok ? _normalizeProfileSummary(data) : undefined,
      importAction: data.import_action,
      importedProfileId: data.imported_profile_id,
      importedProfileName: data.imported_profile_name,
    };
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarExportProfile(
  profileId?: string,
  opts?: string | { pin?: string; passphrase?: string; useRecoveryCode?: boolean; includeHistory?: boolean }
): Promise<{
  ok: boolean;
  reauth_required?: boolean;
  profile_id?: string;
  profile_uuid?: string;
  profile_name?: string;
  filename?: string;
  bytes_len?: number;
  bundle_b64?: string;
  bundle_version?: number;
  format?: string;
  secret_kind?: "passphrase" | "recovery_code";
  recovery_code?: string;
  error?: string;
}> {
  const optObj = typeof opts === "string" ? { pin: opts } : (opts ?? {});
  try {
    const res = await sidecarFetch(
      "/profile/export",
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          ...(profileId ? { profile_id: profileId } : {}),
          ...(optObj.pin ? { pin: optObj.pin } : {}),
          ...(optObj.passphrase ? { passphrase: optObj.passphrase } : {}),
          ...(optObj.useRecoveryCode ? { use_recovery_code: true } : {}),
          ...(typeof optObj.includeHistory === "boolean" ? { include_history: optObj.includeHistory } : {}),
        }),
      },
      60000
    );
    const data = (await res.json()) as {
      ok?: boolean;
      reauth_required?: boolean;
      profile_id?: string;
      profile_uuid?: string;
      profile_name?: string;
      filename?: string;
      bytes_len?: number;
      bundle_b64?: string;
      bundle_version?: number;
      format?: string;
      secret_kind?: "passphrase" | "recovery_code";
      recovery_code?: string;
      error?: string;
    };
    return {
      ...data,
      ok: Boolean(res.ok && data.ok),
      reauth_required: Boolean(res.status === 403 || data.reauth_required),
    };
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export interface SaveExportedFileResult {
  ok: boolean;
  saved: boolean;
  cancelled: boolean;
  path?: string | null;
  bytes_written?: number;
  error?: string | null;
}

export async function saveExportedFileViaTauri(params: {
  defaultFilename: string;
  filterName: string;
  extension: string;
  contentB64: string;
}): Promise<{ available: boolean; result?: SaveExportedFileResult; error?: string }> {
  const hasTauri =
    typeof window !== "undefined" &&
    "__TAURI_INTERNALS__" in (window as unknown as Record<string, unknown>);
  if (!hasTauri) {
    return { available: false };
  }
  try {
    const result = await invoke<SaveExportedFileResult>("save_exported_file", {
      defaultFilename: params.defaultFilename,
      filterName: params.filterName,
      extension: params.extension,
      contentB64: params.contentB64,
    });
    return { available: true, result };
  } catch (e) {
    return { available: true, error: String(e) };
  }
}

export interface ShareFileNativeResult {
  ok: boolean;
  status: string;
  unsupported: boolean;
  path?: string | null;
  error?: string | null;
}

export async function shareFileViaTauri(params: {
  filename: string;
  dataB64: string;
  anchor?: { x: number; y: number; w: number; h: number };
}): Promise<{ available: boolean; result?: ShareFileNativeResult; error?: string }> {
  const hasTauri =
    typeof window !== "undefined" &&
    "__TAURI_INTERNALS__" in (window as unknown as Record<string, unknown>);
  if (!hasTauri) {
    return { available: false };
  }
  try {
    const result = await invoke<ShareFileNativeResult>("share_file_native", {
      filename: params.filename,
      dataB64: params.dataB64,
      anchor: params.anchor ?? null,
    });
    return { available: true, result };
  } catch (e) {
    return { available: true, error: String(e) };
  }
}

export async function sidecarSaveExportToDownloads(params: {
  filename: string;
  contentB64: string;
}): Promise<{
  ok: boolean;
  saved_to?: string;
  filename?: string;
  bytes_written?: number;
  error?: string;
}> {
  try {
    const res = await sidecarFetch(
      "/files/save-export",
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          filename: params.filename,
          content_b64: params.contentB64,
        }),
      },
      20000
    );
    const data = (await res.json()) as {
      ok?: boolean;
      saved_to?: string;
      filename?: string;
      bytes_written?: number;
      error?: string;
    };
    return { ...data, ok: Boolean(res.ok && data.ok) };
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarImportProfile(
  bundleB64: string,
  pin: string,
  opts?: { localPin?: string; activate?: boolean },
  onProgress?: (ev: UnlockStreamEvent) => void
): Promise<ProfileAuthResult> {
  return postProfileAuthWithProgress(
    "/profile/import",
    {
      bundle_b64: bundleB64,
      pin,
      ...(opts?.localPin ? { local_pin: opts.localPin } : {}),
      activate: opts?.activate ?? true,
    },
    onProgress,
    60000
  );
}

export async function sidecarCreateProfile(
  name: string,
  pin: string,
  onProgress?: (ev: UnlockStreamEvent) => void
): Promise<ProfileAuthResult> {
  return postProfileAuthWithProgress("/profile/create", { name, pin }, onProgress);
}

export async function sidecarUnlockProfile(
  profileId: string,
  pin: string,
  onProgress?: (ev: UnlockStreamEvent) => void
): Promise<ProfileAuthResult> {
  return postProfileAuthWithProgress("/profile/unlock", { profile_id: profileId, pin }, onProgress);
}

/**
 * v0.23 quick unlock: a real Touch ID / Windows Hello prompt runs in the Rust host, which releases the PIN only after
 * successful verification; then the normal PIN unlock runs (Argon2id + OS-keychain device key, with progress).
 * The legacy sidecar `/profile/unlock_keychain` path is no longer used (it never verified the user).
 */
export async function sidecarUnlockProfileKeychain(
  profileId: string,
  onProgress?: (ev: UnlockStreamEvent) => void
): Promise<ProfileAuthResult> {
  const prompt = await devicePromptForPin(profileId);
  if (!prompt.ok) {
    if (prompt.code.startsWith("device_auth_not_enrolled")) await deviceAuthRemove(profileId);
    return {
      ok: false,
      error: deviceAuthErrorMessage(prompt.code),
      cancelled: prompt.code === "device_auth_cancelled",
    };
  }
  const res = await postProfileAuthWithProgress("/profile/unlock", { profile_id: profileId, pin: prompt.pin }, onProgress);
  if (!res.ok && /\b(pin|wrong|invalid|incorrect)\b/i.test(res.error ?? "") && !/locked, retry/i.test(res.error ?? "")) {
    // Saved PIN no longer matches (PIN changed): drop the stale enrollment instead of burning more attempts.
    await deviceAuthRemove(profileId);
    return { ok: false, error: deviceAuthErrorMessage("device_auth_stale") };
  }
  return res;
}

export async function sidecarLockProfile(reason?: LockReason): Promise<void> {
  try {
    await sidecarFetch("/profile/lock", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(reason ? { reason } : {}),
    });
  } catch {
    // Ignore
  }
}

export async function sidecarGetAutolockSettings(): Promise<ProfileAutolockConfig | null> {
  try {
    const res = await sidecarFetch("/profile/autolock", { method: "GET" });
    if (!res.ok) return null;
    const body = (await res.json()) as Partial<ProfileAutolockConfig> & { ok?: boolean };
    if (body.ok === false) return null;
    const rawMins = Number(body.autolock_minutes ?? 30);
    return {
      autolock_minutes: Number.isFinite(rawMins) ? rawMins : 30,
      backstop_minutes: typeof body.backstop_minutes === "number" ? body.backstop_minutes : undefined,
      lock_on_sleep: body.lock_on_sleep !== false,
      keep_unlocked_media: body.keep_unlocked_media !== false,
    };
  } catch {
    return null;
  }
}

export async function sidecarUpdateAutolockSettings(
  patch: Partial<Pick<ProfileAutolockConfig, "autolock_minutes" | "lock_on_sleep" | "keep_unlocked_media">>
): Promise<{ ok: boolean; error?: string } & Partial<ProfileAutolockConfig>> {
  try {
    const res = await sidecarFetch("/profile/autolock", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch),
    });
    const body = (await res.json().catch(() => ({}))) as {
      ok?: boolean;
      error?: string;
      autolock_minutes?: number;
      backstop_minutes?: number;
      lock_on_sleep?: boolean;
      keep_unlocked_media?: boolean;
    };
    if (!res.ok || body.ok === false) {
      return { ok: false, error: body.error || `HTTP ${res.status}` };
    }
    return {
      ok: true,
      autolock_minutes: body.autolock_minutes,
      backstop_minutes: body.backstop_minutes,
      lock_on_sleep: body.lock_on_sleep,
      keep_unlocked_media: body.keep_unlocked_media,
    };
  } catch (err) {
    return { ok: false, error: String(err) };
  }
}

export async function sidecarGetPersonalizationSettings(): Promise<ProfilePersonalizationSettings | null> {
  try {
    const res = await sidecarFetch("/profile/personalization", { method: "GET" });
    if (!res.ok) return null;
    const body = (await res.json()) as Partial<ProfilePersonalizationSettings> & { ok?: boolean };
    if (body.ok === false) return null;
    return {
      learn_from_activity: body.learn_from_activity !== false,
      pause_learning: Boolean(body.pause_learning),
      share_interest_summary_cloud: body.share_interest_summary_cloud !== false,
      search_personalization: body.search_personalization !== false,
      mail_notes_summary_mode:
        body.mail_notes_summary_mode === "local_only" ? "local_only" : "selected_model",
      interest_count: Number(body.interest_count ?? 0),
      profile_age_days: Number(body.profile_age_days ?? 0),
    };
  } catch {
    return null;
  }
}

export async function sidecarUpdatePersonalizationSettings(
  patch: Partial<
    Pick<
      ProfilePersonalizationSettings,
      | "learn_from_activity"
      | "share_interest_summary_cloud"
      | "search_personalization"
      | "mail_notes_summary_mode"
    >
  >
): Promise<{ ok: boolean; error?: string } & Partial<ProfilePersonalizationSettings>> {
  try {
    const res = await sidecarFetch("/profile/personalization", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch),
    });
    const body = (await res.json().catch(() => ({}))) as Partial<ProfilePersonalizationSettings> & {
      ok?: boolean;
      error?: string;
    };
    if (!res.ok || body.ok === false) {
      return { ok: false, error: body.error || `HTTP ${res.status}` };
    }
    return { ok: true, ...body };
  } catch (err) {
    return { ok: false, error: String(err) };
  }
}

export async function sidecarResetLearnedInterests(): Promise<{
  ok: boolean;
  cleared_interests?: number;
  error?: string;
}> {
  try {
    const res = await sidecarFetch("/profile/model/reset", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: "{}",
    });
    const body = (await res.json().catch(() => ({}))) as {
      ok?: boolean;
      cleared_interests?: number;
      error?: string;
    };
    if (!res.ok || body.ok === false) {
      return { ok: false, error: body.error || `HTTP ${res.status}` };
    }
    return { ok: true, cleared_interests: Number(body.cleared_interests ?? 0) };
  } catch (err) {
    return { ok: false, error: String(err) };
  }
}

export async function apiGetPowerIdleState(): Promise<PowerIdleState | null> {
  try {
    return await invoke<PowerIdleState>("lock_monitor_power_idle_state");
  } catch {
    return null;
  }
}

export async function sidecarPostPowerState(st: PowerIdleState): Promise<void> {
  try {
    await sidecarFetch("/scheduler/power-state", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(st),
    });
  } catch {
    // Non-critical scheduler signal
  }
}

export async function sidecarDeleteProfile(
  profileId: string,
  pin: string
): Promise<{ ok: boolean; error?: string }> {
  try {
    const res = await sidecarFetch("/profile/delete", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ profile_id: profileId, pin }),
    });
    const data = (await res.json()) as { ok?: boolean; error?: string };
    return { ok: Boolean(res.ok && data.ok), error: data.error };
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarUpsertPassword(payload: {
  service: string;
  username: string;
  password?: string;
  token?: string;
  cookie?: string;
  url?: string;
}): Promise<{ ok: boolean; error?: string }> {
  try {
    const res = await sidecarFetch("/passwords/upsert", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = (await res.json()) as { ok?: boolean; error?: string };
    return { ok: Boolean(res.ok && data.ok), error: data.error };
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarRevealPassword(
  service: string,
  field: string,
  pin: string
): Promise<{ ok: boolean; value?: string; error?: string }> {
  try {
    const res = await sidecarFetch("/passwords/reveal", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ service, field, pin }),
    });
    const data = (await res.json()) as {
      ok?: boolean;
      value?: string;
      error?: string;
    };
    return {
      ok: Boolean(res.ok && data.ok),
      value: data.value,
      error: data.error,
    };
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarMatchLogins(
  targetUrl: string
): Promise<import("./types").PasswordMatchResult | null> {
  try {
    const res = await sidecarFetch("/passwords/match", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url: targetUrl }),
    });
    if (!res.ok) return null;
    const data = (await res.json()) as import("./types").PasswordMatchResult;
    return data;
  } catch {
    return null;
  }
}

export async function sidecarMatchPasswordForUrl(
  targetUrl: string
): Promise<boolean> {
  const data = await sidecarMatchLogins(targetUrl);
  if (!data) return false;
  return Boolean(
    (data.primary && data.primary.length > 0) ||
      (data.related && data.related.length > 0) ||
      data.legacy_available
  );
}

export async function sidecarGetPendingLogins(): Promise<{
  ok: boolean;
  unlocked: boolean;
  pending: import("./types").PendingLoginItem[];
  locked_slot?: import("./types").PendingLoginItem | null;
}> {
  try {
    const res = await sidecarFetch("/passwords/pending");
    if (!res.ok) {
      return { ok: false, unlocked: false, pending: [] };
    }
    const data = (await res.json()) as {
      ok?: boolean;
      unlocked?: boolean;
      pending?: import("./types").PendingLoginItem[];
      locked_slot?: import("./types").PendingLoginItem | null;
    };
    return {
      ok: Boolean(data.ok),
      unlocked: Boolean(data.unlocked),
      pending: Array.isArray(data.pending) ? data.pending : [],
      locked_slot: data.locked_slot ?? null,
    };
  } catch {
    return { ok: false, unlocked: false, pending: [] };
  }
}

export async function sidecarCommitPendingLogin(payload: {
  pending_id: string;
  username?: string;
  title?: string;
  create_new?: boolean;
  login_id?: string;
}): Promise<{ ok: boolean; action?: string; error?: string }> {
  try {
    const res = await sidecarFetch("/passwords/pending/commit", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = (await res.json()) as { ok?: boolean; action?: string; error?: string };
    return { ok: Boolean(res.ok && data.ok), action: data.action, error: data.error };
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarDismissPendingLogin(pending_id: string): Promise<boolean> {
  try {
    const res = await sidecarFetch("/passwords/pending/dismiss", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ pending_id }),
    });
    return res.ok;
  } catch {
    return false;
  }
}

export async function sidecarNeverSavePendingLogin(payload: {
  pending_id?: string;
  origin?: string;
}): Promise<{ ok: boolean; error?: string }> {
  try {
    const res = await sidecarFetch("/passwords/pending/never_save", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = (await res.json()) as { ok?: boolean; error?: string };
    return { ok: Boolean(res.ok && data.ok), error: data.error };
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarListLogins(opts?: {
  query?: string;
  origin?: string;
  sort?: "recent" | "alpha" | "most_used";
}): Promise<{
  ok: boolean;
  logins: import("./types").LoginEntryMetadata[];
  never_save: string[];
  reauth_grace_seconds: number;
  error?: string;
}> {
  try {
    const qs = new URLSearchParams();
    if (opts?.query) qs.set("q", opts.query);
    if (opts?.origin) qs.set("origin", opts.origin);
    if (opts?.sort) qs.set("sort", opts.sort);
    const tail = qs.toString() ? `?${qs.toString()}` : "";
    const res = await sidecarFetch(`/passwords/logins${tail}`);
    const data = (await res.json()) as {
      ok?: boolean;
      logins?: import("./types").LoginEntryMetadata[];
      never_save?: string[];
      reauth_grace_seconds?: number;
      error?: string;
    };
    return {
      ok: Boolean(res.ok && data.ok),
      logins: Array.isArray(data.logins) ? data.logins : [],
      never_save: Array.isArray(data.never_save) ? data.never_save : [],
      reauth_grace_seconds: Number(data.reauth_grace_seconds ?? 0),
      error: data.error,
    };
  } catch (e) {
    return { ok: false, logins: [], never_save: [], reauth_grace_seconds: 0, error: String(e) };
  }
}

export async function sidecarCreateLogin(payload: {
  title: string;
  origins: string[];
  username: string;
  password: string;
  notes?: string;
}): Promise<{ ok: boolean; login?: import("./types").LoginEntryMetadata; error?: string }> {
  try {
    const res = await sidecarFetch("/passwords/logins", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = (await res.json()) as { ok?: boolean; login?: import("./types").LoginEntryMetadata; error?: string };
    return { ok: Boolean(res.ok && data.ok), login: data.login, error: data.error };
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarUpdateLogin(payload: {
  id: string;
  title?: string;
  origins?: string[];
  username?: string;
  password?: string;
  notes?: string;
}): Promise<{ ok: boolean; login?: import("./types").LoginEntryMetadata; error?: string }> {
  try {
    const res = await sidecarFetch("/passwords/logins/update", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = (await res.json()) as { ok?: boolean; login?: import("./types").LoginEntryMetadata; error?: string };
    return { ok: Boolean(res.ok && data.ok), login: data.login, error: data.error };
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarDeleteLogin(id: string): Promise<{ ok: boolean; error?: string }> {
  try {
    const res = await sidecarFetch("/passwords/logins/delete", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ id }),
    });
    const data = (await res.json()) as { ok?: boolean; error?: string };
    return { ok: Boolean(res.ok && data.ok), error: data.error };
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarReauthVault(pin: string): Promise<{ ok: boolean; reauth_grace_seconds?: number; error?: string }> {
  try {
    const res = await sidecarFetch("/passwords/reauth", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ pin }),
    });
    const data = (await res.json()) as { ok?: boolean; reauth_grace_seconds?: number; error?: string };
    return {
      ok: Boolean(res.ok && data.ok),
      reauth_grace_seconds: data.reauth_grace_seconds,
      error: data.error,
    };
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarRevealLoginSecret(
  id: string,
  pin = ""
): Promise<{
  ok: boolean;
  password?: string;
  history?: Array<{ password: string; changed_at: number }>;
  reauth_required?: boolean;
  reauth_grace_seconds?: number;
  error?: string;
}> {
  try {
    const res = await sidecarFetch("/passwords/logins/reveal", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ id, pin, include_history: true }),
    });
    const data = (await res.json()) as {
      ok?: boolean;
      password?: string;
      history?: Array<{ password: string; changed_at: number }>;
      reauth_grace_seconds?: number;
      error?: string;
    };
    return {
      ok: Boolean(res.ok && data.ok),
      password: data.password,
      history: data.history,
      reauth_required: res.status === 403,
      reauth_grace_seconds: data.reauth_grace_seconds,
      error: data.error,
    };
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarGeneratePassword(opts?: {
  mode?: "random" | "passphrase";
  length?: number;
  word_count?: number;
  digits?: boolean;
  symbols?: boolean;
  uppercase?: boolean;
  lowercase?: boolean;
  avoid_ambiguous?: boolean;
}): Promise<import("./types").GeneratedPasswordResult | null> {
  try {
    const res = await sidecarFetch("/passwords/generate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(opts ?? {}),
    });
    if (!res.ok) return null;
    return (await res.json()) as import("./types").GeneratedPasswordResult;
  } catch {
    return null;
  }
}

export async function sidecarRemoveNeverSave(origin: string): Promise<{ ok: boolean; error?: string }> {
  try {
    const res = await sidecarFetch("/passwords/never_save/remove", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ origin }),
    });
    const data = (await res.json()) as { ok?: boolean; error?: string };
    return { ok: Boolean(res.ok && data.ok), error: data.error };
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarPreviewPasswordCsvImport(payload: {
  path?: string;
  csv_text?: string;
}): Promise<import("./types").PasswordImportPreview & { error?: string }> {
  try {
    const res = await sidecarFetch("/passwords/import/preview", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = (await res.json()) as import("./types").PasswordImportPreview & { error?: string };
    return data;
  } catch (e) {
    return {
      ok: false,
      preview_id: "",
      format: "",
      source_filename: "",
      has_source_file: false,
      counts: { total: 0, new: 0, conflicts: 0, duplicates: 0, skipped: 0 },
      rows: [],
      error: String(e),
    };
  }
}

export async function sidecarCommitPasswordCsvImport(payload: {
  preview_id: string;
  conflict_policy: "skip" | "overwrite" | "keep_both";
  shred_source: boolean;
}): Promise<{ ok: boolean; added?: number; updated?: number; skipped?: number; shredded?: boolean; error?: string }> {
  try {
    const res = await sidecarFetch("/passwords/import/commit", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = (await res.json()) as {
      ok?: boolean;
      added?: number;
      updated?: number;
      skipped?: number;
      shredded?: boolean;
      error?: string;
    };
    return {
      ok: Boolean(res.ok && data.ok),
      added: data.added,
      updated: data.updated,
      skipped: data.skipped,
      shredded: data.shredded,
      error: data.error,
    };
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarDiscardPasswordCsvImport(previewId: string): Promise<void> {
  try {
    await sidecarFetch("/passwords/import/discard", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ preview_id: previewId }),
    });
  } catch {
    // Ignore discard errors
  }
}

export async function sidecarExportPasswordsCsv(pin = ""): Promise<{
  ok: boolean;
  csv?: string;
  filename?: string;
  count?: number;
  reauth_required?: boolean;
  error?: string;
}> {
  try {
    const res = await sidecarFetch("/passwords/export", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ pin }),
    });
    const data = (await res.json()) as {
      ok?: boolean;
      csv?: string;
      filename?: string;
      count?: number;
      error?: string;
    };
    return {
      ok: Boolean(res.ok && data.ok),
      csv: data.csv,
      filename: data.filename,
      count: data.count,
      reauth_required: res.status === 403,
      error: data.error,
    };
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarSaveRawEnv(
  rawEnv: string
): Promise<{ ok: boolean; error?: string }> {
  try {
    const res = await sidecarFetch("/passwords/save_env", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ raw_env: rawEnv }),
    });
    const data = (await res.json()) as { ok?: boolean; error?: string };
    return { ok: Boolean(res.ok && data.ok), error: data.error };
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarImportEnvFile(
  path: string
): Promise<{ ok: boolean; error?: string }> {
  try {
    const res = await sidecarFetch("/passwords/import_env", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path }),
    });
    const data = (await res.json()) as { ok?: boolean; error?: string };
    return { ok: Boolean(res.ok && data.ok), error: data.error };
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarDeletePassword(
  service: string
): Promise<{ ok: boolean; error?: string }> {
  try {
    const res = await sidecarFetch("/passwords/delete", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ service }),
    });
    const data = (await res.json()) as { ok?: boolean; error?: string };
    return { ok: Boolean(res.ok && data.ok), error: data.error };
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarRunAnswer(
  question: string,
  conversationId: string,
  signal?: AbortSignal
): Promise<{
  answer: string;
  band: string;
  sources: Array<CitedSourcePreview & { id?: string }>;
  findings?: FindingItem[];
  aborted?: boolean;
}> {
  try {
    const res = await sidecarFetch("/answer", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question, session: conversationId }),
      signal,
    });
    if (!res.ok) {
      throw new Error(`planck3 /answer returned ${res.status}`);
    }
    return await res.json();
  } catch (err) {
    const isAborted =
      Boolean(signal?.aborted) ||
      (err instanceof Error && err.name === "AbortError");
    if (isAborted) {
      return {
        answer: "",
        band: "unknown",
        sources: [],
        aborted: true,
      };
    }
    throw err;
  }
}

export async function sidecarRunRead(
  model: LocalModelId,
  question: string,
  sources: Array<{ id: string; url: string; title: string }>
): Promise<{ answer: string; source_ids: string[] }> {
  const res = await sidecarFetch("/read", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      model,
      question,
      source_ids: sources.map((s) => s.id),
      sources,
    }),
  });
  if (!res.ok) {
    throw new Error(`/read returned ${res.status}`);
  }
  return await res.json();
}

export async function sidecarSummarizeConversation(
  messages: Array<{ role: string; content: string }>,
  summary?: string
): Promise<string> {
  try {
    const res = await sidecarFetch("/chat/summarize", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ messages, summary: summary ?? "" }),
    });
    if (!res.ok) return "";
    const data = (await res.json()) as { summary?: string };
    return String(data.summary ?? "").slice(0, 600);
  } catch {
    return "";
  }
}

export interface OpenTabMeta {
  tab_id: string;
  source_id?: string;
  url: string;
  title: string;
  domain?: string;
  is_active: boolean;
  is_sleeping?: boolean;
}

async function consumeSseStream<T extends Record<string, unknown>>(
  res: Response,
  stallTimeoutMs: number,
  onEvent: (payload: T) => void,
  signal?: AbortSignal
): Promise<{ stalled: boolean; aborted?: boolean; streamError?: string }> {
  if (!res.body) {
    throw new Error("Response has no readable stream body");
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let stalled = false;
  let aborted = false;
  let streamError: string | undefined;

  const readChunkWithWatchdog = async (): Promise<ReadableStreamReadResult<Uint8Array>> => {
    if (signal?.aborted) {
      throw new Error("__SATZ_ABORTED__");
    }
    let timerId: ReturnType<typeof setTimeout> | null = null;
    let onAbort: (() => void) | null = null;
    try {
      return await Promise.race([
        reader.read(),
        new Promise<never>((_, reject) => {
          timerId = setTimeout(() => {
            reject(new Error("__SATZ_STALL_TIMEOUT__"));
          }, stallTimeoutMs);
          if (signal) {
            onAbort = () => reject(new Error("__SATZ_ABORTED__"));
            signal.addEventListener("abort", onAbort, { once: true });
          }
        }),
      ]);
    } finally {
      if (timerId !== null) {
        clearTimeout(timerId);
      }
      if (signal && onAbort) {
        signal.removeEventListener("abort", onAbort);
      }
    }
  };

  try {
    while (true) {
      const { value, done } = await readChunkWithWatchdog();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split("\n");
      buffer = lines.pop() ?? "";
      for (const rawLine of lines) {
        const line = rawLine.trim();
        if (!line.startsWith("data:")) continue;
        const jsonStr = line.slice(5).trim();
        if (!jsonStr) continue;
        try {
          const payload = JSON.parse(jsonStr) as T;
          onEvent(payload);
        } catch {
          // Ignore malformed SSE line
        }
      }
    }
  } catch (err) {
    if (
      Boolean(signal?.aborted) ||
      (err instanceof Error && (err.message === "__SATZ_ABORTED__" || err.name === "AbortError"))
    ) {
      aborted = true;
      try {
        await reader.cancel();
      } catch {
        // Ignore cancel errors
      }
    } else if (err instanceof Error && err.message === "__SATZ_STALL_TIMEOUT__") {
      stalled = true;
      streamError = "model stopped responding after 30 s.";
      try {
        await reader.cancel();
      } catch {
        // Ignore cancel errors
      }
    } else {
      throw err;
    }
  }
  return { stalled, aborted, streamError };
}

export interface ClientTabCommand {
  cmd: "navigate" | "control" | "action";
  tab_id?: string;
  url?: string;
  action?: "back" | "forward" | "reload";
  action_kind?: string;
  expected_origin?: string;
  eid?: string;
  element_label?: string;
  value?: string;
  selector_hint?: unknown;
}

export async function sidecarStreamChat(
  model: LocalModelId,
  messages: Array<{ role: string; content: string; images?: ChatImageAttachment[] }>,
  sources: Array<{ id: string; url: string; title: string; domain: string; is_open_tab: boolean }>,
  web: boolean,
  onDelta: (delta: string) => void,
  onStatus?: (status: string, phase?: string) => void,
  onError?: (err: string) => void,
  summary?: string,
  onSourceStats?: (stats: SourceStatEntry[]) => void,
  mail?: boolean,
  stallTimeoutMs = 30000,
  conversationId?: string,
  userOverrodeModel = false,
  openTabs?: OpenTabMeta[],
  onTabListUpdated?: () => void,
  origin?: ConversationOrigin,
  stagedFiles?: StagedSettingsFile[],
  drives?: boolean,
  effortOpts?: { effortOverride?: string; minEffort?: string; noPersonalization?: boolean; turnId?: string },
  onArtifacts?: (artifacts: import("./chat_artifacts/types").ChatArtifact[]) => void,
  inTabPanel = false,
  onClientTabCommands?: (cmds: ClientTabCommand[]) => void,
  signal?: AbortSignal
): Promise<{
  source_ids: string[];
  cited_sources?: CitedSourcePreview[];
  brain_sources?: BrainCitationItem[];
  proposals?: BrainProposalItem[];
  citation_check?: CitationCheckEntry[];
  citations_ok?: number;
  citations_flagged?: number;
  annotated_text?: string;
  source_stats?: SourceStatEntry[];
  findings?: FindingItem[];
  email_cards?: ChatEmailCard[];
  result_shape?: ChatResultShape;
  tasks?: AgentTaskCard[];
  ui_cards?: SettingsUiCard[];
  chat_artifacts?: import("./chat_artifacts/types").ChatArtifact[];
  effective_model?: LocalModelId;
  effective_web?: boolean;
  effective_mail?: boolean;
  routing_info?: RoutingDecisionInfo;
  cloud_private_disclosure?: import("./types").CloudPrivateDisclosure;
  search_rewrites?: import("./types").SearchRewriteEntry[];
  search_backends?: string[];
  tools_used?: string[];
  tab_list_updated?: boolean;
  client_tab_commands?: ClientTabCommand[];
  error?: string;
  error_code?: string;
  stalled?: boolean;
  stopped?: boolean;
  aborted?: boolean;
}> {
  let res: Response;
  try {
    res = await sidecarFetch("/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        model,
        messages,
        sources,
        web,
        mail: Boolean(mail),
        drives: Boolean(drives),
        summary: summary ?? "",
        conversation_id: conversationId ?? "",
        ...(effortOpts?.turnId ? { turn_id: effortOpts.turnId } : {}),
        user_overrode_model: Boolean(userOverrodeModel),
        open_tabs: openTabs ?? [],
        in_tab_panel: Boolean(inTabPanel),
        origin: origin ?? "chat",
        staged_files: stagedFiles ?? [],
        ...(effortOpts?.effortOverride ? { effort_override: effortOpts.effortOverride } : {}),
        ...(effortOpts?.minEffort ? { min_effort: effortOpts.minEffort } : {}),
        ...(effortOpts?.noPersonalization ? { no_personalization: true } : {}),
        ephemeral: isGuestSession(),
      }),
      signal,
    });
  } catch (err) {
    const isAborted =
      Boolean(signal?.aborted) ||
      (err instanceof Error && err.name === "AbortError");
    if (isAborted) {
      return { source_ids: [], aborted: true };
    }
    throw err;
  }
  if (!res.ok || !res.body) {
    throw new Error(`/chat returned HTTP ${res.status}`);
  }

  let finalSourceIds: string[] = [];
  let citedSources: CitedSourcePreview[] | undefined;
  let brainSources: BrainCitationItem[] | undefined;
  let proposals: BrainProposalItem[] | undefined;
  let citationCheck: CitationCheckEntry[] | undefined;
  let citationsOk: number | undefined;
  let citationsFlagged: number | undefined;
  let annotatedText: string | undefined;
  let sourceStats: SourceStatEntry[] | undefined;
  let findings: FindingItem[] | undefined;
  let emailCards: ChatEmailCard[] | undefined;
  let resultShape: ChatResultShape | undefined;
  let tasks: AgentTaskCard[] | undefined;
  let uiCards: SettingsUiCard[] | undefined;
  let chatArtifacts: import("./chat_artifacts/types").ChatArtifact[] | undefined;
  let effectiveModel: LocalModelId | undefined;
  let effectiveWeb: boolean | undefined;
  let effectiveMail: boolean | undefined;
  let routingInfo: RoutingDecisionInfo | undefined;
  let cloudPrivateDisclosure: import("./types").CloudPrivateDisclosure | undefined;
  let searchRewrites: import("./types").SearchRewriteEntry[] | undefined;
  let searchBackends: string[] | undefined;
  let toolsUsed: string[] | undefined;
  let tabListUpdated = false;
  let clientTabCommands: ClientTabCommand[] | undefined;
  let streamError: string | undefined;
  let streamErrorCode: string | undefined;
  let streamStopped = false;

  type ChatSseEvent = {
    delta?: string;
    status?: string;
    phase?: string;
    error?: string;
    error_code?: string;
    done?: boolean;
    stopped?: boolean;
    answer?: string;
    source_ids?: string[];
    cited_sources?: CitedSourcePreview[];
    brain_sources?: BrainCitationItem[];
    proposals?: BrainProposalItem[];
    citation_check?: CitationCheckEntry[];
    citations_ok?: number;
    citations_flagged?: number;
    annotated_text?: string;
    source_stats?: SourceStatEntry[];
    findings?: FindingItem[];
    email_cards?: ChatEmailCard[];
    result_shape?: ChatResultShape;
    tasks?: AgentTaskCard[];
    ui_cards?: SettingsUiCard[];
    chat_artifacts?: import("./chat_artifacts/types").ChatArtifact[];
    effective_model?: LocalModelId;
    effective_web?: boolean;
    effective_mail?: boolean;
    routing_info?: RoutingDecisionInfo;
    cloud_private_disclosure?: import("./types").CloudPrivateDisclosure;
    search_rewrites?: import("./types").SearchRewriteEntry[];
    search_backends?: string[];
    tools_used?: string[];
    tab_list_updated?: boolean;
    client_tab_commands?: ClientTabCommand[];
  };

  const { stalled, aborted, streamError: stallErr } = await consumeSseStream<ChatSseEvent>(
    res,
    stallTimeoutMs,
    (payload) => {
      if (payload.phase === "heartbeat") {
        return;
      }
      if (payload.client_tab_commands && Array.isArray(payload.client_tab_commands) && payload.client_tab_commands.length > 0) {
        clientTabCommands = payload.client_tab_commands;
        if (onClientTabCommands) onClientTabCommands(payload.client_tab_commands);
      }
      if (payload.tab_list_updated) {
        tabListUpdated = true;
        if (onTabListUpdated) onTabListUpdated();
      }
      if (payload.brain_sources && Array.isArray(payload.brain_sources)) {
        brainSources = payload.brain_sources;
      }
      if (payload.source_stats && Array.isArray(payload.source_stats)) {
        sourceStats = payload.source_stats;
        if (onSourceStats) onSourceStats(payload.source_stats);
      }
      if (payload.chat_artifacts && Array.isArray(payload.chat_artifacts) && !payload.done) {
        chatArtifacts = payload.chat_artifacts;
        if (onArtifacts) onArtifacts(payload.chat_artifacts);
      }
      if (payload.status && onStatus) {
        onStatus(payload.status, payload.phase);
      }
      if (payload.error) {
        streamError = payload.error;
        if (onError) onError(payload.error);
      }
      if (payload.error_code) {
        streamErrorCode = payload.error_code;
      }
      if (payload.delta) {
        onDelta(payload.delta);
      }
      if (payload.done) {
        if (payload.stopped) {
          streamStopped = true;
        }
        finalSourceIds = payload.source_ids ?? [];
        citedSources = payload.cited_sources;
        if (payload.brain_sources) {
          brainSources = payload.brain_sources;
        }
        proposals = payload.proposals;
        citationCheck = payload.citation_check;
        citationsOk = payload.citations_ok;
        citationsFlagged = payload.citations_flagged;
        annotatedText =
          payload.annotated_text !== undefined
            ? payload.annotated_text
            : payload.answer !== undefined
              ? String(payload.answer)
              : annotatedText;
        if (payload.source_stats) {
          sourceStats = payload.source_stats;
        }
        if (payload.findings && Array.isArray(payload.findings)) {
          findings = payload.findings;
        }
        if (payload.email_cards && Array.isArray(payload.email_cards)) {
          emailCards = payload.email_cards;
        }
        if (payload.result_shape && typeof payload.result_shape === "object") {
          resultShape = payload.result_shape;
        }
        if (payload.tasks && Array.isArray(payload.tasks)) {
          tasks = payload.tasks;
        }
        if (payload.ui_cards && Array.isArray(payload.ui_cards)) {
          uiCards = payload.ui_cards;
        }
        if (payload.chat_artifacts && Array.isArray(payload.chat_artifacts)) {
          chatArtifacts = payload.chat_artifacts;
        }
        if (payload.effective_model) {
          effectiveModel = payload.effective_model;
        }
        if (typeof payload.effective_web === "boolean") {
          effectiveWeb = payload.effective_web;
        }
        if (typeof payload.effective_mail === "boolean") {
          effectiveMail = payload.effective_mail;
        }
        if (payload.routing_info) {
          routingInfo = payload.routing_info;
        }
        if (payload.cloud_private_disclosure && typeof payload.cloud_private_disclosure === "object") {
          cloudPrivateDisclosure = payload.cloud_private_disclosure;
        }
        if (Array.isArray(payload.search_rewrites)) {
          searchRewrites = payload.search_rewrites;
        }
        if (Array.isArray(payload.search_backends)) {
          searchBackends = payload.search_backends.map((x) => String(x)).slice(0, 4);
        }
        if (Array.isArray(payload.tools_used)) {
          toolsUsed = payload.tools_used.map((x) => String(x));
        }
      }
    },
    signal
  );
  if (stalled) {
    streamError = "gemma stopped responding after 30 s.";
    if (onError) onError(streamError);
  } else if (stallErr && !streamError && !aborted) {
    streamError = stallErr;
  }

  return {
    source_ids: finalSourceIds,
    cited_sources: citedSources,
    brain_sources: brainSources,
    proposals,
    citation_check: citationCheck,
    citations_ok: citationsOk,
    citations_flagged: citationsFlagged,
    annotated_text: annotatedText,
    source_stats: sourceStats,
    findings,
    email_cards: emailCards,
    result_shape: resultShape,
    tasks,
    ui_cards: uiCards,
    chat_artifacts: chatArtifacts,
    effective_model: effectiveModel,
    effective_web: effectiveWeb,
    effective_mail: effectiveMail,
    routing_info: routingInfo,
    cloud_private_disclosure: cloudPrivateDisclosure,
    search_rewrites: searchRewrites,
    search_backends: searchBackends,
    tools_used: toolsUsed,
    tab_list_updated: tabListUpdated,
    client_tab_commands: clientTabCommands,
    error: streamError,
    error_code: streamErrorCode,
    stalled,
    stopped: streamStopped || undefined,
    aborted,
  };
}

export async function sidecarCancelChat(turnId: string): Promise<{ ok: boolean; found: boolean }> {
  try {
    const res = await sidecarFetch("/chat/cancel", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ turn_id: turnId }),
    });
    if (!res.ok) return { ok: false, found: false };
    const data = (await res.json()) as { ok?: boolean; found?: boolean };
    return { ok: Boolean(data.ok), found: Boolean(data.found) };
  } catch {
    return { ok: false, found: false };
  }
}

export async function sidecarGetMailAccounts(): Promise<{
  unlocked: boolean;
  accounts: MailAccountItem[];
  presets: MailPreset[];
  settings?: Record<string, unknown>;
}> {
  try {
    const res = await sidecarFetch("/mail/accounts");
    if (!res.ok) {
      return { unlocked: false, accounts: [], presets: [] };
    }
    return await res.json();
  } catch {
    return { unlocked: false, accounts: [], presets: [] };
  }
}

export async function sidecarTestMailAccount(
  payload: Record<string, unknown>
): Promise<{ ok: boolean; error?: string; stage?: string }> {
  try {
    const res = await sidecarFetch("/mail/accounts/test", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarAddMailAccount(
  payload: Record<string, unknown>
): Promise<{
  ok: boolean;
  account_id?: string;
  vault_prefix?: string;
  accounts?: MailAccountItem[];
  error?: string;
}> {
  try {
    const res = await sidecarFetch("/mail/accounts/add", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarRemoveMailAccount(
  accountId: string
): Promise<{
  ok: boolean;
  accounts?: MailAccountItem[];
  error?: string;
}> {
  try {
    const res = await sidecarFetch("/mail/accounts/remove", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ account_id: accountId }),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarSyncMail(
  accountId?: string
): Promise<{ ok: boolean; synced_count?: number; error?: string }> {
  try {
    const res = await sidecarFetch("/mail/sync", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(accountId ? { account_id: accountId } : {}),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarGetMailLane(
  name: "inbox" | "pings" | "orders" | "promos" = "inbox",
  cursor = 0,
  accountId?: string | null
): Promise<MailLaneResponse> {
  try {
    const acctParam =
      accountId && accountId !== "all"
        ? `&account_id=${encodeURIComponent(accountId)}`
        : "";
    const res = await sidecarFetch(
      `/mail/lane?name=${encodeURIComponent(name)}&cursor=${cursor}${acctParam}`
    );
    if (!res.ok) {
      return {
        unlocked: false,
        lane: name,
        rows: [],
        counts: { inbox_unread: 0, pings: 0, orders: 0, promos: 0 },
      };
    }
    return await res.json();
  } catch {
    return {
      unlocked: false,
      lane: name,
      rows: [],
      counts: { inbox_unread: 0, pings: 0, orders: 0, promos: 0 },
    };
  }
}

export async function sidecarGetMailStatus(): Promise<MailStatusSummary> {
  try {
    const res = await sidecarFetch("/mail/status");
    if (!res.ok) {
      return {
        unlocked: false,
        accounts_count: 0,
        inbox_unread: 0,
        processing_done: 0,
        processing_total: 0,
        model_version: "cold",
      };
    }
    return await res.json();
  } catch {
    return {
      unlocked: false,
      accounts_count: 0,
      inbox_unread: 0,
      processing_done: 0,
      processing_total: 0,
      model_version: "cold",
    };
  }
}

export async function sidecarGetMailMessage(
  messageId: string
): Promise<Record<string, unknown>> {
  try {
    const res = await sidecarFetch(
      `/mail/message/${encodeURIComponent(messageId)}`
    );
    if (!res.ok) return { ok: false };
    return await res.json();
  } catch {
    return { ok: false };
  }
}

export async function sidecarGetMailMessageHtml(
  messageId: string
): Promise<{
  ok: boolean;
  html?: string;
  csp?: string;
  translated_html?: string;
  translation_source_lang?: string;
  translation_target_lang?: string;
}> {
  try {
    const res = await sidecarFetch(
      `/mail/message/${encodeURIComponent(messageId)}/html`
    );
    if (!res.ok) return { ok: false };
    return await res.json();
  } catch {
    return { ok: false };
  }
}

export async function sidecarOpenMailMessage(
  messageId: string
): Promise<Record<string, unknown>> {
  try {
    const res = await sidecarFetch(
      `/mail/message/${encodeURIComponent(messageId)}/open`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: "{}",
      }
    );
    return await res.json();
  } catch {
    return { ok: false };
  }
}

export async function sidecarLabelMailMessage(
  messageId: string,
  label: "email" | "ping" | "information" | "promotion"
): Promise<Record<string, unknown>> {
  try {
    const res = await sidecarFetch(
      `/mail/message/${encodeURIComponent(messageId)}/label`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ label }),
      }
    );
    return await res.json();
  } catch {
    return { ok: false };
  }
}

export async function sidecarHideMailMessage(
  messageId: string
): Promise<Record<string, unknown>> {
  try {
    const res = await sidecarFetch(
      `/mail/message/${encodeURIComponent(messageId)}/hide`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: "{}",
      }
    );
    return await res.json();
  } catch {
    return { ok: false };
  }
}

export async function sidecarSaveMailAttachment(
  messageId: string,
  partId: string
): Promise<{ ok: boolean; saved_to?: string; filename?: string; error?: string }> {
  try {
    const res = await sidecarFetch(
      `/mail/message/${encodeURIComponent(messageId)}/attachment`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ part_id: partId }),
      }
    );
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarSearchMail(
  query: string,
  accountId?: string | null
): Promise<{ ok: boolean; rows: Array<Record<string, unknown>> }> {
  try {
    const acctParam =
      accountId && accountId !== "all"
        ? `&account_id=${encodeURIComponent(accountId)}`
        : "";
    const res = await sidecarFetch(
      `/mail/search?q=${encodeURIComponent(query)}${acctParam}`
    );
    if (!res.ok) return { ok: false, rows: [] };
    return await res.json();
  } catch {
    return { ok: false, rows: [] };
  }
}

export async function sidecarUpdateMailSettings(
  payload: Record<string, unknown>
): Promise<Record<string, unknown>> {
  try {
    const res = await sidecarFetch("/mail/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    return await res.json();
  } catch {
    return { ok: false };
  }
}

export async function sidecarDraftMailReply(
  payload: Record<string, unknown>
): Promise<{
  ok: boolean;
  draft_id?: string;
  to?: string;
  cc?: string;
  preferred_account_id?: string;
  ambiguous?: boolean;
  candidates?: Array<Record<string, unknown>>;
  subject?: string;
  body?: string;
  model?: string;
  style_applied?: boolean;
  style_rules_summary?: string;
  error?: string;
}> {
  try {
    const res = await sidecarFetch("/mail/draft", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarPrepareMailSend(
  payload: Record<string, unknown>
): Promise<{
  ok: boolean;
  outbox_id?: string;
  confirm_token?: string;
  confirm_line?: string;
  new_recipients?: string[];
  error?: string;
}> {
  try {
    const res = await sidecarFetch("/mail/send/prepare", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarConfirmMailSend(
  outboxId: string,
  confirmToken: string
): Promise<{
  ok: boolean;
  outbox_id?: string;
  status?: string;
  send_after?: number;
  undo_window_seconds?: number;
  error?: string;
}> {
  try {
    const res = await sidecarFetch("/mail/send", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ outbox_id: outboxId, confirm_token: confirmToken }),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarUndoMailSend(
  outboxId: string
): Promise<{ ok: boolean; undone?: boolean; error?: string }> {
  try {
    const res = await sidecarFetch("/mail/send/undo", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ outbox_id: outboxId }),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarGetMailOutboxStatus(
  outboxId: string
): Promise<{
  ok: boolean;
  outbox_id?: string;
  status?: string;
  error?: string;
  from_email?: string;
  smtp_host?: string;
  send_after?: number;
  sent_at?: number;
}> {
  try {
    const res = await sidecarFetch(`/mail/outbox/${encodeURIComponent(outboxId)}`);
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarGetMailTriage(
  accountId?: string | null
): Promise<{
  ok: boolean;
  unlocked?: boolean;
  overview?: string;
  sources?: Array<{
    id: string;
    url: string;
    title: string;
    domain: string;
    is_open_tab: boolean;
  }>;
  emails_needing_attention?: Array<Record<string, unknown>>;
  order_updates?: Array<Record<string, unknown>>;
  expiring_promos?: Array<Record<string, unknown>>;
}> {
  try {
    const acctParam =
      accountId && accountId !== "all"
        ? `?account_id=${encodeURIComponent(accountId)}`
        : "";
    const res = await sidecarFetch(`/mail/triage${acctParam}`);
    if (!res.ok) return { ok: false };
    return await res.json();
  } catch {
    return { ok: false };
  }
}

export async function sidecarGetMailCodes(
  domain: string
): Promise<Array<Record<string, unknown>>> {
  try {
    const res = await sidecarFetch(
      `/mail/codes?domain=${encodeURIComponent(domain)}`
    );
    if (!res.ok) return [];
    const data = (await res.json()) as {
      ok?: boolean;
      codes?: Array<Record<string, unknown>>;
    };
    return data.codes ?? [];
  } catch {
    return [];
  }
}

export async function sidecarGetMailEval(limit = 200): Promise<{
  ok: boolean;
  total_sampled?: number;
  labelled_count?: number;
  items?: Array<Record<string, unknown>>;
}> {
  try {
    const res = await sidecarFetch(`/mail/eval?limit=${limit}`);
    if (!res.ok) return { ok: false, items: [] };
    return await res.json();
  } catch {
    return { ok: false, items: [] };
  }
}

export async function sidecarLabelMailEval(
  messageId: string,
  label: "email" | "ping" | "information" | "promotion",
  extractOk?: boolean | null
): Promise<{ ok: boolean; error?: string }> {
  try {
    const res = await sidecarFetch("/mail/eval/label", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        message_id: messageId,
        label,
        extract_ok: extractOk,
      }),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarGetMailEvalReport(): Promise<Record<string, unknown>> {
  try {
    const res = await sidecarFetch("/mail/eval/report");
    if (!res.ok) return { ok: false };
    return await res.json();
  } catch {
    return { ok: false };
  }
}

export async function sidecarListTasks(
  conversationId?: string
): Promise<AgentTaskCard[]> {
  try {
    const q = conversationId
      ? `?conversation_id=${encodeURIComponent(conversationId)}`
      : "";
    const res = await sidecarFetch(`/tasks${q}`);
    if (!res.ok) return [];
    const data = (await res.json()) as { tasks?: AgentTaskCard[] };
    return Array.isArray(data.tasks) ? data.tasks : [];
  } catch {
    return [];
  }
}

export async function sidecarStopTask(
  taskId: string,
  stopToken: string
): Promise<{ ok: boolean; task?: AgentTaskCard; error?: string }> {
  try {
    const res = await sidecarFetch("/task/stop", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ task_id: taskId, stop_token: stopToken }),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarConfirmTaskStep(
  taskId: string,
  stepId: string,
  confirmToken: string
): Promise<{ ok: boolean; task?: AgentTaskCard; error?: string }> {
  try {
    const res = await sidecarFetch("/task/confirm", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        task_id: taskId,
        step_id: stepId,
        confirm_token: confirmToken,
      }),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarCancelTaskStep(
  taskId: string,
  stepId: string
): Promise<{ ok: boolean; task?: AgentTaskCard; error?: string }> {
  try {
    const res = await sidecarFetch("/task/cancel", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ task_id: taskId, step_id: stepId }),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarAppendTaskStep(
  taskId: string,
  text: string,
  kind = "log"
): Promise<{ ok: boolean; task?: AgentTaskCard; error?: string }> {
  try {
    const res = await sidecarFetch("/task/step", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ task_id: taskId, text, kind }),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarCompleteTask(
  taskId: string,
  resultMd: string,
  stepText?: string
): Promise<{ ok: boolean; task?: AgentTaskCard; error?: string }> {
  try {
    const res = await sidecarFetch("/task/complete", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        task_id: taskId,
        result_md: resultMd,
        step_text: stepText ?? "",
      }),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarPrepareUnsubscribeTask(params: {
  conversation_id: string;
  message_id?: string;
  query?: string;
  sender?: string;
}): Promise<{
  ok: boolean;
  task?: AgentTaskCard;
  preferred_method?: string;
  summary?: string;
  error?: string;
}> {
  try {
    const res = await sidecarFetch("/actor/unsubscribe/prepare", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(params),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarExecuteMailUnsubscribe(params: {
  message_id?: string;
  url?: string;
  method_type?: string;
  task_id?: string;
  step_id?: string;
  archive_sender?: boolean;
  confirm_explicit?: boolean;
}): Promise<{
  ok: boolean;
  executed?: boolean;
  needs_browser_actor?: boolean;
  method?: string;
  url?: string;
  label?: string;
  http_status?: number;
  sent_to?: string;
  from_addr?: string;
  subject?: string;
  excerpt?: string;
  post_error?: string;
  fallback_mailto?: Record<string, unknown> | null;
  task?: AgentTaskCard;
  error?: string;
}> {
  try {
    const res = await sidecarFetch("/mail/unsubscribe/execute", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(params),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarHideMailSender(
  sender: string,
  taskId?: string
): Promise<{
  ok: boolean;
  sender?: string;
  hidden_count?: number;
  task?: AgentTaskCard;
  error?: string;
}> {
  try {
    const res = await sidecarFetch("/mail/sender/hide", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ sender, task_id: taskId ?? "" }),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarRunComparer(
  conversationId: string,
  sources: Array<{
    id?: string;
    url: string;
    title?: string;
    domain?: string;
    text?: string;
  }>,
  goal = "compare these",
  taskId?: string,
  stepId?: string
): Promise<{
  ok: boolean;
  task?: AgentTaskCard;
  table_md?: string;
  uncited_cells?: number;
  source_ids?: string[];
  cited_sources?: Array<{ url: string; title: string; domain?: string }>;
  error?: string;
}> {
  try {
    const res = await sidecarFetch("/agent/compare", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        conversation_id: conversationId,
        sources,
        goal,
        task_id: taskId ?? "",
        step_id: stepId ?? "",
      }),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarAddWatch(payload: {
  conversation_id: string;
  query_or_url: string;
  cadence_seconds?: number;
  condition?: string;
  title?: string;
  initial_value?: string;
  task_id?: string;
  step_id?: string;
}): Promise<{ ok: boolean; watch?: WatchItem; task?: AgentTaskCard; error?: string }> {
  try {
    const res = await sidecarFetch("/watch/add", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarListWatches(
  conversationId?: string
): Promise<{ watches: WatchItem[]; watch_badges: string[] }> {
  try {
    const q = conversationId
      ? `?conversation_id=${encodeURIComponent(conversationId)}`
      : "";
    const res = await sidecarFetch(`/watches${q}`);
    if (!res.ok) return { watches: [], watch_badges: [] };
    const data = (await res.json()) as {
      watches?: WatchItem[];
      watch_badges?: string[];
    };
    return {
      watches: Array.isArray(data.watches) ? data.watches : [],
      watch_badges: Array.isArray(data.watch_badges) ? data.watch_badges : [],
    };
  } catch {
    return { watches: [], watch_badges: [] };
  }
}

export async function sidecarDeleteWatch(
  watchId: string
): Promise<{ ok: boolean }> {
  try {
    const res = await sidecarFetch("/watch/delete", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ watch_id: watchId }),
    });
    return await res.json();
  } catch {
    return { ok: false };
  }
}

export async function sidecarAckWatchBadge(
  conversationId: string
): Promise<{ ok: boolean; watch_badges?: string[] }> {
  try {
    const res = await sidecarFetch("/watch/ack", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ conversation_id: conversationId }),
    });
    return await res.json();
  } catch {
    return { ok: false };
  }
}

export async function sidecarCheckWatches(
  force = true
): Promise<{
  ok: boolean;
  checked?: number;
  triggered?: number;
  watch_badges?: string[];
}> {
  try {
    const res = await sidecarFetch("/watch/check", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ force }),
    });
    return await res.json();
  } catch {
    return { ok: false };
  }
}

export async function sidecarGetMailAttachmentData(
  messageId: string,
  partId: string
): Promise<{
  ok: boolean;
  filename?: string;
  mime?: string;
  size?: number;
  preview_allowed?: boolean;
  data_url?: string;
  text_preview?: string;
  saved_path?: string;
  error?: string;
}> {
  try {
    const res = await sidecarFetch(
      `/mail/message/${encodeURIComponent(messageId)}/attachment?part_id=${encodeURIComponent(partId)}`
    );
    if (!res.ok) return { ok: false };
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarFetchConversationPreviews(
  conversationId: string
): Promise<
  Record<
    string,
    {
      url: string;
      domain: string;
      title: string;
      findings: FindingItem[];
    }
  >
> {
  try {
    const res = await sidecarFetch(
      `/sources/previews?conversation_id=${encodeURIComponent(conversationId)}`
    );
    if (!res.ok) return {};
    const data = (await res.json()) as {
      ok?: boolean;
      by_source?: Record<
        string,
        {
          url: string;
          domain: string;
          title: string;
          findings: FindingItem[];
        }
      >;
    };
    return data.by_source ?? {};
  } catch {
    return {};
  }
}

export async function sidecarGetModelConfig(): Promise<ModelManagementConfig | null> {
  try {
    const res = await sidecarFetch("/models/config");
    if (!res.ok) return null;
    return await res.json();
  } catch {
    return null;
  }
}

export async function sidecarUpdateModelConfig(
  payload: Record<string, unknown>
): Promise<ModelManagementConfig> {
  try {
    const res = await sidecarFetch("/models/config", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    return await res.json();
  } catch (e) {
    return {
      ok: false,
      roles: {
        chat: "planck3 (web)",
        web_answer: "planck3 (web)",
        reader: "planck (reader)",
        news_planner: "planck3 (web)",
        news_capture: "planck3 (web)",
        news_reader: "planck (reader)",
        news_analyzer: "template",
        mail_classifier: "local",
        brain_encoder: "planck13 (local)",
      },
      cloud_providers: [],
      error: String(e),
    };
  }
}

export async function sidecarSearchHfModels(
  query: string,
  limit = 8
): Promise<{ ok: boolean; results: HfRepoSearchEntry[]; error?: string }> {
  try {
    const qs = new URLSearchParams({ q: query, limit: String(limit) });
    const res = await sidecarFetch(`/models/hf/search?${qs.toString()}`);
    return await res.json();
  } catch (e) {
    return { ok: false, results: [], error: String(e) };
  }
}

export async function sidecarInspectHfRepo(
  repoId: string,
  token = ""
): Promise<{
  ok: boolean;
  repo_id?: string;
  gated?: boolean;
  private?: boolean;
  pipeline_tag?: string;
  file_count?: number;
  total_bytes?: number;
  files?: Array<{ path: string; size: number }>;
  error?: string;
}> {
  try {
    const res = await sidecarFetch("/models/hf/inspect", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ repo_id: repoId, token }),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarStartHfDownload(payload: {
  repo_id: string;
  token?: string;
  target_dir?: string;
  use_as_chat?: boolean;
  role_slot?: string;
}): Promise<{ ok: boolean; download?: HfDownloadJob; already_running?: boolean; error?: string }> {
  try {
    const res = await sidecarFetch("/models/hf/download", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarCancelHfDownload(
  downloadId: string
): Promise<{ ok: boolean; error?: string }> {
  try {
    const res = await sidecarFetch("/models/hf/cancel", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ download_id: downloadId }),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarListHfDownloads(): Promise<{
  ok: boolean;
  downloads: HfDownloadJob[];
}> {
  try {
    const res = await sidecarFetch("/models/hf/downloads");
    if (!res.ok) return { ok: false, downloads: [] };
    return await res.json();
  } catch {
    return { ok: false, downloads: [] };
  }
}

export async function sidecarGetLocalModels(): Promise<{
  ok: boolean;
  local_models?: LocalModelsSnapshot;
}> {
  try {
    const res = await sidecarFetch("/models/local");
    if (!res.ok) return { ok: false };
    return await res.json();
  } catch {
    return { ok: false };
  }
}

export async function sidecarPointLocalModel(payload: {
  role_slot: string;
  path: string;
  label?: string;
  set_active?: boolean;
  trust_unverified?: boolean;
}): Promise<
  ModelManagementConfig & {
    model_id?: string;
    message?: string;
    requires_trust_confirmation?: boolean;
    sha256?: string;
    path?: string;
  }
> {
  try {
    const res = await sidecarFetch("/models/local/add", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    return await res.json();
  } catch (e) {
    return {
      ok: false,
      roles: {
        chat: "planck3 (web)",
        web_answer: "planck3 (web)",
        reader: "planck (reader)",
        mail_classifier: "local",
        brain_encoder: "planck13 (local)",
      },
      cloud_providers: [],
      error: String(e),
    };
  }
}

export async function sidecarRemoveLocalModel(payload: {
  model_id?: string;
  role_slot?: string;
  delete_files?: boolean;
}): Promise<ModelManagementConfig & { message?: string }> {
  try {
    const res = await sidecarFetch("/models/local/remove", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    return await res.json();
  } catch (e) {
    return {
      ok: false,
      roles: {
        chat: "planck3 (web)",
        web_answer: "planck3 (web)",
        reader: "planck (reader)",
        mail_classifier: "local",
        brain_encoder: "planck13 (local)",
      },
      cloud_providers: [],
      error: String(e),
    };
  }
}

export async function sidecarSaveHfToken(
  token: string,
  clear = false
): Promise<ModelManagementConfig & { hf_token_configured?: boolean; hf_token_masked?: string }> {
  try {
    const res = await sidecarFetch("/models/local/token", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ token, clear }),
    });
    return await res.json();
  } catch (e) {
    return {
      ok: false,
      roles: {
        chat: "planck3 (web)",
        web_answer: "planck3 (web)",
        reader: "planck (reader)",
        mail_classifier: "local",
        brain_encoder: "planck13 (local)",
      },
      cloud_providers: [],
      error: String(e),
    };
  }
}

export async function sidecarBrowseLocalModel(
  mode: "directory" | "file" = "directory",
  title = "Select local model"
): Promise<{ ok: boolean; path?: string; cancelled?: boolean; error?: string }> {
  try {
    const res = await sidecarFetch("/models/browse", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ mode, title }),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarFetchNewsStories(
  lane: string = "top",
  topic: string = "",
  explore: boolean = false,
  limit: number = 30
): Promise<{
  ok: boolean;
  lane: string;
  explore: boolean;
  total: number;
  stories: NewsStoryCluster[];
}> {
  try {
    const qs = new URLSearchParams({
      lane,
      topic,
      explore: explore ? "1" : "0",
      limit: String(limit),
    });
    const res = await sidecarFetch(`/news/stories?${qs.toString()}`);
    if (!res.ok) return { ok: false, lane, explore, total: 0, stories: [] };
    return await res.json();
  } catch {
    return { ok: false, lane, explore, total: 0, stories: [] };
  }
}

export async function sidecarRefreshNews(
  force: boolean = true,
  includeSearch: boolean = false,
  processBrain: boolean = true
): Promise<{
  ok: boolean;
  fetched_feeds?: number;
  not_modified?: number;
  articles_ingested?: number;
  clusters?: number;
  brain_synced?: number;
  last_sync_at?: number;
  errors?: string[];
  error?: string;
}> {
  try {
    const res = await sidecarFetch("/news/refresh", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ force, include_search: includeSearch, process_brain: processBrain }),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarSyncNewsBrain(
  limit: number = 12,
  force: boolean = false
): Promise<{
  ok: boolean;
  processed?: number;
  updated?: number;
  total_synced?: number;
  skipped_locked?: boolean;
  error?: string;
}> {
  try {
    const res = await sidecarFetch("/news/sync_brain", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ limit, force }),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarFetchNewsPerspectives(
  clusterId: string,
  refresh: boolean = false
): Promise<NewsPerspectiveMatrix | null> {
  try {
    const qs = new URLSearchParams({
      cluster_id: clusterId,
      refresh: refresh ? "1" : "0",
    });
    const res = await sidecarFetch(`/news/perspectives?${qs.toString()}`);
    if (!res.ok) return null;
    return await res.json();
  } catch {
    return null;
  }
}

export async function sidecarNewsChatAnswer(
  question: string,
  sources?: Array<{ id: string; url: string; title: string; domain: string }>,
  roles?: Record<string, string>
): Promise<{
  ok: boolean;
  answer: string;
  model: string;
  sources: CitedSourcePreview[];
  source_stats?: SourceStatEntry[];
  findings: FindingItem[];
  answer_meta?: AnswerMeta;
  result_shape?: ChatResultShape;
  error?: string;
}> {
  try {
    const res = await sidecarFetch("/news/chat_answer", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question, sources, roles }),
    });
    return await res.json();
  } catch (e) {
    return {
      ok: false,
      answer: `[error: ${e}]`,
      model: "error",
      sources: [],
      findings: [],
      error: String(e),
    };
  }
}

export async function sidecarEnrichUrlPreviews(
  items: Array<{ url: string; title?: string; domain?: string; snippet?: string; image_url?: string }>,
  fetchMissing = true
): Promise<Record<string, CitedSourcePreview>> {
  try {
    const res = await sidecarFetch("/sources/enrich_previews", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ items, fetch_missing: fetchMissing }),
    });
    if (!res.ok) return {};
    const data = (await res.json()) as {
      ok?: boolean;
      previews?: Record<string, CitedSourcePreview>;
    };
    return data.previews ?? {};
  } catch {
    return {};
  }
}

export interface NewsSseCallbacks {
  onDelta: (delta: string) => void;
  onReplaceText?: (text: string) => void;
  onStatus?: (status: string, phase?: string) => void;
  onSourceStats?: (stats: SourceStatEntry[]) => void;
}

export interface NewsSseResult {
  ok: boolean;
  topic?: string;
  cluster_id?: string;
  answer: string;
  annotated_text?: string;
  model: string;
  sources: CitedSourcePreview[];
  source_stats?: SourceStatEntry[];
  findings: FindingItem[];
  answer_meta?: AnswerMeta;
  result_shape?: ChatResultShape;
  blind_spots?: string[];
  system_counterfactual?: string;
  error?: string;
  stalled?: boolean;
  aborted?: boolean;
}

async function consumeNewsStreamResponse(
  res: Response,
  callbacks: NewsSseCallbacks,
  stallTimeoutMs: number,
  timeoutMessage: string,
  signal?: AbortSignal
): Promise<NewsSseResult> {
  let ok = false;
  let topic: string | undefined;
  let clusterId: string | undefined;
  let answer = "";
  let annotatedText: string | undefined;
  let model = "template";
  let finalSources: CitedSourcePreview[] = [];
  let sourceStats: SourceStatEntry[] | undefined;
  let findings: FindingItem[] = [];
  let answerMeta: AnswerMeta | undefined;
  let resultShape: ChatResultShape | undefined;
  let blindSpots: string[] | undefined;
  let systemCounterfactual: string | undefined;
  let streamError: string | undefined;

  type NewsSseEvent = {
    delta?: string;
    replace_text?: string;
    status?: string;
    phase?: string;
    error?: string;
    done?: boolean;
    ok?: boolean;
    topic?: string;
    cluster_id?: string;
    answer?: string;
    annotated_text?: string;
    model?: string;
    sources?: CitedSourcePreview[];
    source_stats?: SourceStatEntry[];
    findings?: FindingItem[];
    answer_meta?: AnswerMeta;
    result_shape?: ChatResultShape;
    blind_spots?: string[];
    system_counterfactual?: string;
  };

  const { stalled, aborted, streamError: stallErr } = await consumeSseStream<NewsSseEvent>(
    res,
    stallTimeoutMs,
    (payload) => {
      if (payload.phase === "heartbeat") return;
      if (payload.status && callbacks.onStatus) {
        callbacks.onStatus(payload.status, payload.phase);
      }
      if (Array.isArray(payload.source_stats)) {
        sourceStats = payload.source_stats;
        callbacks.onSourceStats?.(payload.source_stats);
      }
      if (Array.isArray(payload.sources) && !payload.done) {
        finalSources = payload.sources;
      }
      if (payload.error) {
        streamError = payload.error;
      }
      if (typeof payload.replace_text === "string") {
        callbacks.onReplaceText?.(payload.replace_text);
      }
      if (payload.delta) {
        callbacks.onDelta(payload.delta);
      }
      if (payload.done) {
        ok = Boolean(payload.ok);
        if (typeof payload.topic === "string") topic = payload.topic;
        if (typeof payload.cluster_id === "string") clusterId = payload.cluster_id;
        answer = String(payload.answer ?? "");
        annotatedText = payload.annotated_text;
        model = String(payload.model ?? model);
        if (Array.isArray(payload.sources)) finalSources = payload.sources;
        if (Array.isArray(payload.findings)) findings = payload.findings;
        if (Array.isArray(payload.source_stats)) sourceStats = payload.source_stats;
        if (payload.answer_meta) answerMeta = payload.answer_meta;
        if (payload.result_shape && typeof payload.result_shape === "object") {
          resultShape = payload.result_shape;
        }
        if (Array.isArray(payload.blind_spots)) blindSpots = payload.blind_spots;
        if (typeof payload.system_counterfactual === "string") {
          systemCounterfactual = payload.system_counterfactual;
        }
      }
    },
    signal
  );

  if (aborted) {
    return {
      ok: false,
      topic,
      cluster_id: clusterId,
      answer,
      annotated_text: annotatedText,
      model,
      sources: finalSources,
      source_stats: sourceStats,
      findings,
      answer_meta: answerMeta,
      result_shape: resultShape,
      blind_spots: blindSpots,
      system_counterfactual: systemCounterfactual,
      error: streamError,
      aborted: true,
    };
  }

  if (stalled) {
    return {
      ok: false,
      topic,
      cluster_id: clusterId,
      answer: streamError || stallErr || timeoutMessage,
      model: "error",
      sources: finalSources,
      source_stats: sourceStats,
      findings,
      answer_meta: answerMeta,
      result_shape: resultShape,
      blind_spots: blindSpots,
      system_counterfactual: systemCounterfactual,
      error: stallErr,
      stalled: true,
    };
  }

  return {
    ok: streamError ? false : ok,
    topic,
    cluster_id: clusterId,
    answer,
    annotated_text: annotatedText,
    model,
    sources: finalSources,
    source_stats: sourceStats,
    findings,
    answer_meta: answerMeta,
    result_shape: resultShape,
    blind_spots: blindSpots,
    system_counterfactual: systemCounterfactual,
    error: streamError,
    aborted: false,
  };
}

export async function sidecarStreamNewsChat(
  question: string,
  sources: Array<{ id: string; url: string; title: string; domain: string }>,
  roles: Record<string, string> | undefined,
  callbacks: NewsSseCallbacks,
  stallTimeoutMs = 30000,
  signal?: AbortSignal
): Promise<NewsSseResult> {
  try {
    const res = await sidecarFetch("/news/chat_answer_stream", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question, sources, roles }),
      signal,
    });
    if (res.status === 404) {
      return await sidecarNewsChatAnswer(question, sources, roles);
    }
    if (!res.ok || !res.body) {
      throw new Error(`/news/chat_answer_stream returned HTTP ${res.status}`);
    }
    return await consumeNewsStreamResponse(
      res,
      callbacks,
      stallTimeoutMs,
      "News request timed out after 30 s.",
      signal
    );
  } catch (e) {
    const isAborted =
      Boolean(signal?.aborted) ||
      (e instanceof Error && e.name === "AbortError");
    if (isAborted) {
      return {
        ok: false,
        answer: "",
        model: "aborted",
        sources: [],
        findings: [],
        aborted: true,
      };
    }
    return {
      ok: false,
      answer: `[error: ${e}]`,
      model: "error",
      sources: [],
      findings: [],
      error: String(e),
    };
  }
}

export async function sidecarStreamNewsPerspectives(
  topic: string,
  callbacks: NewsSseCallbacks,
  opts?: {
    clusterId?: string;
    followedStoryId?: string;
    roles?: Record<string, string>;
    messages?: Array<{ role: string; content: string }>;
    stallTimeoutMs?: number;
    signal?: AbortSignal;
  }
): Promise<NewsSseResult> {
  const stallTimeoutMs = opts?.stallTimeoutMs ?? 45000;
  try {
    const res = await sidecarFetch("/news/perspectives_stream", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        topic,
        cluster_id: opts?.clusterId ?? "",
        followed_story_id: opts?.followedStoryId ?? "",
        roles: opts?.roles,
        messages: opts?.messages ?? [],
      }),
      signal: opts?.signal,
    });
    if (!res.ok || !res.body) {
      throw new Error(`/news/perspectives_stream returned HTTP ${res.status}`);
    }
    return await consumeNewsStreamResponse(
      res,
      callbacks,
      stallTimeoutMs,
      "Perspectives request timed out after 45 s.",
      opts?.signal
    );
  } catch (e) {
    const isAborted =
      Boolean(opts?.signal?.aborted) ||
      (e instanceof Error && e.name === "AbortError");
    if (isAborted) {
      return {
        ok: false,
        answer: "",
        model: "aborted",
        sources: [],
        findings: [],
        aborted: true,
      };
    }
    return {
      ok: false,
      answer: `[error: ${e}]`,
      model: "error",
      sources: [],
      findings: [],
      error: String(e),
    };
  }
}

export async function sidecarReweighNewsMeta(
  answerMeta: AnswerMeta
): Promise<AnswerMeta | null> {
  try {
    const res = await sidecarFetch("/news/reweigh", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ answer_meta: answerMeta }),
    });
    if (!res.ok) return null;
    const data = (await res.json()) as { ok?: boolean; answer_meta?: AnswerMeta };
    return data.answer_meta ?? null;
  } catch {
    return null;
  }
}

export async function sidecarTranslateNewsArticle(
  articleId: string,
  targetLang: string = "en"
): Promise<{
  ok: boolean;
  article_id?: string;
  language?: string;
  target_lang?: string;
  title_tr?: string;
  snippet_tr?: string;
  translated_text?: string;
  original_text?: string;
  error?: string;
}> {
  try {
    const res = await sidecarFetch("/news/translate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ article_id: articleId, target_lang: targetLang }),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarFetchNewsSources(opts?: {
  q?: string;
  category?: string;
  band?: string;
  conflicted?: boolean;
  withRss?: boolean;
}): Promise<{
  ok: boolean;
  as_of: string;
  categories: NewsCategoryEntry[];
  total: number;
  sources: NewsSourceEntry[];
}> {
  try {
    const qs = new URLSearchParams({
      q: opts?.q ?? "",
      category: opts?.category ?? "",
      band: opts?.band ?? "",
      conflicted: opts?.conflicted ? "1" : "0",
      with_rss: opts?.withRss ? "1" : "0",
    });
    const res = await sidecarFetch(`/news/sources?${qs.toString()}`);
    if (!res.ok) return { ok: false, as_of: "", categories: [], total: 0, sources: [] };
    return await res.json();
  } catch {
    return { ok: false, as_of: "", categories: [], total: 0, sources: [] };
  }
}

export async function sidecarManageNewsFeed(
  payload: Record<string, unknown>
): Promise<{ ok: boolean; error?: string }> {
  try {
    const res = await sidecarFetch("/news/sources/feed", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarBulkManageNewsFeeds(payload: {
  action: "capture_interests" | "enable_filtered" | "pause_filtered";
  query?: string;
  category?: string;
  band?: string;
  conflicted_only?: boolean;
  with_rss_only?: boolean;
  eligible_only?: boolean;
  refresh?: boolean;
}): Promise<{
  ok: boolean;
  updated?: number;
  feeds_enabled?: number;
  probed?: number;
  discovered?: number;
  error?: string;
}> {
  try {
    const res = await sidecarFetch("/news/feeds/bulk", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarFetchNewsTopics(): Promise<{
  ok: boolean;
  topics: NewsTopicItem[];
}> {
  try {
    const res = await sidecarFetch("/news/topics");
    if (!res.ok) return { ok: false, topics: [] };
    return await res.json();
  } catch {
    return { ok: false, topics: [] };
  }
}

export async function sidecarManageNewsTopic(
  payload: Record<string, unknown>
): Promise<{ ok: boolean; error?: string; feeds_enabled?: number }> {
  try {
    const res = await sidecarFetch("/news/topics", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarMatchNewsTopicFeeds(
  refresh = true
): Promise<{ ok: boolean; feeds_enabled?: number; domains?: string[]; error?: string }> {
  try {
    const res = await sidecarFetch("/news/topics/match_feeds", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ refresh }),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarSaveNewsClusterToBrain(
  clusterId: string
): Promise<{ ok: boolean; error?: string }> {
  try {
    const res = await sidecarFetch("/news/save_to_brain", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ cluster_id: clusterId }),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export interface NewsSettingsOnboardResponse {
  ok: boolean;
  needs_onboarding: boolean;
  topics_count: number;
  enabled_feeds_count: number;
  personal_overrides_count: number;
  prompt_text: string;
  ui_cards: SettingsUiCard[];
  error?: string;
}

export async function sidecarFetchNewsSettingsOnboard(): Promise<NewsSettingsOnboardResponse> {
  try {
    const res = await sidecarFetch("/news/settings/onboard");
    if (!res.ok) {
      return {
        ok: false,
        needs_onboarding: false,
        topics_count: 0,
        enabled_feeds_count: 0,
        personal_overrides_count: 0,
        prompt_text: "",
        ui_cards: [],
        error: `HTTP ${res.status}`,
      };
    }
    return await res.json();
  } catch (e) {
    return {
      ok: false,
      needs_onboarding: false,
      topics_count: 0,
      enabled_feeds_count: 0,
      personal_overrides_count: 0,
      prompt_text: "",
      ui_cards: [],
      error: String(e),
    };
  }
}

export async function sidecarHideNewsCluster(clusterId: string): Promise<boolean> {
  try {
    const res = await sidecarFetch("/news/cluster/hide", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ cluster_id: clusterId }),
    });
    return res.ok;
  } catch {
    return false;
  }
}

export async function sidecarSetGuestMode(guest: boolean): Promise<void> {
  try {
    await sidecarFetch("/profile/guest", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ guest: Boolean(guest) }),
    });
  } catch {
    // Best-effort runtime guest sync
  }
}

export async function sidecarMarkNewsArticleRead(payload: {
  article_id?: string;
  url?: string;
  cluster_id?: string;
  title?: string;
}): Promise<boolean> {
  if (state.lock.locked || isGuestSession()) return false;
  const origin = state.activeDetail?.conversation.origin ?? "";
  if (origin === "settings" || origin === "news_settings") return false;
  try {
    const res = await sidecarFetch("/news/article/read", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        ...payload,
        origin,
        guest: isGuestSession(),
        ephemeral: Boolean(state.activeDetail?.conversation.ephemeral),
      }),
    });
    return res.ok;
  } catch {
    return false;
  }
}

export async function sidecarSendDigestFeedback(payload: {
  action: "open" | "dwell" | "hide" | "hide_source" | "done" | "undone";
  item_id?: string;
  kind?: string;
  domain?: string;
  url?: string;
  title?: string;
  dwell_seconds?: number;
  subject_type?: string;
}): Promise<boolean> {
  if (state.lock.locked || isGuestSession()) return false;
  const origin = state.activeDetail?.conversation.origin ?? "";
  if (origin === "settings" || origin === "news_settings") return false;
  try {
    const res = await sidecarFetch("/digest/feedback", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        ...payload,
        origin,
        guest: isGuestSession(),
        ephemeral: Boolean(state.activeDetail?.conversation.ephemeral),
      }),
    });
    return res.ok;
  } catch {
    return false;
  }
}

export async function sidecarFetchFollowedStories(
  includeUpdates = true
): Promise<{ ok: boolean; stories: NewsFollowedStory[]; error?: string }> {
  try {
    const qs = includeUpdates ? "include_updates=1" : "include_updates=0";
    const res = await sidecarFetch(`/news/followed_stories?${qs}`);
    if (!res.ok) return { ok: false, stories: [] };
    return await res.json();
  } catch (e) {
    return { ok: false, stories: [], error: String(e) };
  }
}

export async function sidecarPinFollowedStory(payload: {
  cluster_id?: string;
  title?: string;
  url?: string;
  article_id?: string;
  keywords?: string[];
}): Promise<{
  ok: boolean;
  already_pinned?: boolean;
  story?: NewsFollowedStory | null;
  error?: string;
}> {
  try {
    const res = await sidecarFetch("/news/followed_stories/pin", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarUnpinFollowedStory(
  storyId: string
): Promise<{ ok: boolean; error?: string }> {
  try {
    const res = await sidecarFetch("/news/followed_stories/unpin", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ story_id: storyId }),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarMarkFollowedStoryRead(
  storyId: string
): Promise<{ ok: boolean }> {
  try {
    const res = await sidecarFetch("/news/followed_stories/read", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ story_id: storyId }),
    });
    return await res.json();
  } catch {
    return { ok: false };
  }
}

export async function sidecarRefreshFollowedStories(
  storyId = ""
): Promise<{
  ok: boolean;
  new_updates_added?: number;
  stories: NewsFollowedStory[];
  error?: string;
}> {
  try {
    const res = await sidecarFetch("/news/followed_stories/refresh", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ story_id: storyId }),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, stories: [], error: String(e) };
  }
}

export async function sidecarFetchStoryArticle(opts: {
  storyId?: string;
  clusterId?: string;
  force?: boolean;
}): Promise<{
  ok: boolean;
  article?: import("./news_article").ArticleDoc;
  cached?: boolean;
  stale?: boolean;
  model?: string;
  error?: string;
}> {
  try {
    const qs = new URLSearchParams();
    if (opts.storyId) qs.set("story_id", opts.storyId);
    if (opts.clusterId) qs.set("cluster_id", opts.clusterId);
    if (opts.force) qs.set("force", "1");
    const res = await sidecarFetch(`/news/story/article?${qs.toString()}`);
    const body = await res.json().catch(() => ({ ok: false, error: `HTTP ${res.status}` }));
    if (!res.ok) {
      return { ok: false, error: body?.error || `HTTP ${res.status}` };
    }
    return body;
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarRefreshStoryArticle(opts: {
  storyId?: string;
  clusterId?: string;
}): Promise<{
  ok: boolean;
  article?: import("./news_article").ArticleDoc;
  cached?: boolean;
  stale?: boolean;
  model?: string;
  error?: string;
}> {
  try {
    const res = await sidecarFetch("/news/story/article/refresh", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        story_id: opts.storyId ?? "",
        cluster_id: opts.clusterId ?? "",
      }),
    });
    const body = await res.json().catch(() => ({ ok: false, error: `HTTP ${res.status}` }));
    if (!res.ok) {
      return { ok: false, error: body?.error || `HTTP ${res.status}` };
    }
    return body;
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarStreamStoryPerspectives(
  opts: {
    storyId?: string;
    clusterId?: string;
    force?: boolean;
    signal?: AbortSignal;
    stallTimeoutMs?: number;
  },
  callbacks?: {
    onStatus?: (status: string, phase?: string) => void;
  }
): Promise<{
  ok: boolean;
  perspectives?: import("./types").StoryPerspectivesV2;
  error?: string;
  aborted?: boolean;
}> {
  const stallTimeoutMs = opts.stallTimeoutMs ?? 45000;
  try {
    const res = await sidecarFetch("/news/story/perspectives", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        story_id: opts.storyId ?? "",
        cluster_id: opts.clusterId ?? "",
        force: Boolean(opts.force),
      }),
      signal: opts.signal,
    });
    if (!res.ok) {
      const errBody = await res.json().catch(() => ({ error: `HTTP ${res.status}` }));
      return { ok: false, error: String(errBody?.error || `HTTP ${res.status}`) };
    }
    const ctype = (res.headers.get("content-type") || "").toLowerCase();
    if (ctype.includes("application/json")) {
      const body = (await res.json().catch(() => ({ ok: false }))) as Record<string, unknown>;
      if (body.ok && Array.isArray(body.framings)) {
        return { ok: true, perspectives: body as unknown as import("./types").StoryPerspectivesV2 };
      }
      return { ok: false, error: String(body.error || "Invalid perspectives response") };
    }

    let finalData: import("./types").StoryPerspectivesV2 | undefined;
    let ok = false;
    let streamError: string | undefined;

    const { stalled, aborted, streamError: stallErr } = await consumeSseStream<Record<string, unknown>>(
      res,
      stallTimeoutMs,
      (payload) => {
        if (payload.phase === "heartbeat") return;
        if (typeof payload.status === "string" && payload.status) {
          callbacks?.onStatus?.(payload.status, typeof payload.phase === "string" ? payload.phase : undefined);
        }
        if (typeof payload.error === "string" && payload.error) {
          streamError = payload.error;
        }
        if (payload.done) {
          ok = Boolean(payload.ok);
          if (ok && Array.isArray(payload.framings)) {
            finalData = payload as unknown as import("./types").StoryPerspectivesV2;
          }
        }
      },
      opts.signal
    );

    if (aborted) return { ok: false, aborted: true, error: "Aborted" };
    if (stalled) return { ok: false, error: stallErr || "Perspectives request timed out." };
    if (!ok || !finalData || streamError) {
      return { ok: false, error: streamError || "Failed to load perspectives." };
    }
    return { ok: true, perspectives: finalData };
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarMineSkillProposals(): Promise<{
  ok: boolean;
  proposals: SkillProposalItem[];
  newly_mined?: SkillProposalItem[];
}> {
  try {
    const res = await sidecarFetch("/skills/mine", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    const data = await res.json();
    return {
      ok: Boolean(res.ok && data.ok),
      proposals: data.proposals ?? [],
      newly_mined: data.newly_mined ?? [],
    };
  } catch {
    return { ok: false, proposals: [] };
  }
}

export async function sidecarAcceptSkillProposal(
  proposalId: string
): Promise<{ ok: boolean; error?: string }> {
  try {
    const res = await sidecarFetch("/skills/proposals/accept", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ proposal_id: proposalId }),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarRejectSkillProposal(
  proposalId: string
): Promise<{ ok: boolean; error?: string }> {
  try {
    const res = await sidecarFetch("/skills/proposals/reject", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ proposal_id: proposalId }),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarSaveAsSkill(payload: {
  conversation_id?: string;
  task_id?: string;
  name?: string;
  user_prompt?: string;
  assistant_text?: string;
  sources?: Array<Record<string, unknown>>;
}): Promise<{ ok: boolean; skill?: Record<string, unknown>; error?: string }> {
  try {
    const res = await sidecarFetch("/skills/save_from_turn", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarRunSkill(
  slug: string,
  conversationId: string
): Promise<{
  ok: boolean;
  status?: string;
  task?: AgentTaskCard;
  error?: string;
}> {
  try {
    const res = await sidecarFetch("/skills/run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ slug, conversation_id: conversationId }),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarContinueSkill(
  taskId: string,
  stepId: string,
  confirmToken?: string
): Promise<{
  ok: boolean;
  status?: string;
  task?: AgentTaskCard;
  error?: string;
}> {
  try {
    const res = await sidecarFetch("/skills/continue", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        task_id: taskId,
        step_id: stepId,
        confirm_token: confirmToken ?? "",
      }),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarLookupDomainRecipe(
  domainOrUrl: string,
  controlKey = ""
): Promise<DomainRecipeItem | null> {
  try {
    const qs = new URLSearchParams({ domain: domainOrUrl, control_key: controlKey, limit: "1" });
    const res = await sidecarFetch(`/recipes?${qs.toString()}`);
    if (!res.ok) return null;
    const data = (await res.json()) as { ok?: boolean; recipes?: DomainRecipeItem[] };
    return data.recipes && data.recipes.length > 0 ? data.recipes[0] : null;
  } catch {
    return null;
  }
}

export async function sidecarRecordDomainRecipe(payload: {
  domain: string;
  control_key: string;
  selector: string;
  label?: string;
  action_kind?: string;
  sample_url?: string;
}): Promise<void> {
  try {
    await sidecarFetch("/recipes/record", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  } catch {
    // Non-critical recipe telemetry
  }
}

export async function sidecarLogBehaviorEvent(payload: {
  event_type: string;
  domain?: string;
  url?: string;
  query?: string;
  metadata?: Record<string, unknown>;
  subject_type?: string;
  subject_key?: string;
  weight?: number;
  provenance?: "user_typed" | "user_action" | "passive";
  dwell_ms?: number;
  context?: Record<string, unknown>;
  origin?: string;
  guest?: boolean;
  ephemeral?: boolean;
  tags?: string[];
}): Promise<void> {
  const effOrigin = payload.origin ?? state.activeDetail?.conversation.origin ?? "";
  const effGuest = Boolean(payload.guest ?? isGuestSession());
  const effEphemeral = Boolean(payload.ephemeral ?? state.activeDetail?.conversation.ephemeral);
  if (
    state.lock.locked ||
    effGuest ||
    effEphemeral ||
    effOrigin === "settings" ||
    effOrigin === "news_settings"
  ) {
    return;
  }
  try {
    await sidecarFetch("/behavior/log", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        ...payload,
        origin: effOrigin,
        guest: effGuest,
        ephemeral: effEphemeral,
      }),
    });
  } catch {
    // Best-effort behavior trace
  }
}

// ---------------------------------------------------------------------------
// v0.41 Browsing History & Autosuggest (CONTRACT.md §2, §3, §4)
// Every helper short-circuits (no request) while locked, in a guest session,
// or with the `history.v1` flag off. Reads return empty results instead of errors.
// ---------------------------------------------------------------------------

/** True when no history request may be made (lock, guest, flag off). */
export function isHistoryRequestBlocked(): boolean {
  return !isHistoryV1Enabled() || Boolean(state.lock.locked) || isGuestSession();
}

const EMPTY_SUGGEST: HistorySuggestResponse = { inline: null, items: [] };

async function historyGetJson<T>(path: string, params: Record<string, string>, signal?: AbortSignal, timeoutMs = 4000): Promise<T | null> {
  if (isHistoryRequestBlocked()) return null;
  const qs = new URLSearchParams(params).toString();
  try {
    const res = await sidecarFetch(`${path}${qs ? `?${qs}` : ""}`, signal ? { signal } : {}, signal ? undefined : timeoutMs);
    if (!res.ok) return null;
    return (await res.json()) as T;
  } catch {
    return null;
  }
}

async function historyPostJson<T>(path: string, body: Record<string, unknown>, timeoutMs = 8000): Promise<T | null> {
  if (isHistoryRequestBlocked()) return null;
  try {
    const res = await sidecarFetch(
      path,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      },
      timeoutMs
    );
    const data = (await res.json().catch(() => null)) as T | null;
    return data;
  } catch {
    return null;
  }
}

/** `POST /history/query`: fire-and-forget; skipped for settings origins and ephemeral conversations. */
export async function sidecarHistoryRecordQuery(
  query: string,
  route: HistoryQueryRoute,
  conversationId?: string | null
): Promise<void> {
  const q = (query || "").trim();
  if (!q || isHistoryRequestBlocked()) return;
  const origin = state.activeDetail?.conversation.origin ?? "";
  const ephemeral = Boolean(state.activeDetail?.conversation.ephemeral);
  if (ephemeral || origin === "settings" || origin === "news_settings") return;
  await historyPostJson("/history/query", {
    query: q.slice(0, 500),
    route,
    ...(conversationId ? { conversation_id: conversationId } : {}),
    origin,
    ephemeral,
  }, 2000);
}

export async function sidecarHistorySuggest(
  q: string,
  context: "command" | "address" | "start",
  opts?: { limit?: number; conversationId?: string; mailContext?: boolean; signal?: AbortSignal }
): Promise<HistorySuggestResponse> {
  const params: Record<string, string> = { q, context, limit: String(opts?.limit ?? 8) };
  if (opts?.conversationId) params.conversation_id = opts.conversationId;
  if (opts?.mailContext) params.mail_context = "1";
  const data = await historyGetJson<HistorySuggestResponse>("/history/suggest", params, opts?.signal);
  if (!data || !Array.isArray(data.items)) return { ...EMPTY_SUGGEST };
  return { inline: data.inline ?? null, items: data.items, took_ms: data.took_ms, skipped: data.skipped };
}

export async function sidecarHistoryTop(limit = 50): Promise<HistorySuggestItem[]> {
  const data = await historyGetJson<{ items?: HistorySuggestItem[] }>("/history/top", { limit: String(limit) });
  return Array.isArray(data?.items) ? data!.items! : [];
}

export async function sidecarHistoryHide(kind: "url" | "query", id: number): Promise<boolean> {
  const data = await historyPostJson<{ ok?: boolean }>("/history/hide", { kind, id });
  return Boolean(data?.ok);
}

export async function sidecarHistoryList(opts: {
  segment: HistorySegment;
  q?: string;
  beforeTs?: number | null;
  limit?: number;
  host?: string;
}): Promise<HistoryListResponse> {
  const params: Record<string, string> = { segment: opts.segment, limit: String(opts.limit ?? 100) };
  if (opts.q) params.q = opts.q;
  if (opts.beforeTs) params.before_ts = String(opts.beforeTs);
  if (opts.host) params.host = opts.host;
  const data = await historyGetJson<HistoryListResponse>("/history/list", params);
  if (!data || !Array.isArray(data.items)) return { items: [], next_before_ts: null };
  return { items: data.items, next_before_ts: data.next_before_ts ?? null, skipped: data.skipped };
}

export async function sidecarHistoryDelete(
  kind: "url" | "query" | "visit" | "closed",
  ids: number[]
): Promise<number> {
  const data = await historyPostJson<{ ok?: boolean; removed?: number }>("/history/delete", { kind, ids });
  return data?.ok ? Number(data.removed ?? 0) : 0;
}

export async function sidecarHistoryForgetSite(host: string): Promise<{ ok: boolean; site?: string; removed?: Record<string, number> }> {
  const data = await historyPostJson<{ ok?: boolean; site?: string; removed?: Record<string, number> }>("/history/forget_site", { host });
  return { ok: Boolean(data?.ok), site: data?.site, removed: data?.removed };
}

export async function sidecarHistoryClear(
  range: HistoryClearRange,
  kinds: HistoryClearKind[]
): Promise<{ ok: boolean; removed?: Partial<HistoryClearCounts> }> {
  const data = await historyPostJson<{ ok?: boolean; removed?: Partial<HistoryClearCounts> }>("/history/clear", { range, kinds });
  return { ok: Boolean(data?.ok), removed: data?.removed };
}

export async function sidecarHistoryClearPreview(
  range: HistoryClearRange,
  kinds: HistoryClearKind[]
): Promise<HistoryClearCounts | null> {
  const data = await historyGetJson<{ counts?: Partial<HistoryClearCounts> }>("/history/clear_preview", {
    range,
    kinds: kinds.join(","),
  });
  if (!data?.counts) return null;
  return {
    pages: Number(data.counts.pages ?? 0),
    visits: Number(data.counts.visits ?? 0),
    queries: Number(data.counts.queries ?? 0),
    closed: Number(data.counts.closed ?? 0),
  };
}

export async function sidecarHistoryPopClosedTab(): Promise<HistoryClosedTab | null> {
  const data = await historyPostJson<{ item?: HistoryClosedTab | null }>("/history/closed_tab/pop", {});
  return data?.item && data.item.url ? data.item : null;
}

export async function sidecarHistoryGetSettings(): Promise<HistorySettings | null> {
  const data = await historyGetJson<HistorySettings>("/history/settings", {});
  if (!data || typeof data.enabled !== "boolean") return null;
  return data;
}

/** UI-only writer (no chat tool writes `history.*` / `search.*`). */
export async function sidecarHistorySetSettings(patch: Partial<HistorySettings>): Promise<HistorySettings | null> {
  const data = await historyPostJson<{ ok?: boolean; settings?: HistorySettings }>("/history/settings", patch as Record<string, unknown>);
  return data?.ok && data.settings ? data.settings : null;
}

export async function sidecarHistoryRemoteSuggest(
  q: string,
  opts?: { signal?: AbortSignal; mailContext?: boolean }
): Promise<{ items: string[]; engine: string }> {
  const params: Record<string, string> = { q };
  if (opts?.mailContext) params.mail_context = "1";
  const data = await historyGetJson<{ items?: unknown[]; engine?: string }>("/history/remote_suggest", params, opts?.signal);
  const items = Array.isArray(data?.items) ? data!.items!.map((x) => String(x)).filter(Boolean) : [];
  return { items, engine: String(data?.engine ?? "") };
}

export async function sidecarHistoryImportSources(): Promise<HistoryImportSource[]> {
  const data = await historyGetJson<{ sources?: HistoryImportSource[] }>("/history/import/sources", {});
  return Array.isArray(data?.sources) ? data!.sources! : [];
}

export async function sidecarHistoryImport(
  req: { source_id: string } | { browser: string; path: string }
): Promise<HistoryImportResult> {
  const data = await historyPostJson<HistoryImportResult>("/history/import", req as Record<string, unknown>, 120000);
  return data ?? { ok: false, error: "unavailable" };
}

export async function sidecarHistoryBootstrapStatus(): Promise<boolean> {
  const data = await historyGetJson<{ pending?: boolean }>("/history/bootstrap_status", {});
  return Boolean(data?.pending);
}

export async function sidecarHistoryBootstrapLegacy(
  rows: Array<{ url: string; title: string; visited_at: number; conversation_id: string }>,
  profileCount: number
): Promise<{ ok: boolean; imported?: number; skipped?: string }> {
  const data = await historyPostJson<{ ok?: boolean; imported?: number; skipped?: string }>(
    "/history/bootstrap_legacy",
    { rows, profile_count: profileCount },
    60000
  );
  return { ok: Boolean(data?.ok), imported: data?.imported, skipped: data?.skipped };
}

/** `capture_tab_snapshot` (Rust): PNG data URL of the visible viewport, or null. Never stored. */
export async function apiCaptureTabSnapshot(tabId: string): Promise<string | null> {
  if (isHistoryRequestBlocked()) return null;
  try {
    const res = await invoke<string | null>("capture_tab_snapshot", { tabId });
    return typeof res === "string" && res.startsWith("data:image/") ? res : null;
  } catch {
    return null;
  }
}

/** `export_legacy_history` (Rust): legacy `history_log` rows for the one-time single-profile bootstrap. */
export async function apiExportLegacyHistory(): Promise<Array<{ url: string; title: string; visited_at: number; conversation_id: string }>> {
  if (isHistoryRequestBlocked()) return [];
  try {
    const rows = await invoke<Array<{ url: string; title: string; visited_at: number; conversation_id: string }>>("export_legacy_history");
    return Array.isArray(rows) ? rows : [];
  } catch {
    return [];
  }
}

export async function sidecarCaptureFailureEval(payload: {
  user_msg: string;
  bad_assistant_answer: string;
  sources?: Array<Record<string, unknown>>;
  prior_messages?: Array<{ role: string; content: string }>;
  model_id?: string;
  web_enabled?: boolean;
  mail_enabled?: boolean;
  tools_used?: string[];
  citation_check?: Array<Record<string, unknown>>;
  tasks?: AgentTaskCard[];
  expected?: Record<string, unknown>;
  title?: string;
  notes?: string;
}): Promise<{ ok: boolean; eval_case?: EvalCaseItem; error?: string }> {
  try {
    const res = await sidecarFetch("/evals/capture", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarRunEvals(payload?: {
  eval_id?: string;
  targets?: string[];
  mode?: string;
}): Promise<EvalSuiteRunSummary & { error?: string }> {
  try {
    const res = await sidecarFetch(
      "/evals/run",
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload ?? {}),
      },
      payload?.mode === "live" ? 360000 : 60000
    );
    return await res.json();
  } catch (e) {
    return { ok: false, total: 0, passed: 0, failed: 0, results: [], error: String(e) };
  }
}

export async function sidecarDeleteEval(evalId: string): Promise<boolean> {
  try {
    const res = await sidecarFetch("/evals/delete", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ eval_id: evalId }),
    });
    return res.ok;
  } catch {
    return false;
  }
}

export async function sidecarRunSkillRedteam(payload?: {
  slug?: string;
  proposal_id?: string;
}): Promise<{
  ok: boolean;
  passed?: boolean;
  audited_count?: number;
  passed_count?: number;
  failed_count?: number;
  summary?: string;
  error?: string;
}> {
  try {
    const res = await sidecarFetch("/skills/redteam", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload ?? {}),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarFetchGoogleOAuthStatus(
  sessionId?: string
): Promise<GoogleOAuthStatus | null> {
  try {
    const qs = sessionId
      ? `?session_id=${encodeURIComponent(sessionId)}`
      : "";
    const res = await sidecarFetch(`/oauth/google/status${qs}`);
    if (!res.ok) return null;
    return (await res.json()) as GoogleOAuthStatus;
  } catch {
    return null;
  }
}

export async function sidecarSaveGoogleOAuthConfig(payload: {
  client_id?: string;
  client_secret?: string;
  client_secret_json?: string;
  scopes?: string[] | string;
  redirect_port?: number;
}): Promise<GoogleOAuthStatus> {
  try {
    const res = await sidecarFetch("/oauth/google/config", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    return (await res.json()) as GoogleOAuthStatus;
  } catch (e) {
    return {
      ok: false,
      unlocked: false,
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
      redirect_port: 0,
      error: String(e),
    };
  }
}

export async function sidecarStartGoogleOAuthLogin(payload: {
  client_id?: string;
  client_secret?: string;
  client_secret_json?: string;
  scopes?: string[] | string;
  connect_gmail?: boolean;
  connect_contacts?: boolean;
  redirect_port?: number;
}): Promise<{
  ok: boolean;
  session_id?: string;
  auth_url?: string;
  redirect_uri?: string;
  scopes?: string[];
  error?: string;
}> {
  try {
    const res = await sidecarFetch("/oauth/google/start", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarRefreshGoogleOAuth(): Promise<GoogleOAuthStatus | null> {
  try {
    const res = await sidecarFetch("/oauth/google/refresh", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    return (await res.json()) as GoogleOAuthStatus;
  } catch {
    return null;
  }
}

export async function sidecarDisconnectGoogleOAuth(
  clearClientConfig: boolean = false
): Promise<GoogleOAuthStatus | null> {
  try {
    const res = await sidecarFetch("/oauth/google/disconnect", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ clear_client_config: clearClientConfig }),
    });
    return (await res.json()) as GoogleOAuthStatus;
  } catch {
    return null;
  }
}

export async function sidecarConnectGmailOAuth(payload?: {
  email?: string;
  label?: string;
  sync_days?: number;
}): Promise<{ ok: boolean; account_id?: string; error?: string }> {
  try {
    const res = await sidecarFetch("/oauth/google/connect_gmail", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload ?? {}),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarFetchRoutingPolicy(): Promise<RoutingPolicySummary | null> {
  try {
    const res = await sidecarFetch("/routing/policy");
    if (!res.ok) return null;
    return (await res.json()) as RoutingPolicySummary;
  } catch {
    return null;
  }
}

export async function sidecarRecordHarnessSignal(
  payload: HarnessSignalPayload
): Promise<{ ok: boolean; policy?: RoutingPolicySummary }> {
  try {
    const res = await sidecarFetch("/telemetry/signal", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    return await res.json();
  } catch {
    return { ok: false };
  }
}

export async function sidecarResetRoutingTelemetry(
  queryType?: string
): Promise<{ ok: boolean; deleted?: number; policy?: RoutingPolicySummary }> {
  try {
    const res = await sidecarFetch("/telemetry/reset", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ query_type: queryType ?? "" }),
    });
    return await res.json();
  } catch {
    return { ok: false };
  }
}

export async function sidecarGetMailStyle(): Promise<{
  ok: boolean;
  diff_count: number;
  min_samples: number;
  samples_until_distill: number;
  has_note: boolean;
  note_path?: string;
  note_summary?: string;
  rules?: string[];
}> {
  try {
    const res = await sidecarFetch("/mail/style");
    return await res.json();
  } catch {
    return { ok: false, diff_count: 0, min_samples: 10, samples_until_distill: 10, has_note: false };
  }
}

export async function sidecarDistillMailStyle(
  force = true
): Promise<{ ok: boolean; distilled?: boolean; reason?: string; diff_count?: number }> {
  try {
    const res = await sidecarFetch("/mail/style/distill", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ force }),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, reason: String(e) };
  }
}

export async function sidecarGetProviders(): Promise<ProviderRegistryState | null> {
  try {
    const res = await sidecarFetch("/providers");
    if (!res.ok) return null;
    return (await res.json()) as ProviderRegistryState;
  } catch {
    return null;
  }
}

export async function sidecarInferProvider(
  input: string,
  categoryId = ""
): Promise<{
  ok: boolean;
  provider_slug?: string;
  display_name?: string;
  domains?: string[];
  url_template?: string;
  mode?: "search_api" | "web_account";
  api_driver?: string;
  vault_service?: string;
  suggested_category_id?: string;
  auth_status?: string;
  masked_auth_label?: string;
  auth_ready?: boolean;
  error?: string;
}> {
  try {
    const res = await sidecarFetch("/providers/infer", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ input, category_id: categoryId }),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarUpsertProviderCategory(payload: {
  category_id?: string;
  label: string;
  parent_group?: string;
  description?: string;
}): Promise<ProviderRegistryState & { category_id?: string }> {
  try {
    const res = await sidecarFetch("/providers/category/upsert", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    return await res.json();
  } catch (e) {
    return {
      ok: false,
      unlocked: false,
      profile_id: null,
      categories: [],
      providers_by_category: {},
      presets: {},
      suggestions: [],
      error: String(e),
    };
  }
}

export async function sidecarDeleteProviderCategory(
  categoryId: string
): Promise<ProviderRegistryState> {
  try {
    const res = await sidecarFetch("/providers/category/delete", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ category_id: categoryId }),
    });
    return await res.json();
  } catch (e) {
    return {
      ok: false,
      unlocked: false,
      profile_id: null,
      categories: [],
      providers_by_category: {},
      presets: {},
      suggestions: [],
      error: String(e),
    };
  }
}

export async function sidecarUpsertProvider(payload: {
  provider_id?: string;
  category_id: string;
  display_name: string;
  provider_slug?: string;
  mode?: "search_api" | "web_account";
  api_driver?: string;
  domains?: string[];
  url_template?: string;
  vault_service?: string;
  constraints_note?: string;
  priority?: number;
  enabled?: boolean;
  credentials?: {
    api_key?: string;
    username?: string;
    password?: string;
    token?: string;
    cookie?: string;
  };
}): Promise<ProviderRegistryState & { provider_id?: string }> {
  try {
    const res = await sidecarFetch("/providers/upsert", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    return await res.json();
  } catch (e) {
    return {
      ok: false,
      unlocked: false,
      profile_id: null,
      categories: [],
      providers_by_category: {},
      presets: {},
      suggestions: [],
      error: String(e),
    };
  }
}

export async function sidecarReorderProviders(
  categoryId: string,
  orderedIds: string[]
): Promise<ProviderRegistryState> {
  try {
    const res = await sidecarFetch("/providers/reorder", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ category_id: categoryId, ordered_ids: orderedIds }),
    });
    return await res.json();
  } catch (e) {
    return {
      ok: false,
      unlocked: false,
      profile_id: null,
      categories: [],
      providers_by_category: {},
      presets: {},
      suggestions: [],
      error: String(e),
    };
  }
}

export async function sidecarDeleteProvider(
  providerId: string,
  deleteCredentials = false
): Promise<ProviderRegistryState> {
  try {
    const res = await sidecarFetch("/providers/delete", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        provider_id: providerId,
        delete_credentials: deleteCredentials,
      }),
    });
    return await res.json();
  } catch (e) {
    return {
      ok: false,
      unlocked: false,
      profile_id: null,
      categories: [],
      providers_by_category: {},
      presets: {},
      suggestions: [],
      error: String(e),
    };
  }
}

export async function sidecarTestProvider(
  providerId: string,
  sampleQuery = "winter jacket"
): Promise<{
  ok: boolean;
  provider_id?: string;
  preview_url?: string;
  auth_status?: string;
  message?: string;
  error?: string;
}> {
  try {
    const res = await sidecarFetch("/providers/test", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ provider_id: providerId, sample_query: sampleQuery }),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarResolveProviderSuggestion(
  suggestionId: string,
  action: "accept" | "dismiss"
): Promise<ProviderRegistryState> {
  try {
    const res = await sidecarFetch("/providers/suggestion/resolve", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ suggestion_id: suggestionId, action }),
    });
    return await res.json();
  } catch (e) {
    return {
      ok: false,
      unlocked: false,
      profile_id: null,
      categories: [],
      providers_by_category: {},
      presets: {},
      suggestions: [],
      error: String(e),
    };
  }
}

export async function sidecarExecuteSetDefaultProvider(
  taskId: string,
  stepId?: string
): Promise<{
  ok: boolean;
  task?: AgentTaskCard;
  message?: string;
  error?: string;
}> {
  try {
    const res = await sidecarFetch("/providers/set_default", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ task_id: taskId, step_id: stepId ?? "" }),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarStageSettingsFile(payload: {
  filename: string;
  mime?: string;
  content_text: string;
}): Promise<{
  ok: boolean;
  staged?: StagedSettingsFile;
  error?: string;
}> {
  try {
    const res = await sidecarFetch("/settings/stage_file", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarConfirmSettingsGate(payload: {
  confirm_token: string;
  action_payload?: Record<string, unknown>;
}): Promise<{
  ok: boolean;
  message?: string;
  error?: string;
  refresh_hints?: string[];
  google_oauth?: GoogleOAuthStatus;
  client_tab_commands?: ClientTabCommand[];
}> {
  try {
    const res = await sidecarFetch("/settings/confirm_gate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function apiExtractTabTranslationDom(tabId: string): Promise<{
  ok: boolean;
  already_extracted?: boolean;
  showing_translated?: boolean;
  has_cached_translation?: boolean;
  url?: string;
  title?: string;
  html_lang?: string;
  block_count?: number;
  blocks?: PageTranslationBlock[];
  error?: string;
}> {
  try {
    return await invoke("extract_tab_translation_dom", { tabId });
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function apiApplyTabTranslationSegments(
  tabId: string,
  mode: "apply" | "restore" | "reapply",
  translations?: Record<string, string>
): Promise<{
  ok: boolean;
  status?: string;
  applied?: number;
  showing_translated?: boolean;
  error?: string;
}> {
  try {
    return await invoke("apply_tab_translation_segments", {
      tabId,
      mode,
      translations: translations ?? null,
    });
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarGetTranslationConfig(): Promise<ContentTranslationConfig | null> {
  try {
    const res = await sidecarFetch("/translation/config");
    if (!res.ok) return null;
    return (await res.json()) as ContentTranslationConfig;
  } catch {
    return null;
  }
}

export async function sidecarUpdateTranslationConfig(payload: {
  known_languages?: string[];
  add_language?: string;
  remove_language?: string;
  primary_language?: string;
  model_preference?: string;
  auto_translate_mail?: boolean;
  auto_translate_news?: boolean;
  mail_include_promos_pings?: boolean;
  backfill_recent?: boolean;
}): Promise<ContentTranslationConfig & { queued_mail?: number }> {
  try {
    const res = await sidecarFetch("/translation/config/update", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    return await res.json();
  } catch (e) {
    return {
      ok: false,
      unlocked: false,
      profile_id: null,
      known_languages: ["en"],
      known_language_details: [{ code: "en", name: "English", native: "English", rtl: false }],
      primary_language: "en",
      primary_language_info: { code: "en", name: "English", native: "English", rtl: false },
      model_preference: "auto_cheapest",
      resolved_model: {
        model_id: "gemma-4-e4b",
        provider: "local",
        is_cloud: false,
        tier_label: "local_free",
        cost_hint: "$0",
        rank: 300,
        mode: "auto_cheapest",
      },
      auto_translate_mail: true,
      auto_translate_news: true,
      mail_include_promos_pings: false,
      mail_max_age_days: 90,
      mail_max_recent: 200,
      catalog: [],
      error: String(e),
    };
  }
}

export async function sidecarTranslateMailMessage(
  messageId: string,
  targetLang = "",
  force = false
): Promise<{
  ok: boolean;
  message_id?: string;
  skipped_allowed?: boolean;
  source_lang?: string;
  target_lang?: string;
  translation?: {
    target_lang: string;
    source_lang: string;
    subject: string;
    snippet: string;
    new_text: string;
    html: string;
    model_id: string;
  } | null;
  error?: string;
}> {
  try {
    const res = await sidecarFetch(
      "/translation/mail",
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          message_id: messageId,
          target_lang: targetLang,
          force,
        }),
      },
      45000
    );
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarBackfillTranslations(): Promise<{
  ok: boolean;
  queued_mail?: number;
  translated_articles?: number;
  error?: string;
}> {
  try {
    const res = await sidecarFetch(
      "/translation/mail/backfill",
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({}),
      },
      60000
    );
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export interface PageTranslateSseEvent {
  phase: "batch" | "done" | "error";
  batch?: number;
  total_batches?: number;
  translations?: Record<string, string>;
  ok?: boolean;
  skipped_allowed?: boolean;
  source_lang?: string;
  target_lang?: string;
  model?: string;
  error?: string;
}

export async function sidecarTranslatePageStream(
  payload: {
    url: string;
    title: string;
    html_lang: string;
    blocks: PageTranslationBlock[];
    force?: boolean;
  },
  onEvent: (ev: PageTranslateSseEvent) => Promise<void> | void
): Promise<PageTranslateSseEvent> {
  let finalEv: PageTranslateSseEvent = { phase: "error", ok: false, error: "empty response" };
  try {
    const res = await sidecarFetch(
      "/translation/page",
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...payload, stream: true }),
      },
      60000
    );
    if (!res.ok) {
      const errJson = await res.json().catch(() => ({}));
      return { phase: "error", ok: false, error: String(errJson.error ?? `HTTP ${res.status}`) };
    }
    const reader = res.body?.getReader();
    if (!reader) {
      const fallback = await res.json().catch(() => ({ ok: false }));
      return { phase: "done", ...fallback };
    }
    const decoder = new TextDecoder();
    let buf = "";
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      const lines = buf.split("\n");
      buf = lines.pop() ?? "";
      for (const ln of lines) {
        const trimmed = ln.trim();
        if (!trimmed.startsWith("data: ")) continue;
        try {
          const ev = JSON.parse(trimmed.slice(6)) as PageTranslateSseEvent;
          await onEvent(ev);
          if (ev.phase === "done" || ev.phase === "error") {
            finalEv = ev;
          }
        } catch {
          // Ignore partial or malformed keepalive chunks
        }
      }
    }
    if (buf.trim().startsWith("data: ")) {
      try {
        const ev = JSON.parse(buf.trim().slice(6)) as PageTranslateSseEvent;
        await onEvent(ev);
        if (ev.phase === "done" || ev.phase === "error") finalEv = ev;
      } catch {
        // ignore
      }
    }
    return finalEv;
  } catch (e) {
    return { phase: "error", ok: false, error: String(e) };
  }
}

export async function sidecarGetI18nStatus(
  lang?: string
): Promise<I18nStatusResponse | null> {
  try {
    const qs = lang ? `?lang=${encodeURIComponent(lang)}` : "";
    const res = await sidecarFetch(`/i18n/status${qs}`);
    if (!res.ok) return null;
    return (await res.json()) as I18nStatusResponse;
  } catch {
    return null;
  }
}

export async function sidecarGetI18nBundle(lang: string): Promise<{
  ok: boolean;
  lang: string;
  label: string;
  dir: "ltr" | "rtl";
  model?: string;
  entries: Record<string, I18nBundleEntry>;
  error?: string;
} | null> {
  try {
    const res = await sidecarFetch(`/i18n/bundle?lang=${encodeURIComponent(lang)}`);
    if (!res.ok) return null;
    return await res.json();
  } catch {
    return null;
  }
}

export async function sidecarSwitchI18nLanguage(payload: {
  lang: string;
  catalog?: Record<string, { text: string; one?: string; hint?: string }>;
  sync_missing?: boolean;
  model?: string;
}): Promise<I18nStatusResponse> {
  try {
    const res = await sidecarFetch("/i18n/translate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        ...payload,
        switch_only: true,
        activate: true,
      }),
    });
    return (await res.json()) as I18nStatusResponse;
  } catch (e) {
    return {
      ok: false,
      active_locale: "en",
      active_label: "English",
      active_dir: "ltr",
      default_model: "gemma-4-e4b",
      model_info: {
        model_id: "gemma-4-e4b",
        local_only: true,
        provider_id: "local",
        host: "localhost",
        disclosure: "",
      },
      target: {
        lang: payload.lang,
        label: payload.lang,
        dir: "ltr",
        model: "",
        total: 0,
        translated: 0,
        missing: 0,
        stale: 0,
        custom_count: 0,
        updated_at: 0,
      },
      locales: [],
      job: {
        running: false,
        lang: "",
        label: "",
        model: "",
        completed: 0,
        total: 0,
        current_batch: 0,
        total_batches: 0,
        error: String(e),
        updated_at: 0,
      },
      error: String(e),
    };
  }
}

export async function sidecarTranslateI18nStream(
  payload: {
    lang: string;
    catalog?: Record<string, { text: string; one?: string; hint?: string }>;
    model?: string;
    only_missing?: boolean;
    force?: boolean;
    activate?: boolean;
  },
  callbacks: {
    onStart?: (ev: {
      lang: string;
      label: string;
      dir: "ltr" | "rtl";
      model: string;
      missing: number;
      stale: number;
    }) => void;
    onBatch?: (ev: {
      batch: number;
      total_batches: number;
      completed: number;
      total: number;
      entries: Record<string, I18nBundleEntry>;
    }) => void;
    onDone?: (ev: {
      ok: boolean;
      lang: string;
      label: string;
      dir: "ltr" | "rtl";
      model: string;
      translated_now: number;
      skipped_or_failed: number;
      cancelled?: boolean;
      entries: Record<string, I18nBundleEntry>;
      error?: string;
    }) => void;
    onError?: (err: string) => void;
  }
): Promise<void> {
  const res = await sidecarFetch("/i18n/translate", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      ...payload,
      stream: true,
    }),
  });
  if (!res.ok || !res.body) {
    throw new Error(`/i18n/translate returned HTTP ${res.status}`);
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  while (true) {
    const { value, done } = await reader.read();
    if (value) {
      buffer += decoder.decode(value, { stream: !done });
    } else if (done) {
      buffer += decoder.decode();
    }
    const frames = buffer.split("\n\n");
    buffer = frames.pop() ?? "";
    for (const frame of frames) {
      for (const line of frame.split("\n")) {
        if (!line.startsWith("data: ")) continue;
        try {
          const ev = JSON.parse(line.slice(6)) as Record<string, unknown>;
          const phase = String(ev.phase || "");
          if (phase === "start") {
            callbacks.onStart?.(
              ev as unknown as {
                lang: string;
                label: string;
                dir: "ltr" | "rtl";
                model: string;
                missing: number;
                stale: number;
              }
            );
          } else if (phase === "batch") {
            callbacks.onBatch?.(
              ev as unknown as {
                batch: number;
                total_batches: number;
                completed: number;
                total: number;
                entries: Record<string, I18nBundleEntry>;
              }
            );
          } else if (phase === "done") {
            callbacks.onDone?.(
              ev as unknown as {
                ok: boolean;
                lang: string;
                label: string;
                dir: "ltr" | "rtl";
                model: string;
                translated_now: number;
                skipped_or_failed: number;
                cancelled?: boolean;
                entries: Record<string, I18nBundleEntry>;
                error?: string;
              }
            );
          } else if (phase === "error") {
            callbacks.onError?.(String(ev.error || "translation failed"));
          }
        } catch {
          // Ignore malformed SSE chunks
        }
      }
    }
    if (done) break;
  }
}

export async function sidecarCancelI18nTranslate(
  lang?: string
): Promise<{ ok: boolean; cancelled?: string[] }> {
  try {
    const res = await sidecarFetch("/i18n/cancel", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(lang ? { lang } : {}),
    });
    return await res.json();
  } catch {
    return { ok: false };
  }
}

export async function sidecarOverrideI18n(payload: {
  lang: string;
  key: string;
  text?: string;
  one?: string;
  reset?: boolean;
  catalog?: Record<string, { text: string; one?: string; hint?: string }>;
}): Promise<{ ok: boolean; error?: string; entry?: I18nBundleEntry }> {
  try {
    const res = await sidecarFetch("/i18n/override", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarExportI18n(lang: string): Promise<{
  ok: boolean;
  pack?: Record<string, unknown>;
  error?: string;
}> {
  try {
    const res = await sidecarFetch(`/i18n/export?lang=${encodeURIComponent(lang)}`);
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarImportI18n(
  pack: Record<string, unknown>,
  activate = true
): Promise<{
  ok: boolean;
  lang?: string;
  label?: string;
  dir?: "ltr" | "rtl";
  imported?: number;
  entries?: Record<string, I18nBundleEntry>;
  error?: string;
}> {
  try {
    const res = await sidecarFetch("/i18n/import", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ pack, activate }),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarFetchDrivesStatus(
  googleSessionId = "",
  onedriveSessionId = ""
): Promise<DrivesStatusResponse | null> {
  try {
    const params = new URLSearchParams();
    if (googleSessionId) params.set("google_session_id", googleSessionId);
    if (onedriveSessionId) params.set("onedrive_session_id", onedriveSessionId);
    const qs = params.toString();
    const res = await sidecarFetch(`/drives/status${qs ? `?${qs}` : ""}`);
    if (!res.ok) return null;
    return await res.json();
  } catch {
    return null;
  }
}

export async function sidecarFetchDrivesList(payload: {
  folder_key?: string;
  provider?: DriveProviderFilter;
  file_type?: DriveFileTypeFilter;
  owner?: string;
  query?: string;
  limit?: number;
}): Promise<DriveListResponse | null> {
  try {
    const res = await sidecarFetch("/drives/list", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (!res.ok) return null;
    return await res.json();
  } catch {
    return null;
  }
}

export async function sidecarFetchDriveCreateTargets(): Promise<DriveCreateTarget[]> {
  try {
    const res = await sidecarFetch("/drives/create_targets");
    if (!res.ok) return [];
    const data = await res.json();
    return Array.isArray(data.targets) ? data.targets : [];
  } catch {
    return [];
  }
}

export async function sidecarSyncDrives(payload?: {
  providers?: string[];
  full_resync?: boolean;
  blocking?: boolean;
}): Promise<{ ok: boolean; error?: string; status?: DrivesStatusResponse }> {
  try {
    const res = await sidecarFetch(
      "/drives/sync",
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload ?? {}),
      },
      60000
    );
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarConnectGoogleDrive(payload?: {
  client_id?: string;
  client_secret?: string;
  client_secret_json?: string;
  login_hint?: string;
  hd?: string;
}): Promise<{
  ok: boolean;
  session_id?: string;
  auth_url?: string;
  redirect_uri?: string;
  error?: string;
}> {
  try {
    const res = await sidecarFetch("/drives/google/connect", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload ?? {}),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarSaveOneDriveConfig(payload: {
  client_id: string;
  tenant_id?: string;
  client_secret?: string;
}): Promise<{ ok: boolean; error?: string }> {
  try {
    const res = await sidecarFetch("/drives/onedrive/config", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarStartOneDriveConnect(payload?: {
  client_id?: string;
  tenant_id?: string;
  client_secret?: string;
  login_hint?: string;
}): Promise<{
  ok: boolean;
  session_id?: string;
  auth_url?: string;
  redirect_uri?: string;
  error?: string;
}> {
  try {
    const res = await sidecarFetch("/drives/onedrive/start", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload ?? {}),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarDisconnectDrive(
  provider: "gdrive" | "onedrive",
  purgeIndex = true,
  clearClientConfig = false
): Promise<{ ok: boolean; error?: string }> {
  try {
    const res = await sidecarFetch("/drives/disconnect", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        provider,
        purge_index: purgeIndex,
        clear_client_config: clearClientConfig,
      }),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarFetchTelemetrySummary(): Promise<TelemetrySummaryResponse | null> {
  try {
    const res = await sidecarFetch("/telemetry/summary");
    if (!res.ok) return null;
    return (await res.json()) as TelemetrySummaryResponse;
  } catch {
    return null;
  }
}

export async function sidecarSetTelemetryConfig(payload: {
  hosted_sync_enabled: boolean;
  hosted_endpoint: string;
}): Promise<{ ok: boolean; instance?: TelemetryInstanceMeta; error?: string }> {
  try {
    const res = await sidecarFetch("/telemetry/config", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarUpdateAppPreferences(payload: {
  auto_check_updates?: boolean;
  auto_download_updates?: boolean;
  ui_theme?: string;
  ui_layout?: string;
}): Promise<{
  ok: boolean;
  auto_check_updates?: boolean;
  auto_download_updates?: boolean;
  ui_theme?: string;
  ui_layout?: string;
  error?: string;
}> {
  try {
    const res = await sidecarFetch("/settings/app-prefs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarSyncTelemetry(limit = 200): Promise<TelemetrySyncResponse> {
  try {
    const res = await sidecarFetch("/telemetry/sync", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ limit }),
    });
    return (await res.json()) as TelemetrySyncResponse;
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarRecordTelemetryEvent(payload: {
  subsystem: string;
  event_name: string;
  ok?: boolean;
  duration_ms?: number | null;
  error_code?: string;
  metrics?: Record<string, unknown>;
}): Promise<{ ok: boolean; error?: string }> {
  try {
    const res = await sidecarFetch(
      "/telemetry/event",
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      },
      3000
    );
    if (!res.ok) return { ok: false, error: `HTTP ${res.status}` };
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarFetchTelemetryBugContext(
  windowMinutes = 30,
  limit = 40
): Promise<TelemetryBugContextResponse | null> {
  try {
    const qs = new URLSearchParams({
      window_minutes: String(windowMinutes),
      limit: String(limit),
    });
    const res = await sidecarFetch(`/telemetry/bug-context?${qs.toString()}`, undefined, 6000);
    if (!res.ok) return null;
    return (await res.json()) as TelemetryBugContextResponse;
  } catch {
    return null;
  }
}

export async function openExternalMailtoViaTauri(
  uri: string
): Promise<{ available: boolean; ok: boolean; error?: string }> {
  const hasTauri =
    typeof window !== "undefined" &&
    "__TAURI_INTERNALS__" in (window as unknown as Record<string, unknown>);
  if (!hasTauri) {
    return { available: false, ok: false };
  }
  try {
    await invoke("open_external_mailto", { uri });
    return { available: true, ok: true };
  } catch (e) {
    return { available: true, ok: false, error: String(e) };
  }
}

export async function sidecarSuggestContacts(
  query: string,
  opts?: {
    limit?: number;
    includeSuggested?: boolean;
    accountId?: string;
    signal?: AbortSignal;
  }
): Promise<ContactSuggestion[]> {
  try {
    const params = new URLSearchParams();
    params.set("q", query);
    params.set("limit", String(opts?.limit ?? 8));
    params.set("include_suggested", opts?.includeSuggested === false ? "0" : "1");
    if (opts?.accountId) params.set("account_id", opts.accountId);
    const res = await sidecarFetch(
      `/mail/contacts/suggest?${params.toString()}`,
      { signal: opts?.signal },
      2500
    );
    if (!res.ok) return [];
    const data = (await res.json()) as {
      ok?: boolean;
      contacts?: ContactSuggestion[];
    };
    return Array.isArray(data.contacts) ? data.contacts : [];
  } catch {
    return [];
  }
}

export async function sidecarListContacts(opts?: {
  q?: string;
  status?: "active" | "suggested" | "hidden" | "all";
  pinned?: boolean;
  limit?: number;
  offset?: number;
}): Promise<{
  ok: boolean;
  contacts: MailContact[];
  total: number;
  counts: { active: number; pinned: number; suggested: number; hidden: number };
}> {
  try {
    const params = new URLSearchParams();
    if (opts?.q) params.set("q", opts.q);
    if (opts?.status) params.set("status", opts.status);
    if (opts?.pinned) params.set("pinned", "1");
    if (opts?.limit !== undefined) params.set("limit", String(opts.limit));
    if (opts?.offset !== undefined) params.set("offset", String(opts.offset));
    const qs = params.toString();
    const res = await sidecarFetch(`/mail/contacts${qs ? `?${qs}` : ""}`);
    if (!res.ok) {
      return {
        ok: false,
        contacts: [],
        total: 0,
        counts: { active: 0, pinned: 0, suggested: 0, hidden: 0 },
      };
    }
    const data = (await res.json()) as {
      ok?: boolean;
      contacts?: MailContact[];
      total?: number;
      counts?: { active: number; pinned: number; suggested: number; hidden: number };
    };
    return {
      ok: Boolean(data.ok ?? true),
      contacts: Array.isArray(data.contacts) ? data.contacts : [],
      total: Number(data.total ?? 0),
      counts: data.counts ?? { active: 0, pinned: 0, suggested: 0, hidden: 0 },
    };
  } catch {
    return {
      ok: false,
      contacts: [],
      total: 0,
      counts: { active: 0, pinned: 0, suggested: 0, hidden: 0 },
    };
  }
}

export async function sidecarSaveContact(payload: Record<string, unknown>): Promise<{
  ok: boolean;
  contact?: MailContact;
  error?: string;
}> {
  try {
    const res = await sidecarFetch("/mail/contacts", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarDeleteContact(
  contactId: string,
  mode: "hide" | "delete" = "hide"
): Promise<{ ok: boolean; mode?: string; error?: string }> {
  try {
    const res = await sidecarFetch("/mail/contacts/delete", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ contact_id: contactId, mode }),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarMergeContacts(
  targetId: string,
  sourceIds: string[]
): Promise<{ ok: boolean; contact?: MailContact; merged_count?: number; error?: string }> {
  try {
    const res = await sidecarFetch("/mail/contacts/merge", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ target_id: targetId, source_ids: sourceIds }),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarGetContactsCleanup(): Promise<ContactsCleanupReport | null> {
  try {
    const res = await sidecarFetch("/mail/contacts/cleanup");
    if (!res.ok) return null;
    return (await res.json()) as ContactsCleanupReport;
  } catch {
    return null;
  }
}

export async function sidecarApplyContactsCleanup(
  actions: Array<Record<string, unknown>>
): Promise<{ ok: boolean; applied?: number; error?: string }> {
  try {
    const res = await sidecarFetch("/mail/contacts/cleanup/apply", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ actions }),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarBackfillContacts(force = true): Promise<{
  ok: boolean;
  scanned_messages?: number;
  created_or_updated?: number;
  brain_projected?: number;
  error?: string;
}> {
  try {
    const res = await sidecarFetch("/mail/contacts/backfill", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ force }),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarImportContacts(
  content: string,
  format?: "vcard" | "csv"
): Promise<{
  ok: boolean;
  imported?: number;
  updated?: number;
  merged?: number;
  skipped?: number;
  error?: string;
}> {
  try {
    const res = await sidecarFetch("/mail/contacts/import", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ content, format }),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarExportContacts(
  format: "vcard" | "csv" = "vcard",
  contactIds?: string[]
): Promise<{
  ok: boolean;
  format?: string;
  filename?: string;
  content?: string;
  error?: string;
}> {
  try {
    const params = new URLSearchParams({ format });
    if (contactIds && contactIds.length > 0) {
      params.set("ids", contactIds.join(","));
    }
    const res = await sidecarFetch(`/mail/contacts/export?${params.toString()}`);
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarImportGoogleContacts(): Promise<{
  ok: boolean;
  imported?: number;
  updated?: number;
  merged?: number;
  skipped?: number;
  needs_scope?: boolean;
  needs_oauth_setup?: boolean;
  required_scope?: string;
  suggested_scopes?: string[];
  error?: string;
}> {
  try {
    const res = await sidecarFetch("/mail/contacts/import/google", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

// ── Native Audio Capture & Whisper Voice Notes APIs ──────────────────────

export async function apiAudioCheckCapabilities(): Promise<AudioCapabilities> {
  try {
    return await invoke<AudioCapabilities>("audio_check_capabilities");
  } catch {
    return {
      mic_available: false,
      mic_device_name: "Unavailable",
      system_audio_supported: false,
      system_audio_mode: "unavailable",
      system_audio_note: "Native audio capture requires desktop shell.",
    };
  }
}

export async function apiAudioStartCapture(
  sessionId: string,
  mode: AudioRecordingMode
): Promise<AudioCaptureStartResult> {
  return await invoke<AudioCaptureStartResult>("audio_start_capture", {
    sessionId,
    mode,
  });
}

export async function apiAudioPauseCapture(): Promise<void> {
  await invoke<void>("audio_pause_capture");
}

export async function apiAudioResumeCapture(): Promise<void> {
  await invoke<void>("audio_resume_capture");
}

export async function apiAudioStopCapture(): Promise<void> {
  try {
    await invoke<void>("audio_stop_capture");
  } catch {
    // Best-effort native stop
  }
}

export async function sidecarAudioStatus(): Promise<AudioStatusResponse | null> {
  try {
    const res = await sidecarFetch("/audio/status");
    if (!res.ok) return null;
    return await res.json();
  } catch {
    return null;
  }
}

export async function sidecarAudioStartSession(payload: {
  mode: AudioRecordingMode;
  title?: string;
  source_url?: string;
  source_title?: string;
  conversation_id?: string;
  note_id?: string;
  language?: string;
}): Promise<{
  ok: boolean;
  session?: AudioStatusResponse["active_session"];
  note?: NoteDetail | null;
  error?: string;
}> {
  try {
    const res = await sidecarFetch("/audio/session/start", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarAudioPauseSession(
  sessionId: string
): Promise<{ ok: boolean; error?: string }> {
  try {
    const res = await sidecarFetch("/audio/session/pause", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: sessionId }),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarAudioResumeSession(
  sessionId: string
): Promise<{ ok: boolean; error?: string }> {
  try {
    const res = await sidecarFetch("/audio/session/resume", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: sessionId }),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarAudioStopSession(
  sessionId: string,
  summarize = true
): Promise<{
  ok: boolean;
  session?: AudioStatusResponse["active_session"];
  transcript?: NoteDetail["transcript"];
  transcript_text?: string;
  note?: NoteDetail | null;
  error?: string;
}> {
  try {
    const res = await sidecarFetch("/audio/session/stop", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: sessionId, summarize }),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarStreamAudioSession(
  sessionId: string,
  onEvent: (ev: AudioStreamEvent) => void,
  signal?: AbortSignal
): Promise<void> {
  const res = await sidecarFetch(
    `/audio/session/stream?session_id=${encodeURIComponent(sessionId)}`,
    { method: "GET", signal }
  );
  if (!res.ok || !res.body) {
    throw new Error(`/audio/session/stream returned HTTP ${res.status}`);
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  while (true) {
    const { value, done } = await reader.read();
    if (value) {
      buffer += decoder.decode(value, { stream: !done });
    } else if (done) {
      buffer += decoder.decode();
    }
    const frames = buffer.split("\n\n");
    buffer = frames.pop() ?? "";
    for (const frame of frames) {
      for (const line of frame.split("\n")) {
        if (!line.startsWith("data: ")) continue;
        try {
          const ev = JSON.parse(line.slice(6)) as AudioStreamEvent;
          onEvent(ev);
        } catch {
          // Ignore malformed SSE lines
        }
      }
    }
    if (done) break;
  }
}

export async function sidecarSaveNoteV2(payload: {
  note_id?: string;
  slug?: string;
  title?: string;
  mode?: NoteMode;
  kind?: NoteKind;
  tags?: string[];
  blocks?: NoteBlock[];
  schema_version?: number;
  summary?: string;
  action_items?: NoteSummary["action_items"];
  notes_body?: string;
  transcript?: NoteDetail["transcript"];
  source_url?: string;
  source_title?: string;
  conversation_id?: string;
  pinned?: boolean;
  chat_pinned?: boolean;
  private?: boolean;
}): Promise<{ ok: boolean; note?: NoteDetail; error?: string }> {
  try {
    const res = await sidecarFetch("/notes/v2/save", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarParseNoteLink(payload: {
  note_id?: string;
  url: string;
  force_refresh?: boolean;
}): Promise<{ ok: boolean; blocked?: boolean; reused?: boolean; link?: NoteLinkCard; error?: string }> {
  try {
    const res = await sidecarFetch(payload.force_refresh ? "/notes/v2/links/retry" : "/notes/v2/links/parse", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function apiReadNotesDropAsset(path: string): Promise<{
  filename: string;
  mime: string;
  bytes: number;
  data_b64: string;
}> {
  return invoke("read_notes_drop_asset", { path });
}

export async function apiValidateNotesPasteAsset(
  filename: string,
  dataB64: string
): Promise<{
  filename: string;
  mime: string;
  bytes: number;
  data_b64: string;
}> {
  return invoke("validate_notes_paste_asset", { filename, dataB64 });
}

export async function sidecarImportNoteAsset(payload: {
  note_id: string;
  filename: string;
  data_b64: string;
  alt?: string;
  keep_original?: boolean;
}): Promise<{ ok: boolean; asset?: NoteAssetItem; note?: NoteDetail; error?: string }> {
  try {
    const res = await sidecarFetch("/notes/v2/assets/import", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarFetchNoteAssetUrl(
  noteId: string,
  assetId: string,
  thumb = false
): Promise<string> {
  try {
    const qs = new URLSearchParams({
      note_id: noteId,
      asset_id: assetId,
      thumb: thumb ? "1" : "0",
    });
    const res = await sidecarFetch(`/notes/v2/assets/file?${qs.toString()}`);
    if (!res.ok) return "";
    const blob = await res.blob();
    return URL.createObjectURL(blob);
  } catch {
    return "";
  }
}

export async function sidecarRunM0Spike(payload: {
  conversation_id: string;
  categories?: string[];
  wait_ms?: number;
  probe_focused_on_empty?: boolean;
  max_sources?: number;
}): Promise<{
  ok: boolean;
  blocked?: boolean;
  platform?: string;
  platform_gate_passed?: boolean;
  recommended_background_rule?: string;
  markdown?: string;
  error?: string;
}> {
  try {
    const res = await sidecarFetch(
      "/shop/m0_spike",
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      },
      300000
    );
    return await res.json();
  } catch (e) {
    return { ok: false, blocked: true, error: String(e) };
  }
}

export async function sidecarDismissShopSource(
  conversationId: string,
  domain: string
): Promise<{ ok: boolean; dismissed_domains?: string[]; error?: string }> {
  try {
    const res = await sidecarFetch("/shop/dismiss_source", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ conversation_id: conversationId, domain }),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarFetchEvalLogsSummary(params: {
  startDate: string;
  endDate: string;
  tzOffsetMin: number;
  includePreunlock?: boolean;
  maxBytes?: number;
}): Promise<EvalLogsSummaryResponse | null> {
  try {
    const qs = new URLSearchParams({
      start_date: params.startDate,
      end_date: params.endDate,
      tz_offset_min: String(params.tzOffsetMin),
      include_preunlock: params.includePreunlock ? "1" : "0",
    });
    if (params.maxBytes) {
      qs.set("max_bytes", String(params.maxBytes));
    }
    const res = await sidecarFetch(`/evals/logs/summary?${qs.toString()}`, undefined, 6000);
    if (!res.ok) return null;
    return (await res.json()) as EvalLogsSummaryResponse;
  } catch {
    return null;
  }
}

export async function sidecarExportEvalLogs(payload: {
  start_date: string;
  end_date: string;
  tz_offset_min: number;
  include_preunlock?: boolean;
  scrub_pii?: boolean;
  include_context?: boolean;
  max_bytes?: number;
  format?: "jsonl" | "json";
}): Promise<EvalLogsExportResponse | null> {
  try {
    const res = await sidecarFetch(
      "/evals/logs/export",
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      },
      12000
    );
    return (await res.json()) as EvalLogsExportResponse;
  } catch {
    return null;
  }
}

export async function sidecarClearEvalLogs(payload: {
  scope?: "active" | "profile" | "preunlock" | "both";
  start_date?: string;
  end_date?: string;
  tz_offset_min?: number;
}): Promise<{ ok: boolean; deleted?: number; error?: string }> {
  try {
    const res = await sidecarFetch("/evals/logs/clear", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarSetEvalLogsConfig(payload: {
  enabled?: boolean;
  retention_days?: number;
}): Promise<EvalLogsConfigResponse & { error?: string }> {
  try {
    const res = await sidecarFetch("/evals/logs/config", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, enabled: true, retention_days: 30, max_db_bytes: 104857600, error: String(e) };
  }
}

export async function apiClipActiveTabArticle(
  tabId: string
): Promise<{
  ok: boolean;
  is_active_tab?: boolean;
  tab_id?: string;
  url?: string;
  title?: string;
  selection_text?: string;
  article_text?: string;
  blocked_reason?: string;
  error?: string;
}> {
  try {
    return await invoke("clip_active_tab_article", { tabId, userAction: true });
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarCaptureToNote(payload: {
  origin: "chat" | "tab" | "selection";
  note_id?: string;
  title?: string;
  kind?: string;
  tags?: string[];
  source_url?: string;
  source_title?: string;
  quote?: string;
  article_text?: string;
  selection_text?: string;
  tab_id?: string;
  is_active_tab?: boolean;
  blocked_reason?: string;
  user_action?: boolean;
}): Promise<{
  ok: boolean;
  blocked?: boolean;
  blocked_reason?: string;
  note?: NoteDetail;
  capture?: NoteCaptureItem;
  error?: string;
}> {
  try {
    const res = await sidecarFetch("/notes/v2/capture", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        ...payload,
        user_action: payload.user_action ?? true,
      }),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarSearchNotesV2(params: {
  query?: string;
  types?: string[];
  mode?: string;
  kind?: string;
  tag?: string;
  pinned?: boolean;
  sort?: "relevance" | "recent";
  limit?: number;
  offset?: number;
}): Promise<NoteSearchResponse> {
  try {
    const qs = new URLSearchParams();
    if (params.query) qs.set("q", params.query);
    if (params.types?.length) qs.set("types", params.types.join(","));
    if (params.mode) qs.set("mode", params.mode);
    if (params.kind) qs.set("kind", params.kind);
    if (params.tag) qs.set("tag", params.tag);
    if (params.pinned) qs.set("pinned", "1");
    if (params.sort) qs.set("sort", params.sort);
    qs.set("limit", String(params.limit ?? 50));
    qs.set("offset", String(params.offset ?? 0));
    const res = await sidecarFetch(`/notes/v2/search?${qs.toString()}`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return (await res.json()) as NoteSearchResponse;
  } catch {
    return {
      notes: [],
      hits: [],
      total: 0,
      counts: { all: 0, meeting: 0, thought: 0, manual: 0, pinned: 0 },
      type_counts: {},
      locked: false,
    };
  }
}

export async function sidecarBulkNotesAction(payload: {
  note_ids: string[];
  action: "pin" | "unpin" | "add_tag" | "remove_tag" | "set_kind" | "soft_delete";
  value?: string;
}): Promise<{
  ok: boolean;
  action?: string;
  affected_ids?: string[];
  undo_expires_at?: number;
  notes?: NoteDetail[];
  error?: string;
}> {
  try {
    const res = await sidecarFetch("/notes/v2/bulk", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarUndoDeleteNotes(noteIds: string[]): Promise<{
  ok: boolean;
  restored_ids?: string[];
  notes?: NoteDetail[];
  error?: string;
}> {
  try {
    const res = await sidecarFetch("/notes/v2/undo-delete", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ note_ids: noteIds }),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarPreviewNoteAssist(payload: {
  action: string;
  note_id?: string;
  prompt?: string;
  model_id?: string;
  use_cloud?: boolean;
  style?: string;
  target_lang?: string;
}): Promise<NoteAssistPreview> {
  try {
    const res = await sidecarFetch("/notes/v2/assist/preview", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    return await res.json();
  } catch (e) {
    return {
      ok: false,
      action: payload.action,
      note_id: payload.note_id || "",
      model: "local:extractive",
      is_cloud: false,
      requires_cloud_confirm: false,
      outgoing_text: "",
      outgoing_hash: "",
      char_count: 0,
      sources: [],
      error: String(e),
    };
  }
}

export async function sidecarRunNoteAssist(payload: {
  action: string;
  note_id?: string;
  prompt?: string;
  model_id?: string;
  use_cloud?: boolean;
  cloud_confirmed?: boolean;
  cloud_text_hash?: string;
  style?: string;
  target_lang?: string;
  insert_block?: boolean;
}): Promise<NoteAssistResult> {
  try {
    const res = await sidecarFetch("/notes/v2/assist/run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarDecideNoteAssistBlock(payload: {
  note_id: string;
  block_id: string;
  decision: "keep" | "discard" | "undo";
}): Promise<NoteAssistResult> {
  try {
    const res = await sidecarFetch("/notes/v2/assist/decide", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarAskNotes(payload: {
  query: string;
  note_id?: string;
  scope?: "note" | "all";
  model_id?: string;
  use_cloud?: boolean;
  cloud_confirmed?: boolean;
  cloud_text_hash?: string;
}): Promise<NoteAssistResult> {
  try {
    const res = await sidecarFetch("/notes/v2/ask", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarGetNoteDetailV2(
  noteIdOrSlug: string
): Promise<{ ok: boolean; note?: NoteDetail; error?: string }> {
  try {
    const qs = new URLSearchParams({ id: noteIdOrSlug });
    const res = await sidecarFetch(`/notes/v2/detail?${qs.toString()}`);
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarFetchNoteVersions(
  noteIdOrSlug: string
): Promise<{ ok: boolean; versions: NoteVersionItem[]; error?: string }> {
  try {
    const qs = new URLSearchParams({ id: noteIdOrSlug });
    const res = await sidecarFetch(`/notes/v2/versions?${qs.toString()}`);
    if (!res.ok) return { ok: false, versions: [] };
    return await res.json();
  } catch (e) {
    return { ok: false, versions: [], error: String(e) };
  }
}

export async function sidecarRestoreNoteVersion(
  noteId: string,
  versionId: string
): Promise<{ ok: boolean; note?: NoteDetail; error?: string }> {
  try {
    const res = await sidecarFetch("/notes/v2/versions/restore", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ note_id: noteId, version_id: versionId }),
    });
    return await res.json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarExportNoteV2(params: {
  note_id: string;
  fmt?: "md" | "zip";
  include_frontmatter?: boolean;
  confirmed_private?: boolean;
}): Promise<NoteExportResult> {
  try {
    const res = await sidecarFetch(
      "/notes/v2/export",
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          note_id: params.note_id,
          fmt: params.fmt ?? "md",
          include_frontmatter: params.include_frontmatter ?? true,
          confirmed_private: params.confirmed_private ?? false,
        }),
      },
      25000
    );
    const data = (await res.json()) as NoteExportResult;
    return {
      ...data,
      ok: Boolean(res.ok && data.ok),
      status: res.status,
    };
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

export async function sidecarFetchNoteConnections(
  noteIdOrSlug: string
): Promise<{
  ok: boolean;
  backlinks: Array<{ note_id: string; slug: string; title: string; anchor: string; kind: string }>;
  related: Array<{ note_id: string; slug: string; title: string; kind: string; score: number }>;
  /** v0.48: "private" or "sensitive" when connections are switched off for this note. */
  related_suppressed?: string;
  error?: string;
}> {
  try {
    const qs = new URLSearchParams({ id: noteIdOrSlug });
    const res = await sidecarFetch(`/notes/v2/connections?${qs.toString()}`);
    if (!res.ok) return { ok: false, backlinks: [], related: [] };
    return await res.json();
  } catch (e) {
    return { ok: false, backlinks: [], related: [], error: String(e) };
  }
}

export async function apiListNotifications(
  cursor?: string | null,
  limit = 50,
  filter: "all" | "unread" = "all"
): Promise<NotificationListResponse> {
  try {
    return await invoke<NotificationListResponse>("notifications_list", {
      cursor: cursor ?? null,
      limit,
      filter,
    });
  } catch {
    return { items: [], next_cursor: null, has_more: false, unread_count: 0 };
  }
}

export async function apiGetNotificationUnreadCount(): Promise<number> {
  try {
    return await invoke<number>("notifications_unread_count");
  } catch {
    return 0;
  }
}

export async function apiMarkNotificationsRead(
  opts: { ids?: string[]; all?: boolean }
): Promise<number> {
  try {
    return await invoke<number>("notifications_mark_read", {
      ids: opts.ids ?? null,
      all: Boolean(opts.all),
    });
  } catch {
    return 0;
  }
}

export async function apiDismissNotification(id: string): Promise<number> {
  try {
    return await invoke<number>("notifications_dismiss", { id });
  } catch {
    return 0;
  }
}

export async function apiRemoveNotification(id: string): Promise<number> {
  try {
    return await invoke<number>("notifications_remove", { id });
  } catch {
    return 0;
  }
}

export async function apiRestoreNotification(
  id: string
): Promise<{ item: NotificationItem | null; unreadCount: number }> {
  try {
    const [item, unreadCount] = await invoke<[NotificationItem | null, number]>(
      "notifications_restore",
      { id }
    );
    return { item, unreadCount };
  } catch {
    return { item: null, unreadCount: 0 };
  }
}

export async function apiClearAllNotifications(): Promise<number> {
  try {
    return await invoke<number>("notifications_clear_all");
  } catch {
    return 0;
  }
}

export async function apiActivateNotification(
  id: string
): Promise<NotificationActivateResult | null> {
  try {
    return await invoke<NotificationActivateResult>("notifications_activate", { id });
  } catch {
    return null;
  }
}

export async function apiSetNotificationsActiveProfile(
  profileId: string | null
): Promise<number> {
  try {
    return await invoke<number>("notifications_set_active_profile", {
      profileId: profileId ?? null,
    });
  } catch {
    return 0;
  }
}

export async function apiPurgeProfileNotifications(
  profileId: string
): Promise<number> {
  try {
    return await invoke<number>("notifications_purge_profile", { profileId });
  } catch {
    return 0;
  }
}

export async function apiIngestInternalNotification(
  kind: "mail" | "system",
  payload: {
    source_id?: string;
    conversation_id?: string | null;
    tab_id?: string | null;
    page_url?: string;
    profile_id?: string | null;
    title: string;
    body?: string;
    tag?: string;
    require_interaction?: boolean;
    silent?: boolean;
  }
): Promise<unknown> {
  try {
    return await invoke("notifications_ingest_internal", { kind, payload });
  } catch {
    return null;
  }
}

export async function apiGetSiteNotificationPermission(
  origin: string
): Promise<SitePermissionState> {
  try {
    const res = await invoke<string>("site_permission_get", {
      origin,
      kind: "notifications",
    });
    return res === "allow" || res === "block" ? res : "ask";
  } catch {
    return "ask";
  }
}

export async function apiSetSiteNotificationPermission(
  origin: string,
  stateVal: SitePermissionState
): Promise<SitePermissionItem | null> {
  try {
    return await invoke<SitePermissionItem>("site_permission_set", {
      origin,
      kind: "notifications",
      state: stateVal,
    });
  } catch {
    return null;
  }
}

export async function apiRemoveSiteNotificationPermission(
  origin: string
): Promise<boolean> {
  try {
    return await invoke<boolean>("site_permission_remove", {
      origin,
      kind: "notifications",
    });
  } catch {
    return false;
  }
}

export async function apiListSiteNotificationPermissions(): Promise<SitePermissionItem[]> {
  try {
    return await invoke<SitePermissionItem[]>("site_permission_list", {
      kind: "notifications",
    });
  } catch {
    return [];
  }
}

export async function apiGetNotificationSettings(): Promise<NotificationSettings | null> {
  try {
    return await invoke<NotificationSettings>("notifications_settings_get");
  } catch {
    return null;
  }
}

export async function apiSetNotificationSettings(
  settings: NotificationSettings
): Promise<NotificationSettings | null> {
  try {
    return await invoke<NotificationSettings>("notifications_settings_set", { settings });
  } catch {
    return null;
  }
}

export async function apiSetNotificationsFeatureEnabled(enabled: boolean): Promise<void> {
  try {
    await invoke("notifications_set_feature_enabled", { enabled });
  } catch {
    // Non-fatal in test/headless builds without Tauri IPC.
  }
}

export async function apiResolveNotificationPermissionRequest(
  requestId: string,
  decision: "allow" | "block" | "not_now"
): Promise<void> {
  try {
    await invoke("notifications_resolve_permission_request", {
      requestId,
      decision,
    });
  } catch {
    // Non-fatal.
  }
}

export async function apiRespondTabMediaPermission(
  requestId: string,
  decision: "allow" | "block"
): Promise<boolean> {
  try {
    await invoke("respond_tab_media_permission", { requestId, decision });
    return true;
  } catch {
    return false;
  }
}

export async function apiLockApp(reason: LockReason = "manual"): Promise<boolean> {
  try {
    const res = await invoke<boolean>("lock_app", { reason });
    return Boolean(res);
  } catch {
    return false;
  }
}

export async function apiLockMonitorConfigGet(): Promise<LockMonitorConfig | null> {
  try {
    return await invoke<LockMonitorConfig>("lock_monitor_config_get");
  } catch {
    return null;
  }
}

export async function apiLockMonitorConfigSet(
  config: LockMonitorConfig
): Promise<LockMonitorConfig | null> {
  try {
    return await invoke<LockMonitorConfig>("lock_monitor_config_set", { config });
  } catch {
    return null;
  }
}

export async function apiLockMonitorSetRecording(active: boolean): Promise<void> {
  try {
    await invoke("lock_monitor_set_recording", { active });
  } catch {
    // Ignore when native Tauri runtime is absent
  }
}

export async function apiLockMonitorSetLocked(locked: boolean): Promise<void> {
  try {
    await invoke("lock_monitor_set_locked", { locked });
  } catch {
    // Ignore when native Tauri runtime is absent
  }
}

export async function apiLockMonitorStayUnlocked(): Promise<void> {
  try {
    await invoke("lock_monitor_stay_unlocked");
  } catch {
    // Ignore when native Tauri runtime is absent
  }
}

export async function apiLockMonitorAckFlush(token: string): Promise<boolean> {
  try {
    return Boolean(await invoke<boolean>("lock_monitor_ack_flush", { token }));
  } catch {
    return false;
  }
}


// ---------- v0.42 Onboarding Refresh (sidecar routes in sidecar/satz_onboarding.py, NOTES_v0.42.md) ----------

async function onboardingJson<T>(path: string, init?: RequestInit): Promise<T | null> {
  try {
    const res = await sidecarFetch(path, init);
    const body = (await res.json().catch(() => null)) as T | null;
    return body;
  } catch {
    return null;
  }
}

function onboardingPost(body: unknown): RequestInit {
  return {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body ?? {}),
  };
}

/** `GET /profile/onboarding`; `available: false` while locked or in a guest session. */
export async function sidecarGetProfileOnboarding(): Promise<import("./types").ProfileOnboardingResponse> {
  const data = await onboardingJson<import("./types").ProfileOnboardingResponse>("/profile/onboarding", { method: "GET" });
  if (!data) return { ok: false, available: false, onboarding: null, reason: "offline" };
  return { ...data, onboarding: data.onboarding ?? null, available: Boolean(data.available) };
}

/** `POST /profile/onboarding` (ids only, never names or PINs). */
export async function sidecarPostProfileOnboarding(patch: {
  completed?: string[];
  skipped?: string[];
  checklist?: Record<string, "done" | "dismissed" | null>;
  tour?: "offered" | "done" | "dismissed";
  version?: number;
  finished?: boolean;
  reset?: boolean;
  legacy_tour_done?: boolean;
}): Promise<{ ok: boolean; onboarding?: import("./types").ProfileOnboardingRecord | null; error?: string }> {
  const data = await onboardingJson<{ ok?: boolean; onboarding?: import("./types").ProfileOnboardingRecord; error?: string }>(
    "/profile/onboarding",
    onboardingPost(patch)
  );
  return { ok: Boolean(data?.ok), onboarding: data?.onboarding ?? null, error: data?.error };
}

export async function sidecarBookmarkImportSources(): Promise<import("./types").BookmarkImportSource[]> {
  const data = await onboardingJson<{ sources?: import("./types").BookmarkImportSource[] }>("/bookmarks/import/sources", { method: "GET" });
  return Array.isArray(data?.sources) ? data!.sources! : [];
}

export async function sidecarBookmarkImportParse(
  req: { source_id: string } | { path: string; kind?: string; browser_label?: string }
): Promise<import("./types").BookmarkImportParseResult> {
  const data = await onboardingJson<import("./types").BookmarkImportParseResult>("/bookmarks/import/parse", onboardingPost(req));
  return data ?? { ok: false, error: "unavailable" };
}

export async function sidecarPasswordImportGuides(): Promise<import("./types").PasswordImportGuide[]> {
  const data = await onboardingJson<{ guides?: import("./types").PasswordImportGuide[] }>("/passwords/import/guide", { method: "GET" });
  return Array.isArray(data?.guides) ? data!.guides! : [];
}

export async function sidecarOnboardingTopics(): Promise<import("./types").OnboardingTopic[]> {
  const data = await onboardingJson<{ topics?: import("./types").OnboardingTopic[] }>("/onboarding/topics", { method: "GET" });
  return Array.isArray(data?.topics) ? data!.topics! : [];
}

export async function sidecarOnboardingInterests(payload: {
  topic_ids: string[];
  labels?: Record<string, string>;
  custom?: string[];
}): Promise<{ ok: boolean; count?: number; error?: string }> {
  const data = await onboardingJson<{ ok?: boolean; count?: number; error?: string }>("/onboarding/interests", onboardingPost(payload));
  return { ok: Boolean(data?.ok), count: data?.count, error: data?.error };
}

/** Counts-only onboarding telemetry (`POST /onboarding/event`, closed allowlists; v1.md §2.7). */
export async function sidecarOnboardingEvent(ev: {
  event: string;
  step?: string;
  ms?: number;
  kind?: string;
  ok?: boolean;
  item?: string;
  state?: string;
  stop?: string;
}): Promise<void> {
  await onboardingJson("/onboarding/event", onboardingPost(ev));
}

/** v0.42 D4: turn this guest session's ephemeral conversations into saved ones (Rust, one statement). */
export async function apiKeepEphemeralConversations(): Promise<number> {
  try {
    const n = await invoke<number>("keep_ephemeral_conversations");
    return Number(n ?? 0);
  } catch {
    return 0;
  }
}
