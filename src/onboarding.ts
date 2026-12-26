import { icon } from "./design-system/icons";
import { apiListConversations } from "./api";
import { getUiLocale, t, tCount, tDynamic, type UiKey } from "./i18n";
import { ONBOARDING_TOUR_STOPS } from "./onboarding_steps";
import {
  bindProfileUploadSectionEvents,
  renderProfileUploadSectionHtml,
} from "./profile_prompt";
import {
  escapeHtml,
  getOnboardingInstallState,
  hasAnyGenerativeModelConfigured,
  isAppLocked,
  isGuestSession,
  MOD_LABEL,
  setRailAccordionPref,
  state,
} from "./state";
import type { CloudProviderInfo, CloudModelInfo, HfDownloadJob } from "./types";

export interface OnboardingActions {
  onCreateProfile: (name: string, pin: string, keepGuestChats?: boolean) => void | Promise<void>;
  onImportProfileFile: (
    bundleB64: string,
    pin: string,
    localPin?: string
  ) => void | Promise<void>;
  onStartDemoMode: () => void;
  onSaveCloudModelKey: (
    providerId: string,
    apiKey: string
  ) => Promise<{ ok: boolean; error?: string }>;
  onSelectChatModel: (modelId: string) => Promise<void>;
  onStartHfDownload: (payload: {
    repo_id: string;
    token?: string;
    use_as_chat?: boolean;
  }) => Promise<void>;
  onCancelHfDownload: (downloadId: string) => Promise<void>;
  onLinkExistingLocalFolder: () => Promise<void>;
  onFinishModelSetup: () => void;
  onSetTourStep: (step: number | null, reachedEnd?: boolean) => void;
  onRenderRail?: () => void;
  /** v0.42 A10: language chosen in Welcome (`auto` = system detection, no background translation). */
  onSelectLanguage?: (lang: string, auto: boolean) => void | Promise<void>;
}

const ONBOARD_LOCAL_PRESETS = [
  {
    repo_id: "google/gemma-4-E4B-it",
    label: "Gemma 4 E4B IT",
    approx_size: "~15.3 GB",
    gated: true,
    notesKey: "onboard.preset_note_gemma4",
  },
  {
    repo_id: "google/gemma-3-4b-it",
    label: "Gemma 3 4B IT",
    approx_size: "~8.0 GB",
    gated: true,
    notesKey: "onboard.preset_note_gemma3",
  },
  {
    repo_id: "Qwen/Qwen2.5-1.5B-Instruct",
    label: "Qwen 2.5 1.5B Instruct",
    approx_size: "~3.1 GB",
    gated: false,
    notesKey: "onboard.preset_note_qwen",
  },
  {
    repo_id: "HuggingFaceTB/SmolLM2-1.7B-Instruct",
    label: "SmolLM2 1.7B Instruct",
    approx_size: "~3.4 GB",
    gated: false,
    notesKey: "onboard.preset_note_smollm",
  },
] as const;

// v0.42 A1/A7: the re-anchored tour comes from the registry (src/onboarding_steps.ts).
const TOUR_STEPS = ONBOARDING_TOUR_STOPS;

let onboardingCloudConnecting = false;
let onboardingCloudError = "";
let onboardingCloudKeyDraft = "";
let onboardingHfTokenDraft = "";
let onboardingCreateNameDraft = "";

function getCloudProvidersForOnboarding(): CloudProviderInfo[] {
  const cfg = state.modelConfig ?? state.sidecar.model_config ?? null;
  if (cfg?.cloud_providers && cfg.cloud_providers.length > 0) {
    return cfg.cloud_providers;
  }
  return [
    {
      id: "gemini",
      label: t("onboard.provider_gemini"),
      env_key: "GEMINI_API_KEY",
      host: "generativelanguage.googleapis.com",
      placeholder: "AIzaSy...",
      configured: false,
      key_source: "none",
      masked_key: "",
      models: [],
      privacy_disclosure: t("settings.cloud_disclosure", {
        host: "generativelanguage.googleapis.com",
      }),
    },
    {
      id: "anthropic",
      label: t("onboard.provider_anthropic"),
      env_key: "ANTHROPIC_API_KEY",
      host: "api.anthropic.com",
      placeholder: "sk-ant-...",
      configured: false,
      key_source: "none",
      masked_key: "",
      models: [],
      privacy_disclosure: t("settings.cloud_disclosure", {
        host: "api.anthropic.com",
      }),
    },
    {
      id: "openai",
      label: t("onboard.provider_openai"),
      env_key: "OPENAI_API_KEY",
      host: "api.openai.com",
      placeholder: "sk-proj-...",
      configured: false,
      key_source: "none",
      masked_key: "",
      models: [],
      privacy_disclosure: t("settings.cloud_disclosure", {
        host: "api.openai.com",
      }),
    },
    {
      id: "mistral",
      label: t("onboard.provider_mistral"),
      env_key: "MISTRAL_API_KEY",
      host: "api.mistral.ai",
      placeholder: "mistral-...",
      configured: false,
      key_source: "none",
      masked_key: "",
      models: [],
      privacy_disclosure: t("settings.cloud_disclosure", {
        host: "api.mistral.ai",
      }),
    },
  ];
}

function getLocalPresetsForOnboarding() {
  const cfg = state.modelConfig ?? state.sidecar.model_config ?? null;
  const catalog = cfg?.local_models?.hf_catalog ?? [];
  const byRepo = new Map<
    string,
    {
      repo_id: string;
      label: string;
      approx_size: string;
      gated: boolean;
      notes: string;
    }
  >();
  for (const item of ONBOARD_LOCAL_PRESETS) {
    byRepo.set(item.repo_id, {
      repo_id: item.repo_id,
      label: item.label,
      approx_size: item.approx_size,
      gated: item.gated,
      notes: t(item.notesKey),
    });
  }
  for (const item of catalog) {
    if (!byRepo.has(item.repo_id)) {
      byRepo.set(item.repo_id, {
        repo_id: item.repo_id,
        label: item.label,
        approx_size: item.approx_size,
        gated: Boolean(item.gated),
        notes: item.notes,
      });
    }
  }
  return Array.from(byRepo.values());
}

