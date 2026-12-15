import { startDitherLoaderAnimation } from "./design-system/brand";
import { icon, type IconName } from "./design-system/icons";
import { deviceUnlockLabel, deviceUnlockReady } from "./device_unlock";
import { formatLocaleDateLine, t, tCount } from "./i18n";
import {
  bindProfileUploadSectionEvents,
  renderProfileUploadSectionHtml,
} from "./profile_prompt";
import {
  escapeHtml,
  formatRelativeTime,
  getAvailableModelsForPicker,
  getModelPrivacySummary,
  getResolvedTheme,
  MOD_LABEL,
  rankCommandBarRoutes,
  state,
} from "./state";
import type { CommandBarRoute, DigestEntry, LocalModelId } from "./types";

export interface StartScreenActions {
  onSubmitStartInput: (raw: string) => void;
  onExecuteCommandRoute?: (route: CommandBarRoute, raw: string) => void;
  onSelectConversation: (id: string) => void;
  onOpenDigestUrl: (url: string, title: string, convId?: string) => void;
  onChangeModel: (model: LocalModelId) => void;
  onToggleWeb: () => void;
  onCloseCommandBar?: () => void;
  onGoHome?: () => void;
  onRefreshDigest?: () => void;
  onToggleVoicePrompt?: (target: "command_start" | "command_overlay") => void;
  onUnlockProfile?: (profileId: string, pin: string) => void;
  onUnlockProfileKeychain?: (profileId: string) => void;
  onCreateProfile?: (name: string, pin: string) => void;
  onImportProfileFile?: (bundleB64: string, pin: string, localPin?: string) => void;
  onOpenOnboarding?: () => void;
  onStartTour?: () => void;
}

function digestKindMeta(kind?: string): { ico: IconName; label: string } {
  switch (kind) {
    case "watch_triggered":
      return { ico: "watch", label: t("start.digest_watch") };
    case "bookmark_changed":
      return { ico: "star", label: t("start.digest_changed") };
    case "mail_reply":
      return { ico: "reply", label: t("start.digest_reply") };
    case "mail_recent":
      return { ico: "mail", label: t("common.mail") };
    case "mail_ping":
      return { ico: "mail", label: t("start.digest_ping") };
    case "mail_order":
      return { ico: "box", label: t("start.digest_order") };
    case "mail_promo":
      return { ico: "spark", label: t("start.digest_promo") };
    case "news_story":
      return { ico: "news", label: t("common.news") };
    case "brain_entity":
      return { ico: "brain", label: t("start.digest_brain") };
    case "digest_adjacent":
      return { ico: "globe", label: t("start.digest_related") };
    case "source_capture":
      return { ico: "doc", label: t("start.digest_captured") };
    default:
      return { ico: "globe", label: t("common.web") };
  }
}

function routeKindIcon(kind: CommandBarRoute["kind"]): string {
  switch (kind) {
    case "open_url":
      return icon("globe", "ico-sm");
    case "ask_model":
      return icon("spark", "ico-sm");
    case "search_mail":
      return icon("mail", "ico-sm");
    case "search_drives":
      return icon("drive", "ico-sm");
    case "search_brain":
      return icon("brain", "ico-sm");
    case "search_news":
      return icon("news", "ico-sm");
    default:
      return icon("cmd", "ico-sm");
  }
}

function convOriginIcon(origin?: string): string {
  switch (origin) {
    case "mail":
      return icon("mail", "ico-sm");
    case "news":
      return icon("news", "ico-sm");
    case "drives":
      return icon("drive", "ico-sm");
    default:
      return icon("chat", "ico-sm");
  }
}

function formatDigestTime(ts?: number): string {
  if (!ts || !Number.isFinite(ts) || ts <= 0) return "";
  return formatRelativeTime(String(Math.floor(ts)));
}

function formatHomeDateLine(): string {
  return formatLocaleDateLine();
}

function formatHomeGreeting(): string {
  const profileInfo = state.knowledge.profile;
  const activeName = profileInfo?.unlocked
    ? profileInfo.active_profile?.name?.trim()
    : "";
  const hour = new Date().getHours();
  if (activeName) {
    return hour < 12
      ? t("start.greeting_morning", { name: activeName })
      : hour < 18
        ? t("start.greeting_afternoon", { name: activeName })
        : t("start.greeting_evening", { name: activeName });
  }
  return t("start.greeting_default");
}

function formatPlainPrivacyNote(rawPrivacy: string): string {
  return rawPrivacy.replace(/^\[|\]$/g, "").trim();
}

function renderBannerClass(msg: string): string {
  return msg.toLowerCase().startsWith("error") ? "banner danger" : "banner warn";
}

