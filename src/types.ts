export type ConversationOrigin =
  | "chat"
  | "direct"
  | "mail"
  | "news"
  | "drives"
  | "notes"
  | "settings"
  | "news_settings"
  | "news_perspectives";
export type ConversationStatus = "active" | "archived";
export type TabKind = "site" | "mail" | "compose";
export type NewsLane = "stories" | "tracked";
export type SettingsLane =
  | "profiles"
  | "passwords"
  | "notifications"
  | "models"
  | "google_mail"
  | "providers"
  | "translation"
  | "sources";

export interface LoginEntryMetadata {
  id: string;
  title: string;
  origins: string[];
  username: string;
  notes: string;
  created_at: number;
  updated_at: number;
  last_used_at: number;
  times_used: number;
  has_password: boolean;
  history_count: number;
  history_timestamps: number[];
  needs_review?: boolean;
  match_tier?: "primary" | "related";
}

export interface PendingLoginItem {
  pending_id: string;
  tab_id?: string;
  origin: string;
  host: string;
  title: string;
  username: string;
  mode: "save" | "update" | "update_or_save";
  source: "capture" | "generated";
  matching_login_id: string;
  existing_candidates: LoginEntryMetadata[];
  created_at: number;
  expires_at: number;
  locked: boolean;
}

export interface PasswordMatchResult {
  ok: boolean;
  unlocked: boolean;
  url: string;
  origin: string;
  host: string;
  etld_plus_1: string | null;
  never_saved: boolean;
  primary: LoginEntryMetadata[];
  related: LoginEntryMetadata[];
  legacy_available?: boolean;
}

export interface GeneratedPasswordResult {
  ok: boolean;
  password: string;
  mode: "random" | "passphrase";
  length: number;
  score: number;
  label: "weak" | "fair" | "good" | "strong" | "excellent";
  entropy_bits: number;
  word_count?: number;
}

export interface PasswordImportPreview {
  ok: boolean;
  preview_id: string;
  format: string;
  source_filename: string;
  has_source_file: boolean;
  counts: {
    total: number;
    new: number;
    conflicts: number;
    duplicates: number;
    skipped: number;
  };
  rows: Array<{
    index: number;
    title: string;
    origins: string[];
    username: string;
    status: "new" | "conflict" | "duplicate";
  }>;
}

export interface Conversation {
  id: string;
  title: string;
  status: ConversationStatus;
  pinned: boolean;
  origin: ConversationOrigin;
  created_at: string;
  last_active_at: string;
  source_count?: number;
  summary?: string | null;
  primary_url?: string | null;
  ephemeral?: boolean;
}

export interface BrowserTab {
  id: string;
  conversation_id: string;
  position: number;
  url: string;
  title: string;
  is_open: boolean;
  suspended?: boolean;
  created_at: string;
  kind?: TabKind;
  last_summary?: string;
}

export interface SourceItem {
  id: string;
  conversation_id: string;
  tab_id: string | null;
  url: string;
  title: string;
  domain: string;
  in_context: boolean;
  added_at: string;
  captured_at: string | null;
  text_chars: number | null;
}

export interface CitationCheckEntry {
  n: number | string;
  sentence_idx: number;
  ok: boolean;
  out_of_range?: boolean;
  missing: string[];
}

export interface BrainCitationItem {
  id: string;
  cite_label: string;
  b_index: number;
  slug: string;
  name: string;
  type: string;
  entity_type?: string;
  summary: string;
  attributes?: Record<string, unknown>;
  aliases?: string[];
  path?: string;
  source_url?: string;
}

export interface SourceStatEntry {
  id: string;
  chars_captured: number;
  chars_sent: number;
  was_cut: boolean;
  capture_mode?: "dom" | "fetch" | "timeout";
  context_tier?: "full" | "excerpt" | "manifest" | "expanded";
}

export interface FindingItem {
  image_url: string;
  title: string;
  price?: string;
  page_url: string;
}

export interface SidecarErrorEntry {
  ts: number;
  scope: string;
  message: string;
}

export interface EmailAttachmentItem {
  filename: string;
  mime: string;
  size: number;
  part_id: string;
  saved_path?: string;
}

export interface MailComposeDraft {
  account_id: string;
  to: string;
  cc: string;
  bcc: string;
  subject: string;
  body: string;
  in_reply_to: string;
  references: string;
  reply_to_message_id: string;
  ai_prompt?: string;
  ai_model?: LocalModelId;
  ai_loading?: boolean;
  ai_draft_id?: string;
  confirm_outbox_id?: string;
  confirm_token?: string;
  confirm_line?: string;
  new_recipients?: string[];
  queued_outbox_id?: string;
  undo_until?: number;
  sent_at?: number;
  sent_to?: string;
  status_msg?: string;
  status_variant?: "info" | "good" | "danger";
}

export interface ChatEmailCard {
  message_id: string;
  source_id: string;
  subject: string;
  from_name: string;
  from_addr: string;
  date: number;
  label: string;
  snippet: string;
  body_text: string;
  quoted_text?: string;
  attachments: EmailAttachmentItem[];
  can_unsubscribe?: boolean;
  unsubscribe_method?: string;
  reason?: "action" | "deadline" | "question" | "change" | "info" | string;
  needs_reply?: boolean;
  due_date?: string;
  ask?: string;
  has_html?: boolean;
  allow_remote_images?: boolean;
  account_id?: string;
}

export interface MailSummaryTopicSentence {
  text: string;
  message_ids: string[];
}

export interface MailSummaryTopic {
  topic_id?: string;
  title: string;
  sentences: MailSummaryTopicSentence[];
  cue: "deadline" | "question" | "change" | "money" | "action" | "info" | string;
  message_ids: string[];
}

export interface MailSummaryHiddenPromo {
  message_id: string;
  subject: string;
  sender?: string;
  from_name?: string;
  from_addr?: string;
  reason: "promotion" | "bulk" | string;
}

export interface MailSummaryPayload {
  window_days?: number;
  date_range?: string;
  window?: {
    days: number;
    start_ts?: number;
    end_ts?: number;
    label: string;
  };
  counts: {
    total_in_window: number;
    candidates?: number;
    candidate_count?: number;
    threads?: number;
    topics?: number;
    hidden_promotions?: number;
    hidden_promotions_count?: number;
    surfaced_emails_count?: number;
    dropped_notices?: number;
    dropped_automated_count?: number;
  };
  topics: MailSummaryTopic[];
  messages: ChatEmailCard[];
  hidden_promotions: MailSummaryHiddenPromo[];
  why_these?: string;
  empty_reason?: string | null;
}

export type ChatResultShape =
  | {
      kind: "mail_messages";
      items: ChatEmailCard[];
      query?: string;
      window_days?: number;
      no_match?: boolean;
      total_available?: number;
    }
  | ({
      kind: "mail_summary";
    } & MailSummaryPayload)
  | {
      kind: "news_stories";
      items: Array<{
        cluster_id?: string;
        article_id?: string;
        source_id: string;
      }>;
      stories?: NewsStoryCluster[];
      query?: string;
      total_available?: number;
    }
  | {
      kind: "page_previews";
      items: CitedSourcePreview[];
    };

export interface ChatImageAttachment {
  id: string;
  name: string;
  mime: string;
  data_url: string;
  width?: number;
  height?: number;
  size?: number;
}

export interface StagedSettingsFile {
  staging_id: string;
  filename: string;
  detected_kind: "google_client_secret" | "env_secrets" | "unknown_text";
  summary: string;
  safe_fields: Record<string, unknown>;
}

export interface SettingsUiCard {
  id: string;
  kind:
    | "profile_create_card"
    | "profile_unlock_card"
    | "device_unlock_card"
    | "profile_photo_card"
    | "shortcuts_card"
    | "google_oauth_connect_card"
    | "vault_secret_input_card"
    | "mail_account_card"
    | "provider_preview_card"
    | "confirm_gate_card"
    | "locale_translate_card"
    | "app_updates_card"
    | "appearance_card"
    | "telemetry_feedback_card"
    | "content_translation_card"
    | "settings_status_card"
    | "news_settings_status_card"
    | "news_topic_suggestions_card"
    | "news_source_suggestions_card"
    | "news_perspectives_preview_card"
    | "news_source_trust_card"
    | "news_add_feed_card"
    | "clarify_card";
  title: string;
  title_key?: string;
  title_vars?: Record<string, string | number>;
  subtitle?: string;
  subtitle_key?: string;
  subtitle_vars?: Record<string, string | number>;
  data: Record<string, unknown>;
  confirm_token?: string;
  resolved?: boolean;
  resolution_note?: string;
  resolution_note_key?: string;
  resolution_note_vars?: Record<string, string | number>;
  error?: string;
}

