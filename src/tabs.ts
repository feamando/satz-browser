import { apiSyncTabWebviews } from "./api";
import { icon } from "./design-system/icons";
import { bindFaviconFallbacks, renderSiteFaviconHtml } from "./favicon";
import { t, tCount } from "./i18n";
import { isModKey } from "./keys";
import { normalizeNotifSiteOriginFromUrl } from "./notifications";
import { escapeHtml, extractDomain, formatClockSecs, getTabOpeningElapsedMs, isAppLocked, isHistoryV1Enabled, isMeetingUrl, isNotificationsV1Enabled, isPasswordsV2Enabled, MOD_LABEL, state } from "./state";
import type { NavSource, SitePermissionState, TabBoundsSpec } from "./types";
import { bindAddressCombobox, closeAddressSuggest } from "./history_suggest";

export interface TopBarActions {
  onNavTab: (tabId: string, action: "back" | "forward" | "reload") => void;
  onNavigateAddress: (tabId: string, url: string, opts?: { navSource?: NavSource }) => void;
  /** v0.41: "Switch to tab" rows in the address dropdown. */
  onSwitchToTab?: (tabId: string) => void;
  onTranslateTab?: (tabId: string, force?: boolean) => void;
  onWatchTab: (tabId: string) => void;
  onClipTabToNote?: (tabId: string) => void;
  onAutofillTab: (tabId: string, loginId?: string) => void;
  onToggleFillChooser?: (tabId: string) => void;
  onGeneratePasswordTab?: (tabId: string) => void;
  onOpenPasswordsLane?: () => void;
  onUnlockForPasswords?: () => void;
  onToggleCodesPopover: (tabId: string) => void;
  onToggleSiteNotifMenu?: (tabId: string) => void;
  onSetSiteNotifPerm?: (tabId: string, origin: string, perm: SitePermissionState) => void;
  onRunComparer: () => void;
  onExitCompare: () => void;
  onToggleCompareMode: () => void;
  onToggleAgentRail: () => void;
  onNewTab: () => void;
  onOpenCommandBar: () => void;
  onClearDrivesSearch?: () => void;
  onToggleRecMenu?: () => void;
  onStartRecording?: (mode: "meeting" | "thought", sourceUrl?: string, sourceTitle?: string) => void;
  onPauseResumeRecording?: () => void;
  onStopRecording?: () => void;
  onOpenRecordingNote?: (noteId: string) => void;
}

export interface TabStripActions {
  onSelectTab: (tabId: string) => void;
  onToggleCompareCandidate: (tabId: string) => void;
  onNewTab: () => void;
  onCloseTab: (tabId: string) => void;
  onToggleCompareMode: () => void;
  onOpenNewsSettings?: (targetTab?: string) => void;
  onOpenNewsHome?: () => void;
}

export interface PasswordBarActions {
  onCommit: (pendingId: string, opts: { username?: string; createNew?: boolean; loginId?: string }) => void;
  onDismiss: (pendingId: string) => void;
  onNeverSave: (pendingId: string, origin: string) => void;
  onUnlock: () => void;
}

export function syncChromeContainer(): void {
  const chrome = document.getElementById("region-chrome");
  const topEl = document.getElementById("region-top");
  const stripEl = document.getElementById("region-tab-strip");
  const pwBarEl = document.getElementById("region-pw-bar");
  const notifBarEl = document.getElementById("region-notif-perm-bar");
  if (!chrome || !topEl || !stripEl) return;
  const allHidden =
    topEl.classList.contains("hidden") &&
    stripEl.classList.contains("hidden") &&
    (!pwBarEl || pwBarEl.classList.contains("hidden")) &&
    (!notifBarEl || notifBarEl.classList.contains("hidden"));
  chrome.classList.add("chrome", "glass");
  chrome.classList.toggle("hidden", allHidden);
  if (state.activeDetail) {
    scheduleWebviewLayoutSync();
  }
}