function renderDigestItemsHtml(
  items: DigestEntry[],
  mode: "start" | "overlay"
): string {
  if (items.length === 0) {
    return `<div class="home-empty">${escapeHtml(t("start.digest_empty"))}</div>`;
  }
  const visible = mode === "overlay" ? items.slice(0, 6) : items;
  return visible
    .map((item) => {
      const kind = digestKindMeta(item.kind);
      const relTime = formatDigestTime(item.ts);
      const leadImg = (item.image_url || "").trim();
      const extraImgs =
        mode === "start" && Array.isArray(item.images)
          ? item.images.filter((u) => u && u !== leadImg).slice(0, 2)
          : [];
      const snippetText = (item.summary || "").trim();
      const reasonText = (item.reason || "").trim();
      const metaParts = [
        kind.label,
        item.domain,
        relTime,
        mode === "start" ? reasonText : "",
      ].filter((p) => Boolean(p && p.trim()));

      return `
        <div
          class="digest ${mode ==="overlay" ? "compact" : ""}"
          data-digest-url="${escapeHtml(item.url)}"
          data-digest-title="${escapeHtml(item.title)}"
          ${item.conversation_id ? `data-digest-conv-id="${escapeHtml(item.conversation_id)}"` : ""}
        >
          <div class="digest-src" title="${escapeHtml(kind.label)}">
            ${icon(kind.ico)}
          </div>
          <div class="digest-body">
            <b>${escapeHtml(item.title)}</b>
            <small>${escapeHtml(metaParts.join(" · "))}</small>
            ${
              mode === "start" && snippetText
                ? `<div class="digest-snippet">${escapeHtml(snippetText)}</div>`
                : ""
            }
            ${
              extraImgs.length > 0
                ? `<div class="digest-thumbs">${extraImgs
                    .map(
                      (iu) =>
                        `<img src="${escapeHtml(iu)}" alt="" loading="lazy" referrerpolicy="no-referrer" />`
                    )
                    .join("")}</div>`
                : ""
            }
          </div>
          ${
            leadImg
              ? `<img class="digest-thumb ${mode ==="overlay" ? "compact" : ""}" src="${escapeHtml(leadImg)}" alt="" loading="lazy" referrerpolicy="no-referrer" />`
              : ""
          }
        </div>
      `;
    })
    .join("");
}

function bindDigestItemEvents(
  root: HTMLElement,
  actions: StartScreenActions,
  closeCommandBarOnClick = false
): void {
  root.querySelectorAll("[data-digest-url]").forEach((el) => {
    el.addEventListener("click", () => {
      const node = el as HTMLElement;
      const url = node.getAttribute("data-digest-url");
      const title = node.getAttribute("data-digest-title") ?? url ?? "";
      const convId = node.getAttribute("data-digest-conv-id") ?? undefined;
      state.commandModelMenuOpen = null;
      if (closeCommandBarOnClick) {
        actions.onCloseCommandBar?.();
      }
      if (url) actions.onOpenDigestUrl(url, title, convId);
    });
  });

  root
    .querySelectorAll("img.digest-thumb, .digest-thumbs img")
    .forEach((imgEl) => {
      imgEl.addEventListener("error", () => {
        imgEl.remove();
      });
    });
}

export function updateStartDigestInPlace(actions: StartScreenActions): boolean {
  const slot = document.getElementById("start-foryou-slot");
  if (!slot) return false;
  slot.innerHTML = renderDigestItemsHtml(state.digestItems, "start");
  const meta = document.getElementById("start-foryou-meta");
  if (meta) {
    const updatedLbl = state.digestUpdatedAt
      ? t("start.updated_rel", { rel: formatRelativeTime(String(Math.floor(state.digestUpdatedAt / 1000))) })
      : "";
    meta.textContent = `${tCount("start.item_count", state.digestItems.length)}${state.digestRefreshing ? ` · ${t("start.updating")}` : updatedLbl ? ` · ${updatedLbl}` : ""}`;
  }
  bindDigestItemEvents(slot, actions, false);
  return true;
}

export function updateOverlayDigestInPlace(actions: StartScreenActions): boolean {
  const slot = document.getElementById("overlay-foryou-slot");
  if (!slot) return false;
  slot.innerHTML = renderDigestItemsHtml(state.digestItems, "overlay");
  const countEl = document.getElementById("overlay-foryou-count");
  if (countEl) {
    countEl.textContent = `(${state.digestItems.length}${state.digestRefreshing ? ` · ${t("start.updating")}` : ""})`;
  }
  bindDigestItemEvents(slot, actions, true);
  return true;
}

function renderRoutesListHtml(
  routes: CommandBarRoute[],
  selectedIdx: number,
  prefixId: string
): string {
  return `
    <div id="${escapeHtml(prefixId)}-routes" class="cmd-results">
      ${routes
        .map((r, idx) => {
          const isSelected = idx === selectedIdx;
          const privacyText = formatPlainPrivacyNote(r.privacy);
          return `
            <button
              type="button"
              class="menu-item"
              data-cmd-route-idx="${idx}"
              aria-selected="${isSelected ? "true" : "false"}"
            >
              ${routeKindIcon(r.kind)}
              <span class="truncate">${escapeHtml(r.label)}</span>
              <span class="end">${escapeHtml(privacyText)}</span>
            </button>
          `;
        })
        .join("")}
    </div>
  `;
}

function renderCommandModelSelectorHtml(mode: "start" | "overlay"): string {
  const models = getAvailableModelsForPicker();
  const cur = models.find((m) => m.id === state.selectedModel);
  const curLabel = cur?.label || state.selectedModel;
  const privacyNote = formatPlainPrivacyNote(
    getModelPrivacySummary(state.selectedModel)
  );
  const menuOpen = state.commandModelMenuOpen === mode;
  const isLocalModel = !state.selectedModel.includes(":");
  return `
    <div class="model-chip-anchor">
      <button
        id="${mode}-model-chip"
        class="status ${isLocalModel ?"status--good" : ""}"
        type="button"
        title="${escapeHtml(privacyNote)}"
        aria-expanded="${menuOpen ? "true" : "false"}"
      >
        <i></i>
        <span class="truncate">${escapeHtml(curLabel)}</span>
        ${icon("chev", "ico-sm")}
      </button>
      ${
        menuOpen
          ? `
            <div class="menu model-menu-pop" id="${mode}-model-menu" role="menu">
              <div class="model-menu-note">${escapeHtml(privacyNote)}</div>
              ${models
                .map(
                  (m) => `
                <button
                  type="button"
                  class="menu-item ${state.selectedModel === m.id ?"active" : ""}"
                  data-select-cmd-model="${escapeHtml(m.id)}"
                >
                  <span class="truncate">${escapeHtml(m.label)}</span>
                  ${state.selectedModel === m.id ? icon("check", "ico-sm") : ""}
                </button>
              `
                )
                .join("")}
            </div>
          `
          : ""
      }
    </div>
  `;
}