export interface CitedSourcePreview {
  url: string;
  title: string;
  domain?: string;
  snippet?: string;
  image_url?: string;
  favicon_url?: string;
  trust?: number | null;
}

export interface CloudPrivateDisclosure {
  provider: string;
  host: string;
  source_kinds: string[];
  interest_disclosure?: string;
}

export interface SearchRewriteEntry {
  original: string;
  rewritten: string;
  terms: string[];
  chip_text: string;
}

export interface RoutingSuggestionItem {
  kind: "enable_web" | "enable_mail" | "switch_model";
  query_type?: string;
  model?: string;
  scope?: "cloud" | "web";
  reason?: string;
}

export interface ChatMessage {
  id: string;
  conversation_id: string;
  role: "user" | "assistant" | "system";
  content: string;
  model: string | null;
  source_ids_json: string | null;
  created_at: string;
  citations_ok?: number | null;
  citations_flagged?: number | null;
  citation_check_json?: string | null;
  extras_json?: string | null;
  citation_check?: CitationCheckEntry[];
  cited_sources?: CitedSourcePreview[];
  brain_sources?: BrainCitationItem[];
  proposals?: BrainProposalItem[];
  findings?: FindingItem[];
  email_cards?: ChatEmailCard[];
  result_shape?: ChatResultShape;
  email_draft?: MailComposeDraft;
  answer_meta?: AnswerMeta;
  cloud_private_disclosure?: CloudPrivateDisclosure;
  search_rewrites?: SearchRewriteEntry[];
  /** v0.44: backends that served web_search this turn, e.g. "browser:duckduckgo", "brave", "ddgs". */
  search_backends?: string[];
  routing_suggestions?: RoutingSuggestionItem[];
  tools_used?: string[];
  images?: ChatImageAttachment[];
  staged_files?: StagedSettingsFile[];
  ui_cards?: SettingsUiCard[];
  chat_artifacts?: import("./chat_artifacts/types").ChatArtifact[];
}

export interface AnswerMetaSourceTrust {
  system: number;
  personal: number | null;
  effective: number;
  category: string;
  family: string;
  why: string;
  conflict: boolean;
}

export interface AnswerMetaSource {
  idx: number;
  role: string;
  domain: string;
  url: string;
  title: string;
  snippet?: string;
  image_url?: string;
  trust: AnswerMetaSourceTrust;
}

export interface AnswerMeta {
  pipeline: string;
  question: string;
  scrubbed_query?: string;
  value?: string | null;
  confidence10: number | null;
  band: string;
  band_label: string;
  qtype: string;
  items: Array<[string, number]>;
  candidates?: Array<{ value: string; r: number; top_trust?: number; sources?: string[] }>;
  conflicts?: Array<{ value: string; domain: string; url: string; r?: number }>;
  divergence?: { system_value: string; system_confidence: number; system_band: string } | null;
  steps: string[];
  sources: AnswerMetaSource[];
  passages?: Array<{ domain: string; url: string; title: string; trust: number; text: string }>;
  models_used?: { planner: string; reader: string; analyzer: string };
  writer_fallback?: boolean;
  writer_problems?: string[];
  privacy_disclosure?: string;
  ms?: number;
}

export interface NewsArticleItem {
  article_id: string;
  url: string;
  domain: string;
  family: string;
  title: string;
  title_tr?: string;
  snippet: string;
  snippet_tr?: string;
  body_text: string;
  translated_text?: string | null;
  language: string;
  translation_source_lang?: string;
  translation_target_lang?: string;
  image_url: string;
  author: string;
  published_at: number;
  trust_system: number;
  trust_effective: number;
  category: string;
  conflict: boolean;
  wire_origin?: string | null;
}

export interface NewsFamilyBadge {
  family: string;
  domain: string;
  url: string;
  trust_system: number;
  trust_effective: number;
  category: string;
  conflict: boolean;
  language: string;
}

export interface NewsStoryCluster {
  cluster_id: string;
  headline: string;
  language?: string;
  translated_headline?: string;
  summary_md: string;
  translated_summary_md?: string;
  translation_source_lang?: string;
  translation_target_lang?: string;
  confidence10: number;
  band: string;
  band_label: string;
  independent_families: number;
  collapsed_mirrors: number;
  topic_tags: string[];
  brain_match_reasons: string[];
  outside_usual: boolean;
  story_rank: number;
  updated_at: number;
  is_read: boolean;
  has_conflict: boolean;
  lead_image: string;
  families: NewsFamilyBadge[];
  articles: NewsArticleItem[];
}

export interface NewsFollowedStoryUpdate {
  article_id: string;
  url: string;
  domain: string;
  family: string;
  title: string;
  title_tr?: string | null;
  snippet: string;
  snippet_tr?: string | null;
  body_text?: string;
  translated_text?: string | null;
  translation_source_lang?: string | null;
  translation_target_lang?: string | null;
  language: string;
  image_url: string;
  published_at: number;
  added_at: number;
  trust_system: number;
  trust_effective: number;
  conflict: boolean;
  is_seed: boolean;
  is_new: boolean;
}

export interface NewsFollowedStory {
  story_id: string;
  title: string;
  summary_overview: string;
  summary_model: string;
  keywords: string[];
  seed_cluster_id: string;
  anchor_domain: string;
  lead_image: string;
  confidence10: number;
  band: string;
  band_label: string;
  independent_families: number;
  update_count: number;
  unread_updates: number;
  status: string;
  created_at: number;
  updated_at: number;
  last_synthesized_at: number;
  updates: NewsFollowedStoryUpdate[];
}

export interface NewsPerspectiveFraming {
  label: string;
  sources: Array<{
    url: string;
    domain: string;
    family: string;
    title: string;
    snippet: string;
    category: string;
    why: string;
    trust_system: number;
    trust_effective: number;
    conflict: boolean;
  }>;
  claims: string[];
}

export interface NewsPerspectiveMatrix {
  ok: boolean;
  cluster_id: string;
  headline: string;
  agreed: string[];
  framings: NewsPerspectiveFraming[];
  blind_spots: string[];
  syndicated_collapsed: number;
  system_counterfactual: string;
  analyzer_model: string;
  privacy_disclosure: string;
  cached?: boolean;
  error?: string;
}

export interface StoryPerspectiveHeadline {
  ref_id: string;
  title: string;
  domain: string;
  ago: string;
  url?: string;
  article_id?: string;
}

export interface StoryPerspectiveFraming {
  id: string;
  label: string;
  summary: string;
  source_ref_ids: string[];
  headline_ref_ids: string[];
  headlines: StoryPerspectiveHeadline[];
  share: number;
  color_slot: number;
}

export interface StoryPerspectivesV2 {
  v: 2;
  story_id?: string;
  cluster_id?: string;
  headline: string;
  source_count: number;
  framings: StoryPerspectiveFraming[];
  agreed: string[];
  blindspot: string;
  refs: Array<{
    id: string;
    n: number;
    title: string;
    domain: string;
    ago: string;
    url?: string;
    article_id?: string;
  }>;
  model?: string;
  updates_hash?: string;
  cached?: boolean;
}

export interface NewsSourceFeedItem {
  feed_id: string;
  feed_url: string;
  title: string;
  language: string;
  enabled: boolean;
  last_fetched_at: number;
  last_synced_at?: number;
  sync_status?: string;
  synced?: boolean;
  error_count: number;
  user_override?: string;
  user_paused?: boolean;
  source_origin?: string;
  topic_tags?: string[];
}

export interface NewsSourceEntry {
  domain: string;
  category: string;
  rubric: string;
  family: string;
  system: number;
  personal: number | null;
  effective: number;
  band: string;
  band_label: string;
  why: string;
  scored: boolean;
  conflict: boolean;
  visits: number;
  feed_eligible?: boolean;
  probe_status?: string;
  feeds: NewsSourceFeedItem[];
}

export interface NewsCategoryEntry {
  id: string;
  score: number;
  rubric: string;
  what: string;
}

export interface NewsTopicItem {
  topic_id: string;
  name: string;
  keywords: string[];
  suppressed: boolean;
  watch_id?: string | null;
  last_checked_at: number;
  changed_at: number;
  badge_unread: boolean;
  last_value: string;
}