/**
 * v0.42 A8 (D10): the chat model a new cloud key selects. The sidecar marks one `recommended` model per provider;
 * fallback is the cheapest general chat model by price tier, then the first entry. Never `models[0]` by position alone.
 */
export function pickRecommendedCloudModel(prov: CloudProviderInfo | null | undefined): string {
  const models: CloudModelInfo[] = prov?.models ?? [];
  if (models.length === 0) return "";
  const rec = prov?.recommended_model;
  if (rec && models.some((m) => m.id === rec)) return rec;
  const flagged = models.find((m) => m.recommended);
  if (flagged) return flagged.id;
  const tiered = models
    .map((m, i) => ({ m, i, tier: Number.isFinite(Number(m.price_tier)) ? Number(m.price_tier) : 2 }))
    .sort((a, b) => a.tier - b.tier || a.i - b.i);
  return tiered[0]?.m.id ?? models[0].id;
}

/** v0.42 A6: the localized cloud disclosure (same `settings.cloud_disclosure` string as Settings). */
export function providerDisclosureText(prov: CloudProviderInfo | null | undefined): string {
  if (!prov) return "";
  const host = prov.disclosure_params?.host || prov.host || "";
  const provider = prov.disclosure_params?.provider || prov.label || "";
  return tDynamic(prov.disclosure_key || "settings.cloud_disclosure", t("settings.cloud_disclosure", { host }), { host, provider });
}

/** v0.42 A10: languages offered in Welcome (native names; the UI catalog is translated by the i18n pipeline). */
export const ONBOARDING_LANGUAGES: Array<{ code: string; native: string }> = [
  { code: "en", native: "English" },
  { code: "de", native: "Deutsch" },
  { code: "fr", native: "Français" },
  { code: "es", native: "Español" },
  { code: "it", native: "Italiano" },
  { code: "pt", native: "Português" },
  { code: "nl", native: "Nederlands" },
  { code: "pl", native: "Polski" },
  { code: "sv", native: "Svenska" },
  { code: "tr", native: "Türkçe" },
  { code: "uk", native: "Українська" },
  { code: "ru", native: "Русский" },
  { code: "ar", native: "العربية" },
  { code: "he", native: "עברית" },
  { code: "hi", native: "हिन्दी" },
  { code: "ja", native: "日本語" },
  { code: "ko", native: "한국어" },
  { code: "zh", native: "中文" },
];

/** First supported tag from `navigator.languages` (then `navigator.language`), else "en". */
export function detectSystemLanguage(): string {
  const supported = new Set(ONBOARDING_LANGUAGES.map((l) => l.code));
  const tags: string[] = [];
  try {
    if (typeof navigator !== "undefined") {
      for (const tag of navigator.languages ?? []) tags.push(tag);
      if (navigator.language) tags.push(navigator.language);
    }
  } catch {
    // Ignore navigator access errors
  }
  for (const raw of tags) {
    const base = String(raw || "").toLowerCase().split(/[-_]/)[0];
    if (supported.has(base)) return base;
  }
  return "en";
}

/** Value preselected in the language select: the active locale once chosen, else the detected system language. */
export function onboardingLanguageSelection(): string {
  const active = (getUiLocale() || "en").toLowerCase().split(/[-_]/)[0];
  if (getOnboardingInstallState().language_done || active !== "en") return active;
  return detectSystemLanguage();
}

let autoLanguageApplied = false;

export function renderOnboardingLanguageSelectHtml(disabled = false): string {
  const sel = onboardingLanguageSelection();
  return `
    <div class="ob-lang">
      <span class="ob-wordmark"><span class="ob-mark" aria-hidden="true"></span>Satz</span>
      <label class="ob-sr-only" for="onboard-lang-select">${escapeHtml(t("onboard.language_label"))}</label>
      <select id="onboard-lang-select" class="select" aria-label="${escapeHtml(t("onboard.language_label"))}" ${disabled ? "disabled" : ""}>
        ${ONBOARDING_LANGUAGES.map(
          (l) => `<option value="${escapeHtml(l.code)}" ${l.code === sel ? "selected" : ""}>${escapeHtml(l.native)}</option>`
        ).join("")}
      </select>
    </div>
  `;
}

export function bindOnboardingLanguageSelect(
  root: ParentNode,
  onSelect: ((lang: string, auto: boolean) => void | Promise<void>) | undefined
): void {
  const sel = root.querySelector("#onboard-lang-select") as HTMLSelectElement | null;
  if (!sel || !onSelect) return;
  sel.addEventListener("change", () => {
    void onSelect(sel.value, false);
  });
  // System detection applies once per install, locally (no background translation is started for it).
  const detected = sel.value;
  if (!autoLanguageApplied && !getOnboardingInstallState().language_done && detected !== "en" && getUiLocale() === "en") {
    autoLanguageApplied = true;
    void onSelect(detected, true);
  }
}

const FOCUSABLE_SEL =
  'button:not([disabled]), [href], input:not([disabled]):not([type="hidden"]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

/** v0.42 A9: keep Tab focus inside the dialog (ARIA dialog pattern). */
export function trapOnboardingFocus(dialog: HTMLElement): void {
  dialog.addEventListener("keydown", (e) => {
    if (e.key !== "Tab") return;
    const items = Array.from(dialog.querySelectorAll<HTMLElement>(FOCUSABLE_SEL)).filter(
      (el) => !el.hidden && el.offsetParent !== null
    );
    if (items.length === 0) {
      e.preventDefault();
      dialog.focus();
      return;
    }
    const first = items[0];
    const last = items[items.length - 1];
    const active = document.activeElement as HTMLElement | null;
    const inside = Boolean(active && dialog.contains(active));
    if (e.shiftKey && (active === first || !inside)) {
      e.preventDefault();
      last.focus();
    } else if (!e.shiftKey && (active === last || !inside)) {
      e.preventDefault();
      first.focus();
    }
  });
}

