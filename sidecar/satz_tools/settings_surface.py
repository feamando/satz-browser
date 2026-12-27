"""Settings chat coverage map (v0.7.11): every Settings surface mapped to how Settings chat reaches it.

Data only (no registry import), so the fallback router, the model-facing prompt, `settings_list_capabilities`,
`scripts/settings_chat_coverage_check.py` and `sidecar/test_settings_chat_evals.py` all read the same rows.

Each `SettingsSurface` names:
- `ui_sections`: `data-settings-accordion="<key>"` keys in `src/` (one key may host several surfaces);
- `ui_anchors`: DOM ids of the control in `src/` (deep-link scroll / focus targets; the gate checks they exist);
- `settings_keys`: stored setting fields the surface covers (the gate checks the sidecar defaults are all mapped);
- `tools`: registry tools (read, prepare or confirm gate) the model may call; `cards`: ui card kinds they emit;
- `fallback_intents`: regexes the deterministic fallback uses (`route="early"` rows are routed by
  `satz_tools.fallback.route_surface_intent` before the generic profile branch; `route="branch"` rows have their own
  branch in `maybe_fallback_settings_cards` and the patterns document and test it);
- `eval_prompts`: chat prompts with the expected tool and card, run by `sidecar/test_settings_chat_evals.py`;
- `chat_writes`: tools on this surface that may change a setting from chat (everything else stays in the UI).

Adding a Settings feature: add a row here (and a tool, a card, an intent and an eval prompt), or the gate fails.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class EvalPrompt:
    prompt: str
    tool: str
    card: str = ""  # expected card kind ("" = text answer only)
    setup: str = "unlocked"  # "unlocked" | "locked" | "none"


@dataclass(frozen=True)
class SettingsSurface:
    id: str
    label: str
    settings_path: str
    hint: str  # one short model-facing line: what chat can do and what stays in the UI
    tools: tuple[str, ...]
    cards: tuple[str, ...]
    fallback_intents: tuple[str, ...]
    eval_prompts: tuple[EvalPrompt, ...]
    ui_sections: tuple[str, ...] = ()
    ui_anchors: tuple[str, ...] = ()
    settings_keys: tuple[str, ...] = ()
    chat_writes: tuple[str, ...] = ()
    route: str = "branch"  # "early" | "branch"
    exclude_intents: tuple[str, ...] = field(default_factory=tuple)
    # Typo-tolerant keywords (v0.7.11, E4): matched against single words and joined word pairs by edit distance.
    # `(keyword, single_word_tolerance, joined_pair_tolerance)`.
    fuzzy_keywords: tuple[tuple[str, int, int], ...] = ()


DEVICE_UNLOCK_PATTERNS: tuple[str, ...] = (
    r"\bfinger\s*print",
    r"\btouch\s*id\b",
    r"\bface\s*id\b",
    r"\bwindows\s+hello\b",
    r"\bbiometric",
    r"\bkeychain\s+unlock\b",
    r"\bunlock\s+(?:it\s+|me\s+)?(?:with|via|using|by)\s+(?:the\s+|my\s+)?(?:os\s+|mac\s+)?keychain\b",
    r"\bdevice\s+unlock\b",
    r"\bquick\s+unlock\b",
    r"\bfingerabdruck",
    r"\bempreintes?\s+digitales?\b",
    r"\bhuella\s+(?:dactilar|digital)\b",
    r"\bimpronta\s+digitale\b",
    r"отпечат\w*\s+пальц",
)

SURFACES: tuple[SettingsSurface, ...] = (
    # --- Settings > Profiles ------------------------------------------------------------------------------------
    SettingsSurface(
        id="profile_photo",
        label="Profile photo",
        settings_path="Settings > Profiles > Photo",
        hint="call settings_get_profile_photo (add, change or remove the photo and the lock screen option happen in Settings; chat never uploads it)",
        tools=("settings_get_profile_photo",),
        cards=("profile_photo_card", "profile_unlock_card", "profile_create_card"),
        fallback_intents=(
            r"\bprofile\s+(?:picture|photo|pic|image)s?\b",
            r"\bavatar",
            r"\b(?:add|upload|change|set|remove|delete|update|replace)\s+(?:a\s+|my\s+|the\s+)?(?:profile\s+)?(?:photo|picture|pic|selfie)\b",
            r"\b(?:photo|picture)\b.{0,40}\block\s+screen\b",
            r"\bprofilbild",
            r"\bphoto\s+de\s+profil\b",
            r"\bfoto\s+de\s+perfil\b",
            r"\bfoto\s+(?:del\s+)?profilo\b",
            r"фото\s+профил",
            r"аватар",
        ),
        eval_prompts=(
            EvalPrompt("can I add a profile picture?", "settings_get_profile_photo", "profile_photo_card"),
            EvalPrompt("change my avatar", "settings_get_profile_photo", "profile_photo_card"),
            EvalPrompt("hide my photo on the lock screen", "settings_get_profile_photo", "profile_photo_card"),
            EvalPrompt("add a profile photo", "settings_get_profile_photo", "profile_unlock_card", setup="locked"),
        ),
        ui_sections=("profiles",),
        ui_anchors=("kb-profile-photo", "kb-photo-change-btn", "kb-photo-lock-toggle"),
        settings_keys=("has_avatar", "avatar_on_lock_screen"),
        route="early",
    ),
    SettingsSurface(
        id="device_unlock",
        label="Touch ID / Windows Hello",
        settings_path="Settings > Profiles",
        hint="call settings_get_device_unlock (turning it on needs the PIN and the OS prompt in Settings)",
        tools=("settings_get_device_unlock",),
        cards=("device_unlock_card", "profile_unlock_card", "profile_create_card"),
        fallback_intents=DEVICE_UNLOCK_PATTERNS,
        eval_prompts=(
            EvalPrompt("set up touch id", "settings_get_device_unlock", "device_unlock_card"),
            EvalPrompt("can I unlock with my fingerprint?", "settings_get_device_unlock", "device_unlock_card"),
            # v0.46 E4 (owner eval export, typos kept): never an unlock card for the unlocked profile, never a profile list.
            EvalPrompt("add foingerprint to unlock", "settings_get_device_unlock", "device_unlock_card"),
            EvalPrompt("I want to set up fingerprint unlock", "settings_get_device_unlock", "device_unlock_card"),
            EvalPrompt("enable tuch id please", "settings_get_device_unlock", "device_unlock_card"),
            EvalPrompt("set up windows helo", "settings_get_device_unlock", "device_unlock_card"),
            EvalPrompt("turn on fingerprint unlock", "settings_get_device_unlock", "profile_unlock_card", setup="locked"),
        ),
        ui_sections=("profiles",),
        ui_anchors=("kb-device-unlock",),
        settings_keys=("device_unlock",),
        route="branch",
        fuzzy_keywords=(
            ("fingerprint", 2, 2),
            ("fingerprints", 2, 2),
            ("biometric", 2, 2),
            ("biometrics", 2, 2),
            ("touchid", 0, 1),
            ("faceid", 0, 1),
            ("windowshello", 2, 2),
            ("keychainunlock", 2, 2),
            ("fingerabdruck", 2, 2),
        ),
    ),
    SettingsSurface(
        id="lock",
        label="Auto-lock",
        settings_path="Settings > Profiles > Lock",
        hint="call settings_get_lock_settings (read only; the timeout and sleep lock are changed in Settings)",
        tools=("settings_get_lock_settings",),
        cards=("settings_status_card",),
        fallback_intents=(
            r"\block\s+settings?\b",
            r"\bauto[\s_-]*lock",
            r"\binactivity\s+timeout\b",
            r"\block\s+on\s+sleep\b",
            r"\bscreen\s+lock\b",
            r"\block\s+(?:satz\s+|the\s+app\s+|the\s+browser\s+|it\s+|me\s+out\s+)?(?:after|in|when|automatically)\b",
            r"\block\s+timer\b",
        ),
        eval_prompts=(
            EvalPrompt("lock after 5 minutes", "settings_get_lock_settings", "settings_status_card"),
            EvalPrompt("what are my auto-lock settings?", "settings_get_lock_settings", "settings_status_card"),
        ),
        ui_sections=("profiles",),
        ui_anchors=("kb-lock-section",),
        settings_keys=("autolock_minutes", "lock_on_sleep", "keep_unlocked_media"),
        route="early",
    ),
    SettingsSurface(
        id="personalization",
        label="Profile & personalization",
        settings_path="Settings > Profiles > Profile & personalization",
        hint="call settings_get_personalization (learning pause, cloud summary, search personalization and interest reset are changed in Settings)",
        tools=("settings_get_personalization",),
        cards=("settings_status_card",),
        fallback_intents=(
            r"\bpersonali[sz]ation\b",
            r"\binterest\s+summary\b",
            r"\blearned\s+interests\b",
            r"\breset\s+(?:my\s+)?(?:learned\s+)?interests\b",
            r"\bsearch\s+personali[sz]ation\b",
            r"\blearn\s+from\s+(?:my\s+)?activity\b",
            r"\bmail\s+and\s+notes\s+summar",
            r"\b(?:turn\s+off|turn\s+on|pause|resume|stop|disable|enable)\s+(?:the\s+)?learning\b",
            r"\bstop\s+learning\b",
        ),
        eval_prompts=(
            EvalPrompt("turn off learning", "settings_get_personalization", "settings_status_card"),
            EvalPrompt("reset my learned interests", "settings_get_personalization", "settings_status_card"),
        ),
        ui_sections=("profiles",),
        ui_anchors=("kb-personalization-section",),
        settings_keys=("learn_from_activity", "share_interest_summary_cloud", "search_personalization", "mail_notes_summary_mode"),
        route="early",
    ),
    SettingsSurface(
        id="passwords",
        label="Passwords",
        settings_path="Settings > Vault and the Passwords tab",
        hint="settings_list_logins lists login metadata (never secrets); settings_open_passwords_lane opens the Passwords tab; delete, update, never-save and import use confirm cards",
        tools=(
            "settings_list_logins",
            "settings_open_passwords_lane",
            "settings_prepare_delete_login",
            "settings_prepare_update_login",
            "settings_prepare_never_save",
            "settings_prepare_import_passwords",
        ),
        cards=("settings_status_card", "confirm_gate_card"),
        fallback_intents=(
            r"\b(?:saved|stored|my)\s+(?:passwords?|logins?)\b",
            r"\bpassword\s+(?:manager|vault|tab)\b",
            r"\bpasswords?\s+(?:lane|list)\b",
            r"\bimport\s+(?:my\s+)?passwords?\b",
        ),
        exclude_intents=(r"\b(?:mail|email|imap|smtp|api\s*key|app\s+password)\b",),
        eval_prompts=(EvalPrompt("open my saved passwords", "settings_open_passwords_lane", "settings_status_card"),),
        ui_sections=("vault",),
        ui_anchors=("kb-open-passwords-lane-btn",),
        route="early",
    ),
    SettingsSurface(
        id="profiles",
        label="Profiles",
        settings_path="Settings > Profiles",
        hint="settings_list_profiles, settings_prepare_create_profile, settings_prepare_unlock_or_switch_profile (PIN cards; never ask for the PIN in chat)",
        tools=("settings_list_profiles", "settings_prepare_create_profile", "settings_prepare_unlock_or_switch_profile"),
        cards=("profile_create_card", "profile_unlock_card"),
        fallback_intents=(
            r"\b(?:create|new|make)\s+(?:a\s+)?(?:[a-z]+\s+){0,2}profile\b",
            r"\b(?:unlock|switch\s+to|open|load)\s+(?:my\s+)?profile\b",
            r"\bprofiles?\b",
        ),
        eval_prompts=(
            EvalPrompt("create profile Work", "settings_prepare_create_profile", "profile_create_card"),
            EvalPrompt("Create a new profile", "settings_prepare_create_profile", "profile_create_card"),
            EvalPrompt("which profiles do I have?", "settings_list_profiles", ""),
        ),
        ui_sections=("profiles",),
        route="branch",
    ),
    # --- History & search ---------------------------------------------------------------------------------------
    SettingsSurface(
        id="search_engine",
        label="Search engine & agent web search",
        settings_path="Settings > History > Search engine",
        hint="call settings_get_search_settings (engine, how agent web search runs, Kagi login opt-in; all changed in Settings)",
        tools=("settings_get_search_settings",),
        cards=("settings_status_card", "profile_unlock_card", "profile_create_card"),
        fallback_intents=(
            r"\bsearch\s+engines?\b",
            r"\b(?:default|which|what)\s+search\b(?!\s+api)",
            r"\bagent(?:'s)?\s+(?:web\s+)?search\b",
            r"\b(?:web\s+)?search\s+(?:capture|backend)\b",
            r"\bkagi\b",
            r"\b(?:duckduckgo|startpage|ecosia|brave\s+search|bing)\b",
            r"\bsearch\s+suggestions?\b",
        ),
        exclude_intents=(r"\bsearch\s+api\b", r"\bsearch\s+personali[sz]ation\b"),
        eval_prompts=(
            EvalPrompt("which search engine does the agent use?", "settings_get_search_settings", "settings_status_card"),
            EvalPrompt("use my Kagi login for agent search", "settings_get_search_settings", "settings_status_card"),
        ),
        ui_sections=("history",),
        ui_anchors=("kb-history-engine",),
        settings_keys=("search_engine", "remote_suggest", "agent_kagi_session"),
        route="early",
    ),
    SettingsSurface(
        id="history",
        label="Browsing history",
        settings_path="Settings > History",
        hint="settings_get_history_settings reads keep history / retention / suggestions; settings_prepare_clear_history(range) shows a confirm card; turning history off or retention changes stay in Settings",
        tools=("settings_get_history_settings", "settings_prepare_clear_history"),
        cards=("settings_status_card", "confirm_gate_card", "profile_unlock_card", "profile_create_card"),
        fallback_intents=(
            r"\b(?:browsing\s+)?history\b",
            r"\brecently\s+closed\s+tabs\b",
            r"\bbrowsing\s+data\b",
        ),
        eval_prompts=(
            EvalPrompt("clear my history from today", "settings_prepare_clear_history", "confirm_gate_card"),
            EvalPrompt("how long do you keep my browsing history?", "settings_get_history_settings", "settings_status_card"),
        ),
        ui_sections=("history",),
        ui_anchors=("kb-history-enabled", "kb-history-retention", "kb-history-clear-btn"),
        settings_keys=("enabled", "retention_days", "suggest_pages", "suggest_queries", "hide_sensitive"),
        route="early",
    ),
    # --- Keyboard shortcuts (src/keys.ts) -----------------------------------------------------------------------
    SettingsSurface(
        id="shortcuts",
        label="Keyboard shortcuts",
        settings_path="Keyboard (src/keys.ts)",
        hint="call settings_list_shortcuts (optional query) for the keys; they are fixed, not configurable",
        tools=("settings_list_shortcuts",),
        cards=("shortcuts_card",),
        fallback_intents=(
            r"\b(?:keyboard\s+)?shortcuts?\b",
            r"\bhot\s*keys?\b",
            r"\bkey\s*(?:bindings?|combos?|combination)\b",
            r"\bkeyboard\s+(?:commands?|keys?)\b",
            r"\bwhich\s+keys?\b",
            r"\btastenk(?:ü|ue)rzel",
            r"\braccourcis?\s+clavier\b",
            r"\batajos?\s+de\s+teclado\b",
            r"горяч\w*\s+клавиш",
        ),
        eval_prompts=(
            EvalPrompt("what's the shortcut for a new note?", "settings_list_shortcuts", "shortcuts_card"),
            EvalPrompt("list keyboard shortcuts", "settings_list_shortcuts", "shortcuts_card"),
        ),
        ui_anchors=(),
        route="early",
    ),
    # --- Notifications, telemetry, translation, language ----------------------------------------------------------
    SettingsSurface(
        id="notifications",
        label="Notifications",
        settings_path="Settings > Notifications",
        hint="settings_get_notification_settings reads banners, Do Not Disturb and site permissions; settings_prepare_set_site_notification_permission shows a confirm card",
        tools=("settings_get_notification_settings", "settings_prepare_set_site_notification_permission"),
        cards=("settings_status_card", "confirm_gate_card"),
        fallback_intents=(
            r"\bnotifications?\b",
            r"\bdo\s+not\s+disturb\b",
            r"\bdnd\b",
            r"\bnotification\s+banners?\b",
        ),
        eval_prompts=(
            EvalPrompt("turn on do not disturb", "settings_get_notification_settings", "settings_status_card"),
            EvalPrompt("which sites can send me notifications?", "settings_get_notification_settings", "settings_status_card"),
        ),
        ui_sections=("notifications",),
        ui_anchors=("kb-notif-master", "kb-notif-dnd"),
        route="early",
    ),
    SettingsSurface(
        id="telemetry",
        label="Telemetry, routing & feedback",
        settings_path="Settings > Telemetry",
        hint="settings_manage_telemetry_and_feedback (summary, hosted sync, bug report popup, routing reset confirm)",
        tools=("settings_manage_telemetry_and_feedback",),
        cards=("telemetry_feedback_card", "confirm_gate_card"),
        fallback_intents=(
            r"\btelemetry\b",
            r"\bdiagnostics?\b",
            r"\bbug\s*report\b",
            r"\breport\s+(?:a\s+)?bug\b",
            r"\bfeature\s+request\b",
            r"\bsend\s+feedback\b",
            r"\b(?:effort\s+)?routing\s+policy\b",
        ),
        eval_prompts=(EvalPrompt("telemetry status", "settings_manage_telemetry_and_feedback", "telemetry_feedback_card"),),
        ui_sections=("telemetry",),
        ui_anchors=("kb-telemetry-feedback-btn",),
        chat_writes=("settings_manage_telemetry_and_feedback",),
    ),
    SettingsSurface(
        id="content_translation",
        label="Mail & News translation",
        settings_path="Settings > Translation",
        hint="settings_manage_content_translation (auto-translate Mail and News, known languages)",
        tools=("settings_manage_content_translation",),
        cards=("content_translation_card",),
        fallback_intents=(r"\bauto[\s_-]*translat", r"\bknown\s+languages?\b", r"\bcontent\s+translation\b"),
        eval_prompts=(EvalPrompt("is auto translate on for mail?", "settings_manage_content_translation", "content_translation_card"),),
        ui_sections=("translation",),
        chat_writes=("settings_manage_content_translation",),
    ),
    SettingsSurface(
        id="language",
        label="Interface language",
        settings_path="Settings > App-wide > Language",
        hint="settings_get_language_status reads it; settings_switch_language / settings_prepare_language_translation switch or translate the UI; settings_set_ui_translation_override fixes one label",
        tools=(
            "settings_get_language_status",
            "settings_switch_language",
            "settings_prepare_language_translation",
            "settings_set_ui_translation_override",
        ),
        cards=("locale_translate_card",),
        fallback_intents=(
            r"\b(?:ui|interface|app|display|browser)\s+language\b",
            r"\bwhat\s+language\b",
            r"\btranslate\s+(?:the\s+)?(?:ui|interface|app|browser)\b",
        ),
        eval_prompts=(
            EvalPrompt("what language is the interface in?", "settings_get_language_status", ""),
            EvalPrompt("switch the interface language to English", "settings_switch_language", ""),
        ),
        chat_writes=("settings_switch_language", "settings_prepare_language_translation", "settings_set_ui_translation_override"),
        route="early",
    ),
    # --- App-wide ------------------------------------------------------------------------------------------------
    SettingsSurface(
        id="appearance",
        label="Theme & layout",
        settings_path="Settings > App-wide",
        hint="settings_manage_appearance (theme system/light/dark, layout floating/flush)",
        tools=("settings_manage_appearance",),
        cards=("appearance_card",),
        fallback_intents=(
            r"\btheme\b",
            r"\bdark\s+mode\b",
            r"\blight\s+mode\b",
            r"\bfloating\s+layout\b",
            r"\bflush\s+layout\b",
            r"\bappearance\b",
        ),
        eval_prompts=(EvalPrompt("switch to dark mode", "settings_manage_appearance", "appearance_card"),),
        chat_writes=("settings_manage_appearance",),
    ),
    SettingsSurface(
        id="updates",
        label="App updates",
        settings_path="Settings > App-wide > Updates",
        hint="settings_manage_app_updates (status, auto-check and background download toggles, check now, install)",
        tools=("settings_manage_app_updates",),
        cards=("app_updates_card",),
        fallback_intents=(
            r"\bauto[\s_-]*updates?\b",
            r"\bapp\s+updates?\b",
            r"\bcheck\s+for\s+updates?\b",
            r"\bbackground\s+(?:update|download)",
        ),
        eval_prompts=(
            EvalPrompt("are app updates automatic?", "settings_manage_app_updates", "app_updates_card"),
            EvalPrompt("are auto updates on?", "settings_manage_app_updates", "app_updates_card"),
        ),
        chat_writes=("settings_manage_app_updates",),
    ),
    # --- Models, providers, accounts -------------------------------------------------------------------------------
    SettingsSurface(
        id="models",
        label="Models & API keys",
        settings_path="Settings > Models",
        hint="settings_get_model_roles / settings_set_model_roles (exact model ids); settings_stage_api_key_or_env opens a key card (never paste keys in chat)",
        tools=("settings_get_model_roles", "settings_set_model_roles", "settings_stage_api_key_or_env"),
        cards=("vault_secret_input_card",),
        fallback_intents=(r"\bmodels?\b", r"\bapi\s*key\b", r"\b(?:gemma|planck|hertz|llm|gemini|mistral|openai|anthropic)\b"),
        settings_keys=("model_roles",),
        eval_prompts=(
            EvalPrompt("which model is used for chat?", "settings_get_model_roles", ""),
            EvalPrompt("add gemini api key", "settings_stage_api_key_or_env", "vault_secret_input_card"),
            # v0.46 E5: "all roles" / "everywhere" must update all seven roles.
            EvalPrompt("use mistral medium everywhere", "settings_set_model_roles", "settings_status_card"),
            EvalPrompt("set all model roles to mistral medium", "settings_set_model_roles", "settings_status_card"),
        ),
        ui_sections=("models",),
        chat_writes=("settings_set_model_roles",),
    ),
    SettingsSurface(
        id="providers",
        label="Action providers",
        settings_path="Settings > Action Providers",
        hint="settings_list_providers; settings_infer_and_prepare_provider previews a provider card; settings_delete_resource_confirm removes with a confirm card",
        tools=("settings_list_providers", "settings_infer_and_prepare_provider", "settings_delete_resource_confirm"),
        cards=("provider_preview_card", "confirm_gate_card"),
        fallback_intents=(r"\bproviders?\b", r"\bsearch\s+api\b"),
        eval_prompts=(EvalPrompt("list my action providers", "settings_list_providers", ""),),
        ui_sections=("providers",),
    ),
    SettingsSurface(
        id="mail",
        label="Mail accounts",
        settings_path="Settings > Mail",
        hint="settings_list_mail_accounts; settings_prepare_add_mail_account opens the account card",
        tools=("settings_list_mail_accounts", "settings_prepare_add_mail_account"),
        cards=("mail_account_card",),
        fallback_intents=(r"\b(?:mail|email|imap|pop3)\s+accounts?\b",),
        eval_prompts=(EvalPrompt("add mail account", "settings_prepare_add_mail_account", "mail_account_card"),),
        ui_sections=("mail",),
    ),
    SettingsSurface(
        id="google_oauth",
        label="Google account",
        settings_path="Settings > Mail > Google",
        hint="settings_configure_google_oauth (staged client_secret file), settings_start_google_oauth, settings_refresh_or_disconnect_google (confirm card)",
        tools=("settings_configure_google_oauth", "settings_start_google_oauth", "settings_refresh_or_disconnect_google"),
        cards=("google_oauth_connect_card", "confirm_gate_card"),
        fallback_intents=(r"\b(?:google|oauth|client[\s_-]*secret|gmail)\b",),
        eval_prompts=(EvalPrompt("connect my google account", "", "google_oauth_connect_card"),),
        ui_anchors=("kb-google-oauth-card",),
    ),
    SettingsSurface(
        id="drives",
        label="Cloud drives",
        settings_path="Settings > Cloud Drives",
        hint="settings_get_summary(section=drives) reads Google Drive / OneDrive status; connecting happens in Settings or via the Google card",
        tools=("settings_get_summary",),
        cards=(),
        fallback_intents=(r"\b(?:drive|drives|google\s+drive|onedrive)\b",),
        eval_prompts=(EvalPrompt("check drives", "settings_get_summary", ""),),
        ui_sections=("drives",),
    ),
    SettingsSurface(
        id="indexing",
        label="Bookmark indexing",
        settings_path="Settings > Indexing",
        hint="call settings_open_section(surface=indexing) to open the list of indexed bookmarks",
        tools=("settings_open_section",),
        cards=("settings_status_card",),
        fallback_intents=(
            r"\bbookmarks?\b.{0,40}\bindex",
            r"\bindex\w*\b.{0,40}\bbookmarks?\b",
            r"\bbookmark\s+indexing\b",
        ),
        eval_prompts=(EvalPrompt("which bookmarks are indexed?", "settings_open_section", "settings_status_card"),),
        ui_sections=("indexing",),
        route="early",
    ),
    # --- News & directory --------------------------------------------------------------------------------------------
    SettingsSurface(
        id="news",
        label="News topics, sources & trust",
        settings_path="News Settings",
        hint="news_settings_* tools (topics, RSS feeds, trust overrides, followed stories, perspectives, feed sync)",
        tools=(
            "news_settings_get_summary",
            "news_settings_list_sources",
            "news_settings_suggest_sources",
            "news_settings_manage_source_feed",
            "news_settings_set_source_trust",
            "news_settings_suggest_topics",
            "news_settings_manage_topic",
            "news_settings_manage_followed_story",
            "news_settings_compare_perspectives",
            "news_settings_capture_interest_sources",
        ),
        cards=(
            "news_settings_status_card",
            "news_topic_suggestions_card",
            "news_source_suggestions_card",
            "news_perspectives_preview_card",
            "news_source_trust_card",
            "news_add_feed_card",
            "confirm_gate_card",
        ),
        fallback_intents=(r"\b(?:topics?|feeds?|rss|sources?|outlets?|followed\s+stor(?:y|ies)|trust)\b",),
        eval_prompts=(EvalPrompt("what topics am I tracking?", "news_settings_get_summary", "news_settings_status_card"),),
        chat_writes=(
            "news_settings_manage_source_feed",
            "news_settings_set_source_trust",
            "news_settings_manage_topic",
            "news_settings_manage_followed_story",
            "news_settings_capture_interest_sources",
        ),
    ),
    SettingsSurface(
        id="directory",
        label="Capabilities & summary",
        settings_path="Settings chat",
        hint="settings_list_capabilities lists tools and surfaces; settings_get_summary(section) summarizes; settings_inspect_staged_file reads a dropped .json/.env",
        tools=("settings_list_capabilities", "settings_get_summary", "settings_inspect_staged_file", "settings_open_section"),
        cards=("settings_status_card",),
        fallback_intents=(r"\bcapabilit", r"\bwhat\s+(?:settings?\s+)?can\s+you\s+(?:do|change|configure|manage)\b"),
        eval_prompts=(EvalPrompt("what settings can you change?", "settings_list_capabilities", ""),),
    ),
)

SURFACES_BY_ID: dict[str, SettingsSurface] = {s.id: s for s in SURFACES}

# Fallback priority for `route="early"` rows (after device unlock, before create / unlock / generic profile branches).
# Specific asks come first: "shortcut to open history" is a shortcut question, "search history" is history.
EARLY_ROUTE_ORDER: tuple[str, ...] = (
    "profile_photo",
    "shortcuts",
    "lock",
    "personalization",
    "passwords",
    "search_engine",
    "history",
    "notifications",
    "language",
    "indexing",
)


def _edit_distance(a: str, b: str, cap: int) -> int:
    """Levenshtein distance, stopping early once every path exceeds `cap`."""
    if abs(len(a) - len(b)) > cap:
        return cap + 1
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, start=1):
        cur = [i] + [0] * len(b)
        for j, cb in enumerate(b, start=1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb))
        if min(cur) > cap:
            return cap + 1
        prev = cur
    return prev[-1]


# Real words one edit away from a short keyword ("touched" vs "touchid"): never treated as typos.
_FUZZY_STOPWORDS = frozenset({"touched", "touches", "faced", "facet", "fingerprinted"})


def fuzzy_keyword_hit(text: str, keywords: tuple[tuple[str, int, int], ...]) -> bool:
    words = [w for w in re.findall(r"[a-zà-ÿа-яё]+", (text or "").lower()) if w not in _FUZZY_STOPWORDS]
    pairs = [words[i] + words[i + 1] for i in range(len(words) - 1)]
    for kw, tol_word, tol_pair in keywords:
        for cands, tol in ((words, tol_word), (pairs, tol_pair)):
            for c in cands:
                if c == kw or (tol and len(c) >= 5 and _edit_distance(c, kw, tol) <= tol):
                    return True
    return False


def surface_matches(surface: SettingsSurface, text: str) -> bool:
    """True when `text` hits one of the surface's fallback intents (or typo-tolerant keywords) and no exclusion."""
    q = (text or "").strip()
    if not q:
        return False
    if any(re.search(p, q, re.IGNORECASE) for p in surface.exclude_intents):
        return False
    if any(re.search(p, q, re.IGNORECASE) for p in surface.fallback_intents):
        return True
    return bool(surface.fuzzy_keywords) and fuzzy_keyword_hit(q, surface.fuzzy_keywords)