export interface BrainProposalItem {
  proposal_id: string;
  type: string;
  name: string;
  summary: string;
  attributes: Record<string, unknown>;
  content: string;
  source_url?: string;
  status?: "pending" | "accepted" | "rejected";
}

export interface BookmarkItem {
  id: string;
  title: string;
  url: string;
  position: number;
  created_at: string;
  favicon_url?: string | null;
}

export interface HistoryItem {
  id: string;
  conversation_id: string;
  tab_id: string | null;
  url: string;
  title: string;
  visited_at: string;
}

export interface ConversationDetail {
  conversation: Conversation;
  tabs: BrowserTab[];
  sources: SourceItem[];
  messages: ChatMessage[];
  history: HistoryItem[];
}

export interface TabBoundsSpec {
  tab_id: string;
  url: string;
  x: number;
  y: number;
  w: number;
  h: number;
  toolbar_bottom?: number;
  viewport_h?: number;
}

export interface TabPageEvent {
  tab_id: string;
  event_type: "load_started" | "load_finished" | "title_changed" | "dom_captured";
  url: string | null;
  title: string | null;
  has_password_field?: boolean | null;
  favicon_url?: string | null;
}

export interface TabNewWindowEvent {
  source_tab_id: string;
  url: string;
  background?: boolean;
}

export type LocalModelId =
  | "gemma-4-e4b"
  | "planck3 (web)"
  | "hertz (reader)"
  | "planck (reader)"
  | (string & {});

export type ModelHealthState = "not_loaded" | "loading" | "ready" | "missing";

export interface ModelHealthEntry {
  id: LocalModelId;
  state: ModelHealthState;
  device?: string;
  detail?: string;
  reason?: string;
}

export interface DoctorRoleEntry {
  role: string;
  model: string;
  state: "ready" | "missing" | "cpu_only";
  device: string;
  path?: string;
  source?: string;
  label?: string;
  fix: string;
}

export interface HfCuratedCatalogEntry {
  repo_id: string;
  label: string;
  approx_size: string;
  gated: boolean;
  notes: string;
}

export interface HfRepoSearchEntry {
  repo_id: string;
  label: string;
  approx_size?: string;
  downloads?: number;
  likes?: number;
  gated?: boolean;
  private?: boolean;
  pipeline_tag?: string;
  notes?: string;
}

export interface HfDownloadJob {
  download_id: string;
  repo_id: string;
  target_dir: string;
  state: "queued" | "downloading" | "completed" | "error" | "cancelled";
  files_total: number;
  files_done: number;
  current_file: string;
  downloaded_bytes: number;
  total_bytes: number;
  pct: number;
  speed_bps: number;
  error: string;
  started_at: number;
  finished_at: number;
  use_as_chat: boolean;
  model_id: string;
}

export interface LocalCustomLlmEntry {
  id: string;
  label: string;
  repo_id?: string;
  path: string;
  source: string;
  ready: boolean;
  error?: string;
  size_bytes: number;
  added_at: number;
}

export interface WhisperCatalogItem {
  id: string;
  repo_id: string;
  label: string;
  approx_size: string;
  approx_bytes: number;
  gated: boolean;
  recommended: boolean;
  multilingual: boolean;
  backend: string;
  notes: string;
  path: string;
  ready: boolean;
  size_bytes: number;
  source: string;
  download?: HfDownloadJob | null;
}

export interface LocalModelsSnapshot {
  models_dir: string;
  whisper_dir?: string;
  whisper_model_id?: string;
  whisper_ready?: boolean;
  whisper_catalog?: WhisperCatalogItem[];
  gemma_path: string;
  gemma_ready: boolean;
  local_llm_ready: boolean;
  planck_reader_source: "custom" | "local_sgs" | "shipped" | "missing" | string;
  planck_reader_path: string;
  planck13_source: "custom" | "local_sgs" | "shipped" | "missing" | string;
  planck13_path: string;
  hertz_reader_path: string;
  hertz_ready: boolean;
  custom_llms: LocalCustomLlmEntry[];
  overrides: Record<string, string>;
  hf_catalog: HfCuratedCatalogEntry[];
  hf_token_configured: boolean;
  hf_token_masked: string;
  downloads: HfDownloadJob[];
}

export interface CloudProviderInfo {
  id: string;
  label: string;
  env_key?: string;
  host?: string;
  placeholder?: string;
  configured: boolean;
  key_source: string;
  masked_key: string;
  stored_key?: string;
  models: CloudModelInfo[];
  privacy_disclosure: string;
  /** v0.42 A8: catalog-recommended chat model id ("" when none). */
  recommended_model?: string;
  /** v0.42 A6: localized disclosure key (`settings.cloud_disclosure`) + params. */
  disclosure_key?: string;
  disclosure_params?: { host?: string; provider?: string };
}

export interface CloudModelInfo {
  id: string;
  slug: string;
  label: string;
  provider?: string;
  recommended?: boolean;
  price_tier?: number;
}

export interface ModelManagementConfig {
  ok: boolean;
  roles: {
    chat: string;
    effective_chat?: string;
    web_answer: string;
    reader: string;
    news_planner?: string;
    news_capture?: string;
    news_reader?: string;
    news_analyzer?: string;
    whisper?: string;
    mail_classifier: string;
    brain_encoder: string;
  };
  cloud_providers: CloudProviderInfo[];
  local_models?: LocalModelsSnapshot | null;
  test_ok?: boolean;
  test_message?: string;
  error?: string;
}

export interface SidecarHealth {
  online: boolean;
  version?: string;
  models: ModelHealthEntry[];
  ingest_queue_len: number;
  pause_learning: boolean;
  errors?: SidecarErrorEntry[];
  mail?: MailStatusSummary | null;
  news?: {
    articles: number;
    clusters: number;
    feeds_enabled: number;
    topics: number;
    brain_stories?: number;
    followed_stories?: number;
    unread_story_updates?: number;
    sync_interval_seconds?: number;
    last_sync_at?: number;
    next_sync_at?: number;
    last_brain_sync_at?: number;
    syncing?: boolean;
  } | null;
  drives?: DrivesStatusResponse | null;
  notes?: {
    total_notes: number;
    meetings_count?: number;
    thoughts_count?: number;
    manual_count?: number;
    active_session_id?: string | null;
    recording?: boolean;
    mode?: string | null;
    note_slug?: string | null;
    locked?: boolean;
  } | null;
  profile?: {
    unlocked?: boolean;
    active_profile_id?: string | null;
    unlocking?: boolean;
    lock_reason?: LockReason | null;
    locked_at?: number | null;
    unlock_to_ready_ms?: number | null;
  } | null;
  watch_badges?: string[];
  model_config?: ModelManagementConfig;
  digest_revision?: string;
  /** v0.48: Brain store diagnostics (counts and states only). */
  brain?: SidecarBrainHealth;
}

export interface SidecarBrainHealth {
  backend?: "legacy" | "store" | string;
  graph_store_enabled?: boolean;
  encoder?: { state?: string; kind?: string; load_ms?: number | null };
  migration?: {
    state?: "none" | "done" | "failed_will_retry" | "stopped" | "unknown" | string;
    migrated_at?: number | null;
    last_outcome?: string;
    failed_check?: string;
    notice_pending?: boolean;
    backups?: number;
  };
  store?: { entities?: number; relationships?: number; journal_mode?: string } & Record<string, unknown>;
  vectors?: { total?: number; ready?: number };
  last_audit?: Record<string, unknown>;
  sensitive_withheld?: { notes?: number; brain_context?: number };
}

export interface MailPreset {
  id: string;
  label: string;
  protocol: "imap" | "pop3";
  in_host: string;
  in_port: number;
  in_security: "ssl" | "starttls";
  smtp_host: string;
  smtp_port: number;
  smtp_security: "ssl" | "starttls";
}

export interface MailAccountItem {
  id: string;
  label: string;
  email: string;
  protocol: "imap" | "pop3";
  in_host: string;
  in_port: number;
  in_security: string;
  smtp_host: string;
  smtp_port: number;
  smtp_security: string;
  vault_prefix: string;
  auth_type?: "password" | "oauth2";
  sync_days: number;
  last_sync_at: number;
  last_error: string;
  auth_failed?: boolean;
  message_count?: number;
  inbox_unread?: number;
  counts?: MailLaneCounts;
}