/** v0.42 A9: arrow keys move between tabs (mirrored in RTL), ARIA tabs pattern with roving tabindex. */
export function bindOnboardingTablistKeys(root: ParentNode): void {
  root.querySelectorAll<HTMLElement>('[role="tablist"]').forEach((list) => {
    list.addEventListener("keydown", (e) => {
      if (e.key !== "ArrowRight" && e.key !== "ArrowLeft" && e.key !== "Home" && e.key !== "End") return;
      const tabs = Array.from(list.querySelectorAll<HTMLElement>('[role="tab"]'));
      const i = tabs.indexOf(document.activeElement as HTMLElement);
      if (i < 0) return;
      e.preventDefault();
      const rtl = getComputedStyle(list).direction === "rtl";
      let next = i;
      if (e.key === "Home") next = 0;
      else if (e.key === "End") next = tabs.length - 1;
      else next = (i + ((e.key === "ArrowRight") !== rtl ? 1 : -1) + tabs.length) % tabs.length;
      tabs[next].focus();
      tabs[next].click();
    });
  });
}

let onboardingReturnFocus: HTMLElement | null = null;

/** Remember the trigger that opened onboarding so focus returns to it on close (A9). */
export function rememberOnboardingReturnFocus(): void {
  const active = document.activeElement as HTMLElement | null;
  if (active && active !== document.body && !active.closest("#onboarding-overlay")) onboardingReturnFocus = active;
}

export function restoreOnboardingReturnFocus(): void {
  const el = onboardingReturnFocus;
  onboardingReturnFocus = null;
  if (el && document.contains(el)) {
    try {
      el.focus();
    } catch {
      // Ignore focus errors
    }
  }
}

let guestChatIdsFromStore: string[] = [];
let guestChatQueryInFlight = false;

export function guestEphemeralChatCount(): number {
  if (!isGuestSession()) return 0;
  const ids = new Set(state.conversations.filter((c) => c.ephemeral).map((c) => c.id));
  const active = state.activeDetail?.conversation;
  if (active?.ephemeral) ids.add(active.id);
  for (const id of guestChatIdsFromStore) ids.add(id);
  return ids.size;
}

/** Ask the store for this guest session's chats once per Create view, so "keep these chats" counts them all. */
export function refreshGuestChatCount(rerender: () => void): void {
  if (!isGuestSession() || guestChatQueryInFlight) return;
  guestChatQueryInFlight = true;
  void apiListConversations("guest")
    .then((rows) => {
      const next = rows.filter((c) => c.ephemeral).map((c) => c.id);
      const changed = next.join(",") !== guestChatIdsFromStore.join(",");
      guestChatIdsFromStore = next;
      if (changed && isGuestSession()) rerender();
    })
    .finally(() => {
      guestChatQueryInFlight = false;
    });
}

function renderOnboardingDownloadsHtml(downloads: HfDownloadJob[]): string {
  if (!downloads || downloads.length === 0) return "";
  return `
    <div class="onboard-dl-list">
      ${downloads
        .slice(0, 3)
        .map((dl) => {
          const isActive = dl.state === "queued" || dl.state === "downloading";
          const pct = Math.max(0, Math.min(100, Number(dl.pct ?? 0)));
          const detail = dl.current_file || dl.error || dl.state;
          return `
            <div class="source-row">
              <div class="source-row-top">
                <span class="truncate">${escapeHtml(
                  t("settings.lm_hf_dl_progress", {
                    repo: dl.repo_id,
                    state: dl.state,
                    pct: pct.toFixed(1),
                    done: dl.files_done,
                    total: dl.files_total,
                    file: detail,
                  })
                )}</span>
                ${
                  isActive
                    ? `<button type="button" class="btn btn--danger btn--s" data-onboard-hf-cancel="${escapeHtml(dl.download_id)}">${escapeHtml(t("settings.lm_hf_cancel_btn"))}</button>`
                    : ""
                }
              </div>
              <div class="lm-progress-track"><div class="lm-progress-fill" style="width:${pct}%"></div></div>
            </div>
          `;
        })
        .join("")}
    </div>
  `;
}

export function updateOnboardingDownloadsInPlace(
  actions: Pick<OnboardingActions, "onCancelHfDownload">
): boolean {
  const slot = document.getElementById("onboard-dl-slot");
  if (!slot) return false;
  const cfg = state.modelConfig ?? state.sidecar.model_config ?? null;
  const downloads =
    state.hfDownloads.length > 0
      ? state.hfDownloads
      : (cfg?.local_models?.downloads ?? []);
  slot.innerHTML = renderOnboardingDownloadsHtml(downloads);
  slot
    .querySelectorAll<HTMLButtonElement>("[data-onboard-hf-cancel]")
    .forEach((btn) => {
      btn.addEventListener("click", () => {
        const dlId = btn.getAttribute("data-onboard-hf-cancel") ?? "";
        if (dlId) void actions.onCancelHfDownload(dlId);
      });
    });
  return true;
}

export function renderOnboardingKeepChatsHtml(): string {
  const n = guestEphemeralChatCount();
  if (n <= 0) return "";
  return `<label class="kb-tel-toggle"><input id="onboard-keep-chats" type="checkbox" checked /><span>${escapeHtml(tCount("onboard.keep_chats", n))}</span></label>`;
}