export function renderBigBarHtml(
  mode: "start" | "overlay",
  routes: CommandBarRoute[],
  selectedIdx: number
): string {
  const boxId = mode === "start" ? "start-command-bar-box" : "command-bar-modal";
  const inputId = mode === "start" ? "start-main-input" : "command-bar-input";
  const routesSlotId =
    mode === "start" ? "start-routes-slot" : "overlay-routes-slot";

  return `
    <div id="${boxId}" class="cmd glass ${mode ==="overlay" ? "cmd-bigbar" : ""}" data-tier="2">
      <div class="cmd-field">
          ${icon("cmd", "ico-sm")}
          <input
            id="${inputId}"
  
            type="text"
            spellcheck="false"
            autocorrect="off"
            autocapitalize="off"
            placeholder="${escapeHtml(t("start.cmd_placeholder"))}"
            value="${escapeHtml(state.commandBarInput)}"
          />
          ${
            mode === "start"
              ? `<span class="kbd">${escapeHtml(MOD_LABEL)}+K</span>`
              : `<button id="command-bar-close-btn" class="ibtn ibtn--s" type="button" title="${escapeHtml(t("start.cmd_close_title"))}">${icon("x", "ico-sm")}</button>`
          }
        </div>

        <div class="cmd-foot">
          <div class="chips">
            ${renderCommandModelSelectorHtml(mode)}
            <button
              id="${mode}-web-toggle"
              type="button"
              class="btn btn--secondary btn--s ${state.webSearchEnabled ?"is-on" : ""}"
              aria-pressed="${state.webSearchEnabled ? "true" : "false"}"
              title="${escapeHtml(t("start.toggle_web_title"))}"
            >
              ${icon("globe", "ico-sm")}
              <span>${escapeHtml(t("common.web"))}</span>
            </button>
            ${
              mode === "overlay"
                ? `
                  <button id="command-bar-home-btn" class="btn btn--secondary btn--s" type="button" title="${escapeHtml(t("start.go_home_title"))}">
                    ${icon("home", "ico-sm")}
                    <span>${escapeHtml(t("rail.home"))}</span>
                  </button>
                  <button id="command-bar-refresh-btn" class="btn btn--secondary btn--s" type="button" title="${escapeHtml(t("start.refresh_digest_title"))}">
                    ${icon("reload", "ico-sm")}
                    <span>${escapeHtml(t("common.refresh"))}</span>
                  </button>
                `
                : ""
            }
            <button
              id="${mode}-mic-btn"
              class="btn btn--ghost btn--s mic-btn ${
                state.audioRecording &&
                (state.audioRecording.mode === "command_prompt" ||
                  state.audioVoiceTarget?.target ===
                    (mode === "overlay" ? "command_overlay" : "command_start"))
                  ? "is-on active rec"
                  : ""
              }"
              type="button"
              title="${escapeHtml(t("voice.cmd_mic_title", { mod: MOD_LABEL }))}"
            >
              ${icon("mic", "ico-sm")}
            </button>
          </div>
          <button
            id="${mode}-submit-btn"
            class="btn btn--primary btn--s send"
            type="button"
            title="${escapeHtml(t("start.run_route_title"))}"
          >
            ${icon("send", "ico-sm")}
            <span>${escapeHtml(t("common.send"))}</span>
          </button>
        </div>

        <div id="${routesSlotId}">
          ${renderRoutesListHtml(routes, selectedIdx, mode)}
        </div>

        ${
          mode === "overlay"
            ? `
              <div class="sep cmd-sep"></div>
              <div class="cmd-foryou-head">
                <div class="label">
                  <span>${escapeHtml(t("start.foryou"))}</span>
                  <span class="ct" id="overlay-foryou-count">(${state.digestItems.length}${state.digestRefreshing ? ` · ${escapeHtml(t("start.updating"))}` : ""})</span>
                  <button id="overlay-open-home-foryou-btn" class="btn btn--ghost btn--s end" type="button">${escapeHtml(t("start.view_all"))}</button>
          </div>
        </div>
        <div id="overlay-foryou-slot" class="cmd-foryou-list">
          ${renderDigestItemsHtml(state.digestItems, "overlay")}
        </div>
      `
      : ""
  }
</div>
  `;
}

// v0.23 device unlock: preferred profile (an enrolled one first) and a Touch ID / Windows Hello button bound to a
// profile <select>, hidden whenever the selected profile has no device enrollment.
function preferredUnlockProfileId(profiles: Array<{ id: string }>): string {
  const active = state.knowledge.profile?.active_profile_id ?? "";
  const enrolled = profiles.find((p) => deviceUnlockReady(p.id));
  return enrolled?.id || (profiles.some((p) => p.id === active) ? active : profiles[0]?.id || "");
}

function deviceUnlockButtonHtml(btnId: string, pid: string, disabledAttr: string): string {
  return `<button id="${btnId}" class="btn" type="button" ${deviceUnlockReady(pid) ? "" : "hidden"} ${disabledAttr}>${escapeHtml(deviceUnlockLabel())}</button>`;
}

function bindDeviceUnlockButton(
  root: ParentNode,
  selectId: string,
  btnId: string,
  onUnlock: ((profileId: string) => void) | undefined
): void {
  const sel = root.querySelector(`#${selectId}`) as HTMLSelectElement | null;
  const btn = root.querySelector(`#${btnId}`) as HTMLButtonElement | null;
  if (!btn) return;
  sel?.addEventListener("change", () => {
    btn.hidden = !deviceUnlockReady(sel.value);
  });
  btn.addEventListener("click", () => {
    if (state.profileUnlocking) return;
    const pid = sel?.value || "";
    if (pid && onUnlock) onUnlock(pid);
  });
}