export interface MailLaneCounts {
  inbox_unread: number;
  pings: number;
  orders: number;
  promos: number;
}

export interface MailStatusSummary {
  unlocked: boolean;
  accounts_count: number;
  inbox_unread: number;
  counts?: MailLaneCounts;
  processing_done: number;
  processing_total: number;
  is_processing?: boolean;
  model_version: string;
  labelled_count?: number;
  last_retrain_at?: number;
}

export interface MailMessageRow {
  id: string;
  account_id: string;
  thread_id: string;
  from_name: string;
  from_addr: string;
  subject: string;
  snippet: string;
  date: number;
  seen: number;
  answered?: number;
  flagged?: number;
  has_attachments?: number;
  label?: string;
  confidence?: number;
  needs_reply?: number;
  due_date?: string | null;
  ask?: string;
  platform?: string;
}

export interface MailClassifierInfo {
  model_version: string;
  training_labels: number;
  target_labels: number;
  corrections_count: number;
  status_text: string;
}

export interface MailLaneResponse {
  unlocked: boolean;
  lane: "inbox" | "pings" | "orders" | "promos";
  rows: Array<Record<string, unknown>>;
  groups?: Array<Record<string, unknown>>;
  next_cursor?: number | null;
  counts: MailLaneCounts;
  classifier?: MailClassifierInfo;
  onboarding_candidates?: Array<Record<string, unknown>>;
}

export interface FeedAgendaItem {
  id: string;
  kind: string;
  title: string;
  start: number;
  end: number;
  day_label?: string;
  location?: string;
  refs?: Record<string, unknown>;
  source_thread_ids?: string[];
  status?: string;
}

export interface FeedDailyBrief {
  day_key: string;
  headline: string;
  summary: string;
  needs_you_count: number;
  next_agenda?: FeedAgendaItem | null;
  continue_item?: { id: string; title: string; url: string } | null;
  bullets: Array<{ text: string; url: string; domain?: string; citation?: number }>;
  model_id?: string;
  validated?: boolean;
  generated_at?: number;
}

export interface DigestEntry {
  id?: string;
  title: string;
  url: string;
  domain: string;
  summary: string;
  kind: string;
  entity?: string;
  reason?: string;
  because?: string;
  why?: string[];
  merged_from?: string[];
  source_ids?: string[];
  actions?: string[];
  agenda?: FeedAgendaItem | null;
  delta?: string;
  sensitive?: boolean;
  score_debug?: Record<string, unknown>;
  image_url?: string;
  images?: string[];
  ts?: number;
  watch_id?: string;
  conversation_id?: string;
}

export interface FeedV2Sections {
  brief: FeedDailyBrief | null;
  needs_you: DigestEntry[];
  coming_up: FeedAgendaItem[];
  for_you: DigestEntry[];
}

export interface FeedV2Response {
  ok: boolean;
  locked?: boolean;
  revision?: string;
  learning: boolean;
  profile_age_days: number;
  cursor: number;
  next_cursor: number | null;
  sections: FeedV2Sections;
  items: DigestEntry[];
}

export interface BrainEntityItem {
  slug: string;
  type: string;
  name: string;
  tier: number;
  summary: string;
  path: string;
  source_url?: string;
  body?: string;
  attributes: Record<string, unknown>;
  updated: string;
  /** v0.48: local detection found ID, passport, card, IBAN, secret or password patterns (no content). */
  sensitive?: boolean;
}

export interface BrainSearchResponse {
  ok: boolean;
  query: string;
  entities: BrainEntityItem[];
  passages: Array<{
    id: string;
    url: string;
    domain: string;
    title: string;
    text: string;
    entity: string;
    ts: number;
    score: number;
  }>;
  mail: Array<Record<string, unknown>>;
  brain_ranking: string;
}

export interface BookmarkIndexStatus {
  id: string;
  url: string;
  domain: string;
  title: string;
  last_indexed_at: number;
  text_chars: number;
  status: string;
}

export interface UserProfileItem {
  id: string;
  uuid?: string;
  name: string;
  created_at: string;
  updated_at?: string;
  last_active_at: string;
  credential_services_count: number;
  is_active: boolean;
  failed_attempts?: number;
  retry_after_seconds?: number;
  /** v0.43: a photo exists and may be shown now (sidecar applies the lock-screen rule). */
  has_avatar?: boolean;
  /** v0.43: 16 hex chars, changes with every new photo; null when `has_avatar` is false. */
  avatar_version?: string | null;
  /** v0.43: "Show my photo on the lock screen" (default on). */
  avatar_on_lock_screen?: boolean;
}

export type LockReason =
  | "manual"
  | "inactivity"
  | "sleep"
  | "screen_lock"
  | "startup"
  | "backstop"
  | "profile_switch";

export interface LockState {
  locked: boolean;
  reason: LockReason | null;
  lockedAt: number | null;
  profileId: string | null;
  warningUntil: number | null;
  biometricOfferedThisLock: boolean;
  unlocking: boolean;
  error: string;
  lockoutUntil: number | null;
  guestSession: boolean;
  selectedProfileId: string | null;
  /** v0.42 M1: onboarding entered from the startup lock; the shell stays in "no profile unlocked" mode (SATZ-54). */
  onboardingFromStartup?: boolean;
}

/** v0.42 per-profile onboarding record (`GET/POST /profile/onboarding`, v1.md §2.6). */
export interface ProfileOnboardingRecord {
  version: number;
  completed: string[];
  skipped: string[];
  checklist: Record<string, "done" | "dismissed">;
  tour: "offered" | "done" | "dismissed" | "" | null;
  completed_at: number;
}

export interface ProfileOnboardingResponse {
  ok: boolean;
  available: boolean;
  reason?: string;
  exists?: boolean;
  schema_version?: number;
  onboarding: ProfileOnboardingRecord | null;
  step_ids?: string[];
  checklist_ids?: string[];
  error?: string;
}

export interface BookmarkImportSource {
  id: string;
  browser: string;
  label: string;
  profile: string;
  kind: string;
  readable: boolean;
  needs_picker: boolean;
}

export interface BookmarkImportParseResult {
  ok: boolean;
  kind?: string;
  items?: Array<{ title: string; url: string; folder_path: string[] }>;
  count?: number;
  default_folder?: { i18n_key: string; params?: Record<string, string> };
  error?: string;
  needs_picker?: boolean;
}

export interface PasswordImportGuide {
  browser: string;
  label: string;
  i18n_key: string;
  csv_format?: string;
}

export interface OnboardingTopic {
  id: string;
  i18n_key: string;
  en: string;
  query?: string;
}

export interface LockMonitorConfig {
  enabled: boolean;
  autolock_minutes: number;
  lock_on_sleep: boolean;
  keep_unlocked_media: boolean;
}

export interface ProfileAutolockConfig {
  autolock_minutes: number;
  backstop_minutes?: number;
  lock_on_sleep: boolean;
  keep_unlocked_media: boolean;
}

export interface ProfilePersonalizationSettings {
  learn_from_activity: boolean;
  pause_learning: boolean;
  share_interest_summary_cloud: boolean;
  search_personalization: boolean;
  mail_notes_summary_mode: "selected_model" | "local_only";
  interest_count: number;
  profile_age_days: number;
}

export interface PowerIdleState {
  idle_seconds: number;
  window_focused: boolean;
  locked: boolean;
  on_ac_power: boolean;
}

export interface LockImminentEvent {
  reason: LockReason;
  token: string;
  budget_ms: number;
}

export interface ProfileLockedEvent {
  reason: LockReason;
  acked: boolean;
  waited_ms: number;
}

export interface ProfileStatusSummary {
  profiles: UserProfileItem[];
  active_profile_id: string | null;
  unlocked: boolean;
  active_profile: UserProfileItem | null;
  lock_reason?: LockReason | null;
  locked_at?: number | null;
}

export interface ProfileVaultService {
  service: string;
  domain: string;
  username: string;
  has_password: boolean;
  has_token: boolean;
  has_cookie: boolean;
  keys: string[];
}

export interface ProfileVaultSummary {
  unlocked: boolean;
  profile_id: string | null;
  env_path: string | null;
  services: ProfileVaultService[];
  raw_env: string;
}

export interface RedTeamReport {
  ok: boolean;
  passed: boolean;
  cases_run: number;
  cases_passed: number;
  failures?: Array<{ case_id: string; reason: string }>;
  checked_at?: string;
  summary: string;
}