function renderWelcomeStepHtml(): string {
  const mode = state.onboardingMode;
  const busy = Boolean(state.profileUnlocking);
  const dis = busy ? "disabled" : "";
  const errBanner = state.onboardingValidationMsg
    ? `<div class="banner danger" role="alert">${escapeHtml(state.onboardingValidationMsg)}</div>`
    : !busy && state.profileStatusMessage
      ? `<div class="banner ${state.profileStatusMessage.toLowerCase().startsWith("error") ? "danger" : "warn"}">${escapeHtml(state.profileStatusMessage)}</div>`
      : "";
  const panelId = mode === "create" ? "onboard-panel-create" : mode === "upload" ? "onboard-panel-upload" : "onboard-panel-demo";
  const tabId = mode === "create" ? "onboard-tab-create" : mode === "upload" ? "onboard-tab-upload" : "onboard-tab-demo";

  let bodyHtml = "";
  if (mode === "create") {
    bodyHtml = `
      <div class="section onboard-pane" role="tabpanel" id="${panelId}" aria-labelledby="${tabId}">
        <div class="muted">${escapeHtml(t("onboard.create_desc"))}</div>
        <div class="form-row">
          <input
            id="onboard-create-name"
            class="input"
            type="text"
            spellcheck="false"
            autocorrect="off"
            autocapitalize="off"
            aria-label="${escapeHtml(t("profile.name_placeholder"))}"
            value="${escapeHtml(onboardingCreateNameDraft)}"
            placeholder="${escapeHtml(t("profile.name_placeholder"))}"
            ${dis}
          />
          <input
            id="onboard-create-pin"
            class="input pin"
            type="password"
            inputmode="numeric"
            maxlength="6"
            spellcheck="false"
            autocorrect="off"
            autocapitalize="off"
            aria-label="${escapeHtml(t("profile.pin6_placeholder"))}"
            placeholder="${escapeHtml(t("profile.pin6_placeholder"))}"
            ${dis}
          />
        </div>
        ${renderOnboardingKeepChatsHtml()}
        <div class="onboard-actions-row">
          <button id="onboard-create-submit-btn" type="button" class="btn btn--primary" ${dis}>
            ${busy ? `<span class="satz-spinner" aria-hidden="true"></span>` : ""}
            <span>${escapeHtml(busy ? t("profile.creating") : t("onboard.create_btn"))}</span>
          </button>
        </div>
      </div>
    `;
  } else if (mode === "upload") {
    bodyHtml = `
      <div class="section onboard-pane" role="tabpanel" id="${panelId}" aria-labelledby="${tabId}">
        <div class="muted">${escapeHtml(t("onboard.upload_desc"))}</div>
        ${renderProfileUploadSectionHtml("onboard")}
      </div>
    `;
  } else {
    bodyHtml = `
      <div class="section onboard-pane" role="tabpanel" id="${panelId}" aria-labelledby="${tabId}">
        <div class="muted">${escapeHtml(t("onboard.demo_desc"))}</div>
        <div class="onboard-actions-row">
          <button id="onboard-demo-start-btn" type="button" class="btn btn--primary" ${dis}>
            ${icon("spark", "ico-sm")}
            <span>${escapeHtml(t("onboard.demo_btn"))}</span>
          </button>
        </div>
      </div>
    `;
  }

  const tab = (m: "create" | "upload" | "demo", id: string, ctl: string, label: string) =>
    `<button type="button" role="tab" id="${id}" aria-controls="${ctl}" data-onboard-mode="${m}" aria-selected="${mode === m ? "true" : "false"}" tabindex="${mode === m ? "0" : "-1"}" ${dis}>${escapeHtml(label)}</button>`;
  const hiddenPanels = (["create", "upload", "demo"] as const)
    .filter((m) => m !== mode)
    .map((m) => `<div role="tabpanel" id="onboard-panel-${m}" aria-labelledby="onboard-tab-${m}" hidden></div>`)
    .join("");

  return `
    ${renderOnboardingLanguageSelectHtml(busy)}
    <div class="card-h">
      ${icon("spark", "ico-sm")}
      <b id="onboard-dialog-title">${escapeHtml(t("onboard.welcome_title"))}</b>
      <span class="end badge soft">${escapeHtml(t("onboard.badge_step", { step: 1, total: 2 }))}</span>
    </div>
    <div class="muted">${escapeHtml(t("onboard.welcome_sub"))}</div>
    <div class="seg onboard-mode-tabs" role="tablist" aria-label="${escapeHtml(t("onboard.welcome_title"))}">
      ${tab("create", "onboard-tab-create", "onboard-panel-create", t("onboard.tab_create"))}
      ${tab("upload", "onboard-tab-upload", "onboard-panel-upload", t("onboard.tab_upload"))}
      ${tab("demo", "onboard-tab-demo", "onboard-panel-demo", t("onboard.tab_demo"))}
    </div>
    ${errBanner}
    ${bodyHtml}
    ${hiddenPanels}
  `;
}

function modelSetupContext() {
  const cfg = state.modelConfig ?? state.sidecar.model_config ?? null;
  const providers = getCloudProvidersForOnboarding();
  const selectedProv =
    providers.find((p) => p.id === state.onboardingCloudProviderId) ?? providers[0];
  const presets = getLocalPresetsForOnboarding();
  const selectedPreset =
    presets.find((p) => p.repo_id === state.onboardingLocalRepoId) ?? presets[0];
  const lm = cfg?.local_models ?? null;
  const downloads =
    state.hfDownloads.length > 0
      ? state.hfDownloads
      : (lm?.downloads ?? []);
  const hasActiveDownload = downloads.some(
    (d) => d.state === "queued" || d.state === "downloading"
  );
  return { cfg, providers, selectedProv, presets, selectedPreset, lm, downloads, hasActiveDownload };
}

export function onboardingModelStatus(): { hasModelConfigured: boolean; hasActiveDownload: boolean; hasCloudChat: boolean } {
  const { cfg, providers, hasActiveDownload } = modelSetupContext();
  const roleChat = cfg?.roles?.chat ?? state.selectedModel;
  const hasCloudChat = providers.some((p) => p.configured && p.models.some((m) => m.id === roleChat));
  return { hasModelConfigured: hasAnyGenerativeModelConfigured(cfg), hasActiveDownload, hasCloudChat };
}