export function renderStartScreen(
  container: HTMLElement,
  actions: StartScreenActions,
  autoFocusInput = true
): void {
  const resumeConvs = state.conversations
    .filter((c) => c.status === "active" && c.origin !== "settings")
    .slice(0, 6);

  const initialRoutes = rankCommandBarRoutes(state.commandBarInput);
  const clampedIdx = Math.max(
    0,
    Math.min(state.commandBarSelectedIdx, Math.max(0, initialRoutes.length - 1))
  );

  const profileInfo = state.knowledge.profile;
  const profilesList = profileInfo?.profiles ?? [];
  const startUnlockDefaultPid = preferredUnlockProfileId(profilesList);
  const isUnlocked = Boolean(
    profileInfo?.unlocked && profileInfo?.active_profile
  );

  const unlockBusy = Boolean(state.profileUnlocking);
  const unlockDisabledAttr = unlockBusy ? "disabled" : "";
  const unlockPromptHtml = !isUnlocked
    ? profilesList.length === 0
      ? `
      <div class="card start-unlock-card" id="start-demo-profile-card">
        <div class="card-h">
          ${icon("spark", "ico-sm")}
          <b>${escapeHtml(t("onboard.demo_banner_title"))}</b>
          <span class="end badge soft">${escapeHtml(t("onboard.demo_rail_label"))}</span>
        </div>
        <div class="muted">${escapeHtml(t("onboard.demo_banner_sub"))}</div>
        ${
          !unlockBusy && state.profileStatusMessage
            ? `<div class="${renderBannerClass(state.profileStatusMessage)}">${escapeHtml(state.profileStatusMessage)}</div>`
            : ""
        }
        <div class="form-row">
          <button id="start-open-onboard-btn" class="btn btn--primary" type="button" ${unlockDisabledAttr}>${escapeHtml(t("onboard.demo_setup_btn"))}</button>
          <button id="start-start-tour-btn" class="btn" type="button" ${unlockDisabledAttr}>${escapeHtml(t("onboard.demo_tour_btn"))}</button>
        </div>
        ${renderProfileUploadSectionHtml("start")}
      </div>
    `
      : `
      <div class="card start-unlock-card" id="start-profile-unlock-card">
        <div class="card-h">
          ${icon("lock", "ico-sm")}
          <b>${escapeHtml(t("profile.locked_title"))}</b>
          <span class="end muted">${escapeHtml(unlockBusy ? t("profile.unlocking_short") : t("profile.unlock_subtitle"))}</span>
        </div>
        ${
          unlockBusy
            ? `<div class="unlock-loading-row" role="status" aria-live="polite"><span class="satz-spinner" aria-hidden="true"></span><span>${escapeHtml(state.profileUnlockLabel || t("profile.unlocking_long"))}</span></div>`
            : ""
        }
        ${
          !unlockBusy && state.profileStatusMessage
            ? `<div class="${renderBannerClass(state.profileStatusMessage)}">${escapeHtml(state.profileStatusMessage)}</div>`
            : ""
        }
        <div class="form-row">
          <select id="start-unlock-profile-select" class="select" ${unlockDisabledAttr}>
            ${profilesList
              .map(
                (p) =>
                  `<option value="${escapeHtml(p.id)}" ${p.id === startUnlockDefaultPid ? "selected" : ""}>${escapeHtml(p.name)} (${escapeHtml(p.id)})</option>`
              )
              .join("")}
          </select>
          <input
            id="start-unlock-pin-input"
            class="input pin"
            type="password"
            inputmode="numeric"
            maxlength="6"
            spellcheck="false"
            autocorrect="off"
            autocapitalize="off"
            placeholder="${escapeHtml(t("profile.pin_placeholder"))}"
            ${unlockDisabledAttr}
          />
          <button id="start-unlock-profile-btn" class="btn btn--primary" type="button" ${unlockDisabledAttr}>${escapeHtml(unlockBusy ? t("profile.unlocking_short") : t("profile.unlock_btn"))}</button>
          ${deviceUnlockButtonHtml("start-unlock-device-btn", startUnlockDefaultPid, unlockDisabledAttr)}
        </div>
        <div class="sep"></div>
        <div class="section">
          <div class="muted">${escapeHtml(t("profile.or_create_new"))}</div>
          <div class="form-row">
            <input
              id="start-create-profile-name"
              class="input"
              type="text"
              spellcheck="false"
              autocorrect="off"
              autocapitalize="off"
              placeholder="${escapeHtml(t("profile.name_placeholder"))}"
              ${unlockDisabledAttr}
            />
            <input
              id="start-create-profile-pin"
              class="input pin"
              type="password"
              inputmode="numeric"
              maxlength="6"
              spellcheck="false"
              autocorrect="off"
              autocapitalize="off"
              placeholder="${escapeHtml(t("profile.pin6_placeholder"))}"
              ${unlockDisabledAttr}
            />
            <button id="start-create-profile-btn" class="btn" type="button" ${unlockDisabledAttr}>${escapeHtml(unlockBusy ? t("profile.creating") : t("profile.create_unlock"))}</button>
          </div>
        </div>
        ${renderProfileUploadSectionHtml("start")}
      </div>
    `
    : "";

  const updatedLabel = state.digestUpdatedAt
    ? ` · ${t("start.updated_rel", { rel: formatRelativeTime(String(Math.floor(state.digestUpdatedAt / 1000))) })}`
    : "";
  const foryouMeta = `${tCount("start.item_count", state.digestItems.length)}${state.digestRefreshing ? ` · ${t("start.updating")}` : updatedLabel}`;

  container.innerHTML = `
    <div class="home">
      <div class="home-hello">
        <div class="home-date">${escapeHtml(formatHomeDateLine())}</div>
        <h1 class="home-greet">${escapeHtml(formatHomeGreeting())}</h1>
      </div>

      ${renderBigBarHtml("start", initialRoutes, clampedIdx)}

      ${unlockPromptHtml}

      <div class="home-cols">
        <div>
          <div class="label home-section-head">
            <span>${escapeHtml(t("start.foryou"))}</span>
            <span class="ct" id="start-foryou-meta">${escapeHtml(foryouMeta)}</span>
            <button id="start-refresh-digest-btn" class="btn btn--ghost btn--s end" type="button">${escapeHtml(t("common.refresh"))}</button>
          </div>
          <div id="start-foryou-slot">
            ${renderDigestItemsHtml(state.digestItems, "start")}
          </div>
        </div>

        <div>
          <div class="label home-section-head">
            <span>${escapeHtml(t("start.resume"))}</span>
            <span class="end">${escapeHtml(tCount("start.conversation_count", resumeConvs.length))}</span>
          </div>
          ${
            resumeConvs.length === 0
              ? `<div class="home-empty">${escapeHtml(t("start.no_recent_convs"))}</div>`
              : resumeConvs
                  .map(
                    (c) => `
                <div class="row" data-resume-id="${escapeHtml(c.id)}">
                  ${convOriginIcon(c.origin)}
                  <span class="t">${escapeHtml(c.title)}</span>
                  <span class="meta">${escapeHtml(t("rail.src_count", { count: c.source_count ?? 0 }))} · ${escapeHtml(formatRelativeTime(c.last_active_at))}</span>
                </div>
              `
                  )
                  .join("")
          }
        </div>
      </div>
    </div>
  `;

  bindBigBarEvents(
    container,
    "#start-main-input",
    "#start-routes-slot",
    "start",
    actions,
    false,
    autoFocusInput && isUnlocked && !state.commandModelMenuOpen,
    () => renderStartScreen(container, actions, false)
  );

  const startPinInput = container.querySelector(
    "#start-unlock-pin-input"
  ) as HTMLInputElement | null;
  if (autoFocusInput && !isUnlocked && startPinInput) {
    startPinInput.focus();
  }

  const triggerStartUnlock = () => {
    if (state.profileUnlocking) return;
    const sel = container.querySelector(
      "#start-unlock-profile-select"
    ) as HTMLSelectElement | null;
    const pid = sel?.value || profilesList[0]?.id || "";
    const pin = startPinInput?.value.trim() ?? "";
    if (pid && pin && actions.onUnlockProfile) {
      actions.onUnlockProfile(pid, pin);
    }
  };

  container
    .querySelector("#start-unlock-profile-btn")
    ?.addEventListener("click", triggerStartUnlock);
  bindDeviceUnlockButton(container, "start-unlock-profile-select", "start-unlock-device-btn", actions.onUnlockProfileKeychain);
  startPinInput?.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      triggerStartUnlock();
    }
  });

  const triggerStartCreate = () => {
    if (state.profileUnlocking) return;
    const nameEl = container.querySelector(
      "#start-create-profile-name"
    ) as HTMLInputElement | null;
    const pinEl = container.querySelector(
      "#start-create-profile-pin"
    ) as HTMLInputElement | null;
    const name = nameEl?.value.trim() ?? "";
    const pin = pinEl?.value.trim() ?? "";
    if (name && pin && actions.onCreateProfile) {
      actions.onCreateProfile(name, pin);
    }
  };

  container
    .querySelector("#start-create-profile-btn")
    ?.addEventListener("click", triggerStartCreate);
  container
    .querySelector("#start-create-profile-pin")
    ?.addEventListener("keydown", (e) => {
      if ((e as KeyboardEvent).key === "Enter") {
        e.preventDefault();
        triggerStartCreate();
      }
    });

  container
    .querySelector("#start-open-onboard-btn")
    ?.addEventListener("click", () => {
      actions.onOpenOnboarding?.();
    });
  container
    .querySelector("#start-start-tour-btn")
    ?.addEventListener("click", () => {
      actions.onStartTour?.();
    });

  bindProfileUploadSectionEvents(container, "start", actions.onImportProfileFile);

  container
    .querySelector("#start-refresh-digest-btn")
    ?.addEventListener("click", () => {
      actions.onRefreshDigest?.();
    });

  container.querySelectorAll("[data-resume-id]").forEach((el) => {
    el.addEventListener("click", () => {
      const id = (el as HTMLElement).getAttribute("data-resume-id");
      state.commandModelMenuOpen = null;
      if (id) actions.onSelectConversation(id);
    });
  });

  bindDigestItemEvents(container, actions, false);
}