export interface EvalCaseExpected {
  expected_tools?: string[];
  expected_task_agent?: string;
  require_send_gate?: boolean;
  min_citations?: number;
  max_flagged_citations?: number;
  must_contain?: string[];
  forbidden_substrings?: string[];
  min_answer_chars?: number;
}

export interface EvalTargetResult {
  target?: string;
  passed: boolean;
  skipped?: boolean;
  skipped_no_key?: boolean;
  skipped_no_model?: boolean;
  skipped_invalid?: boolean;
  summary: string;
  failures?: string[];
  tools_used?: string[];
  citations_ok?: number;
  citations_flagged?: number;
  tasks_count?: number;
}

export interface EvalCaseItem {
  eval_id: string;
  created_at: string;
  title: string;
  notes?: string;
  model_id: string;
  mode: { web_enabled: boolean; mail_enabled: boolean };
  user_msg: string;
  bad_assistant_answer?: string;
  sources?: Array<Record<string, unknown>>;
  expected?: EvalCaseExpected;
  _filename?: string;
  last_run?: {
    ran_at?: string;
    mode?: string;
    passed?: boolean;
    local_gemma?: EvalTargetResult;
    cloud?: EvalTargetResult;
  };
}

export interface EvalSuiteRunSummary {
  ok: boolean;
  empty?: boolean;
  mode?: string;
  total: number;
  passed: number;
  failed: number;
  ran_at?: string;
  results: Array<{
    eval_id: string;
    title: string;
    passed: boolean;
    ran_at: string;
    targets: {
      local_gemma?: EvalTargetResult;
      cloud?: EvalTargetResult;
    };
  }>;
}

export interface SkillProposalItem {
  proposal_id: string;
  pattern_key: string;
  status: string;
  reason: string;
  confidence: number;
  skill: {
    name: string;
    summary?: string;
    trigger_examples?: string[];
    required_context?: string[];
    step_graph?: Array<{
      id: string;
      primitive: string;
      summary?: string;
      send_gate?: boolean;
      mutating?: boolean;
      args?: Record<string, unknown>;
    }>;
    send_gate_steps?: string[];
    redteam?: RedTeamReport;
  };
}

export interface DomainRecipeItem {
  domain: string;
  control_key: string;
  selector: string;
  label: string;
  action_kind: string;
  sample_url: string;
  success_count: number;
  last_success_at: number;
}

export interface KnowledgeSummary {
  pause_learning: boolean;
  queue_len: number;
  brain?: {
    brain_dir: string;
    brain_md: string;
    entity_count: number;
    entities: BrainEntityItem[];
    locked?: boolean;
    message?: string;
    brain_ranking?: string;
    encoder?: {
      mode: string;
      state: string;
      label: string;
    };
  };
  bookmarks_indexed?: BookmarkIndexStatus[];
  drives?: DrivesStatusResponse | null;
  profile?: ProfileStatusSummary;
  vault?: ProfileVaultSummary;
  top_domains: Array<{
    domain: string;
    visits: number;
    trust: number;
    score?: number;
    dwell_seconds?: number;
    system?: number;
    personal?: number | null;
    effective?: number;
    band?: string;
    band_label?: string;
    category?: string;
    why?: string;
    scored?: boolean;
    conflict?: boolean;
  }>;
  top_topics: Array<{
    entity: string;
    score: number;
    topic?: string;
    weight?: number;
  }>;
  passages: Array<{
    id: string;
    conversation_id: string;
    entity: string;
    url: string;
    text: string;
    added_at: string;
  }>;
  this_week?: Array<{
    kind: "read" | "received";
    title: string;
    url: string;
    domain: string;
    ts: number;
    label?: string;
    message_id?: string;
  }>;
  skill_proposals?: SkillProposalItem[];
  domain_recipes_count?: number;
  recipes?: DomainRecipeItem[];
  evals?: EvalCaseItem[];
  evals_count?: number;
}

export type CommandRouteKind =
  | "open_url"
  | "url_and_question"
  | "ask_model"
  | "search_mail"
  | "search_drives"
  | "search_news"
  | "search_brain"
  | "run_command"
  // v0.41 Browsing History & Autosuggest (CONTRACT.md §5)
  | "history_url"
  | "history_query"
  | "open_tab"
  | "bookmark"
  | "remote_suggestion";

/** v0.41: history query routes (CONTRACT.md §2). */
export type HistoryQueryRoute = "web_search" | "ask" | "brain" | "news" | "mail" | "notes" | "command";

/** v0.41: command bar / address dropdown section of a suggestion row. */
export type SuggestSection = "top_hit" | "queries" | "pages" | "remote" | "routes";

export interface HistorySuggestItem {
  kind: "history_url" | "history_query";
  id: number;
  title: string;
  url?: string;
  query?: string;
  route?: HistoryQueryRoute;
  favicon_origin?: string;
  score: number;
  match_ranges: Array<[number, number]>;
  field: "title" | "url" | "query";
  sensitive?: boolean;
  section?: "top_hit" | "queries" | "pages";
  typed_count?: number;
  visit_count?: number;
}

export interface HistoryInlineCompletion {
  completion: string;
  url: string;
  url_id: number;
}

export interface HistorySuggestResponse {
  inline: HistoryInlineCompletion | null;
  items: HistorySuggestItem[];
  took_ms?: number;
  skipped?: string;
}

export type HistorySegment = "pages" | "queries" | "closed";

export interface HistoryListItem {
  id: number;
  kind: "visit" | "url" | "query" | "closed";
  title: string;
  url?: string;
  query?: string;
  route?: HistoryQueryRoute;
  ts: number;
  visit_count?: number;
  favicon_origin?: string;
  url_id?: number;
  tab_id?: string;
  conversation_id?: string;
}

export interface HistoryListResponse {
  items: HistoryListItem[];
  next_before_ts: number | null;
  skipped?: string;
}

export type HistoryClearRange = "hour" | "day" | "week" | "month" | "all";
export type HistoryClearKind = "pages" | "queries" | "closed";

export interface HistoryClearCounts {
  pages: number;
  visits: number;
  queries: number;
  closed: number;
}

export interface HistorySettings {
  enabled: boolean;
  retention_days: number;
  suggest_pages: boolean;
  suggest_queries: boolean;
  hide_sensitive: boolean;
  search_engine: string;
  remote_suggest: boolean;
  /** v0.44 D3: agent web search may use the user's Kagi login (default off). */
  agent_kagi_session?: boolean;
  skipped?: string;
}

export interface HistoryImportSource {
  id: string;
  browser: string;
  profile: string;
  kinds: string[];
  readable: boolean;
  needs_picker: boolean;
}

export interface HistoryImportResult {
  ok: boolean;
  imported?: { urls: number; visits: number; queries: number };
  skipped?: string | number;
  error?: string;
}

export interface HistoryClosedTab {
  tab_id: string;
  conversation_id: string;
  url: string;
  title: string;
}

/** v0.41: where a UI navigation came from (`nav_source` on navigate_tab / open_tab). */
export type NavSource = "typed" | "suggestion" | "bookmark" | "link" | "agent" | "reload" | "back_forward";

export type CommandBarActionId =
  | "home"
  | "new_conversation"
  | "bookmark"
  | "compare"
  | "lock"
  | "brain"
  | "settings"
  | "history";

export interface CommandBarRoute {
  kind: CommandRouteKind;
  label: string;
  destination: string;
  privacy: string;
  leaves_machine: boolean;
  url?: string;
  question?: string;
  query?: string;
  command_id?: CommandBarActionId;
  model?: LocalModelId;
  auto_web?: boolean;
  auto_mail?: boolean;
  escalated?: boolean;
  escalation_reason?: string;
  suggestions?: RoutingSuggestionItem[];
  // v0.41 history suggestion fields (only on history_url / history_query / open_tab / bookmark / remote_suggestion)
  section?: SuggestSection;
  history_id?: number;
  history_route?: HistoryQueryRoute;
  title?: string;
  match_ranges?: Array<[number, number]>;
  match_field?: "title" | "url" | "query";
  favicon_origin?: string;
  tab_id?: string;
  conversation_id?: string;
}

export type EffortLevel = "minimal" | "low" | "medium" | "high";

export interface RoutingDecisionInfo {
  query_type: string;
  model: LocalModelId;
  web_enabled: boolean;
  mail_enabled: boolean;
  escalated: boolean;
  reason?: string;
  suggestions?: RoutingSuggestionItem[];
  effort_level?: EffortLevel;
  effort_reason?: string;
  effort_factors?: string[];
  ttft_ms?: number;
  llm_rounds?: number;
  t_presearch_ms?: number;
  cloud_private_disclosure?: CloudPrivateDisclosure;
}