/** Cloud model body (provider, key, model select preselected to the recommended model). Shared by v1 and v2. */
export function renderOnboardingCloudBodyHtml(): string {
  const { cfg, providers, selectedProv } = modelSetupContext();
  const models = selectedProv?.models ?? [];
  const envKey =
    selectedProv?.env_key ?? `${(selectedProv?.id ?? "cloud").toUpperCase()}_API_KEY`;
  const keyVal = onboardingCloudKeyDraft || selectedProv?.stored_key || "";
  const dis = onboardingCloudConnecting ? "disabled" : "";
  const roleChat = cfg?.roles?.chat ?? state.selectedModel;
  const selectedModelId = models.some((m) => m.id === roleChat) ? roleChat : pickRecommendedCloudModel(selectedProv);
  const disclosure = providerDisclosureText(selectedProv);
  return `
      <div class="section onboard-pane">
        <div class="muted">${escapeHtml(t("onboard.cloud_desc"))}</div>
        <div class="form-row">
          <div class="kb-form-field">
            <label for="onboard-cloud-provider-select">${escapeHtml(t("onboard.cloud_provider_label"))}</label>
            <select id="onboard-cloud-provider-select" class="select" ${dis}>
              ${providers
                .map(
                  (p) =>
                    `<option value="${escapeHtml(p.id)}" ${p.id === selectedProv?.id ? "selected" : ""}>${escapeHtml(p.label)}</option>`
                )
                .join("")}
            </select>
          </div>
        </div>
        ${disclosure ? `<div class="muted onboard-disclosure">${escapeHtml(disclosure)}</div>` : ""}
        <div class="form-row">
          <input
            id="onboard-cloud-key-input"
            class="input"
            type="password"
            spellcheck="false"
            autocorrect="off"
            autocapitalize="off"
            aria-label="${escapeHtml(t("onboard.cloud_key_label"))}"
            value="${escapeHtml(keyVal)}"
            placeholder="${escapeHtml(t("settings.paste_key_ph", { envKey, hint: selectedProv?.placeholder ?? "api key" }))}"
            ${dis}
          />
          <button id="onboard-cloud-vis-btn" type="button" class="btn" ${dis}>${escapeHtml(t("settings.show_key"))}</button>
          <button id="onboard-cloud-connect-btn" type="button" class="btn btn--primary" ${dis}>
            ${onboardingCloudConnecting ? `<span class="satz-spinner" aria-hidden="true"></span>` : ""}
            <span>${escapeHtml(onboardingCloudConnecting ? t("onboard.cloud_connecting") : t("onboard.cloud_connect_btn"))}</span>
          </button>
        </div>
        ${
          selectedProv?.configured && models.length > 0
            ? `
              <div class="form-row">
                <span class="badge good">${escapeHtml(t("onboard.cloud_connected_badge", { count: models.length }))}</span>
                <label class="muted" for="onboard-cloud-model-select">${escapeHtml(t("onboard.cloud_active_model_label"))}</label>
                <select id="onboard-cloud-model-select" class="select">
                  ${models
                    .map(
                      (m) =>
                        `<option value="${escapeHtml(m.id)}" ${selectedModelId === m.id ? "selected" : ""}>${escapeHtml(m.label || m.slug)}${m.id === pickRecommendedCloudModel(selectedProv) ? ` (${escapeHtml(t("onboard.cloud_recommended_suffix"))})` : ""}</option>`
                    )
                    .join("")}
                </select>
              </div>
            `
            : ""
        }
      </div>
    `;
}

/** Local model body (presets plus `hf_catalog`, download or link a folder). Shared by v1 and v2. */
export function renderOnboardingLocalBodyHtml(): string {
  const { lm, presets, selectedPreset, downloads } = modelSetupContext();
  const gemmaReady = Boolean(lm?.gemma_ready);
  const readyCustom = (lm?.custom_llms ?? []).filter((m) => Boolean(m.ready));
  const localReadyLabel = gemmaReady
    ? "gemma-4-e4b"
    : readyCustom[0]?.label || readyCustom[0]?.id || "";
  return `
      <div class="section onboard-pane">
        <div class="muted">${escapeHtml(t("onboard.local_desc"))}</div>
        ${
          localReadyLabel
            ? `<div><span class="badge good">${escapeHtml(t("onboard.local_ready_badge", { model: localReadyLabel }))}</span></div>`
            : ""
        }
        <div class="kb-form-field">
          <label for="onboard-local-repo-select">${escapeHtml(t("onboard.local_pick_label"))}</label>
          <select id="onboard-local-repo-select" class="select">
            ${presets
              .map(
                (p) =>
                  `<option value="${escapeHtml(p.repo_id)}" ${p.repo_id === selectedPreset?.repo_id ? "selected" : ""}>${escapeHtml(p.label)} (${escapeHtml(p.approx_size)}${p.gated ? ` · ${escapeHtml(t("onboard.local_gated_suffix"))}` : ""})</option>`
              )
              .join("")}
          </select>
        </div>
        ${
          selectedPreset?.notes
            ? `<div class="muted">${escapeHtml(selectedPreset.notes)}</div>`
            : ""
        }
        ${
          selectedPreset?.gated
            ? `
              <div class="banner warn">${escapeHtml(t("onboard.local_hf_gated_note"))}</div>
              <div class="form-row">
                <input
                  id="onboard-hf-token-input"
                  class="input"
                  type="password"
                  spellcheck="false"
                  autocorrect="off"
                  autocapitalize="off"
                  aria-label="${escapeHtml(t("settings.lm_hf_token_ph"))}"
                  value="${escapeHtml(onboardingHfTokenDraft)}"
                  placeholder="${escapeHtml(t("settings.lm_hf_token_ph"))}"
                />
              </div>
            `
            : ""
        }
        <div class="onboard-actions-row">
          <button id="onboard-local-download-btn" type="button" class="btn btn--primary">
            ${icon("upload", "ico-sm")}
            <span>${escapeHtml(t("onboard.local_download_btn"))}</span>
          </button>
          <button id="onboard-local-link-btn" type="button" class="btn">
            ${icon("folder", "ico-sm")}
            <span>${escapeHtml(t("onboard.local_link_existing_btn"))}</span>
          </button>
        </div>
        <div id="onboard-dl-slot">${renderOnboardingDownloadsHtml(downloads)}</div>
      </div>
    `;
}

export function renderOnboardingModelStatusBanner(): string {
  return onboardingCloudError
    ? `<div class="banner danger" role="alert">${escapeHtml(onboardingCloudError)}</div>`
    : state.modelConfigStatusMsg
      ? `<div class="banner ${state.modelConfigStatusMsg.toLowerCase().startsWith("error") ? "danger" : "warn"}">${escapeHtml(state.modelConfigStatusMsg)}</div>`
      : "";
}

export function clearOnboardingModelDrafts(): void {
  onboardingCloudKeyDraft = "";
  onboardingHfTokenDraft = "";
  onboardingCloudError = "";
}