export function renderCommandBarOverlay(
  actions: StartScreenActions,
  autoFocusInput = true
): void {
  let overlay = document.getElementById("command-bar-overlay");
  if (!state.commandBarOpen) {
    state.commandModelMenuOpen = null;
    if (overlay) {
      overlay.remove();
    }
    return;
  }

  if (!overlay) {
    overlay = document.createElement("div");
    overlay.id = "command-bar-overlay";
    overlay.className = "cmd-backdrop";
    document.body.appendChild(overlay);
  } else {
    overlay.className = "cmd-backdrop";
  }

  const routes = rankCommandBarRoutes(state.commandBarInput);
  const clampedIdx = Math.max(
    0,
    Math.min(state.commandBarSelectedIdx, Math.max(0, routes.length - 1))
  );

  overlay.innerHTML = renderBigBarHtml("overlay", routes, clampedIdx);

  overlay.onclick = (e) => {
    if (e.target === overlay) {
      state.commandModelMenuOpen = null;
      actions.onCloseCommandBar?.();
    }
  };

  overlay
    .querySelector("#command-bar-home-btn")
    ?.addEventListener("click", () => {
      state.commandModelMenuOpen = null;
      actions.onCloseCommandBar?.();
      actions.onGoHome?.();
    });

  overlay
    .querySelector("#overlay-open-home-foryou-btn")
    ?.addEventListener("click", () => {
      state.commandModelMenuOpen = null;
      actions.onCloseCommandBar?.();
      actions.onGoHome?.();
    });

  overlay
    .querySelector("#command-bar-refresh-btn")
    ?.addEventListener("click", () => {
      actions.onRefreshDigest?.();
    });

  overlay
    .querySelector("#command-bar-close-btn")
    ?.addEventListener("click", () => {
      state.commandModelMenuOpen = null;
      actions.onCloseCommandBar?.();
    });

  bindDigestItemEvents(overlay, actions, true);

  bindBigBarEvents(
    overlay,
    "#command-bar-input",
    "#overlay-routes-slot",
    "overlay",
    actions,
    true,
    autoFocusInput && !state.commandModelMenuOpen,
    () => renderCommandBarOverlay(actions, false)
  );
}