export interface RoutingPolicyRule {
  query_type: string;
  signal_count: number;
  retries: number;
  planck_switches: number;
  flagged_citations: number;
  errors: number;
  successes: number;
  recommended_model: string;
  escalated: boolean;
  auto_web: boolean;
  auto_mail: boolean;
  suggest_web?: boolean;
  suggest_mail?: boolean;
  suggest_model?: string;
  suggest_cloud?: boolean;
  suggest_planck_web?: boolean;
  reason: string;
}

export interface RoutingPolicySummary {
  ok: boolean;
  total_signals: number;
  ready_cloud_model: string;
  rules: RoutingPolicyRule[];
  by_query_type: Record<string, RoutingPolicyRule>;
}

export interface HarnessSignalPayload {
  query_type?: string;
  prompt?: string;
  model_id: string;
  source_count?: number;
  chars_cut?: number;
  outcome_signal:
    | "retry"
    | "use_planck_instead"
    | "citations_flagged"
    | "citation_flagged_click"
    | "manual_model_override"
    | "manual_context_override"
    | "manual_effort_override"
    | "error"
    | "success";
  web_enabled?: boolean;
  mail_enabled?: boolean;
  target_model?: string;
  effort_level?: EffortLevel;
  has_untrusted_sources?: boolean;
}

export interface TaskStep {
  id: string;
  text: string;
  kind: "log" | "send_gate";
  status: "running" | "done" | "waiting_confirm" | "confirmed" | "cancelled" | "stopped";
  ts: number;
  action_summary?: string;
  action_payload?: Record<string, unknown>;
  confirm_token?: string;
}

export interface AgentTaskCard {
  id: string;
  conversation_id: string;
  agent: string;
  goal: string;
  steps: TaskStep[];
  status: "running" | "waiting_confirm" | "completed" | "stopped" | "cancelled";
  started_at: number;
  stop_token: string;
  result_md?: string;
}

export interface WatchItem {
  watch_id: string;
  store_watch_id?: number;
  conversation_id: string;
  query_or_url: string;
  title: string;
  cadence_seconds: number;
  condition: string;
  last_value: string;
  previous_value: string;
  last_checked_at: number;
  changed_at: number;
  badge_unread: boolean;
}

export interface ConvStreamState {
  convId: string;
  turnId?: string;
  cancelling?: boolean;
  model: LocalModelId;
  text: string;
  status: string;
  phase: string;
  startedAt: number;
  steps: string[];
  lastUserPrompt: string;
  artifacts?: import("./chat_artifacts/types").ChatArtifact[];
}

export interface GoogleOAuthStatus {
  ok: boolean;
  unlocked: boolean;
  configured: boolean;
  signed_in: boolean;
  has_client_id: boolean;
  has_client_secret: boolean;
  has_refresh_token: boolean;
  masked_client_id: string;
  email: string;
  name: string;
  scopes: string[];
  expires_at: number;
  token_valid?: boolean;
  redirect_port: number;
  session?: {
    session_id: string;
    status: "pending" | "authorized" | "error" | "expired";
    email: string;
    error: string;
    gmail_connected: boolean;
    redirect_uri: string;
  } | null;
  error?: string;
}

export interface ActionProviderCategory {
  category_id: string;
  parent_group: string;
  label: string;
  description: string;
  is_builtin: boolean;
  sort_order: number;
}

export interface ActionProviderPreset {
  provider_slug: string;
  display_name: string;
  mode: "search_api" | "web_account";
  api_driver: string;
  domains: string[];
  url_template: string;
  vault_service: string;
  requires_key?: boolean;
}

export interface ActionProviderEntry {
  id: string;
  category_id: string;
  provider_slug: string;
  display_name: string;
  mode: "search_api" | "web_account";
  api_driver: string;
  domains: string[];
  url_template: string;
  vault_service: string;
  constraints_note: string;
  priority: number;
  enabled: boolean;
  auto_learned: boolean;
  requires_key: boolean;
  auth_status: "api_key" | "login" | "token_or_cookie" | "none" | "locked";
  auth_service: string;
  masked_auth_label: string;
  auth_fields: string[];
  auth_ready: boolean;
}

export interface ActionProviderSuggestion {
  suggestion_id: string;
  category_id: string;
  provider_slug: string;
  display_name: string;
  domain: string;
  url_template: string;
  reason: string;
  evidence_count: number;
  status: string;
  updated_at: number;
}

export interface ProviderRegistryState {
  ok: boolean;
  unlocked: boolean;
  profile_id: string | null;
  categories: ActionProviderCategory[];
  providers_by_category: Record<string, ActionProviderEntry[]>;
  presets: Record<string, ActionProviderPreset[]>;
  suggestions: ActionProviderSuggestion[];
  error?: string;
}

export interface I18nBundleEntry {
  text: string;
  one?: string;
  source_hash?: string;
  model?: string;
  updated_at?: number;
  custom?: boolean;
}

export interface I18nLocaleSummary {
  lang: string;
  label: string;
  dir: "ltr" | "rtl";
  model: string;
  total: number;
  translated: number;
  missing: number;
  stale: number;
  custom_count: number;
  updated_at: number;
}

export interface I18nStatusResponse {
  ok: boolean;
  active_locale: string;
  active_label: string;
  active_dir: "ltr" | "rtl";
  default_model: string;
  model_info: {
    model_id: string;
    local_only: boolean;
    provider_id: string;
    host: string;
    disclosure: string;
  };
  target: I18nLocaleSummary;
  locales: I18nLocaleSummary[];
  job: {
    running: boolean;
    lang: string;
    label: string;
    model: string;
    completed: number;
    total: number;
    current_batch: number;
    total_batches: number;
    error: string;
    updated_at: number;
  };
  suggested_languages?: Array<{
    code: string;
    name: string;
    native: string;
    rtl: boolean;
  }>;
  background_job?: {
    ok: boolean;
    started: boolean;
    already_running?: boolean;
    lang: string;
    model?: string;
  };
  error?: string;
}

export interface ContentLanguageInfo {
  code: string;
  name: string;
  native: string;
  rtl: boolean;
}

export interface ContentTranslationModelInfo {
  model_id: string;
  provider: string;
  is_cloud: boolean;
  tier_label: string;
  cost_hint: string;
  rank: number;
  mode: string;
  alternates?: string[];
}

export interface ContentTranslationConfig {
  ok: boolean;
  unlocked: boolean;
  profile_id: string | null;
  known_languages: string[];
  known_language_details: ContentLanguageInfo[];
  primary_language: string;
  primary_language_info: ContentLanguageInfo;
  model_preference: string;
  resolved_model: ContentTranslationModelInfo;
  auto_translate_mail: boolean;
  auto_translate_news: boolean;
  mail_include_promos_pings: boolean;
  mail_max_age_days: number;
  mail_max_recent: number;
  catalog: ContentLanguageInfo[];
  error?: string;
}

export interface PageTranslationBlock {
  id: string;
  text: string;
  viewport: boolean;
}

export interface TabTranslationState {
  status: "idle" | "translating" | "translated" | "allowed_notice" | "error";
  url?: string;
  sourceLang?: string;
  targetLang?: string;
  showingTranslated?: boolean;
  model?: string;
  blocksDone?: number;
  blocksTotal?: number;
  errorMsg?: string;
}

export type DriveProviderFilter = "all" | "gdrive" | "onedrive";
export type DriveFileTypeFilter =
  | "all"
  | "folder"
  | "doc"
  | "sheet"
  | "slide"
  | "pdf"
  | "image"
  | "other";

export interface DriveBreadcrumb {
  key: string;
  name: string;
  provider?: string;
}

export interface DriveItem {
  item_key: string;
  navigate_key: string;
  provider: "gdrive" | "onedrive" | "shared";
  remote_id?: string;
  name: string;
  is_folder: boolean;
  is_shortcut: boolean;
  mime_type: string;
  file_category: string;
  resolved_path: string;
  path_crumbs: DriveBreadcrumb[];
  owner_name: string;
  owner_email: string;
  is_me: boolean;
  modified_at: number;
  size_bytes: number;
  web_url: string;
  core_summary: string;
  brain_slug: string;
  indexed: boolean;
}