function renderModelSetupStepHtml(): string {
  const cfg = state.modelConfig ?? state.sidecar.model_config ?? null;
  const activeName =
    state.knowledge.profile?.active_profile?.name ||
    state.knowledge.profile?.active_profile_id ||
    t("onboard.profile_fallback");
  const tab = state.onboardingModelTab;
  const { hasActiveDownload } = modelSetupContext();
  const hasModelConfigured = hasAnyGenerativeModelConfigured(cfg);
  const tabBodyHtml = tab === "cloud" ? renderOnboardingCloudBodyHtml() : renderOnboardingLocalBodyHtml();
  const finishLabel = hasModelConfigured
    ? t("onboard.models_continue_btn")
    : hasActiveDownload
      ? t("onboard.models_continue_dl_btn")
      : t("onboard.models_skip_btn");
  const tabBtn = (id: "cloud" | "local", label: string) =>
    `<button type="button" role="tab" id="onboard-model-tab-${id}" aria-controls="onboard-model-panel" data-onboard-model-tab="${id}" aria-selected="${tab === id ? "true" : "false"}" tabindex="${tab === id ? "0" : "-1"}">${escapeHtml(label)}</button>`;

  return `
    <div class="card-h">
      ${icon("spark", "ico-sm")}
      <b id="onboard-dialog-title">${escapeHtml(t("onboard.models_title"))}</b>
      <span class="end badge soft">${escapeHtml(t("onboard.badge_step", { step: 2, total: 2 }))}</span>
    </div>
    <div class="muted">${escapeHtml(t("onboard.models_sub", { name: activeName }))}</div>
    <div class="seg onboard-mode-tabs" role="tablist" aria-label="${escapeHtml(t("onboard.models_title"))}">
      ${tabBtn("cloud", t("onboard.models_tab_cloud"))}
      ${tabBtn("local", t("onboard.models_tab_local"))}
    </div>
    ${renderOnboardingModelStatusBanner()}
    <div role="tabpanel" id="onboard-model-panel" aria-labelledby="onboard-model-tab-${tab}">${tabBodyHtml}</div>
    <div class="sep"></div>
    <div class="onboard-footer">
      ${
        hasModelConfigured || hasActiveDownload
          ? `<button id="onboard-models-skip-btn" type="button" class="btn btn--ghost btn--s">${escapeHtml(t("onboard.models_skip_btn"))}</button>`
          : `<span></span>`
      }
      <button id="onboard-models-finish-btn" type="button" class="btn btn--primary">
        <span>${escapeHtml(finishLabel)}</span>
      </button>
    </div>
  `;
}

/** Bind the cloud/local model controls inside `root`; `rerender` repaints the current onboarding surface. */
export function bindOnboardingModelControls(
  root: HTMLElement,
  actions: OnboardingActions,
  rerender: () => void
): void {
  const provSelect = root.querySelector(
    "#onboard-cloud-provider-select"
  ) as HTMLSelectElement | null;
  provSelect?.addEventListener("change", () => {
    state.onboardingCloudProviderId = provSelect.value;
    onboardingCloudKeyDraft = "";
    onboardingCloudError = "";
    rerender();
  });

  const keyInput = root.querySelector(
    "#onboard-cloud-key-input"
  ) as HTMLInputElement | null;
  keyInput?.addEventListener("input", () => {
    onboardingCloudKeyDraft = keyInput.value;
  });

  root
    .querySelector("#onboard-cloud-vis-btn")
    ?.addEventListener("click", (e) => {
      if (!keyInput) return;
      const btn = e.currentTarget as HTMLButtonElement;
      if (keyInput.type === "password") {
        keyInput.type = "text";
        btn.textContent = t("settings.hide_key");
      } else {
        keyInput.type = "password";
        btn.textContent = t("settings.show_key");
      }
    });

  const submitCloudKey = async () => {
    if (onboardingCloudConnecting) return;
    const pid = provSelect?.value || state.onboardingCloudProviderId || "gemini";
    const keyVal = (keyInput?.value ?? onboardingCloudKeyDraft).trim();
    if (!keyVal) return;
    onboardingCloudConnecting = true;
    onboardingCloudError = "";
    rerender();
    try {
      const res = await actions.onSaveCloudModelKey(pid, keyVal);
      if (!res.ok) {
        onboardingCloudError = `${t("common.error_prefix")} ${res.error || t("main.model_cfg_err")}`;
      } else {
        onboardingCloudKeyDraft = "";
      }
    } finally {
      onboardingCloudConnecting = false;
      rerender();
    }
  };

  root
    .querySelector("#onboard-cloud-connect-btn")
    ?.addEventListener("click", () => {
      void submitCloudKey();
    });
  keyInput?.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      void submitCloudKey();
    }
  });

  const cloudModelSelect = root.querySelector(
    "#onboard-cloud-model-select"
  ) as HTMLSelectElement | null;
  cloudModelSelect?.addEventListener("change", () => {
    if (cloudModelSelect.value) {
      void actions.onSelectChatModel(cloudModelSelect.value);
    }
  });

  const repoSelect = root.querySelector(
    "#onboard-local-repo-select"
  ) as HTMLSelectElement | null;
  repoSelect?.addEventListener("change", () => {
    state.onboardingLocalRepoId = repoSelect.value;
    rerender();
  });

  const hfTokInput = root.querySelector(
    "#onboard-hf-token-input"
  ) as HTMLInputElement | null;
  hfTokInput?.addEventListener("input", () => {
    onboardingHfTokenDraft = hfTokInput.value;
  });

  root
    .querySelector("#onboard-local-download-btn")
    ?.addEventListener("click", () => {
      const repoId = repoSelect?.value || state.onboardingLocalRepoId;
      const tok = (hfTokInput?.value ?? onboardingHfTokenDraft).trim();
      void actions.onStartHfDownload({
        repo_id: repoId,
        token: tok,
        use_as_chat: true,
      });
    });

  root
    .querySelector("#onboard-local-link-btn")
    ?.addEventListener("click", () => {
      void actions.onLinkExistingLocalFolder();
    });

  updateOnboardingDownloadsInPlace(actions);
}