# Settings sections without a dedicated card kind fall back to the generic deep-link card of `settings_open_section`.
SECTION_DEEPLINKS: dict[str, tuple[str, str]] = {
    # surface id -> (accordion key, scroll target id)
    s.id: (s.ui_sections[0] if s.ui_sections else "", s.ui_anchors[0] if s.ui_anchors else "")
    for s in SURFACES
    if s.ui_sections or s.ui_anchors
}

# Cards a Settings turn may emit that do not belong to one surface.
SHARED_CARD_KINDS: tuple[str, ...] = ("confirm_gate_card", "clarify_card", "settings_status_card")

PROMPT_BLOCK_MAX_CHARS = 5400

# Facts the model got wrong in real Settings chats (v0.46 E4 / E5). Always included, in both prompt variants.
PROMPT_FACTS: tuple[str, ...] = (
    "- FACT: Touch ID / Windows Hello is turned on per profile in Settings > Profiles after that profile is unlocked; creating a new profile does not turn it on, and an unlocked profile needs no unlock card.",
    "- FACT: never invent profile names; use names from settings_list_profiles or the user's own words.",
    "- FACT: never say a setting changed, or that all model roles changed, unless this turn's tool result shows it (check `roles_not_matching`).",
)
PROMPT_BLOCK_COMPACT_MAX_CHARS = 3200