function bindBigBarEvents(
  root: HTMLElement,
  inputSelector: string,
  slotSelector: string,
  prefixId: "start" | "overlay",
  actions: StartScreenActions,
  isOverlay: boolean,
  autoFocusInput: boolean,
  onRefreshSelf: () => void
): void {
  const input = root.querySelector(inputSelector) as HTMLInputElement | null;
  const slot = root.querySelector(slotSelector) as HTMLElement | null;
  if (!input || !slot) return;

  if (autoFocusInput) {
    input.focus();
    const len = input.value.length;
    input.setSelectionRange(len, len);
  }

  const refreshSlot = () => {
    const routes = rankCommandBarRoutes(state.commandBarInput);
    if (state.commandBarSelectedIdx >= routes.length) {
      state.commandBarSelectedIdx = 0;
    }
    slot.innerHTML = renderRoutesListHtml(
      routes,
      state.commandBarSelectedIdx,
      prefixId
    );
    bindRouteClicks();
  };

  const executeRouteAt = (idx: number) => {
    const routes = rankCommandBarRoutes(state.commandBarInput);
    const chosen = routes[idx] ?? routes[0];
    if (!chosen) return;
    const raw = state.commandBarInput.trim();
    state.commandBarInput = "";
    state.commandBarSelectedIdx = 0;
    state.commandModelMenuOpen = null;
    if (actions.onExecuteCommandRoute) {
      actions.onExecuteCommandRoute(chosen, raw);
    } else if (raw) {
      actions.onSubmitStartInput(raw);
    }
  };

  const bindRouteClicks = () => {
    slot.querySelectorAll("[data-cmd-route-idx]").forEach((el) => {
      el.addEventListener("click", () => {
        const idx = Number(
          (el as HTMLElement).getAttribute("data-cmd-route-idx") ?? "0"
        );
        executeRouteAt(idx);
      });
    });
  };

  bindRouteClicks();

  root.querySelector(`#${prefixId}-submit-btn`)?.addEventListener("click", () => {
    executeRouteAt(state.commandBarSelectedIdx);
  });

  root
    .querySelector(`#${prefixId}-model-chip`)
    ?.addEventListener("click", (e) => {
      e.stopPropagation();
      state.commandModelMenuOpen =
        state.commandModelMenuOpen === prefixId ? null : prefixId;
      onRefreshSelf();
    });

  root.querySelectorAll("[data-select-cmd-model]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const mId = (btn as HTMLElement).getAttribute("data-select-cmd-model");
      state.commandModelMenuOpen = null;
      if (mId) {
        actions.onChangeModel(mId as LocalModelId);
        if (isOverlay) {
          renderCommandBarOverlay(actions, false);
        }
      } else {
        onRefreshSelf();
      }
    });
  });

  root
    .querySelector(`#${prefixId}-web-toggle`)
    ?.addEventListener("click", () => {
      actions.onToggleWeb();
      if (isOverlay) {
        renderCommandBarOverlay(actions, false);
      }
    });

  root
    .querySelector(`#${prefixId}-mic-btn`)
    ?.addEventListener("click", () => {
      actions.onToggleVoicePrompt?.(isOverlay ? "command_overlay" : "command_start");
    });

  input.addEventListener("input", () => {
    state.commandBarInput = input.value;
    state.commandBarSelectedIdx = 0;
    refreshSlot();
  });

  input.addEventListener("keydown", (e) => {
    const routes = rankCommandBarRoutes(state.commandBarInput);
    if (e.key === "ArrowDown") {
      e.preventDefault();
      state.commandBarSelectedIdx =
        routes.length > 0
          ? (state.commandBarSelectedIdx + 1) % routes.length
          : 0;
      refreshSlot();
      return;
    }
    if (e.key === "ArrowUp") {
      e.preventDefault();
      state.commandBarSelectedIdx =
        routes.length > 0
          ? (state.commandBarSelectedIdx - 1 + routes.length) % routes.length
          : 0;
      refreshSlot();
      return;
    }
    if (e.key === "Enter") {
      e.preventDefault();
      executeRouteAt(state.commandBarSelectedIdx);
      return;
    }
    if (e.key === "Escape") {
      if (state.commandModelMenuOpen === prefixId) {
        e.preventDefault();
        state.commandModelMenuOpen = null;
        onRefreshSelf();
        return;
      }
      if (isOverlay) {
        e.preventDefault();
        actions.onCloseCommandBar?.();
      } else {
        input.value = "";
        state.commandBarInput = "";
        state.commandBarSelectedIdx = 0;
        refreshSlot();
      }
    }
  });
}