export function renderPasswordSaveBar(actions: PasswordBarActions): void {
  const bar = document.getElementById("region-pw-bar");
  if (!bar) return;

  if (
    isAppLocked() ||
    !isPasswordsV2Enabled() ||
    state.showKnowledgeView ||
    state.showBrainView ||
    state.pendingPasswords.length === 0
  ) {
    bar.classList.add("hidden");
    bar.innerHTML = "";
    syncChromeContainer();
    return;
  }

  const item = state.pendingPasswords[0];
  bar.classList.remove("hidden");

  if (item.locked || !state.knowledge.profile?.unlocked) {
    bar.innerHTML = `
      <div class="pw-save-bar-lead">
        ${icon("lock", "ico-sm")}
        <span class="pw-save-bar-title">${escapeHtml(t("pw.bar.locked_prompt", { host: item.host || item.origin }))}</span>
      </div>
      <div class="pw-save-bar-acts">
        <button id="pw-bar-unlock-btn" class="btn btn--primary btn--s" type="button">${escapeHtml(t("pw.bar.unlock"))}</button>
        <button id="pw-bar-dismiss-btn" class="btn btn--secondary btn--s" type="button">${escapeHtml(t("pw.bar.not_now"))}</button>
      </div>
    `;
    bar.querySelector("#pw-bar-unlock-btn")?.addEventListener("click", () => actions.onUnlock());
    bar.querySelector("#pw-bar-dismiss-btn")?.addEventListener("click", () => actions.onDismiss(item.pending_id));
    syncChromeContainer();
    return;
  }

  const cands = Array.isArray(item.existing_candidates) ? item.existing_candidates : [];
  const defaultChoice =
    item.mode === "update_or_save" || item.mode === "update"
      ? (state.pendingPasswordChoiceById[item.pending_id] || item.matching_login_id || cands[0]?.id || "__new__")
      : "__new__";
  const showSelector = item.mode === "update_or_save" || (item.mode === "update" && cands.length > 0);
  const promptText =
    item.mode === "update"
      ? t("pw.bar.update_prompt", {
          username: item.username || cands[0]?.username || item.host,
          host: item.host || item.origin,
        })
      : item.mode === "update_or_save"
        ? t("pw.bar.update_or_save_prompt", { host: item.host || item.origin })
        : t("pw.bar.save_prompt", { host: item.host || item.origin });
  const primaryLabel =
    defaultChoice !== "__new__" && item.mode !== "save" ? t("pw.bar.update") : t("pw.bar.save");

  bar.innerHTML = `
    <div class="pw-save-bar-lead">
      ${icon("lock", "ico-sm")}
      <span class="pw-save-bar-title">${escapeHtml(promptText)}</span>
      ${
        showSelector
          ? `<select id="pw-bar-choice-select" class="pw-save-bar-select">
              ${cands
                .map(
                  (c) =>
                    `<option value="${escapeHtml(c.id)}"${defaultChoice === c.id ? " selected" : ""}>${escapeHtml(
                      t("pw.bar.update_candidate", { username: c.username || c.title || item.host })
                    )}</option>`
                )
                .join("")}
              <option value="__new__"${defaultChoice === "__new__" ? " selected" : ""}>${escapeHtml(
                t("pw.bar.save_new_option", { username: item.username || item.host })
              )}</option>
            </select>`
          : `<input id="pw-bar-user-input" class="pw-save-bar-user" type="text" spellcheck="false" autocomplete="off" placeholder="${escapeHtml(
              t("pw.bar.username_ph")
            )}" value="${escapeHtml(item.username)}" />`
      }
    </div>
    <div class="pw-save-bar-acts">
      <button id="pw-bar-save-btn" class="btn btn--primary btn--s" type="button">${escapeHtml(primaryLabel)}</button>
      ${
        item.mode !== "update"
          ? `<button id="pw-bar-never-btn" class="btn btn--secondary btn--s" type="button">${escapeHtml(t("pw.bar.never"))}</button>`
          : ""
      }
      <button id="pw-bar-dismiss-btn" class="btn btn--secondary btn--s" type="button">${escapeHtml(t("pw.bar.not_now"))}</button>
    </div>
  `;

  const selEl = bar.querySelector("#pw-bar-choice-select") as HTMLSelectElement | null;
  selEl?.addEventListener("change", () => {
    state.pendingPasswordChoiceById[item.pending_id] = selEl.value;
    const saveBtn = bar.querySelector("#pw-bar-save-btn");
    if (saveBtn) {
      saveBtn.textContent = selEl.value === "__new__" ? t("pw.bar.save") : t("pw.bar.update");
    }
  });
  bar.querySelector("#pw-bar-save-btn")?.addEventListener("click", () => {
    const userInput = bar.querySelector("#pw-bar-user-input") as HTMLInputElement | null;
    const choice = selEl ? selEl.value : item.mode === "update" ? item.matching_login_id || "__new__" : "__new__";
    const createNew = choice === "__new__";
    actions.onCommit(item.pending_id, {
      username: userInput ? userInput.value.trim() : item.username,
      createNew,
      loginId: createNew ? undefined : choice,
    });
  });
  bar.querySelector("#pw-bar-never-btn")?.addEventListener("click", () => {
    actions.onNeverSave(item.pending_id, item.origin);
  });
  bar.querySelector("#pw-bar-dismiss-btn")?.addEventListener("click", () => {
    actions.onDismiss(item.pending_id);
  });
  syncChromeContainer();
}

export function renderTopBar(actions: TopBarActions): void {
  const container = document.getElementById("region-top");
  if (!container) return;

  const detail = state.activeDetail;
  if (isAppLocked() || !detail || state.showKnowledgeView || state.showBrainView) {
    if (state.addressSuggestOpen) closeAddressSuggest({ silent: true });
    container.classList.add("hidden");
    container.classList.remove("chrome-row");
    container.innerHTML = "";
    syncChromeContainer();
    return;
  }

  container.classList.remove("hidden");
  container.classList.add("chrome-row");

  // v0.41: keep what the user is typing (and the open dropdown) across top bar re-renders.
  const prevAddr = isHistoryV1Enabled()
    ? (container.querySelector("[data-address-tab]") as HTMLInputElement | null)
    : null;
  const keepAddr =
    prevAddr && document.activeElement === prevAddr
      ? {
          tabId: prevAddr.getAttribute("data-address-tab") || "",
          value: prevAddr.value,
          selStart: prevAddr.selectionStart,
          selEnd: prevAddr.selectionEnd,
        }
      : null;

  const openTabs = detail.tabs.filter((t) => t.is_open);
  const isMailConv = detail.conversation.origin === "mail";
  const isNewsConv = detail.conversation.origin === "news";
  const isDrivesConv = detail.conversation.origin === "drives";
  const isNotesConv = detail.conversation.origin === "notes";
  const isSettingsConv = detail.conversation.origin === "settings";
  const isNewsSettingsConv = detail.conversation.origin === "news_settings";
  const isAnySettingsConv = isSettingsConv || isNewsSettingsConv;
  const isCompare = state.compareMode && state.compareTabIds.length >= 2;
  const activeTab = !isCompare
    ? openTabs.find((t) => t.id === state.activeTabId)
    : undefined;
  const isMailMsgTab = Boolean(
    activeTab && (activeTab.kind === "mail" || activeTab.url.startsWith("satzmail://"))
  );
  const isComposeTab = activeTab?.kind === "compose";
  const isSiteTab = Boolean(activeTab && !isMailMsgTab && !isComposeTab);
  const siteTab = isSiteTab ? activeTab! : null;
  const isChatTab = !isCompare && state.activeTabId === "chat";
  const tabsVisible =
    isMailConv ||
    isNewsConv ||
    isDrivesConv ||
    isNotesConv ||
    isAnySettingsConv ||
    openTabs.length > 0;
  const supportsAgent =
    !isAnySettingsConv && (isCompare || isChatTab || isSiteTab || isMailMsgTab);
  const tabDomain = siteTab ? extractDomain(siteTab.url) : "";
  const promoCacheKey = siteTab ? `${siteTab.id}:${tabDomain}` : "";
  const activePromoCodes = siteTab
    ? (state.siteTabPromoCodes[promoCacheKey] ??
        state.siteTabPromoCodes[siteTab.id] ??
        [])
    : [];
  const showCodesPopover = Boolean(
    siteTab &&
      state.openCodesPopoverTabId === siteTab.id &&
      activePromoCodes.length > 0
  );

  const navHtml = `
      <div class="top-nav">
        <button class="ibtn ibtn--s" type="button" data-nav-btn="back"${siteTab ? ` data-tab="${escapeHtml(siteTab.id)}"` : ""} title="${escapeHtml(t("top.back"))}">${icon("back")}</button>
        <button class="ibtn ibtn--s" type="button" data-nav-btn="forward"${siteTab ? ` data-tab="${escapeHtml(siteTab.id)}"` : ""} title="${escapeHtml(t("top.forward"))}">${icon("fwd")}</button>
        <button class="ibtn ibtn--s" type="button" data-nav-btn="reload"${siteTab ? ` data-tab="${escapeHtml(siteTab.id)}"` : ""} title="${escapeHtml(t("top.reload"))}">${icon("reload")}</button>
      </div>
    `;

  let centerHtml = "";
  if (siteTab) {
    const isSecure = siteTab.url.startsWith("https://");
    const addrIcon = isSecure ? icon("lock", "ico-sm") : icon("globe", "ico-sm");
    const displayVal = siteTab.url === "about:blank" ? "" : siteTab.url;
    const notifV1 = isNotificationsV1Enabled();
    const siteNotifOrigin = notifV1 ? normalizeNotifSiteOriginFromUrl(siteTab.url) : null;
    const cachedPermEntry = siteNotifOrigin ? state.tabNotifPermByTab[siteTab.id] : undefined;
    const currentSitePerm: SitePermissionState =
      cachedPermEntry && cachedPermEntry.origin === siteNotifOrigin ? cachedPermEntry.state : "ask";
    const isQuietBlocked = Boolean(
      siteNotifOrigin &&
        state.notifQuietBlockedByTab[siteTab.id] === siteNotifOrigin &&
        currentSitePerm !== "allow"
    );
    const siteMenuOpen = Boolean(siteNotifOrigin && state.siteNotifMenuOpenTabId === siteTab.id);
    const siteHostLabel = siteNotifOrigin ? extractDomain(siteNotifOrigin) : tabDomain;

    const siteLeadHtml = siteNotifOrigin
      ? `
        <div class="notif-site-anchor">
          <button
            id="top-site-info-btn"
            type="button"
            class="ibtn ibtn--s notif-site-btn ${siteMenuOpen ? "active on" : ""}"
            data-site-info-tab="${escapeHtml(siteTab.id)}"
            aria-expanded="${siteMenuOpen ? "true" : "false"}"
            title="${escapeHtml(t("notif.site_info_title"))}"
          >${addrIcon}</button>
          ${
            siteMenuOpen
              ? `
                <div class="menu notif-site-menu" role="dialog" aria-label="${escapeHtml(t("notif.site_info_title"))}">
                  <div class="notif-site-menu-head">
                    <strong class="truncate">${escapeHtml(siteHostLabel)}</strong>
                    <span class="muted">${escapeHtml(t("notif.site_perm_label"))}</span>
                  </div>
                  <div class="seg notif-site-seg" role="group" aria-label="${escapeHtml(t("notif.site_perm_label"))}">
                    <button type="button" data-site-notif-tab="${escapeHtml(siteTab.id)}" data-site-notif-origin="${escapeHtml(siteNotifOrigin)}" data-site-notif-perm="allow" aria-pressed="${currentSitePerm === "allow"}">${escapeHtml(t("notif.perm_allow"))}</button>
                    <button type="button" data-site-notif-tab="${escapeHtml(siteTab.id)}" data-site-notif-origin="${escapeHtml(siteNotifOrigin)}" data-site-notif-perm="block" aria-pressed="${currentSitePerm === "block"}">${escapeHtml(t("notif.perm_block"))}</button>
                    <button type="button" data-site-notif-tab="${escapeHtml(siteTab.id)}" data-site-notif-origin="${escapeHtml(siteNotifOrigin)}" data-site-notif-perm="ask" aria-pressed="${currentSitePerm === "ask"}">${escapeHtml(t("notif.perm_ask"))}</button>
                  </div>
                </div>
              `
              : ""
          }
        </div>
      `
      : addrIcon;

    const quietChipHtml = isQuietBlocked
      ? `
        <button
          id="top-notif-quiet-chip"
          type="button"
          class="chip notif-quiet-chip ${siteMenuOpen ? "active" : ""}"
          data-site-info-tab="${escapeHtml(siteTab.id)}"
          title="${escapeHtml(t("notif.quiet_blocked_title"))}"
        >
          ${icon("bell-off", "ico-sm")}
          <span>${escapeHtml(t("notif.quiet_blocked_short"))}</span>
        </button>
      `
      : "";

    centerHtml = `
      <div class="addr" data-tier="2">
        ${siteLeadHtml}
        <input
          id="address-input-${escapeHtml(siteTab.id)}"
          class="address-input"
          data-address-tab="${escapeHtml(siteTab.id)}"
          type="text"
          spellcheck="false"
          autocorrect="off"
          autocapitalize="off"
          placeholder="${escapeHtml(t("top.addr_placeholder"))}"
          value="${escapeHtml(displayVal)}"
        />
        ${
          activePromoCodes.length > 0
            ? `
              <div class="suffix codes-pop-anchor">
                ${quietChipHtml}
                <button
                  type="button"
                  data-codes-pill-tab="${escapeHtml(siteTab.id)}"
                  class="chip is-on ${showCodesPopover ?"active" : ""}"
                  title="${escapeHtml(t("top.promo_title", { domain: tabDomain }))}"
                >
                  ${escapeHtml(tCount("top.promo_count", activePromoCodes.length))}
                </button>
                ${
                  showCodesPopover
                    ? `
                      <div class="menu codes-pop-menu">
                        ${activePromoCodes
                          .map((c) => {
                            const codeStr = String(c.code ?? "");
                            const valStr = String(c.discount_value ?? "");
                            const expStr = String(c.expiry ?? "");
                            return `
                              <button class="menu-item" type="button" data-copy-promo-code="${escapeHtml(codeStr)}">
                                <strong>${escapeHtml(codeStr)}</strong>
                                <span class="muted">${valStr ? escapeHtml(valStr) : ""}${expStr ? ` · ${escapeHtml(t("top.promo_exp", { expiry: expStr }))}` : ""}</span>
                              </button>
                            `;
                          })
                          .join("")}
                      </div>
                    `
                    : ""
                }
              </div>
            `
            : `<span class="suffix">${quietChipHtml}<span class="kbd">${escapeHtml(MOD_LABEL.toUpperCase())}+L</span></span>`
        }
      </div>
    `;
  } else if (isCompare) {
    centerHtml = `
      <div class="addr" data-tier="2">
        ${icon("compare", "ico-sm")}
        <span class="addr-static truncate">${escapeHtml(t("top.compare_panes", { count: Math.min(4, state.compareTabIds.length) }))}</span>
      </div>
    `;
  } else if (isComposeTab) {
    centerHtml = `
      <div class="addr" data-tier="2">
        ${icon("compose", "ico-sm")}
        <span class="addr-static truncate">${escapeHtml(t("top.compose_message"))}</span>
      </div>
    `;
  } else if (isMailMsgTab && activeTab) {
    centerHtml = `
      <div class="addr" data-tier="2">
        ${icon("mail", "ico-sm")}
        <span class="addr-static truncate">${escapeHtml(activeTab.title || t("top.email_message"))}</span>
      </div>
    `;
  } else if (isMailConv) {
    const activeAcct = state.mailAccounts.find(
      (a) => a.id === state.mailActiveAccountId
    );
    const scopeLabel = activeAcct
      ? activeAcct.label || activeAcct.email
      : t("rail.all_mail");
    const laneKeyMap: Record<string, string> = {
      inbox: t("top.mail_inbox"),
      pings: t("top.mail_pings"),
      orders: t("top.mail_orders"),
      promos: t("top.mail_promos"),
    };
    const laneLabel = state.activeTabId.startsWith("lane:")
      ? ` · ${laneKeyMap[state.activeTabId.slice(5)] ?? state.activeTabId.slice(5)}`
      : state.activeTabId === "chat"
        ? ` · ${t("common.chat")}`
        : "";
    centerHtml = `
      <div class="addr addr-static-box" data-tier="2">
        ${icon("mail", "ico-sm")}
        <span class="addr-static truncate">${escapeHtml(t("common.mail"))} · ${escapeHtml(scopeLabel)}${escapeHtml(laneLabel)}</span>
      </div>
    `;
  } else if (isSettingsConv || isNewsSettingsConv) {
    const prof = state.knowledge.profile;
    const isUnlocked = Boolean(prof?.unlocked && prof?.active_profile);
    const labelText = isNewsSettingsConv
      ? isUnlocked
        ? t("top.news_settings_chat", { name: prof?.active_profile?.name || "profile" })
        : t("top.news_settings_locked")
      : isUnlocked
        ? t("top.settings_unlocked", { name: prof?.active_profile?.name || "profile" })
        : t("top.settings_locked");
    centerHtml = `
      <div class="addr addr-static-box" data-tier="2">
        ${icon("settings", "ico-sm")}
        <span class="addr-static truncate">${escapeHtml(labelText)}</span>
      </div>
    `;
  } else {
    const drivesQuery = isDrivesConv ? state.drivesSearchQuery.trim() : "";
    const promptHint = isNewsConv
      ? t("top.search_explore_news")
      : isDrivesConv
        ? drivesQuery
          ? t("top.search_drives_active", { query: drivesQuery })
          : t("top.search_explore_drives")
        : isNotesConv
          ? t("top.search_explore_notes")
          : detail.conversation.title || t("top.search_or_url");
    centerHtml = `
      <div class="addr" data-tier="2">
        <button id="top-cmd-addr-btn" class="addr-trigger" type="button" title="${escapeHtml(t("rail.cmd_title", { mod: MOD_LABEL }))}">
          ${icon("search", "ico-sm")}
          <span class="truncate">${escapeHtml(promptHint)}</span>
          <span class="suffix"><span class="kbd">${escapeHtml(MOD_LABEL.toUpperCase())}+K</span></span>
        </button>
        ${
          isDrivesConv && drivesQuery
            ? `<button id="top-clear-drives-search-btn" class="ibtn ibtn--s" type="button" title="${escapeHtml(t("common.clear"))}">${icon("x", "ico-sm")}</button>`
            : ""
        }
      </div>
    `;
  }

  const activeRec = state.audioRecording;
  const isRecLive = Boolean(
    activeRec && (activeRec.state === "recording" || activeRec.state === "paused" || activeRec.state === "stopping")
  );
  const isMeetingPage = Boolean(siteTab && isMeetingUrl(siteTab.url));
  const recRmsPct = activeRec && activeRec.state === "recording"
    ? Math.min(100, Math.max(8, Math.round(Math.max(state.audioMicRms, state.audioSystemRms) * 650)))
    : 0;
  const recControlsHtml = isRecLive && activeRec
    ? `
      <div class="rec-live-pill rec ${activeRec.state ==="paused" ? "paused" : ""}">
        <span class="dot rec" aria-hidden="true"></span>
        <span class="rec-live-badge">${escapeHtml(activeRec.state === "paused" ? t("voice.paused") : t("voice.rec_label"))}</span>
        <span id="top-rec-timer" class="rec-live-timer">${escapeHtml(formatClockSecs(activeRec.elapsed_secs))}</span>
        <span class="rec-rms-track" aria-hidden="true"><span id="top-rec-rms-fill" class="rec-rms-fill" style="width:${recRmsPct}%"></span></span>
        <button id="top-rec-pause-btn" class="rec-ctrl-btn" type="button" title="${escapeHtml(activeRec.state === "paused" ? t("voice.resume") : t("voice.pause"))}">${escapeHtml(activeRec.state === "paused" ? t("voice.resume") : t("voice.pause"))}</button>
        <button id="top-rec-stop-btn" class="rec-ctrl-btn stop" type="button" title="${escapeHtml(t("voice.stop"))}">${escapeHtml(t("voice.stop"))}</button>
        ${
          activeRec.note_id
            ? `<button id="top-rec-open-note-btn" class="rec-ctrl-btn" type="button" data-rec-open-note="${escapeHtml(activeRec.note_id)}" title="${escapeHtml(t("voice.open_note"))}">${escapeHtml(t("voice.open_note"))}</button>`
            : ""
        }
      </div>
    `
    : `
      <div class="rec-anchor">
        <button
          id="top-rec-menu-btn"
          class="btn btn--secondary btn--s rec rec-trigger ${isMeetingPage ?"rec-suggested" : ""} ${state.recPopoverOpen ? "on" : ""}"
          type="button"
          aria-expanded="${state.recPopoverOpen ? "true" : "false"}"
          title="${escapeHtml(isMeetingPage ? t("voice.record_meeting_hint") : t("voice.rec_btn_title"))}"
        >
          <span class="dot rec" aria-hidden="true"></span>
          <span>${escapeHtml(t("voice.rec_short"))}</span>
        </button>
        ${
          state.recPopoverOpen
            ? `
              <div class="menu rec-popover" role="menu">
                <button class="menu-item" type="button" data-rec-start-mode="meeting">
                  ${icon("users", "ico-sm")}
                  <span>${escapeHtml(t("voice.record_meeting"))}</span>
                </button>
                <button class="menu-item" type="button" data-rec-start-mode="thought">
                  ${icon("mic", "ico-sm")}
                  <span>${escapeHtml(t("voice.record_thought"))}</span>
                </button>
              </div>
            `
            : ""
        }
      </div>
    `;

  const topActionBtnCls = "btn btn--secondary btn--s";
  const topIconBtnCls = "ibtn ibtn--s";
  const actionsHtml = `
    <div class="top-actions">
      ${
        !tabsVisible
          ? `<button id="tab-strip-add-btn" class="${topIconBtnCls}" type="button" title="${escapeHtml(t("top.new_tab_title", { mod: MOD_LABEL }))}">${icon("plus")}</button>`
          : ""
      }
      ${(() => {
        if (!siteTab) return "";
        const matchInfo = state.tabLoginMatches[siteTab.id];
        const primary = matchInfo?.primary ?? [];
        const related = matchInfo?.related ?? [];
        const totalMatches = primary.length + related.length;
        const hasPwField = Boolean(state.tabHasPasswordField[siteTab.id]);
        const isUnlocked = Boolean(state.knowledge.profile?.unlocked);
        if (!hasPwField && totalMatches === 0 && isUnlocked) return "";
        if (!isUnlocked && !hasPwField && !state.tabCanFillLogin[siteTab.id]) return "";

        const chooserOpen = Boolean(
          state.loginChooserOpen && state.loginChooserTabId === siteTab.id
        );
        const pillLabel = !isUnlocked
          ? t("pw.fill.unlock_to_fill")
          : totalMatches > 0
            ? tCount("pw.fill.saved_count", totalMatches)
            : t("top.fill_login");
        const relDomain = matchInfo?.etld_plus_1 || tabDomain;

        return `
          <div class="pw-chooser-anchor">
            <button
              id="top-fill-v2-btn"
              class="${topActionBtnCls} ${chooserOpen ? "active on" : ""}"
              type="button"
              data-fill-chooser-tab="${escapeHtml(siteTab.id)}"
              aria-expanded="${chooserOpen ? "true" : "false"}"
              title="${escapeHtml(t("pw.fill.trigger_title", { mod: MOD_LABEL }))}"
            >
              ${icon("lock", "ico-sm")}
              <span>${escapeHtml(pillLabel)}</span>
            </button>
            ${
              chooserOpen
                ? `
                  <div class="menu pw-chooser-pop" role="menu">
                    ${
                      !isUnlocked
                        ? `
                          <div class="pw-chooser-section">${escapeHtml(t("pw.fill.locked_title"))}</div>
                          <div class="pw-chooser-empty">${escapeHtml(t("pw.fill.locked_desc"))}</div>
                          <button class="menu-item" type="button" data-fill-unlock-btn="1">
                            ${icon("lock", "ico-sm")}
                            <span>${escapeHtml(t("pw.fill.unlock_btn"))}</span>
                          </button>
                        `
                        : `
                          ${
                            primary.length > 0
                              ? primary
                                  .map(
                                    (entry) => `
                                      <button class="menu-item pw-chooser-item" type="button" data-fill-login-id="${escapeHtml(entry.id)}" data-fill-tab="${escapeHtml(siteTab.id)}">
                                        <span class="pw-chooser-item-row">
                                          <strong>${escapeHtml(entry.title || siteTab.title || tabDomain)}</strong>
                                          <span class="badge soft">${escapeHtml(t("pw.fill.exact_badge"))}</span>
                                        </span>
                                        <span class="pw-chooser-sub truncate">${escapeHtml(entry.username || entry.origins[0] || "")}</span>
                                      </button>
                                    `
                                  )
                                  .join("")
                              : ""
                          }
                          ${
                            related.length > 0
                              ? `
                                <div class="pw-chooser-section">${escapeHtml(t("pw.fill.other_logins_for", { domain: relDomain }))}</div>
                                ${related
                                  .map(
                                    (entry) => `
                                      <button class="menu-item pw-chooser-item" type="button" data-fill-login-id="${escapeHtml(entry.id)}" data-fill-tab="${escapeHtml(siteTab.id)}">
                                        <span class="pw-chooser-item-row">
                                          <strong>${escapeHtml(entry.title || entry.origins[0] || relDomain)}</strong>
                                          <span class="pw-chooser-sub">${escapeHtml(extractDomain(entry.origins[0] || ""))}</span>
                                        </span>
                                        <span class="pw-chooser-sub truncate">${escapeHtml(entry.username || "")}</span>
                                      </button>
                                    `
                                  )
                                  .join("")}
                              `
                              : ""
                          }
                          ${
                            totalMatches === 0
                              ? `<div class="pw-chooser-empty">${escapeHtml(t("pw.fill.none_for_site"))}</div>`
                              : ""
                          }
                          <div class="pw-chooser-sep" role="separator"></div>
                          <button class="menu-item" type="button" data-generate-pw-tab="${escapeHtml(siteTab.id)}">
                            ${icon("auto", "ico-sm")}
                            <span>${escapeHtml(t("pw.fill.suggest_password"))}</span>
                          </button>
                          <button class="menu-item" type="button" data-manage-passwords-btn="1">
                            ${icon("settings", "ico-sm")}
                            <span>${escapeHtml(t("pw.fill.manage_passwords"))}</span>
                          </button>
                        `
                    }
                  </div>
                `
                : ""
            }
          </div>
        `;
      })()}
      ${
        siteTab
          ? (() => {
              const tr = state.tabTranslationState[siteTab.id];
              const primaryLang = state.contentTranslationConfig?.primary_language || "en";
              if (tr?.status === "translating") {
                const lbl =
                  tr.blocksTotal && tr.blocksTotal > 0
                    ? t("top.translating_progress", {
                        done: tr.blocksDone ?? 0,
                        total: tr.blocksTotal,
                      })
                    : t("top.translating_page");
                return `<button class="${topActionBtnCls} active" type="button" data-translate-tab="${escapeHtml(siteTab.id)}" disabled title="${escapeHtml(t("top.translate_title", { lang: primaryLang }))}">${icon("translate", "ico-sm")}<span>${escapeHtml(lbl)}</span></button>`;
              }
              if (tr?.status === "translated") {
                const showingTr = tr.showingTranslated !== false;
                const src = tr.sourceLang || "?";
                const tgt = tr.targetLang || primaryLang;
                const lbl = showingTr
                  ? t("top.translated_badge", { src, tgt })
                  : t("top.show_translated_badge", { src, tgt });
                return `<button class="${topActionBtnCls} ${showingTr ?"active on" : ""}" type="button" data-translate-tab="${escapeHtml(siteTab.id)}" title="${escapeHtml(t("top.restore_page_title"))}">${icon("translate", "ico-sm")}<span>${escapeHtml(lbl)}</span></button>`;
              }
              if (tr?.status === "allowed_notice") {
                const src = tr.sourceLang || primaryLang;
                return `<span class="badge soft">${escapeHtml(t("top.page_allowed_notice", { lang: src }))}</span><button class="${topActionBtnCls}" type="button" data-translate-tab="${escapeHtml(siteTab.id)}" data-translate-force="1" title="${escapeHtml(t("top.page_allowed_title", { lang: src }))}">${icon("translate", "ico-sm")}<span>${escapeHtml(t("top.translate_anyway"))}</span></button>`;
              }
              const errTitle =
                tr?.status === "error" && tr.errorMsg
                  ? t("top.translate_error", { error: tr.errorMsg })
                  : t("top.translate_title", { lang: primaryLang });
              return `<button class="${topActionBtnCls}" type="button" data-translate-tab="${escapeHtml(siteTab.id)}"${tr?.status === "error" ? ` data-translate-force="1"` : ""} title="${escapeHtml(errTitle)}">${icon("translate", "ico-sm")}<span>${escapeHtml(t("top.translate_page"))}</span></button>`;
            })()
          : ""
      }
      ${
        siteTab
          ? `<button class="${topIconBtnCls}" type="button" data-clip-tab-note="${escapeHtml(siteTab.id)}" title="${escapeHtml(t("top.clip_note_title"))}">${icon("doc")}</button><button class="${topIconBtnCls}" type="button" data-watch-tab="${escapeHtml(siteTab.id)}" title="${escapeHtml(t("top.watch_title"))}">${icon("watch")}</button>`
          : ""
      }
      ${recControlsHtml}
      ${
        isCompare
          ? `
            <button id="compare-run-comparer-btn" class="btn btn--primary btn--s" type="button" title="${escapeHtml(t("top.compare_these_title"))}">${icon("compare", "ico-sm")}<span>${escapeHtml(t("top.compare_these"))}</span></button>
            <button id="compare-exit-btn" class="${topActionBtnCls}" type="button">${escapeHtml(t("common.exit"))}</button>
          `
          : openTabs.length >= 2
            ? `
              <button
                id="tab-strip-compare-btn"
                class="${topActionBtnCls} ${state.compareTabIds.length >= 2 ?"active on" : ""}"
                type="button"
                title="${escapeHtml(t("top.compare_title", { mod: MOD_LABEL }))}"
              >
                ${icon("compare", "ico-sm")}
                <span>${escapeHtml(state.compareTabIds.length >= 2 ? t("top.compare_n", { count: state.compareTabIds.length }) : t("common.compare"))}</span>
              </button>
            `
            : ""
      }
      ${
        supportsAgent
          ? `
            <button
              id="toggle-agent-rail-btn"
              class="${topIconBtnCls} ${state.agentRailOpen ?"active on" : ""}"
              type="button"
              title="${escapeHtml(t("top.toggle_agent_title", { mod: MOD_LABEL }))}"
            >
              ${icon("panel")}
            </button>
          `
          : ""
      }
    </div>
  `;

  container.innerHTML = `${navHtml}${centerHtml}${actionsHtml}`;
  syncChromeContainer();

  container.querySelector("#top-rec-menu-btn")?.addEventListener("click", (e) => {
    e.stopPropagation();
    actions.onToggleRecMenu?.();
  });

  container.querySelectorAll("[data-rec-start-mode]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const mode = (btn as HTMLElement).getAttribute("data-rec-start-mode") as
        | "meeting"
        | "thought"
        | null;
      if (mode) {
        actions.onStartRecording?.(mode, siteTab?.url, siteTab?.title);
      }
    });
  });

  container.querySelector("#top-rec-pause-btn")?.addEventListener("click", () => {
    actions.onPauseResumeRecording?.();
  });

  container.querySelector("#top-rec-stop-btn")?.addEventListener("click", () => {
    actions.onStopRecording?.();
  });

  container.querySelector("#top-rec-open-note-btn")?.addEventListener("click", () => {
    const nid = (
      container.querySelector("#top-rec-open-note-btn") as HTMLElement | null
    )?.getAttribute("data-rec-open-note");
    if (nid) {
      actions.onOpenRecordingNote?.(nid);
    }
  });

  container.querySelectorAll("[data-nav-btn]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const action = el.getAttribute("data-nav-btn") as "back" | "forward" | "reload" | null;
      const tabId = el.getAttribute("data-tab");
      if (action && tabId) actions.onNavTab(tabId, action);
    });
  });

  const addrInput = container.querySelector("[data-address-tab]") as HTMLInputElement | null;
  if (addrInput && isHistoryV1Enabled()) {
    const addrTabId = addrInput.getAttribute("data-address-tab") || "";
    if (keepAddr && keepAddr.tabId === addrTabId) {
      addrInput.value = keepAddr.value;
      addrInput.focus();
      try {
        addrInput.setSelectionRange(keepAddr.selStart ?? keepAddr.value.length, keepAddr.selEnd ?? keepAddr.value.length);
      } catch {
        // ignore
      }
    }
    bindAddressCombobox(addrInput, addrTabId, {
      onNavigate: (tabId, value, navSource) => actions.onNavigateAddress(tabId, value, { navSource }),
      onSwitchToTab: (tabId) => actions.onSwitchToTab?.(tabId),
      // Immediate (not debounced): the native page must hide as soon as the dropdown opens.
      onWebviewSync: () => {
        void syncWebviewsNow();
      },
    });
  } else if (state.addressSuggestOpen) {
    closeAddressSuggest({ silent: true });
  }
  addrInput?.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.defaultPrevented) {
      e.preventDefault();
      const tabId = addrInput.getAttribute("data-address-tab");
      if (tabId) actions.onNavigateAddress(tabId, addrInput.value, { navSource: "typed" });
    }
  });

  container.querySelector("#top-cmd-addr-btn")?.addEventListener("click", () => {
    actions.onOpenCommandBar();
  });

  container.querySelector("#top-clear-drives-search-btn")?.addEventListener("click", () => {
    actions.onClearDrivesSearch?.();
  });

  if (!tabsVisible) {
    container.querySelector("#tab-strip-add-btn")?.addEventListener("click", () => {
      actions.onNewTab();
    });
  }

  container.querySelectorAll("[data-fill-chooser-tab]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const tabId = (btn as HTMLElement).getAttribute("data-fill-chooser-tab");
      if (tabId) actions.onToggleFillChooser?.(tabId);
    });
  });

  container.querySelectorAll("[data-fill-login-id]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const el = btn as HTMLElement;
      const loginId = el.getAttribute("data-fill-login-id") || "";
      const tabId = el.getAttribute("data-fill-tab") || "";
      if (tabId && loginId) actions.onAutofillTab(tabId, loginId);
    });
  });

  container.querySelectorAll("[data-generate-pw-tab]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const tabId = (btn as HTMLElement).getAttribute("data-generate-pw-tab");
      if (tabId) actions.onGeneratePasswordTab?.(tabId);
    });
  });

  container.querySelectorAll("[data-manage-passwords-btn]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      actions.onOpenPasswordsLane?.();
    });
  });

  container.querySelectorAll("[data-fill-unlock-btn]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      actions.onUnlockForPasswords?.();
    });
  });

  container.querySelectorAll("[data-translate-tab]").forEach((btn) => {
    btn.addEventListener("click", (ev) => {
      const el = btn as HTMLElement;
      const tabId = el.getAttribute("data-translate-tab");
      if (!tabId) return;
      const force =
        el.getAttribute("data-translate-force") === "1" || (ev as MouseEvent).shiftKey;
      actions.onTranslateTab?.(tabId, force);
    });
  });

  container.querySelectorAll("[data-watch-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const tabId = (btn as HTMLElement).getAttribute("data-watch-tab");
      if (tabId) {
        actions.onWatchTab(tabId);
        (btn as HTMLElement).classList.add("active");
      }
    });
  });

  container.querySelectorAll("[data-clip-tab-note]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const tabId = (btn as HTMLElement).getAttribute("data-clip-tab-note");
      if (tabId) {
        actions.onClipTabToNote?.(tabId);
      }
    });
  });

  container.querySelectorAll("[data-codes-pill-tab]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const tabId = (btn as HTMLElement).getAttribute("data-codes-pill-tab");
      if (tabId) actions.onToggleCodesPopover(tabId);
    });
  });

  container.querySelectorAll("[data-site-info-tab]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const tabId = (btn as HTMLElement).getAttribute("data-site-info-tab");
      if (tabId) actions.onToggleSiteNotifMenu?.(tabId);
    });
  });

  container.querySelectorAll("[data-site-notif-perm]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const el = btn as HTMLElement;
      const tabId = el.getAttribute("data-site-notif-tab") || "";
      const origin = el.getAttribute("data-site-notif-origin") || "";
      const perm = el.getAttribute("data-site-notif-perm") as SitePermissionState | null;
      if (tabId && origin && perm) {
        actions.onSetSiteNotifPerm?.(tabId, origin, perm);
      }
    });
  });

  container.querySelectorAll("[data-copy-promo-code]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const code = el.getAttribute("data-copy-promo-code") || "";
      if (code && navigator.clipboard) {
        void navigator.clipboard.writeText(code);
        el.innerHTML = `<strong>${escapeHtml(code)}</strong> <span class="muted">${escapeHtml(t("top.promo_copied"))}</span>`;
      }
    });
  });

  container.querySelector("#tab-strip-compare-btn")?.addEventListener("click", () => {
    actions.onToggleCompareMode();
  });

  container.querySelector("#compare-run-comparer-btn")?.addEventListener("click", () => {
    actions.onRunComparer();
  });

  container.querySelector("#compare-exit-btn")?.addEventListener("click", () => {
    actions.onExitCompare();
  });

  container.querySelector("#toggle-agent-rail-btn")?.addEventListener("click", () => {
    actions.onToggleAgentRail();
  });
}

export function renderTabStrip(actions: TabStripActions): void {
  const container = document.getElementById("region-tab-strip");
  if (!container) return;

  const detail = state.activeDetail;
  if (isAppLocked() || !detail || state.showKnowledgeView || state.showBrainView) {
    container.classList.add("hidden");
    container.classList.remove("chrome-row");
    container.innerHTML = "";
    syncChromeContainer();
    return;
  }

  const openTabs = detail.tabs.filter((t) => t.is_open);
  const isMailConv = detail.conversation.origin === "mail";
  const isNewsConv = detail.conversation.origin === "news";
  const isDrivesConv = detail.conversation.origin === "drives";
  const isNotesConv = detail.conversation.origin === "notes";
  const isSettingsConv = detail.conversation.origin === "settings";
  const isNewsSettingsConv = detail.conversation.origin === "news_settings";
  const isAnySettingsConv = isSettingsConv || isNewsSettingsConv;

  if (!isMailConv && !isNewsConv && !isDrivesConv && !isNotesConv && !isAnySettingsConv && openTabs.length === 0) {
    container.classList.add("hidden");
    container.classList.remove("chrome-row");
    container.innerHTML = "";
    syncChromeContainer();
    return;
  }

  container.classList.remove("hidden");
  container.classList.add("chrome-row");

  const isChatActive = state.activeTabId === "chat" && !state.compareMode;
  const counts = state.mailCounts;

  const mailLaneTabsHtml = isMailConv
    ? `
      <button type="button" class="tab tab-pinned ${!state.compareMode && state.activeTabId ==="lane:inbox" ? "active on" : ""}" aria-selected="${!state.compareMode && state.activeTabId === "lane:inbox" ? "true" : "false"}" data-lane-tab="inbox">
        <span>${escapeHtml(t("top.mail_inbox"))}</span>
        ${counts.inbox_unread > 0 ? `<span class="count">${counts.inbox_unread}</span>` : ""}
      </button>
      <button type="button" class="tab tab-pinned ${!state.compareMode && state.activeTabId ==="lane:pings" ? "active on" : ""}" aria-selected="${!state.compareMode && state.activeTabId === "lane:pings" ? "true" : "false"}" data-lane-tab="pings">
        <span>${escapeHtml(t("top.mail_pings"))}</span>
        ${counts.pings > 0 ? `<span class="count">${counts.pings}</span>` : ""}
      </button>
      <button type="button" class="tab tab-pinned ${!state.compareMode && state.activeTabId ==="lane:orders" ? "active on" : ""}" aria-selected="${!state.compareMode && state.activeTabId === "lane:orders" ? "true" : "false"}" data-lane-tab="orders">
        <span>${escapeHtml(t("top.mail_orders"))}</span>
        ${counts.orders > 0 ? `<span class="count">${counts.orders}</span>` : ""}
      </button>
      <button type="button" class="tab tab-pinned ${!state.compareMode && state.activeTabId ==="lane:promos" ? "active on" : ""}" aria-selected="${!state.compareMode && state.activeTabId === "lane:promos" ? "true" : "false"}" data-lane-tab="promos">
        <span>${escapeHtml(t("top.mail_promos"))}</span>
        ${counts.promos > 0 ? `<span class="count">${counts.promos}</span>` : ""}
      </button>
    `
    : "";

  const newsClusterCount = state.newsStories.length || state.sidecar.news?.clusters || 0;
  const newsTrackedCount = state.newsFollowedStories.length || state.sidecar.news?.followed_stories || 0;
  const newsTopicCount = state.newsTopics.length || state.sidecar.news?.topics || 0;
  const newsLaneTabsHtml = isNewsConv
    ? `
      <button type="button" class="tab tab-pinned ${!state.compareMode && state.activeTabId ==="news-lane:stories" ? "active on" : ""}" aria-selected="${!state.compareMode && state.activeTabId === "news-lane:stories" ? "true" : "false"}" data-news-lane-tab="stories" title="${escapeHtml(t("top.news_stories_title"))}">
        <span>${escapeHtml(t("top.news_stories"))}</span>
        ${newsClusterCount > 0 ? `<span class="count">${newsClusterCount}</span>` : ""}
      </button>
      <button type="button" class="tab tab-pinned ${!state.compareMode && state.activeTabId ==="news-lane:tracked" ? "active on" : ""}" aria-selected="${!state.compareMode && state.activeTabId === "news-lane:tracked" ? "true" : "false"}" data-news-lane-tab="tracked" title="${escapeHtml(t("top.news_tracked_title"))}">
        <span>${escapeHtml(t("top.news_tracked"))}</span>
        ${newsTrackedCount > 0 ? `<span class="count">${newsTrackedCount}</span>` : ""}
      </button>
      <button type="button" class="tab tab-pinned ${!state.compareMode && state.activeTabId ==="news-lane:perspectives" ? "active on" : ""}" aria-selected="${!state.compareMode && state.activeTabId === "news-lane:perspectives" ? "true" : "false"}" data-news-lane-tab="perspectives" title="${escapeHtml(t("top.news_perspectives_title"))}">
        <span>${escapeHtml(t("top.news_perspectives"))}</span>
      </button>
      <button type="button" class="tab tab-pinned" data-open-news-settings="news-settings-manual" title="${escapeHtml(t("top.news_settings_title"))}">
        ${icon("settings", "ico-sm")}
        <span>${escapeHtml(t("top.news_settings"))}</span>
        ${newsTopicCount > 0 ? `<span class="count">${newsTopicCount}</span>` : ""}
      </button>
    `
    : "";

  const isDrivesFilesActive =
    !state.compareMode && state.activeTabId === "drives-lane:files";
  const drivesTotalCount =
    state.drivesStatus?.total_files ?? state.sidecar.drives?.total_files ?? 0;
  const drivesLaneTabsHtml = isDrivesConv
    ? `
      <button type="button" class="tab tab-pinned ${isDrivesFilesActive ?"active on" : ""}" aria-selected="${isDrivesFilesActive ? "true" : "false"}" data-drives-lane-tab="files" title="${escapeHtml(t("top.drives_files_title"))}">
        ${icon("folder", "ico-sm")}
        <span>${escapeHtml(t("top.drives_files"))}</span>
        ${drivesTotalCount > 0 ? `<span class="count">${drivesTotalCount}</span>` : ""}
      </button>
    `
    : "";

  const isManualSettingsActive =
    !state.compareMode && state.activeTabId === "settings-manual";
  const isPasswordsLaneActive =
    !state.compareMode && state.activeTabId === "passwords-lane";
  const isManualNewsSettingsActive =
    !state.compareMode && state.activeTabId === "news-settings-manual";
  const settingsLaneTabsHtml = isSettingsConv
    ? `
      <button type="button" class="tab tab-pinned ${isManualSettingsActive ?"active on" : ""}" aria-selected="${isManualSettingsActive ? "true" : "false"}" data-tab-id="settings-manual">
        ${icon("settings", "ico-sm")}
        <span>${escapeHtml(t("top.settings_manual"))}</span>
      </button>
      ${
        isPasswordsV2Enabled()
          ? `
            <button type="button" class="tab tab-pinned ${isPasswordsLaneActive ?"active on" : ""}" aria-selected="${isPasswordsLaneActive ? "true" : "false"}" data-tab-id="passwords-lane">
              ${icon("lock", "ico-sm")}
              <span>${escapeHtml(t("top.passwords_lane"))}</span>
            </button>
          `
          : ""
      }
      <button type="button" class="tab tab-pinned ${isManualNewsSettingsActive ?"active on" : ""}" aria-selected="${isManualNewsSettingsActive ? "true" : "false"}" data-tab-id="news-settings-manual">
        ${icon("news", "ico-sm")}
        <span>${escapeHtml(t("top.news_settings_manual"))}</span>
      </button>
    `
    : isNewsSettingsConv
      ? `
        <button type="button" class="tab tab-pinned ${isManualNewsSettingsActive ?"active on" : ""}" aria-selected="${isManualNewsSettingsActive ? "true" : "false"}" data-tab-id="news-settings-manual">
          ${icon("settings", "ico-sm")}
          <span>${escapeHtml(t("top.news_settings_manual"))}</span>
        </button>
        <button type="button" class="tab tab-pinned" data-jump-back-news="1" title="${escapeHtml(t("top.back_to_news"))}">
          ${icon("news", "ico-sm")}
          <span>${escapeHtml(t("top.back_to_news"))}</span>
        </button>
      `
      : "";

  const laneTabsContentHtml = `
    <button type="button" class="${isChatActive ?"active on" : ""}" aria-selected="${isChatActive ? "true" : "false"}" data-tab-id="chat">
      ${icon(isNotesConv ? "doc" : "chat", "ico-sm")}
      <span>${escapeHtml(isNotesConv ? t("common.notes") : t("common.chat"))}</span>
    </button>
    ${mailLaneTabsHtml}
    ${newsLaneTabsHtml}
    ${drivesLaneTabsHtml}
    ${settingsLaneTabsHtml}
  `;

  const openTabsContentHtml = openTabs
    .map((tab, idx) => {
      const isActive = !state.compareMode && state.activeTabId === tab.id;
      const isSelectedForCompare = state.compareTabIds.includes(tab.id);
      const isTabAudible = state.audibleTabIds.includes(tab.id);
      const openElapsedMs = getTabOpeningElapsedMs(tab.id);
      const domain =
        tab.kind === "mail"
          ? t("common.mail")
          : tab.kind === "compose"
            ? t("top.tab_compose")
            : extractDomain(tab.url);
      const leadIcon =
        tab.kind === "mail"
          ? icon("mail", "ico-sm")
          : tab.kind === "compose"
            ? icon("compose", "ico-sm")
            : renderSiteFaviconHtml(tab.url, null, "globe");
      const label = tab.title || domain;
      return `
        <div
          class="webtab ${isActive ?"active on" : ""} ${isSelectedForCompare ? "selected-compare" : ""} ${openElapsedMs !== null ? "tab-opening" : ""}"
          ${openElapsedMs !== null ? `style="--tab-open-delay: -${openElapsedMs}ms"` : ""}
          aria-selected="${isActive ? "true" : "false"}"
          data-site-tab-id="${escapeHtml(tab.id)}"
          title="${escapeHtml(t("top.tab_source_title", { index: idx + 1, label: tab.title || tab.url }))}"
        >
          ${leadIcon}
          <span class="ttl">${escapeHtml(label)}</span>
          ${isTabAudible ? `<span class="tab-audio-ico" title="${escapeHtml(t("top.tab_playing_audio"))}">${icon("sound", "ico-sm")}</span>` : ""}
          <button class="ibtn ibtn--s" type="button" data-close-tab-id="${escapeHtml(tab.id)}" title="${escapeHtml(t("top.close_tab"))}">${icon("x", "ico-sm")}</button>
        </div>
      `;
    })
    .join("");

  container.innerHTML = `
      <div class="lanes seg seg-sm" role="tablist">
        ${laneTabsContentHtml}
      </div>
      ${openTabs.length > 0 ? `<span class="tabs-sep" aria-hidden="true"></span>` : ""}
      ${openTabsContentHtml}
      ${isAnySettingsConv ? "" : `<button id="tab-strip-add-btn" class="ibtn ibtn--s" type="button" title="${escapeHtml(t("top.new_tab_title", { mod: MOD_LABEL }))}">${icon("plus", "ico-sm")}</button>`}
    `;

  syncChromeContainer();
  bindFaviconFallbacks(container);

  container.querySelector('[data-tab-id="chat"]')?.addEventListener("click", () => {
    actions.onSelectTab("chat");
  });

  container.querySelector('[data-tab-id="settings-manual"]')?.addEventListener("click", () => {
    actions.onSelectTab("settings-manual");
  });

  container.querySelector('[data-tab-id="passwords-lane"]')?.addEventListener("click", () => {
    actions.onSelectTab("passwords-lane");
  });

  container.querySelector('[data-tab-id="news-settings-manual"]')?.addEventListener("click", () => {
    actions.onSelectTab("news-settings-manual");
  });

  container.querySelector("[data-open-news-settings]")?.addEventListener("click", (e) => {
    const attr = (e.currentTarget as HTMLElement).getAttribute("data-open-news-settings");
    const targetTab = attr && attr !== "1" ? attr : "news-settings-manual";
    actions.onOpenNewsSettings?.(targetTab);
  });

  container.querySelector("[data-jump-back-news]")?.addEventListener("click", () => {
    actions.onOpenNewsHome?.();
  });

  container.querySelectorAll("[data-lane-tab]").forEach((el) => {
    el.addEventListener("click", () => {
      const lane = (el as HTMLElement).getAttribute("data-lane-tab");
      if (lane) {
        actions.onSelectTab(`lane:${lane}`);
      }
    });
  });

  container.querySelectorAll("[data-news-lane-tab]").forEach((el) => {
    el.addEventListener("click", () => {
      const lane = (el as HTMLElement).getAttribute("data-news-lane-tab");
      if (lane) {
        actions.onSelectTab(`news-lane:${lane}`);
      }
    });
  });

  container.querySelectorAll("[data-drives-lane-tab]").forEach((el) => {
    el.addEventListener("click", () => {
      const lane = (el as HTMLElement).getAttribute("data-drives-lane-tab");
      if (lane) {
        actions.onSelectTab(`drives-lane:${lane}`);
      }
    });
  });

  container.querySelectorAll("[data-site-tab-id]").forEach((el) => {
    el.addEventListener("click", (e) => {
      const target = e.target as HTMLElement;
      if (target.closest("[data-close-tab-id]")) return;
      const tabId = (el as HTMLElement).getAttribute("data-site-tab-id");
      if (!tabId) return;
      if (isModKey(e as MouseEvent)) {
        actions.onToggleCompareCandidate(tabId);
      } else {
        actions.onSelectTab(tabId);
      }
    });
    el.addEventListener("mousedown", (e) => {
      if ((e as MouseEvent).button === 1) {
        e.preventDefault();
      }
    });
    el.addEventListener("auxclick", (e) => {
      const me = e as MouseEvent;
      if (me.button !== 1) return;
      me.preventDefault();
      me.stopPropagation();
      const tabId = (el as HTMLElement).getAttribute("data-site-tab-id");
      if (tabId) actions.onCloseTab(tabId);
    });
  });

  container.querySelectorAll("[data-close-tab-id]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const tabId = (btn as HTMLElement).getAttribute("data-close-tab-id");
      if (tabId) actions.onCloseTab(tabId);
    });
  });

  const addBtn = container.querySelector("#tab-strip-add-btn");
  addBtn?.addEventListener("click", () => {
    actions.onNewTab();
  });
  addBtn?.addEventListener("mousedown", (e) => {
    if ((e as MouseEvent).button === 1) e.preventDefault();
  });
  addBtn?.addEventListener("auxclick", (e) => {
    if ((e as MouseEvent).button === 1) {
      e.preventDefault();
      e.stopPropagation();
      actions.onNewTab();
    }
  });

  container.addEventListener("mousedown", (e) => {
    if ((e as MouseEvent).button === 1 && e.target === container) {
      e.preventDefault();
    }
  });
  const isAnySettingsConvForMouse =
    detail.conversation.origin === "settings" || detail.conversation.origin === "news_settings";
  container.addEventListener("auxclick", (e) => {
    if (!isAnySettingsConvForMouse && (e as MouseEvent).button === 1 && e.target === container) {
      e.preventDefault();
      e.stopPropagation();
      actions.onNewTab();
    }
  });
}

let syncTimeout: number | null = null;

export function scheduleWebviewLayoutSync(): void {
  if (syncTimeout !== null) {
    window.clearTimeout(syncTimeout);
  }
  syncTimeout = window.setTimeout(() => {
    void syncWebviewsNow();
  }, 25);
}

export async function syncWebviewsNow(): Promise<void> {
  const detail = state.activeDetail;
  if (
    isAppLocked() ||
    !detail ||
    state.showKnowledgeView ||
    state.showBrainView ||
    state.commandBarOpen ||
    state.addressSuggestOpen ||
    state.historyViewOpen ||
    state.profilePromptOpen ||
    // v0.42 A1: hide webviews only while a tour popover is actually shown.
    (state.onboardingTourStep !== null && Boolean(document.getElementById("onboard-tour-popover"))) ||
    state.postUnlockLoading ||
    state.mailComposeModalOpen ||
    state.feedbackModalOpen ||
    state.whisperPromptModalOpen ||
    state.recPopoverOpen ||
    state.loginChooserOpen ||
    state.telemetryOpen ||
    state.showErrorLog ||
    state.chatImagePreview !== null ||
    (!state.compareMode &&
      (state.activeTabId === "chat" ||
        state.activeTabId === "settings-manual" ||
        state.activeTabId === "passwords-lane" ||
        state.activeTabId === "news-settings-manual" ||
        state.activeTabId.startsWith("lane:") ||
        state.activeTabId.startsWith("news-lane:") ||
        state.activeTabId.startsWith("drives-lane:")))
  ) {
    await apiSyncTabWebviews([]);
    return;
  }

  const visible: TabBoundsSpec[] = [];
  const viewportH = Math.max(0, Math.round(window.innerHeight));
  const tabStripRect = document
    .getElementById("region-tab-strip")
    ?.getBoundingClientRect();
  const chromeEl = document.getElementById("region-chrome");
  const chromeRect =
    chromeEl && !chromeEl.classList.contains("hidden")
      ? chromeEl.getBoundingClientRect()
      : undefined;
  const minStripBottom = Math.max(
    tabStripRect && tabStripRect.height > 0 ? Math.ceil(tabStripRect.bottom) + 4 : 34,
    chromeRect && chromeRect.height > 0 ? Math.ceil(chromeRect.bottom) + 4 : 0
  );

  const measureSlotBounds = (tabId: string, url: string, slot: HTMLElement): TabBoundsSpec => {
    const rect = slot.getBoundingClientRect();
    const parentEl = slot.parentElement;
    const toolbarEl =
      parentEl?.querySelector(".tile-h");
    const toolbarRect = toolbarEl?.getBoundingClientRect();
    const toolbarBottom = Math.max(
      minStripBottom,
      toolbarRect ? Math.ceil(toolbarRect.bottom) : minStripBottom
    );
    const clampedTop = Math.max(Math.round(rect.top), toolbarBottom);
    const clampedHeight = Math.max(0, Math.round(rect.bottom) - clampedTop);
    return {
      tab_id: tabId,
      url,
      x: Math.round(rect.left),
      y: clampedTop,
      w: Math.max(0, Math.round(rect.width)),
      h: clampedHeight,
      toolbar_bottom: toolbarBottom,
      viewport_h: viewportH,
    };
  };

  if (state.compareMode) {
    for (const tabId of state.compareTabIds.slice(0, 4)) {
      const tab = detail.tabs.find((t) => t.id === tabId && t.is_open);
      const slot = document.getElementById(`webview-slot-${tabId}`);
      if (
        tab &&
        tab.kind !== "compose" &&
        tab.kind !== "mail" &&
        tab.url !== "about:blank" &&
        !tab.url.startsWith("satzmail://") &&
        slot
      ) {
        visible.push(measureSlotBounds(tab.id, tab.url, slot));
      }
    }
  } else {
    const tab = detail.tabs.find(
      (t) => t.id === state.activeTabId && t.is_open
    );
    const slot = document.getElementById(`webview-slot-${state.activeTabId}`);
    if (
      tab &&
      tab.kind !== "compose" &&
      tab.kind !== "mail" &&
      tab.url !== "about:blank" &&
      !tab.url.startsWith("satzmail://") &&
      slot
    ) {
      visible.push(measureSlotBounds(tab.id, tab.url, slot));
    }
  }

  await apiSyncTabWebviews(visible);
}