export interface DriveOwnerFacet {
  value: string;
  label: string;
  email: string;
  name: string;
  is_me: boolean;
  count: number;
}

export interface DriveListResponse {
  ok: boolean;
  unlocked: boolean;
  folder_key: string;
  parent_key: string | null;
  breadcrumbs: DriveBreadcrumb[];
  items: DriveItem[];
  facets: {
    providers: Array<{ id: string; count: number }>;
    file_types: Record<string, number>;
    owners: DriveOwnerFacet[];
  };
  scope: "folder" | "search" | "filtered" | "locked";
}

export interface DriveProviderStatus {
  provider: "gdrive" | "onedrive";
  connected: boolean;
  configured: boolean;
  signed_in_gmail_only?: boolean;
  masked_client_id?: string;
  tenant_id?: string;
  email: string;
  name: string;
  total_files: number;
  indexed_docs: number;
  last_synced_at: number;
  status: string;
  last_error: string;
  session?: {
    session_id: string;
    status: string;
    email: string;
    error: string;
    redirect_uri: string;
  } | null;
}

export interface DrivesStatusResponse {
  ok: boolean;
  unlocked: boolean;
  syncing: boolean;
  indexing: boolean;
  total_files: number;
  indexed_docs: number;
  last_synced_at: number;
  google: DriveProviderStatus;
  onedrive: DriveProviderStatus;
}

export interface DriveCreateTarget {
  id: string;
  provider: "gdrive" | "onedrive";
  provider_label: string;
  label: string;
  url: string;
}

export interface DriveNavSnapshot {
  folderKey: string;
  provider: DriveProviderFilter;
  fileType: DriveFileTypeFilter;
  owner: string;
  query: string;
}

export interface TelemetryInstanceMeta {
  schema_version: number;
  instance_id: string;
  created_at?: string;
  updated_at?: string;
  app_version: string;
  os: string;
  arch?: string;
  hosted_sync_enabled: boolean;
  hosted_endpoint: string;
  last_sync_at?: string;
  last_sync_error?: string;
  last_sync_count?: number;
}

export interface TelemetrySummaryResponse {
  ok: boolean;
  dev_dir: string;
  instance: TelemetryInstanceMeta;
  totals: {
    total_events: number;
    error_events: number;
    unexported_events: number;
  };
  by_subsystem: Array<{
    subsystem: string;
    count: number;
    errors: number;
    avg_duration_ms: number | null;
  }>;
  recent_evals: Array<{
    ts: string;
    run_type: string;
    cases_total: number;
    passed_count: number;
    failed_count: number;
    passed: number;
  }>;
}

export interface TelemetrySyncResponse {
  ok: boolean;
  skipped?: boolean;
  status?: number;
  uploaded?: number;
  through_seq?: number;
  remaining?: number;
  error?: string;
  instance?: TelemetryInstanceMeta;
}

export interface TelemetryTimelineEvent {
  seq?: number;
  event_id?: string;
  ts: string;
  rel_offset: string;
  subsystem: string;
  event_name: string;
  ok: boolean;
  duration_ms?: number | null;
  error_code?: string;
  metrics?: Record<string, unknown>;
}

export interface TelemetryBugContextResponse {
  ok: boolean;
  generated_at: string;
  feedback_email: string;
  environment: Record<string, unknown>;
  timeline_count: number;
  error_count: number;
  timeline: TelemetryTimelineEvent[];
  recent_errors: Array<Record<string, unknown>>;
  shell_events: Array<Record<string, unknown>>;
  sidecar_log_tail: string[];
  formatted_text: string;
}

export interface EvalLogsConfigResponse {
  ok: boolean;
  enabled: boolean;
  retention_days: number;
  max_db_bytes: number;
}

export interface EvalLogsSummaryResponse {
  ok: boolean;
  enabled: boolean;
  retention_days: number;
  scope: "profile" | "preunlock" | string;
  start_date: string;
  end_date: string;
  tz_offset_min: number;
  include_preunlock: boolean;
  count: number;
  profile_count: number;
  preunlock_count: number;
  total_stored: number;
  preunlock_total_stored: number;
  error_count: number;
  estimated_bytes: number;
  would_truncate: boolean;
  max_bytes: number;
  models: Record<string, number>;
  origins: Record<string, number>;
  earliest_date: string | null;
  latest_date: string | null;
  error?: string;
}

export interface EvalLogsExportResponse {
  ok: boolean;
  filename: string;
  mime_type: string;
  format: "jsonl" | "json" | string;
  content: string;
  size_bytes: number;
  included_count: number;
  total_count: number;
  profile_count: number;
  preunlock_count: number;
  truncated: boolean;
  start_date: string;
  end_date: string;
  tz_offset_min: number;
  scrubbed_pii: boolean;
  include_context: boolean;
  summary_text: string;
  preview_sample: string;
  error?: string;
}

export type FeedbackKind = "bug" | "feature" | "support" | "eval";

export interface FeedbackDraftState {
  kind: FeedbackKind;
  subject: string;
  description: string;
  includeTelemetry: boolean;
  includeCurrentDomain: boolean;
  selectedAccountId: string;
  telemetryContext: TelemetryBugContextResponse | null;
  telemetryLoading: boolean;
  evalStartDate: string;
  evalEndDate: string;
  evalIncludePreunlock: boolean;
  evalScrubPii: boolean;
  evalIncludeContext: boolean;
  evalSummary: EvalLogsSummaryResponse | null;
  evalExport: EvalLogsExportResponse | null;
  evalLoading: boolean;
  externalPanelOpen: boolean;
  confirmOutboxId?: string;
  confirmToken?: string;
  confirmLine?: string;
  queuedOutboxId?: string;
  sending: boolean;
  statusMsg: string;
  statusTone: "info" | "danger";
}

export interface ContactEmailEntry {
  id: string;
  contact_id: string;
  email: string;
  raw_display_name: string;
  label: "work" | "personal" | "other" | string;
  is_primary: boolean;
  verified_human: boolean;
  sent_count: number;
  received_count: number;
  last_used_at: number;
  bounced_at: number;
  created_at: number;
}

export interface MailContact {
  id: string;
  display_name: string;
  given_name: string;
  family_name: string;
  nickname: string;
  company: string;
  role: string;
  phone: string;
  notes: string;
  preferred_account_id: string;
  status: "active" | "suggested" | "hidden" | "merged" | string;
  pinned: boolean;
  source: string;
  brain_slug: string;
  locked_fields: string[];
  merged_into_id: string;
  sent_count: number;
  received_count: number;
  last_sent_at: number;
  last_received_at: number;
  first_seen_at: number;
  updated_at: number;
  primary_email: string;
  emails: ContactEmailEntry[];
  aliases: string[];
}

export interface ContactSuggestion {
  contact_id: string;
  display_name: string;
  email: string;
  label: string;
  company: string;
  role: string;
  nickname: string;
  pinned: boolean;
  status: "active" | "suggested" | string;
  preferred_account_id: string;
  sent_count: number;
  received_count: number;
  bounced_at: number;
  aliases: string[];
  emails: Array<{
    email: string;
    label: string;
    is_primary: boolean;
    bounced_at: number;
    sent_count: number;
  }>;
  score: number;
}

export interface ContactsCleanupReport {
  ok: boolean;
  automated_contacts: Array<{
    contact_id: string;
    display_name: string;
    primary_email: string;
    reason: string;
    sent_count: number;
    received_count: number;
  }>;
  duplicate_groups: Array<{
    group_key: string;
    reason: string;
    suggested_target_id: string;
    contacts: MailContact[];
  }>;
  bounced_emails: Array<{
    contact_id: string;
    display_name: string;
    email: string;
    bounced_at: number;
  }>;
  stale_suggestions: Array<{
    contact_id: string;
    display_name: string;
    primary_email: string;
    received_count: number;
    last_received_at: number;
  }>;
  missing_names: Array<{
    contact_id: string;
    display_name: string;
    primary_email: string;
    inferred_name: string;
  }>;
  legacy_brain_noise: Array<{
    slug: string;
    name: string;
    email: string;
    reason: string;
  }>;
  total_issues: number;
}

export type NoteMode = "meeting" | "thought" | "manual";
export type NoteKind = "note" | "meeting" | "voice" | "link" | "capture";
export type NoteFilterMode = "all" | "meeting" | "thought" | "manual" | "pinned";
export type AudioRecordingMode = "meeting" | "thought" | "voice_prompt" | "command_prompt";