export function renderOnboardingOverlay(actions: OnboardingActions): void {
  let overlay = document.getElementById("onboarding-overlay");
  const isUnlocked = Boolean(
    state.knowledge.profile?.unlocked && state.knowledge.profile?.active_profile
  );

  const shouldShow =
    !isAppLocked() &&
    state.profilePromptOpen &&
    (state.onboardingStep === "welcome" || state.onboardingStep === "models") &&
    !(state.onboardingStep === "welcome" && isUnlocked);

  if (!shouldShow) {
    if (overlay) {
      overlay.remove();
      restoreOnboardingReturnFocus();
    }
    return;
  }

  const prevFocusId = (document.activeElement as HTMLElement | null)?.id || "";
  const isNew = !overlay;
  if (!overlay) {
    rememberOnboardingReturnFocus();
    overlay = document.createElement("div");
    overlay.id = "onboarding-overlay";
    overlay.className = "modal-backdrop";
    document.body.appendChild(overlay);
  } else {
    overlay.className = "modal-backdrop";
  }

  const innerHtml =
    state.onboardingStep === "models"
      ? renderModelSetupStepHtml()
      : renderWelcomeStepHtml();

  overlay.innerHTML = `
    <div id="onboarding-modal" class="card profile-modal onboard-modal" role="dialog" aria-modal="true" aria-labelledby="onboard-dialog-title" tabindex="-1">
      ${innerHtml}
    </div>
  `;
  const modal = overlay.querySelector("#onboarding-modal") as HTMLElement;
  trapOnboardingFocus(modal);
  bindOnboardingTablistKeys(overlay);
  const rerender = () => renderOnboardingOverlay(actions);
  if (!isNew && prevFocusId) {
    (overlay.querySelector(`#${CSS.escape(prevFocusId)}`) as HTMLElement | null)?.focus();
  }

  if (state.onboardingStep === "welcome") {
    bindOnboardingLanguageSelect(overlay, actions.onSelectLanguage);
    if (isNew && state.onboardingMode === "create") refreshGuestChatCount(rerender);
    overlay
      .querySelectorAll<HTMLButtonElement>("[data-onboard-mode]")
      .forEach((btn) => {
        btn.addEventListener("click", () => {
          if (state.profileUnlocking) return;
          const m = btn.getAttribute("data-onboard-mode");
          if ((m === "create" || m === "upload" || m === "demo") && m !== state.onboardingMode) {
            state.onboardingMode = m;
            state.onboardingValidationMsg = "";
            state.profileStatusMessage = "";
            rerender();
            (document.getElementById(`onboard-tab-${m}`) as HTMLElement | null)?.focus();
          }
        });
      });

    const nameEl = overlay.querySelector(
      "#onboard-create-name"
    ) as HTMLInputElement | null;
    const pinEl = overlay.querySelector(
      "#onboard-create-pin"
    ) as HTMLInputElement | null;
    nameEl?.addEventListener("input", () => {
      onboardingCreateNameDraft = nameEl.value;
    });

    const submitCreate = () => {
      if (state.profileUnlocking) return;
      const name = (nameEl?.value ?? onboardingCreateNameDraft).trim();
      const pin = (pinEl?.value ?? "").trim();
      if (!name) {
        state.onboardingValidationMsg = t("onboard.err_name_required");
        rerender();
        (overlay?.querySelector("#onboard-create-name") as HTMLInputElement | null)?.focus();
        return;
      }
      if (!/^\d{6}$/.test(pin)) {
        state.onboardingValidationMsg = t("onboard.err_pin_6digits");
        rerender();
        (overlay?.querySelector("#onboard-create-pin") as HTMLInputElement | null)?.focus();
        return;
      }
      const keep = Boolean((overlay?.querySelector("#onboard-keep-chats") as HTMLInputElement | null)?.checked);
      state.onboardingValidationMsg = "";
      onboardingCreateNameDraft = "";
      void actions.onCreateProfile(name, pin, keep);
    };

    overlay
      .querySelector("#onboard-create-submit-btn")
      ?.addEventListener("click", submitCreate);
    nameEl?.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        pinEl?.focus();
      }
    });
    pinEl?.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        submitCreate();
      }
    });

    if (isNew && state.onboardingMode === "create" && !state.profileUnlocking) {
      if (onboardingCreateNameDraft) {
        pinEl?.focus();
      } else {
        nameEl?.focus();
      }
    } else if (isNew) {
      modal.focus();
    }

    if (state.onboardingMode === "upload") {
      bindProfileUploadSectionEvents(
        overlay,
        "onboard",
        actions.onImportProfileFile
      );
    }

    overlay
      .querySelector("#onboard-demo-start-btn")
      ?.addEventListener("click", () => {
        if (state.profileUnlocking) return;
        actions.onStartDemoMode();
      });
    return;
  }

  // Step 2: Model Setup bindings
  overlay
    .querySelectorAll<HTMLButtonElement>("[data-onboard-model-tab]")
    .forEach((btn) => {
      btn.addEventListener("click", () => {
        const nextTab = btn.getAttribute("data-onboard-model-tab");
        if ((nextTab === "cloud" || nextTab === "local") && nextTab !== state.onboardingModelTab) {
          state.onboardingModelTab = nextTab;
          onboardingCloudError = "";
          rerender();
          (document.getElementById(`onboard-model-tab-${nextTab}`) as HTMLElement | null)?.focus();
        }
      });
    });
  bindOnboardingModelControls(overlay, actions, rerender);
  if (isNew) modal.focus();

  const finishSetup = () => {
    clearOnboardingModelDrafts();
    actions.onFinishModelSetup();
  };

  overlay
    .querySelector("#onboard-models-finish-btn")
    ?.addEventListener("click", finishSetup);
  overlay
    .querySelector("#onboard-models-skip-btn")
    ?.addEventListener("click", finishSetup);
}

function clearTourHighlights(): void {
  document
    .querySelectorAll(".onboard-anchor-active")
    .forEach((el) => el.classList.remove("onboard-anchor-active"));
}

function findTourAnchor(idx: number): HTMLElement | null {
  const stop = TOUR_STEPS[idx];
  if (!stop) return null;
  const el = document.querySelector(`[data-onboard-anchor="${stop.tourAnchor}"]`) as HTMLElement | null;
  if (!el) return null;
  const r = el.getBoundingClientRect();
  if (r.width <= 0 || r.height <= 0 || el.closest("[hidden], .hidden")) return null;
  return el;
}

/** v0.42 A1: the nearest stop from `from` in `dir` whose anchor is rendered (missing anchors are skipped). */
export function resolveTourStep(from: number, dir: 1 | -1 = 1): number | null {
  for (let i = from; i >= 0 && i < TOUR_STEPS.length; i += dir) {
    const stop = TOUR_STEPS[i];
    if (stop.accKey && !state.railAccordion[stop.accKey]) {
      if (document.querySelector(`[data-acc="${stop.accKey}"]`)) return i;
      continue;
    }
    if (findTourAnchor(i)) return i;
  }
  return null;
}