def get_surface(surface_id: str) -> SettingsSurface | None:
    return SURFACES_BY_ID.get(str(surface_id or "").strip().lower())


def all_card_kinds() -> list[str]:
    out: list[str] = []
    for s in SURFACES:
        for c in (*s.cards, *SHARED_CARD_KINDS):
            if c not in out:
                out.append(c)
    return sorted(out)


def describe_surfaces() -> list[dict[str, Any]]:
    """Compact machine-readable rows for `settings_list_capabilities` and MCP introspection."""
    return [
        {
            "id": s.id,
            "label": s.label,
            "settings_path": s.settings_path,
            "tools": list(s.tools),
            "cards": list(s.cards),
            "chat_can_change": list(s.chat_writes),
        }
        for s in SURFACES
    ]


def format_surface_prompt_block(*, compact: bool = False, max_chars: int | None = None) -> str:
    """Model-facing Settings map generated from `SURFACES` (bounded). Adding a row updates what the model is told.

    `compact` (local 4B models, which already get every tool signature) lists label and tools only.
    """
    cap = int(max_chars or (PROMPT_BLOCK_COMPACT_MAX_CHARS if compact else PROMPT_BLOCK_MAX_CHARS))
    head = (
        "SETTINGS SURFACES (each Settings area and the tool that reaches it; call the tool before answering, and only "
        "say a card or button is shown below when a tool result in this turn reports `ui_card_emitted`):"
    )
    lines = [head, *PROMPT_FACTS]
    used = len(head) + sum(1 + len(f) for f in PROMPT_FACTS)
    for s in SURFACES:
        short = f"- {s.label}: {', '.join(s.tools[:3])}."
        line = short if compact else f"- {s.label} ({s.settings_path}): {s.hint}."
        if used + 1 + len(line) > cap:
            line = short
            if used + 1 + len(line) > cap:
                break
        lines.append(line)
        used += 1 + len(line)
    return "\n".join(lines)