let stopPostUnlockDither: (() => void) | null = null;

function syncGlassLoadStepList(listEl: HTMLElement): void {
  const steps = state.unlockSteps ?? [];
  const existingRows = Array.from(listEl.children) as HTMLElement[];
  const needsRebuild =
    existingRows.length !== steps.length ||
    steps.some((st, idx) => existingRows[idx]?.getAttribute("data-step-id") !== st.id);

  if (needsRebuild) {
    listEl.innerHTML = steps
      .map((st) => {
        const markHtml =
          st.status === "done"
            ? icon("check", "ico-sm")
            : `<span class="glass-step-dot" aria-hidden="true"></span>`;
        return `
          <li class="glass-load-step" data-step-id="${escapeHtml(st.id)}" data-status="${escapeHtml(st.status)}">
            <span class="glass-step-mark" aria-hidden="true">${markHtml}</span>
            <span class="glass-step-label">${escapeHtml(st.label)}</span>
            <span class="glass-step-detail">${escapeHtml(st.detail ?? "")}</span>
          </li>
        `;
      })
      .join("");
    return;
  }

  for (let i = 0; i < steps.length; i++) {
    const st = steps[i];
    const li = existingRows[i];
    const prevStatus = li.getAttribute("data-status");
    if (prevStatus !== st.status) {
      li.setAttribute("data-status", st.status);
      const markEl = li.querySelector(".glass-step-mark");
      if (markEl && (prevStatus === "done" || st.status === "done")) {
        markEl.innerHTML =
          st.status === "done"
            ? icon("check", "ico-sm")
            : `<span class="glass-step-dot" aria-hidden="true"></span>`;
      }
    }
    const lblEl = li.querySelector(".glass-step-label");
    if (lblEl && lblEl.textContent !== st.label) {
      lblEl.textContent = st.label;
    }
    const detEl = li.querySelector(".glass-step-detail");
    const nextDetail = st.detail ?? "";
    if (detEl && detEl.textContent !== nextDetail) {
      detEl.textContent = nextDetail;
    }
  }
}

export function renderPostUnlockGlassOverlay(): void {
  const existing = document.getElementById("post-unlock-glass-overlay");
  if (!state.postUnlockLoading) {
    if (stopPostUnlockDither) {
      stopPostUnlockDither();
      stopPostUnlockDither = null;
    }
    existing?.remove();
    return;
  }

  const labelText = state.postUnlockLabel || t("profile.syncing_vault");
  const activeName =
    state.knowledge.profile?.active_profile?.name ||
    state.postUnlockTitle ||
    state.knowledge.profile?.active_profile_id ||
    t("profile.unlocking_short");

  if (existing) {
    const statusEl = document.getElementById("post-unlock-status-text");
    if (statusEl && statusEl.textContent !== labelText) {
      statusEl.textContent = labelText;
    }
    const titleEl = document.getElementById("post-unlock-profile-title");
    if (titleEl && titleEl.textContent !== activeName) {
      titleEl.textContent = activeName;
    }
    const listEl = document.getElementById("post-unlock-step-list");
    if (listEl) {
      syncGlassLoadStepList(listEl);
    }
    return;
  }

  if (stopPostUnlockDither) {
    stopPostUnlockDither();
    stopPostUnlockDither = null;
  }

  const overlay = document.createElement("div");
  overlay.id = "post-unlock-glass-overlay";
  overlay.className = "glass-load-backdrop";
  overlay.innerHTML = `
    <div class="glass-load-panel" role="status" aria-live="polite">
      <canvas id="post-unlock-dither-canvas" aria-hidden="true"></canvas>
      <div id="post-unlock-profile-title" class="glass-load-title">${escapeHtml(activeName)}</div>
      <div id="post-unlock-status-text" class="glass-load-status">${escapeHtml(labelText)}</div>
      <ul id="post-unlock-step-list" class="glass-load-steps"></ul>
    </div>
  `;
  document.body.appendChild(overlay);

  const listEl = document.getElementById("post-unlock-step-list");
  if (listEl) {
    syncGlassLoadStepList(listEl);
  }

  const cv = document.getElementById("post-unlock-dither-canvas") as HTMLCanvasElement | null;
  if (cv) {
    stopPostUnlockDither = startDitherLoaderAnimation(cv, {
      size: 76,
      theme: getResolvedTheme(),
    });
  }
}