export function onboardingTourStopCount(): number {
  return TOUR_STEPS.length;
}

export function onboardingTourStopId(idx: number): string {
  return TOUR_STEPS[idx]?.id ?? "";
}

export function renderOnboardingTourPopover(
  actions: Pick<OnboardingActions, "onSetTourStep" | "onRenderRail">
): void {
  const existing = document.getElementById("onboard-tour-popover");
  clearTourHighlights();

  const requested = state.onboardingTourStep;
  const blockedByOverlay =
    isAppLocked() ||
    state.profilePromptOpen ||
    state.postUnlockLoading ||
    state.commandBarOpen ||
    state.mailComposeModalOpen ||
    state.showKnowledgeView ||
    state.showBrainView;

  if (requested === null || requested < 0 || requested >= TOUR_STEPS.length || blockedByOverlay) {
    existing?.remove();
    return;
  }

  const first = TOUR_STEPS[requested];
  if (first.accKey && !state.railAccordion[first.accKey] && document.querySelector(`[data-acc="${first.accKey}"]`)) {
    state.railAccordion[first.accKey] = true;
    setRailAccordionPref(state.railAccordion);
    actions.onRenderRail?.();
  }

  // A1: skip stops whose anchor is not rendered; end the tour (and un-hide webviews) when none is left.
  let stepIdx: number | null = requested;
  let anchorEl = findTourAnchor(requested);
  if (!anchorEl) {
    stepIdx = resolveTourStep(requested + 1, 1);
    anchorEl = stepIdx !== null ? findTourAnchor(stepIdx) : null;
  }
  if (stepIdx === null || !anchorEl) {
    existing?.remove();
    actions.onSetTourStep(null);
    return;
  }
  if (stepIdx !== requested) {
    state.onboardingTourStep = stepIdx;
  }
  const step = TOUR_STEPS[stepIdx];
  const curIdx = stepIdx;

  anchorEl.scrollIntoView({ block: "nearest" });
  anchorEl.classList.add("onboard-anchor-active");

  const pop = existing ?? document.createElement("div");
  pop.id = "onboard-tour-popover";
  pop.className = "onboard-tour-popover glass";
  pop.setAttribute("role", "dialog");
  pop.setAttribute("aria-labelledby", "onboard-tour-title");
  pop.setAttribute("aria-describedby", "onboard-tour-body");
  pop.setAttribute("data-tour-stop", step.id);
  if (!existing) {
    document.body.appendChild(pop);
  }

  const nextIdx = resolveTourStep(curIdx + 1, 1);
  const prevIdx = curIdx > 0 ? resolveTourStep(curIdx - 1, -1) : null;
  const isLast = nextIdx === null;
  pop.innerHTML = `
    <div class="onboard-tour-arrow" aria-hidden="true"></div>
    <div class="onboard-tour-head">
      <b id="onboard-tour-title">${escapeHtml(t(step.titleKey as UiKey))}</b>
      <span class="badge soft end">${escapeHtml(t("onboard.tour_counter", { step: curIdx + 1, total: TOUR_STEPS.length }))}</span>
    </div>
    <p class="onboard-tour-body" id="onboard-tour-body">${escapeHtml(t(step.bodyKey as UiKey, { mod: MOD_LABEL.toUpperCase() }))}</p>
    <div class="onboard-tour-foot">
      <button id="onboard-tour-skip-btn" type="button" class="btn btn--ghost btn--s">${escapeHtml(t("onboard.tour_skip"))}</button>
      <div class="end onboard-tour-nav">
        ${
          prevIdx !== null
            ? `<button id="onboard-tour-prev-btn" type="button" class="btn btn--s">${escapeHtml(t("onboard.tour_back"))}</button>`
            : ""
        }
        <button id="onboard-tour-next-btn" type="button" class="btn btn--primary btn--s">${escapeHtml(isLast ? t("onboard.tour_done") : t("onboard.tour_next"))}</button>
      </div>
    </div>
  `;

  // Beside the rail for rail anchors (mirrored in RTL); below (or above) the anchor for Home anchors.
  const rect = anchorEl.getBoundingClientRect();
  const railEl = document.getElementById("region-rail");
  const inRail = Boolean(railEl && railEl.contains(anchorEl));
  const railRect = railEl?.getBoundingClientRect();
  const popRect = pop.getBoundingClientRect();
  const popW = popRect.width || 310;
  const popH = popRect.height || 170;
  const isRtl = document.documentElement.dir === "rtl";
  let left: number;
  let top: number;
  const arrow = pop.querySelector(".onboard-tour-arrow") as HTMLElement | null;
  if (inRail) {
    left = isRtl
      ? Math.max(12, (railRect ? railRect.left : rect.left) - popW - 12)
      : Math.min(window.innerWidth - popW - 12, (railRect ? railRect.right : rect.right) + 12);
    const anchorCenterY = rect.top + rect.height / 2;
    top = Math.max(12, Math.min(anchorCenterY - 34, window.innerHeight - popH - 12));
    if (arrow) {
      arrow.hidden = false;
      arrow.style.top = `${Math.round(Math.max(18, Math.min(popH - 22, anchorCenterY - top - 6)))}px`;
    }
  } else {
    left = isRtl ? rect.right - popW : rect.left;
    const below = rect.bottom + 10;
    top = below + popH + 12 <= window.innerHeight ? below : Math.max(12, rect.top - popH - 10);
    if (arrow) arrow.hidden = true;
  }
  left = Math.max(12, Math.min(left, window.innerWidth - popW - 12));
  top = Math.max(12, Math.min(top, window.innerHeight - popH - 12));
  pop.style.left = `${Math.round(left)}px`;
  pop.style.top = `${Math.round(top)}px`;
  pop.classList.toggle("rtl", isRtl);

  pop
    .querySelector("#onboard-tour-skip-btn")
    ?.addEventListener("click", () => {
      actions.onSetTourStep(null);
    });
  pop
    .querySelector("#onboard-tour-prev-btn")
    ?.addEventListener("click", () => {
      if (prevIdx !== null) actions.onSetTourStep(prevIdx);
    });
  pop
    .querySelector("#onboard-tour-next-btn")
    ?.addEventListener("click", () => {
      actions.onSetTourStep(isLast ? null : nextIdx, isLast);
    });
}