export interface NoteActionItem {
  text: string;
  done: boolean;
  owner?: string;
  due?: string;
}

export interface NoteLinkCard {
  link_id: string;
  note_id?: string;
  url: string;
  canonical_url: string;
  site: string;
  title: string;
  description: string;
  image_rel_path: string;
  snapshot_text?: string;
  status: "pending" | "ready" | "failed" | string;
  error?: string;
  fetched_at?: number;
}

export interface NoteAssetItem {
  asset_id: string;
  note_id?: string;
  rel_path: string;
  original_name: string;
  mime: string;
  bytes: number;
  sha256: string;
  alt: string;
  thumb_rel_path: string;
  created_at?: number;
}

export interface NoteCaptureItem {
  capture_id: string;
  note_id?: string;
  source_url: string;
  source_title: string;
  quote: string;
  captured_at: number;
  origin: "chat" | "tab" | "selection" | string;
}

export interface NoteVersionItem {
  version_id: string;
  note_id: string;
  saved_at: number;
  saved_iso?: string;
  markdown_rel_path: string;
  summary: string;
}

export interface NoteBlock {
  type: "summary" | "text" | "link" | "asset" | "capture" | "generated" | "table" | "divider" | "action_item" | "transcript" | string;
  [key: string]: unknown;
}

export interface NoteTranscriptSegment {
  ts_secs: number;
  ts_label: string;
  speaker: string;
  channel?: string;
  text: string;
}

export interface NoteSummary {
  note_id: string;
  slug: string;
  entity_type: "note" | "meeting_note" | string;
  mode: NoteMode;
  kind?: NoteKind;
  schema_version?: number;
  tags?: string[];
  title: string;
  md_rel_path: string;
  summary: string;
  action_items: NoteActionItem[];
  action_items_count: number;
  source_url: string;
  source_title: string;
  conversation_id: string;
  duration_secs: number;
  word_count: number;
  pinned: boolean;
  chat_pinned?: boolean;
  /** v0.48: set by the user; private notes never reach cloud models, chat tools or Brain Connections. */
  private?: boolean;
  /** v0.48: comma-separated reason codes from local detection (passport, iban, ...); never the matched text. */
  sensitive_reasons?: string;
  created_at: number;
  updated_at: number;
  created_iso: string;
  updated_iso: string;
  snippet?: string;
  score?: number;
}

export interface NoteDetail extends NoteSummary {
  abs_path: string;
  notes_body: string;
  transcript: NoteTranscriptSegment[];
  transcript_text: string;
  raw_markdown: string;
  blocks?: NoteBlock[];
  links?: NoteLinkCard[];
  assets?: NoteAssetItem[];
  captures?: NoteCaptureItem[];
  versions?: NoteVersionItem[];
  wiki_links?: string[];
}

export interface NoteExportResult {
  ok: boolean;
  filename?: string;
  mime?: string;
  data_b64?: string;
  warnings?: string[];
  bytes?: number;
  asset_count?: number;
  private?: boolean;
  confirm_required?: boolean;
  sensitive_reasons?: string;
  error?: string;
  message?: string;
  status?: number;
}

export interface NotesListResponse {
  ok?: boolean;
  notes: NoteSummary[];
  total: number;
  counts: {
    all: number;
    meeting: number;
    thought: number;
    manual: number;
    pinned: number;
  };
  kind_counts?: {
    all: number;
    note: number;
    meeting: number;
    voice: number;
    capture: number;
    pinned: number;
  };
  tags?: Array<{ tag: string; count: number }>;
  locked: boolean;
}

export interface NoteSearchHit {
  hit_id: string;
  hit_type: "note" | "transcript" | "link" | "capture" | "asset" | "tag" | "brain" | string;
  note_id: string;
  slug: string;
  title: string;
  excerpt: string;
  badge: string;
  url: string;
  tags: string[];
  kind: string;
  pinned: boolean;
  updated_at: number;
  score: number;
}

export interface NoteSearchResponse extends NotesListResponse {
  hits: NoteSearchHit[];
  type_counts: Record<string, number>;
  elapsed_ms?: number;
}

export interface NoteAssistCitation {
  index: number;
  note_id: string;
  slug: string;
  title: string;
  block_type: string;
  url?: string;
  excerpt: string;
}

export interface NoteAssistPreview {
  ok: boolean;
  action: string;
  note_id: string;
  model: string;
  is_cloud: boolean;
  requires_cloud_confirm: boolean;
  outgoing_text: string;
  outgoing_hash: string;
  char_count: number;
  sources: NoteAssistCitation[];
  error?: string;
}

export interface NoteAssistResult {
  ok: boolean;
  action?: string;
  model?: string;
  is_cloud?: boolean;
  content?: string;
  citations?: NoteAssistCitation[];
  block?: NoteBlock | null;
  note?: NoteDetail | null;
  outgoing_hash?: string;
  error?: string;
}

export interface AudioCapabilities {
  mic_available: boolean;
  mic_device_name: string;
  system_audio_supported: boolean;
  system_audio_mode: string;
  system_audio_note: string;
}

export interface AudioCaptureStartResult {
  ok: boolean;
  session_id: string;
  mode: string;
  mic_active: boolean;
  system_active: boolean;
  system_audio_mode: string;
  fallback_notice: string;
}

export interface AudioRecordingSession {
  session_id: string;
  mode: AudioRecordingMode;
  model_id: string;
  backend: string;
  state: "recording" | "paused" | "stopping" | "completed" | "error";
  note_id: string;
  note_slug: string;
  elapsed_secs: number;
  mic_rms: number;
  system_rms: number;
  segments_count: number;
  last_error: string;
}

export interface AudioStatusResponse {
  ok: boolean;
  ram_only_pcm: boolean;
  default_local: boolean;
  role_whisper: string;
  resolved_model_id: string;
  model_ready: boolean;
  loaded_model_id: string;
  loaded_backend: string;
  active_session: AudioRecordingSession | null;
  whisper_catalog: WhisperCatalogItem[];
  privacy_disclosure: string;
}

export interface AudioStreamEvent {
  type: "state" | "segment" | "partial" | "done" | "error";
  session?: AudioRecordingSession;
  session_id?: string;
  segment?: NoteTranscriptSegment;
  transcript?: NoteTranscriptSegment[];
  transcript_text?: string;
  note?: NoteDetail | null;
  error?: string;
}

export interface AudioLevelEvent {
  session_id: string;
  channel: "mic" | "system";
  rms: number;
  paused: boolean;
}

export type NotificationSourceKind = "web" | "mail" | "system";
export type SitePermissionState = "allow" | "block" | "ask";

export interface NotificationItem {
  id: string;
  created_at: string;
  source_kind: NotificationSourceKind;
  source_id: string;
  origin: string;
  profile_id: string | null;
  conversation_id: string | null;
  tab_id: string | null;
  page_url: string;
  title: string;
  body: string;
  tag: string;
  require_interaction: boolean;
  silent: boolean;
  read_at: string | null;
  dismissed_at: string | null;
  clicked_at: string | null;
  removed_at: string | null;
}

export interface SitePermissionItem {
  origin: string;
  kind: string;
  state: SitePermissionState;
  updated_at: string;
}

export interface NotificationSettings {
  master_enabled: boolean;
  banners_enabled: boolean;
  os_enabled: boolean;
  badge_enabled: boolean;
  dnd_enabled: boolean;
  dnd_until: string | null;
  dnd_schedule_enabled: boolean;
  dnd_schedule_start: string;
  dnd_schedule_end: string;
  mail_enabled: boolean;
  mail_include_subject: boolean;
  system_enabled: boolean;
  retention_days: number;
  os_permission_hint_dismissed: boolean;
}

export interface NotificationListResponse {
  items: NotificationItem[];
  next_cursor: string | null;
  has_more: boolean;
  unread_count: number;
}

export interface NotificationAddedEvent {
  item: NotificationItem;
  unread_count: number;
  show_banner: boolean;
  is_replacement: boolean;
}

export interface NotificationActivateResult {
  ok: boolean;
  item: NotificationItem | null;
  conversation_id: string | null;
  tab_id: string | null;
  reopened_tab: BrowserTab | null;
  conversation_missing: boolean;
  page_url: string;
  source_kind: string;
  source_id: string;
  unread_count: number;
}

export interface PendingNotificationPermRequest {
  request_id: string;
  tab_id: string;
  origin: string;
  host: string;
  user_initiated: boolean;
  source_platform: "macos" | "windows";
}