export function renderProfileUnlockOverlay(actions: {
  onUnlockProfile?: (profileId: string, pin: string) => void;
  onUnlockProfileKeychain?: (profileId: string) => void;
  onCreateProfile?: (name: string, pin: string) => void;
  onImportProfileFile?: (bundleB64: string, pin: string, localPin?: string) => void;
  onDismissProfilePrompt?: () => void;
}): void {
  let overlay = document.getElementById("profile-unlock-overlay");
  const profileInfo = state.knowledge.profile;
  const isUnlocked = Boolean(
    profileInfo?.unlocked && profileInfo?.active_profile
  );

  if (!state.profilePromptOpen || isUnlocked || state.onboardingStep !== null) {
    if (overlay) {
      overlay.remove();
    }
    return;
  }

  if (!overlay) {
    overlay = document.createElement("div");
    overlay.id = "profile-unlock-overlay";
    overlay.className = "modal-backdrop";
    document.body.appendChild(overlay);
  } else {
    overlay.className = "modal-backdrop";
  }

  const profilesList = profileInfo?.profiles ?? [];
  const modalUnlockDefaultPid = preferredUnlockProfileId(profilesList);
  const unlockBusy = Boolean(state.profileUnlocking);
  const disabledAttr = unlockBusy ? "disabled" : "";

  overlay.innerHTML = `
    <div id="profile-unlock-modal" class="card profile-modal">
      <div class="card-h">
        ${icon("lock", "ico-sm")}
        <b>${escapeHtml(t("profile.unlock_modal_title"))}</b>
        <button id="profile-modal-dismiss-btn" class="btn btn--ghost btn--s end" type="button" ${disabledAttr}>${escapeHtml(t("profile.skip"))}</button>
      </div>
      ${
        unlockBusy
          ? `<div class="unlock-loading-row" role="status" aria-live="polite"><span class="satz-spinner" aria-hidden="true"></span><span>${escapeHtml(state.profileUnlockLabel || t("profile.unlocking_long"))}</span></div>`
          : ""
      }
      ${
        !unlockBusy && state.profileStatusMessage
          ? `<div class="${renderBannerClass(state.profileStatusMessage)}">${escapeHtml(state.profileStatusMessage)}</div>`
          : ""
      }
      ${
        profilesList.length > 0
          ? `
            <div class="section">
              <div class="muted">${escapeHtml(t("profile.unlock_modal_hint"))}</div>
              <div class="form-row">
                <select id="profile-modal-select" class="select" ${disabledAttr}>
                  ${profilesList
                    .map(
                      (p) =>
                        `<option value="${escapeHtml(p.id)}" ${p.id === modalUnlockDefaultPid ? "selected" : ""}>${escapeHtml(p.name)} (${escapeHtml(p.id)})</option>`
                    )
                    .join("")}
                </select>
                <input
                  id="profile-modal-pin"
                  class="input pin"
                  type="password"
                  inputmode="numeric"
                  maxlength="6"
                  spellcheck="false"
                  autocorrect="off"
                  autocapitalize="off"
                  placeholder="${escapeHtml(t("profile.pin_placeholder"))}"
                  ${disabledAttr}
                />
                <button id="profile-modal-unlock-btn" class="btn btn--primary" type="button" ${disabledAttr}>${escapeHtml(unlockBusy ? t("profile.unlocking_short") : t("profile.unlock_btn"))}</button>
                ${deviceUnlockButtonHtml("profile-modal-device-btn", modalUnlockDefaultPid, disabledAttr)}
              </div>
            </div>
            <div class="sep"></div>
          `
          : ""
      }
      <div class="section">
        <div class="muted">${escapeHtml(profilesList.length > 0 ? t("profile.or_create_new") : t("profile.create_new_hint"))}</div>
        <div class="form-row">
          <input
            id="profile-modal-create-name"
            class="input"
            type="text"
            spellcheck="false"
            autocorrect="off"
            autocapitalize="off"
            placeholder="${escapeHtml(t("profile.name_placeholder"))}"
            ${disabledAttr}
          />
          <input
            id="profile-modal-create-pin"
            class="input pin"
            type="password"
            inputmode="numeric"
            maxlength="6"
            spellcheck="false"
            autocorrect="off"
            autocapitalize="off"
            placeholder="${escapeHtml(t("profile.pin6_placeholder"))}"
            ${disabledAttr}
          />
          <button id="profile-modal-create-btn" class="btn" type="button" ${disabledAttr}>${escapeHtml(unlockBusy ? t("profile.creating") : t("profile.create_unlock"))}</button>
        </div>
      </div>
      ${renderProfileUploadSectionHtml("modal")}
    </div>
  `;

  const pinEl = overlay.querySelector(
    "#profile-modal-pin"
  ) as HTMLInputElement | null;
  const createNameEl = overlay.querySelector(
    "#profile-modal-create-name"
  ) as HTMLInputElement | null;
  if (!unlockBusy) {
    if (pinEl) {
      pinEl.focus();
    } else {
      createNameEl?.focus();
    }
  }

  overlay
    .querySelector("#profile-modal-dismiss-btn")
    ?.addEventListener("click", () => {
      if (state.profileUnlocking) return;
      actions.onDismissProfilePrompt?.();
    });

  const doUnlock = () => {
    if (state.profileUnlocking) return;
    const sel = overlay?.querySelector(
      "#profile-modal-select"
    ) as HTMLSelectElement | null;
    const pid = sel?.value || profilesList[0]?.id || "";
    const pin = pinEl?.value.trim() ?? "";
    if (pid && pin && actions.onUnlockProfile) {
      actions.onUnlockProfile(pid, pin);
    }
  };

  overlay
    .querySelector("#profile-modal-unlock-btn")
    ?.addEventListener("click", doUnlock);
  bindDeviceUnlockButton(overlay, "profile-modal-select", "profile-modal-device-btn", actions.onUnlockProfileKeychain);
  pinEl?.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      doUnlock();
    } else if (e.key === "Escape") {
      e.preventDefault();
      if (!state.profileUnlocking) {
        actions.onDismissProfilePrompt?.();
      }
    }
  });

  const doCreate = () => {
    if (state.profileUnlocking) return;
    const cPinEl = overlay?.querySelector(
      "#profile-modal-create-pin"
    ) as HTMLInputElement | null;
    const name = createNameEl?.value.trim() ?? "";
    const pin = cPinEl?.value.trim() ?? "";
    if (name && pin && actions.onCreateProfile) {
      actions.onCreateProfile(name, pin);
    }
  };

  overlay
    .querySelector("#profile-modal-create-btn")
    ?.addEventListener("click", doCreate);
  overlay
    .querySelector("#profile-modal-create-pin")
    ?.addEventListener("keydown", (e) => {
      if ((e as KeyboardEvent).key === "Enter") {
        e.preventDefault();
        doCreate();
      }
    });

  bindProfileUploadSectionEvents(overlay, "modal", actions.onImportProfileFile);
}
