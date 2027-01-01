import {
  deviceAuthAvailable,
  deviceAuthEnroll,
  deviceAuthErrorMessage,
  deviceAuthRemove,
  deviceUnlockLabel,
  deviceUnlockReady,
  refreshDeviceAuth,
} from "./device_unlock";
import { listen } from "@tauri-apps/api/event";
import {
  applySiteNotificationPermissionChange,
  bootstrapNotificationsState,
  closeNotifFeed,
  handleNotificationActivatedEvent,
  handleNotificationAddedEvent,
  handleNotificationDismissedEvent,
  handleNotificationPermissionCleared,
  handleNotificationPermissionRequested,
  refreshNotificationSettingsAndPerms,
  registerNotificationCallbacks,
  renderNotifBanners,
  renderNotifFeed,
  renderNotifPermBar,
  syncTabNotificationPermission,
} from "./notifications";
import {
  enterGuestSessionWithoutProfile,
  enterLockedState,
  exitLockedState,
  exitStartupLockForOnboarding,
  flushBeforeLock,
  paintLockScreenWordmark,
  registerActiveStreamController,
  registerLockHooks,
  renderLockRegion,
  replayPendingSavesOnUnlock,
} from "./lock";
import { playLockScreenUnlockSuccess, renderLockSoonBar } from "./lock_screen";
import {
  isOnboardingV2FlowOpen,
  loadProfileOnboardingState,
  onboardingTourEnded,
  onboardingTourStopShown,
  onboardingV2AfterProfileCreated,
  onboardingV2AfterProfileImported,
  onboardingV2HandleEscape,
  openOnboardingSetupAgain,
  registerOnboardingV2Host,
  renderOnboardingV2Overlay,
  type OnboardingV2Host,
} from "./onboarding_v2";
import {
  cancelProfilePhotoCropDialog,
  disarmCreatePhoto,
  hasArmedCreatePhoto,
  postPendingCreatePhoto,
  registerProfilePhotoHost,
  requestProfilePhotoFocus,
} from "./profile_photo_ui";
import { syncChromeContainer } from "./tabs";
import {
  type ClientTabCommand,
  apiAddBookmark,
  apiAddMessage,
  apiLockApp,
  apiLockMonitorAckFlush,
  apiLockMonitorConfigSet,
  apiLockMonitorStayUnlocked,
  apiIngestInternalNotification,
  apiPurgeProfileNotifications,
  apiSetNotificationsActiveProfile,
  apiMarkNotificationsRead,
  apiArchiveConversation,
  apiApplyTabTranslationSegments,
  apiAutofillTabCredentials,
  apiCaptureOpenTabs,
  apiClipActiveTabArticle,
  apiCloseTab,
  apiControlTab,
  apiCreateConversation,
  apiDeleteConversation,
  apiDeleteEphemeralConversations,
  apiKeepEphemeralConversations,
  sidecarSetGuestMode,
  apiEnsureMailConversation,
  apiEnsureNewsConversation,
  apiEnsureNewsPerspectivesConversation,
  apiEnsureNewsSettingsConversation,
  apiEnsureDrivesConversation,
  apiEnsureNotesConversation,
  apiEnsureSettingsConversation,
  apiExecuteTabAction,
  apiExecuteTabUnsubscribeActor,
  apiExtractTabTranslationDom,
  apiCopySecretToClipboard,
  apiFillGeneratedPasswordInTab,
  apiPickPasswordImportCsvFile,
  apiFocusWebview,
  apiRespondTabMediaPermission,
  apiGetAudioState,
  apiGetConversation,
  apiListBookmarks,
  apiSetNotificationsFeatureEnabled,
  apiListConversations,
  apiNavigateAndCaptureTab,
  apiNavigateTab,
  apiOpenTab,
  apiPinConversation,
  apiRemoveBookmark,
  apiRenameBookmark,
  apiRenameConversation,
  apiReorderBookmarks,
  apiSetBookmarkFavicon,
  apiSetConversationSummary,
  apiSetSourceInContext,
  apiUpdateMessageExtras,
  saveExportedFileViaTauri,
  shareFileViaTauri,
  sidecarSaveExportToDownloads,
  sidecarAcceptBrainProposal,
  sidecarAcceptSkillProposal,
  sidecarAckWatchBadge,
  sidecarAddMailAccount,
  sidecarAddWatch,
  sidecarAppendTaskStep,
  sidecarBackfillTranslations,
  sidecarBrowseLocalModel,
  sidecarCancelHfDownload,
  sidecarCancelTaskStep,
  sidecarCaptureFailureEval,
  sidecarCaptureToNote,
  sidecarCancelI18nTranslate,
  sidecarCompleteTask,
  sidecarConfirmSettingsGate,
  sidecarConfirmTaskStep,
  sidecarConnectGmailOAuth,
  sidecarConnectGoogleDrive,
  sidecarContinueSkill,
  sidecarCreateProfile,
  sidecarDeleteBrainEntity,
  sidecarSetBrainEntityPrivacy,
  sidecarAckBrainNotice,
  sidecarDeleteEval,
  sidecarDeletePassage,
  sidecarDeletePassword,
  sidecarDeleteProfile,
  sidecarDeleteProvider,
  sidecarDeleteProviderCategory,
  sidecarDisconnectGoogleOAuth,
  sidecarDraftMailReply,
  sidecarExecuteMailUnsubscribe,
  sidecarExecuteSetDefaultProvider,
  sidecarExportI18n,
  sidecarExportProfile,
  sidecarFetchConversationPreviews,
  sidecarFetchDigest,
  sidecarFetchDigestV2,
  sidecarFetchDoctor,
  sidecarFetchEvalLogsSummary,
  sidecarFetchGoogleOAuthStatus,
  sidecarFetchHealth,
  sidecarFetchKnowledge,
  sidecarFetchNewsStories,
  sidecarFetchRoutingPolicy,
  sidecarFetchTelemetrySummary,
  sidecarGetAutolockSettings,
  sidecarGetPersonalizationSettings,
  sidecarPostPowerState,
  sidecarResetLearnedInterests,
  sidecarUpdatePersonalizationSettings,
  apiGetPowerIdleState,
  sidecarClearEvalLogs,
  sidecarSetEvalLogsConfig,
  sidecarSetTelemetryConfig,
  sidecarSyncTelemetry,
  sidecarGetI18nBundle,
  sidecarGetI18nStatus,
  sidecarGetMailAccounts,
  sidecarGetMailAttachmentData,
  sidecarGetMailCodes,
  sidecarCommitPendingLogin,
  sidecarDismissPendingLogin,
  sidecarGetMailStatus,
  sidecarGetModelConfig,
  sidecarGetPendingLogins,
  sidecarNeverSavePendingLogin,
  sidecarGetProviders,
  sidecarGetTranslationConfig,
  sidecarHideMailSender,
  sidecarImportEnvFile,
  sidecarImportI18n,
  sidecarImportProfile,
  sidecarInferProvider,
  sidecarInspectHfRepo,
  sidecarListHfDownloads,
  sidecarListTasks,
  sidecarListWatches,
  sidecarLockProfile,
  sidecarLogBehaviorEvent,
  sidecarLookupDomainRecipe,
  sidecarSendDigestFeedback,
  sidecarCommitPasswordCsvImport,
  sidecarCreateLogin,
  sidecarDeleteLogin,
  sidecarDiscardPasswordCsvImport,
  sidecarExportPasswordsCsv,
  sidecarGeneratePassword,
  sidecarListLogins,
  sidecarMatchLogins,
  sidecarMatchPasswordForUrl,
  sidecarPreviewPasswordCsvImport,
  sidecarReauthVault,
  sidecarRemoveNeverSave,
  sidecarRevealLoginSecret,
  sidecarUpdateLogin,
  sidecarFetchNewsSettingsOnboard,
  sidecarFetchStoryArticle,
  sidecarManageNewsFeed,
  sidecarManageNewsTopic,
  sidecarMineSkillProposals,
  sidecarPointLocalModel,
  sidecarRemoveLocalModel,
  sidecarSaveHfToken,
  sidecarSearchHfModels,
  sidecarStartHfDownload,
  sidecarStreamNewsChat,
  sidecarOverrideI18n,
  sidecarPrepareUnsubscribeTask,
  sidecarRecordDomainRecipe,
  sidecarRecordHarnessSignal,
  sidecarRecordTelemetryEvent,
  sidecarRefreshGoogleOAuth,
  sidecarRefreshNews,
  sidecarRejectBrainProposal,
  sidecarRejectSkillProposal,
  sidecarReorderProviders,
  sidecarResetRoutingTelemetry,
  sidecarResolveFavicons,
  sidecarResolveProviderSuggestion,
  sidecarRevealPassword,
  sidecarReweighNewsMeta,
  sidecarRunAnswer,
  sidecarRunComparer,
  sidecarRunEvals,
  sidecarRunM0Spike,
  sidecarDismissShopSource,
  sidecarRunRead,
  sidecarRunSkill,
  sidecarRunSkillRedteam,
  sidecarSaveAsSkill,
  sidecarSaveGoogleOAuthConfig,
  sidecarSaveRawEnv,
  sidecarSearchBrain,
  sidecarSearchMail,
  sidecarSetDomainTrust,
  sidecarSetPauseLearning,
  sidecarStageSettingsFile,
  sidecarStartGoogleOAuthLogin,
  sidecarStopTask,
  sidecarCancelChat,
  sidecarStreamChat,
  sidecarSummarizeConversation,
  sidecarSwitchI18nLanguage,
  sidecarSyncBookmarks,
  sidecarSyncDrives,
  sidecarSyncMail,
  sidecarFetchDriveCreateTargets,
  sidecarFetchDrivesList,
  sidecarFetchDrivesStatus,
  sidecarDisconnectDrive,
  sidecarStartOneDriveConnect,
  sidecarEnrichUrlPreviews,
  sidecarTestProvider,
  sidecarTranslateI18nStream,
  sidecarTranslateMailMessage,
  sidecarTranslatePageStream,
  sidecarUnlockProfile,
  sidecarUnlockProfileKeychain,
  sidecarUpdateAppPreferences,
  sidecarUpdateAutolockSettings,
  sidecarUpdateModelConfig,
  sidecarUpdateTranslationConfig,
  sidecarUpsertBrainEntity,
  sidecarUpsertPassword,
  sidecarUpsertProvider,
  sidecarUpsertProviderCategory,
  apiAudioStopCapture,
  sidecarBulkNotesAction,
  sidecarExportNoteV2,
  sidecarGetNoteDetailV2,
  sidecarSaveNoteV2,
} from "./api";
import type { PasswordsLaneActions } from "./passwords_view";
import { closeWhisperSetupModal,
  initAudioCaptureListeners,
  pauseOrResumeRecordingFlow,
  renderWhisperSetupModal,
  startRecordingFlow,
  stopRecordingFlow,
  toggleVoicePromptDictation,
  type AudioUiCallbacks,
} from "./audio";
import {
  addChatImageFiles,
  appendStreamingDelta,
  applyCachedPreviewsToChatDom,
  closeChatLinkPreviewPopover,
  extractImageFilesFromDataTransfer,
  renderChatImagePreviewOverlay,
  renderChatPanel,
  replaceStreamingText,
  tickStreamingElapsed,
  updateStreamingArtifacts,
  updateStreamingStatus,
} from "./chat";
import { pushDrivesNavHistory, renderDrivesView } from "./drives";
import { refreshNotesWorkspace, renderNotesView, type NoteExportAction } from "./notes";
import { destroyNotesBodyEditorIfActive, flushPendingNoteSaveV2, notesEditorApi } from "./notes_v2";
import { bindKeyboardShortcuts, shouldActivateOnClick } from "./keys";
import { closeFindBar, findStep, isFindBarOpen, openFindBar, syncFindBarAfterRender } from "./find_bar";
import {
  exportCatalogManifest,
  getUiLocale,
  mergeActiveLocaleEntries,
  setActiveLocaleBundle,
  switchActiveLocale,
  t,
  tCount,
} from "./i18n";
import { fontsReady } from "./design-system/brand";
import { icon } from "./design-system/icons";
import {
  renderBrainView,
  renderKnowledgeView,
  type KnowledgeActions,
} from "./knowledge";
import {
  bindMailIframeInteractions,
  buildMailIframeSrcdoc,
  consumeRecentEmailLinkOpen,
  findEmailIframeLinkLabel,
  normalizeEmailLinkUrl,
  parseMailtoHref,
  refreshMailState,
  renderComposeTabView,
  renderEmailAgentRailCardsHtml,
  renderEmailTabHeaderHtml,
  renderMailComposeModalOverlay,
  renderMailLaneView,
  resetComposeOutboxTrackers,
  resolveMailBodySource,
  sidecarGetMailMessage,
  sidecarGetMailMessageHtml,
  sidecarHideMailMessage,
  sidecarLabelMailMessage,
  sidecarOpenMailMessage,
  sidecarSaveContact,
  sidecarSaveMailAttachment,
  sidecarUpdateMailSettings,
} from "./mail";
import {
  paintNewsWordmark,
  refreshNewsState,
  renderNewsLaneView,
  renderNewsSettingsManualView,
  triggerLoadStoryPerspectives,
} from "./news";
import { parsePerspectivesTopicPrompt } from "./news_article";
import {
  pickRecommendedCloudModel,
  renderOnboardingOverlay,
  renderOnboardingTourPopover,
  updateOnboardingDownloadsInPlace,
  type OnboardingActions,
} from "./onboarding";
import {
  closeFeedbackModal,
  openFeedbackModal,
  renderFeedbackModalOverlay,
} from "./feedback";
import { findConversationForBookmarkUrl, renderRail } from "./rail";
import { renderSourcesPanel } from "./sources";
import {
  renderCommandBarOverlay,
  renderProfileUnlockOverlay,
  renderStartScreen,
  updateOverlayDigestInPlace,
  updateStartDigestInPlace,
} from "./start";
import {
  applyUiPreferences,
  applyUiSidebarWidths,
  cacheSiteFavicon,
  cacheUrlPreviews,
  clampSidebarWidth,
  classifyStartInput,
  DEFAULT_AGENT_WIDTH_PX,
  DEFAULT_RAIL_WIDTH_PX,
  escapeHtml,
  extractDomain,
  extractExplicitUrlFromPrompt,
  getActiveTabSources,
  getAutoUpdateCheckPref,
  getAutoUpdateDownloadPref,
  getCachedUrlPreview,
  getComposeModelsForPicker,
  getDefaultComposeModelId,
  getOnboardingTourDonePref,
  getOriginFromUrl,
  getUiAgentFoldedPref,
  getUiLayoutPref,
  getUiSidebarWidthPref,
  getUiTabAgentFoldedPref,
  getUiThemePref,
  hasAnyActiveStream,
  isAppLocked,
  isConvStreaming,
  isEffectiveWebEnabledForConv,
  isFeedV2Enabled,
  isGuestSession,
  isLockScreenEnabled,
  isNoProfileUnlockedShell,
  isOnboardingNetworkHold,
  isOnboardingV2Enabled,
  isNotesV2Enabled,
  isNotificationsV1Enabled,
  isPasswordsV2Enabled,
  isPrivateChatOrigin,
  markTabOpening,
  MAX_AGENT_WIDTH_PX,
  MAX_RAIL_WIDTH_PX,
  MIN_AGENT_WIDTH_PX,
  MIN_RAIL_WIDTH_PX,
  MOD_LABEL,
  normalizePreviewUrlKey,
  normalizeUrl,
  resolveLearnedRouteForPrompt,
  setAutoUpdateCheckPref,
  setAutoUpdateDownloadPref,
  setOnboardingInstallState,
  setOnboardingNetworkHold,
  setOnboardingTourDonePref,
  signalOnboardingChecklist,
  setRailAccordionPref,
  setUiAgentFoldedPref,
  setUiLayoutPref,
  setUiSidebarWidthPref,
  setUiTabAgentFoldedPref,
  setUiThemePref,
  state,
  syncConfiguredChatModel,
  type SidebarPanelKind,
} from "./state";
import { renderStatusLine, setErrorLogReportHandler } from "./status";
import {
  apiExportLegacyHistory,
  sidecarHistoryBootstrapLegacy,
  sidecarHistoryBootstrapStatus,
  sidecarHistoryDelete,
  sidecarHistoryPopClosedTab,
  sidecarHistoryRecordQuery,
} from "./api";
import { clearHistorySuggestCaches, closeAddressSuggest } from "./history_suggest";
import {
  closeHistoryView,
  handleHistoryEscape,
  isHistoryViewOpen,
  loadHistorySettings,
  openHistoryView,
  refreshHistoryView,
  registerHistoryViewActions,
  renderHistoryView,
  resetHistoryViewForLock,
} from "./history_view";
import { buildEngineSearchUrl, isHistoryV1Enabled, isSearchLikeAddressInput, rankCommandBarRoutes } from "./state";
import type { HistoryQueryRoute, NavSource, SidecarHealth } from "./types";
import {
  renderPasswordSaveBar,
  renderTabStrip,
  renderTopBar,
  scheduleWebviewLayoutSync,
  syncWebviewsNow,
} from "./tabs";
import {
  flushPendingClientTelemetry,
  getLocalDateString,
  getLocalTzOffsetMinutes,
  initClientTelemetryListeners,
  pushClientUiError,
  recordClientTelemetry,
} from "./telemetry_client";
import type {
  ChatImageAttachment,
  CommandBarRoute,
  EffortLevel,
  FeedbackKind,
  LocalModelId,
  LockImminentEvent,
  LockReason,
  MailComposeDraft,
  NewsLane,
  NewsStoryCluster,
  ProfileAutolockConfig,
  ProfilePersonalizationSettings,
  ProfileLockedEvent,
  StagedSettingsFile,
  TabNewWindowEvent,
  TabPageEvent,
} from "./types";
import {
  type ProfileAuthResult,
  type UnlockStreamEvent,
} from "./api";
import {
  abortUnlockTail,
  announceUnlock,
  applyUnlockStepUpdate,
  createUnlockProgressSteps,
  isUnlockStepSettled,
  onUnlockAbort,
  playPromptUnlockSuccess,
  playUnlockLanding,
  showUnlockRetry,
  startUnlockTail,
  syncAllUnlockProgress,
  syncUnlockTailChip,
  unlockHandoffDue,
  unlockProgressPrefixes,
  unlockPendingCount,
  unlockProgressHeadline,
  unlockStepOutcomeText,
  unlockStreamEventUpdates,
  UNLOCK_OPTIONAL_GRACE_MS,
  UNLOCK_STEP_ORDER,
} from "./unlock_panel";
import type {
  UnlockStepId,
  UnlockStepStatus,
  UiLayoutPref,
  UiThemePref,
} from "./state";
import {
  checkForAppUpdate,
  downloadAndInstallAppUpdate,
  downloadPendingAppUpdate,
  getInstalledAppVersion,
} from "./updater";

// v0.22 N1: explicit open-tab references that may attach browser tabs to Settings / News Settings turns.
const SETTINGS_EXPLICIT_TAB_REF_RE = /\b(this\s+(?:tab|page|site|article)|open\s+tabs?)\b/i;

let resizeObserver: ResizeObserver | null = null;
let chromeResizeObserver: ResizeObserver | null = null;
let streamingTimerId: number | null = null;
let sidecarPollTimerId: number | null = null;
let sidecarPollInFlight = false;
let digestFetchPromise: Promise<void> | null = null;
let startupSyncKey = "";
const sidecarBootStartedAt = Date.now();

function scheduleSidecarPoll(delayMs: number): void {
  if (sidecarPollTimerId !== null) {
    window.clearTimeout(sidecarPollTimerId);
  }
  sidecarPollTimerId = window.setTimeout(() => {
    void pollSidecarState();
  }, delayMs);
}

interface ActiveChatTurnHandle {
  turnId: string;
  abortCtrl: AbortController;
  userStopped: boolean;
  fallbackTimerId: number | null;
}

const activeChatTurns = new Map<string, ActiveChatTurnHandle>();

function startStreamingProgress(
  convId: string,
  model: LocalModelId,
  initialStatus: string,
  phase: string,
  userPrompt: string,
  turnId?: string
): void {
  state.lastPromptByConv[convId] = userPrompt;
  state.streamsByConv[convId] = {
    convId,
    turnId,
    cancelling: false,
    model,
    text: "",
    status: initialStatus,
    phase,
    startedAt: Date.now(),
    steps: [initialStatus],
    lastUserPrompt: userPrompt,
  };
  if (streamingTimerId === null) {
    streamingTimerId = window.setInterval(() => {
      tickStreamingElapsed();
    }, 200);
  }
  renderRailRegion();
}

function stopStreamingTurn(convId?: string): void {
  const cid = convId ?? state.activeDetail?.conversation.id ?? "";
  if (!cid) return;
  const streamState = state.streamsByConv[cid];
  const handle = activeChatTurns.get(cid);
  if (!streamState && !handle) return;
  if (streamState) {
    if (streamState.cancelling) return;
    streamState.cancelling = true;
  }
  updateStreamingStatus(cid, t("chat.stop_generating"), "stopping");
  const turnId = handle?.turnId || streamState?.turnId || "";
  if (handle) {
    handle.userStopped = true;
    if (handle.fallbackTimerId === null) {
      handle.fallbackTimerId = window.setTimeout(() => {
        handle.fallbackTimerId = null;
        try {
          handle.abortCtrl.abort();
        } catch {
          // Ignore already-aborted controller
        }
      }, 1500);
    }
  }
  if (turnId) {
    void sidecarCancelChat(turnId);
  } else if (handle) {
    try {
      handle.abortCtrl.abort();
    } catch {
      // Ignore already-aborted controller
    }
  }
}

function stopStreamingProgress(convId: string): string {
  const handle = activeChatTurns.get(convId);
  if (handle?.fallbackTimerId !== null && handle?.fallbackTimerId !== undefined) {
    window.clearTimeout(handle.fallbackTimerId);
    handle.fallbackTimerId = null;
  }
  const streamedText = state.streamsByConv[convId]?.text ?? "";
  delete state.streamsByConv[convId];
  if (!hasAnyActiveStream() && streamingTimerId !== null) {
    window.clearInterval(streamingTimerId);
    streamingTimerId = null;
  }
  renderRailRegion();
  return streamedText;
}

async function refreshCompletedConversation(
  convId: string,
  savedMsgId?: string
): Promise<void> {
  const latest = await apiGetConversation(convId);
  if (state.activeDetail?.conversation.id === convId) {
    state.chatPinToBottom = true;
    state.activeDetail = latest;
    if (state.activeDetail) {
      await hydrateConversationPreviews(state.activeDetail);
      if (savedMsgId) {
        const msgObj = state.activeDetail.messages.find(
          (m) => m.id === savedMsgId
        );
        if (msgObj) {
          if (state.messageProposals[savedMsgId]) {
            msgObj.proposals = state.messageProposals[savedMsgId];
          }
          if (state.messageFindings[savedMsgId]) {
            msgObj.findings = state.messageFindings[savedMsgId];
          }
          if (state.messageBrainSources[savedMsgId]) {
            msgObj.brain_sources = state.messageBrainSources[savedMsgId];
          }
          if (state.messageEmailCards[savedMsgId]) {
            msgObj.email_cards = state.messageEmailCards[savedMsgId];
          }
          if (state.messageResultShape[savedMsgId]) {
            msgObj.result_shape = state.messageResultShape[savedMsgId];
          }
          if (state.messageCitedSources[savedMsgId]) {
            msgObj.cited_sources = state.messageCitedSources[savedMsgId];
          }
          if (state.messageAnswerMeta[savedMsgId]) {
            msgObj.answer_meta = state.messageAnswerMeta[savedMsgId];
          }
          if (state.messageCloudDisclosures[savedMsgId]) {
            msgObj.cloud_private_disclosure = state.messageCloudDisclosures[savedMsgId];
          }
          if (state.messageSearchRewrites[savedMsgId]) {
            msgObj.search_rewrites = state.messageSearchRewrites[savedMsgId];
          }
          if (state.messageSearchBackends[savedMsgId]) {
            msgObj.search_backends = state.messageSearchBackends[savedMsgId];
          }
          if (state.messageRoutingSuggestions[savedMsgId]) {
            msgObj.routing_suggestions = state.messageRoutingSuggestions[savedMsgId];
          }
          seedUrlPreviewCacheFromDetail(state.activeDetail);
        }
      }
    }
    renderAllRegions();
  } else {
    await refreshLists();
    renderRailRegion();
  }
}

function applyDigestUiUpdate(): void {
  const actions = getStartScreenActions();
  if (!state.activeDetail && !state.showKnowledgeView && !state.showBrainView) {
    if (!updateStartDigestInPlace(actions)) {
      renderViewportRegion();
    }
  }
  if (state.commandBarOpen) {
    if (!updateOverlayDigestInPlace(actions)) {
      renderCommandBarOverlay(actions);
    }
  }
}

async function refreshDigest(
  revisionSnapshot?: string | null,
  opts?: { cursor?: number; append?: boolean; refreshBrief?: boolean }
): Promise<void> {
  if (!state.sidecar.online) return;
  const v2 = isFeedV2Enabled();
  const lockedOrGuest =
    state.lock.locked ||
    isGuestSession() ||
    (v2 && state.knowledge.profile?.unlocked === false);
  if (lockedOrGuest) {
    state.digestItems = [];
    state.digestSections = null;
    state.digestNextCursor = null;
    state.digestLoadingMore = false;
    state.feedLearning = false;
    state.feedMenuOpenId = null;
    state.feedWhyOpenId = null;
    applyDigestUiUpdate();
    return;
  }
  const append = Boolean(opts?.append);
  if (append) {
    if (state.digestLoadingMore || state.digestNextCursor === null) return;
    state.digestLoadingMore = true;
    applyDigestUiUpdate();
    try {
      const resp = await sidecarFetchDigestV2({
        cursor: opts?.cursor ?? state.digestNextCursor ?? 0,
        limit: 12,
        recordImpressions: false,
      });
      if (resp && resp.ok) {
        const prev = state.digestSections ?? resp.sections;
        const existingIds = new Set(
          (prev.for_you ?? []).map((it) => it.id || it.url)
        );
        const appended = (resp.sections.for_you ?? []).filter(
          (it) => !existingIds.has(it.id || it.url)
        );
        state.digestSections = {
          brief: prev.brief ?? resp.sections.brief,
          needs_you: prev.needs_you,
          coming_up: prev.coming_up,
          for_you: [...(prev.for_you ?? []), ...appended],
        };
        state.digestItems = [...state.digestItems, ...appended];
        state.digestNextCursor = resp.next_cursor;
        state.feedLearning = Boolean(resp.learning);
      }
    } finally {
      state.digestLoadingMore = false;
      applyDigestUiUpdate();
    }
    return;
  }
  if (digestFetchPromise) {
    await digestFetchPromise;
    return;
  }
  state.digestRefreshing = true;
  applyDigestUiUpdate();
  digestFetchPromise = (async () => {
    try {
      if (v2) {
        const resp = await sidecarFetchDigestV2({
          cursor: 0,
          limit: 8,
          refreshBrief: Boolean(opts?.refreshBrief),
          recordImpressions: true,
        });
        if (resp && resp.ok) {
          state.digestSections = resp.sections;
          state.digestItems = resp.items ?? resp.sections.for_you ?? [];
          state.digestNextCursor = resp.next_cursor;
          state.feedLearning = Boolean(resp.learning);
          state.digestHiddenIds = {};
          state.digestDoneIds = {};
          state.digestUpdatedAt = Date.now();
          if (revisionSnapshot !== undefined) {
            state.digestRevision = revisionSnapshot;
          } else if (resp.revision) {
            state.digestRevision = resp.revision;
          } else if (state.sidecar.digest_revision) {
            state.digestRevision = state.sidecar.digest_revision;
          }
          return;
        }
      }
      const items = await sidecarFetchDigest();
      state.digestItems = items;
      state.digestSections = null;
      state.digestNextCursor = null;
      state.feedLearning = false;
      state.digestUpdatedAt = Date.now();
      if (revisionSnapshot !== undefined) {
        state.digestRevision = revisionSnapshot;
      } else if (state.sidecar.digest_revision) {
        state.digestRevision = state.sidecar.digest_revision;
      }
    } finally {
      state.digestRefreshing = false;
      digestFetchPromise = null;
      applyDigestUiUpdate();
    }
  })();
  await digestFetchPromise;
}

async function refreshLiveDigestSources(): Promise<void> {
  if (!state.sidecar.online) return;
  await refreshDigest(null);
  state.digestRefreshing = true;
  applyDigestUiUpdate();
  try {
    const tasks: Array<Promise<unknown>> = [];
    if (state.knowledge.profile?.unlocked) {
      tasks.push(
        sidecarSyncMail().then(async () => {
          await refreshMailState();
        })
      );
    }
    tasks.push(
      sidecarRefreshNews(false, false).then(async () => {
        await refreshNewsState("stories");
      })
    );
    await Promise.allSettled(tasks);
    const nextHealth = await sidecarFetchHealth();
    if (nextHealth.online) {
      state.sidecar = nextHealth;
      if (nextHealth.mail?.counts) {
        state.mailCounts = nextHealth.mail.counts;
      }
    }
    await refreshDigest(nextHealth.digest_revision ?? state.sidecar.digest_revision ?? null);
    renderRailRegion();
    renderStatusLine();
  } finally {
    state.digestRefreshing = false;
    applyDigestUiUpdate();
  }
}

function triggerStartupSyncIfNeeded(syncKey: string): void {
  if (!state.sidecar.online || startupSyncKey === syncKey) return;
  startupSyncKey = syncKey;
  void refreshDigest(null);
  if (
    syncKey.startsWith("unlocked:") &&
    state.newsStories.length === 0 &&
    !state.sidecar.news?.last_sync_at
  ) {
    // v0.42: no network the user did not start while onboarding runs; the first news sync waits for Home.
    if (isOnboardingNetworkHold() || (isOnboardingV2Enabled() && (isOnboardingV2FlowOpen() || onboardingV2CreateInFlight))) {
      deferredStartupNewsSync = true;
      return;
    }
    void sidecarRefreshNews(false, false).then(async () => {
      await refreshNewsState(state.newsActiveLane || "stories");
      renderRailRegion();
    });
  }
}

async function refreshRoutingPolicy(): Promise<void> {
  if (!state.sidecar.online) return;
  const pol = await sidecarFetchRoutingPolicy();
  if (pol && pol.ok) {
    state.routingPolicy = pol;
  }
}

function getLastTurnTelemetryContext(
  convId: string,
  msgId?: string
): {
  prompt: string;
  model: string;
  sourceCount: number;
  charsCut: number;
  hasUntrustedSources: boolean;
} {
  const detail = state.activeDetail;
  const msgs = detail?.conversation.id === convId ? detail.messages : [];
  const targetMsg = msgId ? msgs.find((m) => m.id === msgId) : undefined;
  const fallbackAsst = [...msgs].reverse().find((m) => m.role === "assistant");
  const model =
    targetMsg?.model || fallbackAsst?.model || state.selectedModel || "planck3 (web)";
  let sourceCount = 0;
  let charsCut = 0;
  let hasUntrustedSources = false;
  const convOrigin = String(detail?.conversation.origin || "").toLowerCase();
  if (
    convOrigin === "mail" ||
    convOrigin === "news" ||
    convOrigin === "news_perspectives" ||
    convOrigin === "drives"
  ) {
    hasUntrustedSources = true;
  }
  const citedList = targetMsg?.cited_sources ?? fallbackAsst?.cited_sources ?? [];
  if (citedList.length > 0) {
    hasUntrustedSources = true;
  }
  const rawSids = targetMsg?.source_ids_json ?? fallbackAsst?.source_ids_json;
  if (rawSids) {
    try {
      const sids = JSON.parse(rawSids) as unknown;
      if (Array.isArray(sids)) {
        sourceCount = sids.length;
        for (const sid of sids) {
          const sidStr = String(sid);
          if (/^(?:web|mail|mail_summary|drive|gdrive|onedrive|news|rss|bookmark|https?):/i.test(sidStr)) {
            hasUntrustedSources = true;
          }
          const matchedSrc = detail?.sources?.find((s) => s.id === sidStr);
          if (
            matchedSrc?.url &&
            /^(?:https?:|satzmail:|satzdrive:|gdrive:|onedrive:)/i.test(matchedSrc.url)
          ) {
            hasUntrustedSources = true;
          }
          const st = state.sourceStats[sidStr];
          if (st?.was_cut) {
            charsCut += Math.max(0, (st.chars_captured || 0) - (st.chars_sent || 0));
          }
        }
      }
    } catch {
      // Ignore parse errors
    }
  }
  const prompt = state.lastPromptByConv[convId] ?? "";
  return { prompt, model, sourceCount, charsCut, hasUntrustedSources };
}

function nextEffortTier(prev?: EffortLevel | string): EffortLevel {
  if (prev === "minimal") return "low";
  if (prev === "low") return "medium";
  if (prev === "medium" || prev === "high") return "high";
  return "low";
}

function recordHarnessOutcomeSignal(
  outcomeSignal:
    | "retry"
    | "use_planck_instead"
    | "citation_flagged_click"
    | "manual_model_override"
    | "manual_context_override"
    | "manual_effort_override",
  opts: {
    prompt?: string;
    modelId?: string;
    sourceCount?: number;
    charsCut?: number;
    webEnabled?: boolean;
    mailEnabled?: boolean;
    targetModel?: string;
    effortLevel?: EffortLevel | string;
    hasUntrustedSources?: boolean;
  }
): void {
  if (!state.sidecar.online) return;
  const eff =
    opts.effortLevel === "minimal" ||
    opts.effortLevel === "low" ||
    opts.effortLevel === "medium" ||
    opts.effortLevel === "high"
      ? opts.effortLevel
      : undefined;
  void sidecarRecordHarnessSignal({
    prompt: opts.prompt ?? "",
    model_id: opts.modelId ?? state.selectedModel,
    source_count: opts.sourceCount ?? 0,
    chars_cut: opts.charsCut ?? 0,
    outcome_signal: outcomeSignal,
    web_enabled: Boolean(
      opts.webEnabled ??
        isEffectiveWebEnabledForConv(
          state.activeDetail?.conversation.id,
          state.activeDetail?.conversation.origin
        )
    ),
    mail_enabled: Boolean(opts.mailEnabled ?? state.mailContextEnabled),
    target_model: opts.targetModel ?? "",
    ...(eff ? { effort_level: eff } : {}),
    ...(opts.hasUntrustedSources ? { has_untrusted_sources: true } : {}),
  }).then((res) => {
    if (res.ok && res.policy) {
      state.routingPolicy = res.policy;
    }
  });
}

async function refreshContentTranslationConfig(unlocked: boolean): Promise<void> {
  if (!unlocked) {
    state.contentTranslationConfig = null;
    state.contentTranslationStatusMsg = "";
    return;
  }
  const cfg = await sidecarGetTranslationConfig();
  if (cfg && cfg.ok) {
    state.contentTranslationConfig = cfg;
  } else if (cfg && cfg.unlocked === false) {
    state.contentTranslationConfig = null;
  }
}

// v0.45 (Direction A): one unlock run per submit. Rows are fed only by real events: the sidecar SSE stream
// (`vault`, `store`, `mail`, `drives`) and the client task resolutions in `syncAfterProfileAuthChange(true)`. The
// hand-off rule (`unlockHandoffDue`, unlock_panel.ts) replaces the old 4.5 s cap; rows still running after hand-off
// stream into one shell chip; locking again (`abortUnlockTail` from lock.ts) kills the run and its tail.
const UNLOCK_HEADLINE_PRIORITY: UnlockStepId[] = UNLOCK_STEP_ORDER;
let unlockHeadlineByStep: Partial<Record<UnlockStepId, string>> = {};

interface UnlockRun {
  gen: number;
  startedAt: number;
  requiredDoneAt: number | null;
  storeDone: boolean;
  brainCoreDone: boolean;
  handedOff: boolean;
  handoffAt: number | null;
  waiters: Array<() => void>;
  graceTimer: number | null;
}
let unlockRun: UnlockRun | null = null;

function liveUnlockRun(): UnlockRun | null {
  return unlockRun && unlockRun.gen === state.unlockRunGen ? unlockRun : null;
}

function beginUnlockRun(opts: { vaultDone?: boolean } = {}): UnlockRun {
  if (unlockRun?.graceTimer) window.clearTimeout(unlockRun.graceTimer);
  unlockRun?.waiters.splice(0).forEach((w) => w());
  unlockHeadlineByStep = {};
  state.unlockRunGen += 1;
  state.unlockSteps = createUnlockProgressSteps({ vaultDone: opts.vaultDone });
  unlockRun = {
    gen: state.unlockRunGen,
    startedAt: performance.now(),
    requiredDoneAt: null,
    storeDone: Boolean(opts.vaultDone),
    brainCoreDone: false,
    handedOff: false,
    handoffAt: null,
    waiters: [],
    graceTimer: null,
  };
  if (opts.vaultDone) unlockHeadlineByStep.brain = t("profile.status_hydrating_brain");
  return unlockRun;
}

function endUnlockRun(): void {
  if (unlockRun?.graceTimer) window.clearTimeout(unlockRun.graceTimer);
  unlockRun?.waiters.splice(0).forEach((w) => w());
  unlockRun = null;
  unlockHeadlineByStep = {};
  state.unlockSteps = [];
}

// Lock entry (lock.ts) aborts the run and its tail; release anyone waiting on the hand-off.
onUnlockAbort(() => {
  endUnlockRun();
});

function initPostUnlockHydrationSteps(profileTitle = ""): void {
  state.postUnlockTitle = profileTitle;
  beginUnlockRun({ vaultDone: true });
  state.postUnlockLabel = t("profile.status_hydrating_brain");
}

/** Leaves the panel phase. A run that handed off keeps its rows for the shell chip; any other run ends. */
function clearUnlockOverlayState(): void {
  state.postUnlockLoading = false;
  state.postUnlockLabel = "";
  state.postUnlockTitle = "";
  if (!liveUnlockRun()?.handedOff) endUnlockRun();
}

function checkUnlockHandoff(): void {
  const run = liveUnlockRun();
  if (!run || run.handedOff) return;
  if (!unlockHandoffDue(state.unlockSteps, run.requiredDoneAt, Date.now())) return;
  run.handedOff = true;
  run.handoffAt = performance.now();
  if (run.graceTimer) window.clearTimeout(run.graceTimer);
  run.graceTimer = null;
  run.waiters.splice(0).forEach((w) => w());
  // v0.48: a Brain upgrade that rolled back during this unlock is announced after hand-off (toasts are off while locked).
  window.setTimeout(() => void maybeShowBrainUpgradeNotice(), 1500);
}

let brainUpgradeNoticeShown = false;

/** Shows "Brain upgrade will retry next time" once per app session, with a "Report a problem" action. */
async function maybeShowBrainUpgradeNotice(): Promise<void> {
  if (brainUpgradeNoticeShown || isAppLocked()) return;
  let health: SidecarHealth | null = null;
  try {
    health = await sidecarFetchHealth();
  } catch {
    return;
  }
  if (!health?.brain?.migration?.notice_pending) return;
  const host = document.getElementById("region-toast");
  if (!host) return;
  brainUpgradeNoticeShown = true;
  const toast = document.createElement("div");
  toast.className = "toast";
  toast.setAttribute("role", "status");
  const text = document.createElement("span");
  text.textContent = t("brain.notice_upgrade_retry");
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "btn btn--s";
  btn.textContent = t("brain.notice_report");
  btn.addEventListener("click", (ev) => {
    ev.stopPropagation();
    toast.remove();
    openFeedbackDialog({ kind: "bug", subject: t("brain.notice_upgrade_retry"), includeTelemetry: true });
  });
  toast.append(text, " ", btn);
  toast.addEventListener("click", () => toast.remove());
  host.appendChild(toast);
  window.setTimeout(() => toast.remove(), 12000);
  void sidecarAckBrainNotice();
}

/** Resolves when the hand-off rule fires (or the run is gone). */
function waitForUnlockHandoff(): Promise<void> {
  const run = liveUnlockRun();
  if (!run || run.handedOff) return Promise.resolve();
  return new Promise<void>((resolve) => {
    run.waiters.push(resolve);
    checkUnlockHandoff();
  });
}

function updateUnlockStep(
  id: UnlockStepId,
  status: UnlockStepStatus,
  detail?: string,
  headline?: string,
  opts: { countDetail?: boolean; reopen?: boolean } = {}
): void {
  const run = liveUnlockRun();
  if (!run) return;
  if (state.unlockSteps.length === 0) state.unlockSteps = createUnlockProgressSteps();
  const { steps, prevStatus } = applyUnlockStepUpdate(
    state.unlockSteps,
    { id, status, detail, countDetail: opts.countDetail, reopen: opts.reopen },
    Date.now()
  );
  state.unlockSteps = steps;
  const row = steps.find((s) => s.id === id);
  if (row && row.status === status) {
    if (status === "running" && headline) unlockHeadlineByStep[id] = headline;
    else if (status !== "running") delete unlockHeadlineByStep[id];
  }
  // Outcomes, never counts: visible rows on the panel, every tail row after hand-off.
  if (row && prevStatus !== row.status && isUnlockStepSettled(row) && (!row.hidden || run.handedOff)) {
    announceUnlock(unlockStepOutcomeText(row));
  }
  if (
    run.requiredDoneAt === null &&
    steps.filter((s) => s.required).every((s) => s.status === "done")
  ) {
    run.requiredDoneAt = Date.now();
    run.graceTimer = window.setTimeout(checkUnlockHandoff, UNLOCK_OPTIONAL_GRACE_MS + 10);
  }

  const nextLabel = unlockProgressHeadline(steps, unlockHeadlineByStep);
  if (nextLabel) {
    state.postUnlockLabel = nextLabel;
    if (!run.handedOff) state.profileUnlockLabel = nextLabel;
  }
  if (run.handedOff) {
    if (syncUnlockTailChip(steps) && steps.every((s) => s.required || isUnlockStepSettled(s))) endUnlockRun();
    return;
  }
  syncAllUnlockProgress(steps, state.postUnlockLabel);
  checkUnlockHandoff();
}

/** The Brain row is done when the server's `store done` arrived and the client brain task resolved. */
function maybeFinishBrainRow(): void {
  const run = liveUnlockRun();
  if (!run || !run.storeDone || !run.brainCoreDone) return;
  updateUnlockStep("brain", "done", t("profile.detail_ready"));
}

function applySidecarUnlockStreamEvent(ev: UnlockStreamEvent): void {
  for (const u of unlockStreamEventUpdates(ev)) {
    updateUnlockStep(u.id, u.status, u.detail, u.headline);
    if (u.storeDone && liveUnlockRun()) {
      liveUnlockRun()!.storeDone = true;
      maybeFinishBrainRow();
    }
  }
}

/** The server accepted the PIN: the vault and the store are open even if the stream skipped those events. */
function markUnlockServerPhaseDone(): void {
  const run = liveUnlockRun();
  if (!run) return;
  const vault = state.unlockSteps.find((s) => s.id === "vault");
  if (vault && vault.status !== "done") updateUnlockStep("vault", "done", t("profile.detail_ready"));
  run.storeDone = true;
  maybeFinishBrainRow();
}

/** Client telemetry, counts and times only: submit to hand-off, and optional rows still running at hand-off. */
function recordUnlockHandoffTelemetry(): number {
  const run = liveUnlockRun();
  const pending = unlockPendingCount(state.unlockSteps);
  if (!run) return pending;
  const ms = Math.round((run.handoffAt ?? performance.now()) - run.startedAt);
  recordClientTelemetry("profile", "unlock_handoff", {
    ok: true,
    durationMs: ms,
    metrics: { unlock_handoff_ms: ms, unlock_optional_pending: pending },
  });
  return pending;
}

/** After the success transition: rows still running continue in the shell chip, or the run ends. */
function continueUnlockTail(): void {
  const run = liveUnlockRun();
  if (!run) return;
  if (!run.handedOff || !startUnlockTail(state.unlockSteps)) endUnlockRun();
}

function renderProfilePromptOrOnboarding(): void {
  renderProfileUnlockOverlay(getProfilePromptActions());
  if (isOnboardingV2Enabled()) {
    registerOnboardingV2Host(getOnboardingV2Host());
    renderOnboardingV2Overlay();
  } else {
    renderOnboardingOverlay(getOnboardingActions());
  }
}

/** v0.42 registry flow host (flag `onboarding.v2`): the v1 actions plus the new steps' side effects. */
function getOnboardingV2Host(): OnboardingV2Host {
  return {
    ...getOnboardingActions(),
    onStartGuest: () => {
      enterOnboardingDemoMode();
    },
    onCancelToLock: () => {
      state.onboardingStep = null;
      state.onboardingFlow = null;
      state.profilePromptOpen = false;
      state.profileImportDraft = null;
      enterLockedState("startup");
    },
    onOpenLockSettings: () => {
      state.settingsScrollTarget = "kb-lock-section";
      void openSettingsConversation("settings-manual");
    },
    onOpenMailSetup: () => {
      void openAddMailAccountSettings();
    },
    onFlowClosed: () => {
      runDeferredStartupNewsSync();
      renderAllRegions();
      scheduleWebviewLayoutSync();
    },
    onStartTour: () => {
      startOnboardingTourFromHome();
    },
    onBookmarksImported: async () => {
      await refreshLists();
      renderRailRegion();
    },
    onUpdatePersonalization: handleUserUpdatePersonalization,
    onToggleAutoUpdateCheck: () => {
      // Same pref write as Settings; no update check is started from onboarding (no unrequested network).
      syncLocalAppPrefsToSidecar();
    },
  };
}

function renderOnboardingTour(): void {
  renderOnboardingTourPopover({
    onSetTourStep: (step, reachedEnd) => {
      setOnboardingTourStep(step, reachedEnd);
    },
    onRenderRail: () => {
      renderRailRegion();
    },
  });
}

function setOnboardingTourStep(step: number | null, reachedEnd = false): void {
  const wasActive = state.onboardingTourStep !== null;
  state.onboardingTourStep = step;
  if (step === null) {
    setOnboardingTourDonePref(true);
    if (wasActive) onboardingTourEnded(reachedEnd);
  }
  renderOnboardingTour();
  if (step !== null && isOnboardingV2Enabled()) {
    onboardingTourStopShown(document.getElementById("onboard-tour-popover")?.getAttribute("data-tour-stop") || "");
  }
  scheduleWebviewLayoutSync();
}

function startOnboardingTourFromHome(): void {
  state.showBrainView = false;
  state.showKnowledgeView = false;
  state.activeDetail = null;
  state.activeTabId = "chat";
  state.compareMode = false;
  state.profileMenuOpen = false;
  state.telemetryOpen = false;
  state.profilePromptOpen = false;
  state.onboardingStep = null;
  state.onboardingTourStep = 0;
  setOnboardingTourDonePref(false);
  renderAllRegions();
  scheduleWebviewLayoutSync();
}

function openProfileGateOrOnboarding(): void {
  const profilesCount = state.knowledge.profile?.profiles.length ?? 0;
  if (
    isLockScreenEnabled() &&
    profilesCount > 0 &&
    !state.knowledge.profile?.unlocked &&
    state.onboardingStep === null
  ) {
    enterLockedState("startup");
    return;
  }
  if (profilesCount === 0 && !state.knowledge.profile?.unlocked) {
    if (state.onboardingStep === null) {
      state.onboardingStep = "welcome";
      state.onboardingMode = "create";
    }
    state.onboardingValidationMsg = "";
  } else if (!state.knowledge.profile?.unlocked) {
    state.onboardingStep = null;
  }
  state.profilePromptOpen = true;
  renderProfilePromptOrOnboarding();
  scheduleWebviewLayoutSync();
  maybeAutoOfferDeviceUnlock();
}

/**
 * v0.42 A12 + SATZ-54: "Try without a profile" is always a guest session (ephemeral chats, no saved conversations
 * or bookmarks), with 0 profiles too and also when onboarding was opened from the startup lock.
 */
function enterOnboardingDemoMode(): void {
  if (state.knowledge.profile?.unlocked && state.knowledge.profile?.active_profile) {
    state.onboardingStep = null;
    state.profilePromptOpen = false;
    renderProfilePromptOrOnboarding();
    return;
  }
  state.profileImportDraft = null;
  state.onboardingValidationMsg = "";
  syncConfiguredChatModel(state.modelConfig ?? state.sidecar.model_config ?? null, true);
  void startGuestSession();
}

function finishOnboardingModelSetup(): void {
  state.onboardingStep = null;
  state.profilePromptOpen = false;
  state.profilePromptDismissed = false;
  if (!getOnboardingTourDonePref()) {
    state.onboardingTourStep = 0;
  }
  renderProfilePromptOrOnboarding();
  renderAllRegions();
  scheduleWebviewLayoutSync();
}

function getOnboardingActions(): OnboardingActions {
  return {
    onCreateProfile: (name: string, pin: string, keepGuestChats?: boolean) => {
      void performProfileUnlockOrCreate({
        mode: "create",
        name,
        pin,
        closeModalOnSuccess: true,
        fromOnboarding: true,
        keepGuestChats: Boolean(keepGuestChats),
      });
    },
    onImportProfileFile: (bundleB64: string, pin: string, localPin?: string) => {
      void performProfileUnlockOrCreate({
        mode: "import",
        bundleB64,
        pin,
        localPin,
        closeModalOnSuccess: true,
        fromOnboarding: true,
      });
    },
    onStartDemoMode: () => {
      enterOnboardingDemoMode();
    },
    onSaveCloudModelKey: async (providerId: string, apiKey: string) => {
      const res = await sidecarUpdateModelConfig({
        provider_id: providerId,
        api_key: apiKey,
        refresh_models: true,
      });
      if (!res.ok) {
        const err = res.error ?? t("main.model_cfg_err");
        state.modelConfigStatusMsg = `${t("common.error_prefix")} ${err}`;
        return { ok: false, error: err };
      }
      const prov = res.cloud_providers?.find((p) => p.id === providerId);
      // v0.42 A8 (D10): the catalog's recommended model, not the first listed one.
      const recommendedModelId = pickRecommendedCloudModel(prov);
      let latestCfg = res;
      if (recommendedModelId) {
        const selRes = await sidecarUpdateModelConfig({ role_chat: recommendedModelId });
        if (selRes.ok) latestCfg = selRes;
      }
      syncConfiguredChatModel(latestCfg, true);
      state.modelConfigStatusMsg = res.test_message || t("main.model_cfg_saved");
      state.sidecar = await sidecarFetchHealth();
      if (state.sidecar.model_config) {
        syncConfiguredChatModel(state.sidecar.model_config, false);
      }
      renderAllRegions();
      showAppToast(state.modelConfigStatusMsg);
      return { ok: true };
    },
    onSelectChatModel: async (modelId: string) => {
      const res = await sidecarUpdateModelConfig({ role_chat: modelId });
      if (res.ok) {
        syncConfiguredChatModel(res, true);
        state.modelConfigStatusMsg = t("main.model_cfg_saved");
      } else {
        state.modelConfigStatusMsg = `${t("common.error_prefix")} ${res.error ?? t("main.model_cfg_err")}`;
      }
      renderAllRegions();
      renderOnboardingOverlay(getOnboardingActions());
    },
    onStartHfDownload: async (payload) => {
      const res = await sidecarStartHfDownload(payload);
      if (res.ok && res.download) {
        const existing = state.hfDownloads.filter(
          (d) => d.download_id !== res.download!.download_id
        );
        state.hfDownloads = [res.download, ...existing];
        state.modelConfigStatusMsg = t("main.lm_dl_started", {
          repo: res.download.repo_id,
        });
        ensureHfDownloadPolling();
        showAppToast(state.modelConfigStatusMsg);
      } else {
        state.modelConfigStatusMsg = `${t("common.error_prefix")} ${res.error ?? t("onboard.err_download_failed")}`;
        showAppToast(state.modelConfigStatusMsg, "danger");
      }
      renderOnboardingOverlay(getOnboardingActions());
    },
    onCancelHfDownload: async (downloadId: string) => {
      const res = await sidecarCancelHfDownload(downloadId);
      if (res.ok) {
        const dlRes = await sidecarListHfDownloads();
        if (dlRes.ok) state.hfDownloads = dlRes.downloads;
        ensureHfDownloadPolling();
      }
      renderOnboardingOverlay(getOnboardingActions());
    },
    onLinkExistingLocalFolder: async () => {
      const res = await sidecarBrowseLocalModel("directory", t("settings.lm_point_title"));
      if (!res.ok || !res.path) return;
      let linkRes = await sidecarPointLocalModel({
        role_slot: "chat_llm",
        path: res.path,
        set_active: true,
      });
      if (!linkRes.ok && linkRes.requires_trust_confirmation && linkRes.sha256) {
        const accepted = await openTrustCheckpointDialog(
          linkRes.sha256,
          linkRes.path || res.path
        );
        if (accepted) {
          linkRes = await sidecarPointLocalModel({
            role_slot: "chat_llm",
            path: res.path,
            set_active: true,
            trust_unverified: true,
          });
        }
      }
      if (linkRes.ok) {
        syncConfiguredChatModel(linkRes, true);
        state.modelConfigStatusMsg =
          linkRes.message || t("main.lm_linked_ok", { path: res.path });
        showAppToast(state.modelConfigStatusMsg);
      } else {
        state.modelConfigStatusMsg = `${t("common.error_prefix")} ${linkRes.error ?? t("onboard.err_link_failed")}`;
        showAppToast(state.modelConfigStatusMsg, "danger");
      }
      const [docRoles, health] = await Promise.all([
        sidecarFetchDoctor(),
        sidecarFetchHealth(),
      ]);
      state.doctorRoles = docRoles;
      state.sidecar = health;
      renderAllRegions();
      renderOnboardingOverlay(getOnboardingActions());
    },
    onFinishModelSetup: () => {
      finishOnboardingModelSetup();
    },
    onSetTourStep: (step: number | null, reachedEnd?: boolean) => {
      setOnboardingTourStep(step, reachedEnd);
    },
    onRenderRail: () => {
      renderRailRegion();
    },
    onSelectLanguage: async (lang: string, auto: boolean) => {
      await handleOnboardingLanguage(lang, auto);
    },
  };
}

/** v0.42 A10 / `ob.language`: switch the UI language from Welcome (install-wide; per profile once one exists). */
async function handleOnboardingLanguage(lang: string, auto: boolean): Promise<void> {
  if (!auto) setOnboardingInstallState({ language_done: true });
  if (lang === "en") {
    switchActiveLocale("en");
  } else {
    const res = await sidecarSwitchI18nLanguage({ lang, catalog: getCatalogManifestRecord(), sync_missing: false });
    if (res.ok && res.active_locale && res.active_locale !== "en") {
      state.i18nStatus = res;
      const bundle = await sidecarGetI18nBundle(res.active_locale);
      setActiveLocaleBundle(res.active_locale, res.active_label || res.active_locale, res.active_dir === "rtl" ? "rtl" : "ltr", bundle?.entries ?? {});
      const missing = (res.target?.missing ?? 0) + (res.target?.stale ?? 0);
      // An explicit choice may fill missing strings in the background; system detection never starts that.
      if (!auto && missing > 0 && !state.i18nTranslating) void handleTranslateUiLanguage(res.active_locale, false, true);
    } else if (!res.ok || res.active_locale === "en") {
      // Offline or no bundle yet: apply direction locally so the modal re-renders in the chosen script.
      switchActiveLocale(lang);
    }
  }
  if (!auto) setOnboardingInstallState({ language_done: true });
  renderAllRegions();
  renderProfilePromptOrOnboarding();
}

async function startGuestSession(): Promise<void> {
  await apiDeleteEphemeralConversations();
  stopTaskPolling();
  state.activeDetail = null;
  state.activeTabId = "chat";
  state.compareMode = false;
  state.compareTabIds = [];
  state.showKnowledgeView = false;
  state.showBrainView = false;
  state.conversations = [];
  state.notesSelectedId = null;
  state.notesActiveDetail = null;
  state.notesList = [];
  state.mailAccounts = [];
  state.mailMessageDetails = {};
  state.mailMessageHtml = {};
  state.onboardingStep = null;
  state.onboardingFlow = null;
  state.profilePromptOpen = false;
  state.profilePromptDismissed = true;
  state.bookmarks = [];
  enterGuestSessionWithoutProfile();
  renderProfilePromptOrOnboarding();
  await refreshLists();
  renderAllRegions();
  scheduleWebviewLayoutSync();
}

function startOnboardingFromStartupLock(mode: "create" | "upload"): void {
  exitStartupLockForOnboarding();
  state.conversations = [];
  state.activeDetail = null;
  state.showKnowledgeView = false;
  state.showBrainView = false;
  state.onboardingStep = "welcome";
  state.onboardingMode = mode;
  state.profileImportDraft = null;
  state.onboardingValidationMsg = "";
  state.profilePromptOpen = true;
  state.profilePromptDismissed = false;
  renderProfilePromptOrOnboarding();
  renderAllRegions();
  scheduleWebviewLayoutSync();
}

// Held only between a successful create and the hand-off to the v2 flow (same call stack); never stored.
let onboardingV2CreatedPin = "";
let onboardingV2CreateInFlight = false;
let deferredStartupNewsSync = false;

function runDeferredStartupNewsSync(): void {
  if (isOnboardingV2FlowOpen()) return;
  setOnboardingNetworkHold(false);
  if (!deferredStartupNewsSync) return;
  deferredStartupNewsSync = false;
  if (!state.knowledge.profile?.unlocked || isAppLocked()) return;
  void sidecarRefreshNews(false, false).then(async () => {
    await refreshNewsState(state.newsActiveLane || "stories");
    renderRailRegion();
  });
}

async function performProfileUnlockOrCreate(opts: {
  mode: "unlock" | "keychain" | "create" | "import";
  profileId?: string;
  name?: string;
  pin?: string;
  bundleB64?: string;
  localPin?: string;
  closeModalOnSuccess?: boolean;
  fromOnboarding?: boolean;
  /** v0.42 D4: keep this guest session's chats when the profile is created. */
  keepGuestChats?: boolean;
}): Promise<{
  ok: boolean;
  error: string;
  cancelled?: boolean;
  retryAfterSeconds?: number;
  lockoutUntil?: number;
}> {
  if (state.profileUnlocking) {
    return { ok: false, error: t("profile.unlocking_progress") };
  }
  const prevPromptOpen = state.profilePromptOpen;
  const lockedScreenActive = isLockScreenEnabled() && state.lock.locked;
  if (isOnboardingV2Enabled() && opts.mode === "create") {
    setOnboardingNetworkHold(true);
  }
  const matchedProfName =
    opts.mode === "create"
      ? (opts.name ?? "").trim()
      : opts.mode === "import"
        ? state.profileImportDraft?.filename ?? t("profile.upload_btn")
        : (state.knowledge.profile?.profiles.find((p) => p.id === opts.profileId)?.name ??
            opts.profileId ??
            "");

  state.revealedPasswords = {};
  state.profileUnlocking = true;
  state.profileUnlockLabel =
    opts.mode === "create"
      ? t("profile.status_creating_vault")
      : opts.mode === "import"
        ? t("profile.status_decrypting_bundle")
        : opts.mode === "keychain"
          ? t("profile.status_checking_keychain")
          : t("profile.status_verifying_pin");
  state.profileStatusMessage = "";
  // v0.45: an unlock from the first-run modal keeps the modal (its panel streams the rows) until hand-off.
  const holdPromptModal = (opts.mode === "unlock" || opts.mode === "keychain") && prevPromptOpen && !lockedScreenActive;
  if (!holdPromptModal) state.profilePromptOpen = false;
  // v0.45: every unlock path, the lock screen included, streams its rows into the shared panel.
  state.postUnlockLoading = true;
  state.postUnlockTitle = matchedProfName;
  beginUnlockRun();
  updateUnlockStep(
    "vault",
    "running",
    opts.mode === "create"
      ? t("profile.detail_creating_vault")
      : opts.mode === "import"
        ? t("profile.detail_decrypting_bundle")
        : opts.mode === "keychain"
          ? t("profile.detail_checking_keychain")
          : t("profile.detail_verifying_pin"),
    state.profileUnlockLabel
  );
  renderProfilePromptOrOnboarding();
  renderAllRegions();
  scheduleWebviewLayoutSync();
  let ok = false;
  let errMsg = "";
  let cancelled = false;
  let retryAfterSeconds: number | undefined;
  let lockoutUntil: number | undefined;
  try {
    const res: ProfileAuthResult =
      opts.mode === "create"
        ? await sidecarCreateProfile(opts.name ?? "", opts.pin ?? "", applySidecarUnlockStreamEvent)
        : opts.mode === "import"
          ? await sidecarImportProfile(
              opts.bundleB64 ?? "",
              opts.pin ?? "",
              { localPin: opts.localPin, activate: true },
              applySidecarUnlockStreamEvent
            )
          : opts.mode === "keychain"
            ? await sidecarUnlockProfileKeychain(opts.profileId ?? "", applySidecarUnlockStreamEvent)
            : await sidecarUnlockProfile(opts.profileId ?? "", opts.pin ?? "", applySidecarUnlockStreamEvent);
    ok = Boolean(res.ok);
    cancelled = Boolean(res.cancelled);
    retryAfterSeconds = res.retryAfterSeconds;
    lockoutUntil = res.lockoutUntil;
    if (ok && res.profile) {
      // v0.42 A3 + SATZ-54: a create or import that started from the startup lock or a guest session ends the
      // sidecar guest mode (no lock needed), and the shell leaves "no profile unlocked" mode.
      const fromNoProfileShell = Boolean(state.lock.onboardingFromStartup || state.lock.guestSession);
      if ((opts.mode === "create" || opts.mode === "import") && fromNoProfileShell) {
        if (opts.mode === "create" && opts.keepGuestChats && state.lock.guestSession) {
          await apiKeepEphemeralConversations();
        }
        await sidecarSetGuestMode(false);
        state.lock = { ...state.lock, guestSession: false, onboardingFromStartup: false };
      }
      state.knowledge = { ...state.knowledge, profile: res.profile };
      if (opts.mode === "create" && hasArmedCreatePhoto()) {
        // v0.43: the optional photo picked in the create form is posted once, now that the profile is unlocked.
        // A refusal keeps the profile (the reason shows in Settings > Profiles and as a notice).
        state.profileUnlockLabel = t("profile.avatar.saving");
        await postPendingCreatePhoto();
      } else if (opts.mode === "create") {
        disarmCreatePhoto();
      }
      state.profileImportDraft = null;
      state.onboardingValidationMsg = "";
      if (opts.mode === "create" && isOnboardingV2Enabled()) {
        // v0.42 registry flow: the full flow advances; a profile created elsewhere gets the per-profile sheet.
        state.modelConfigStatusMsg = "";
        if (!opts.fromOnboarding) {
          state.onboardingStep = null;
          state.onboardingFlow = null;
        }
        onboardingV2CreatedPin = opts.pin ?? "";
        onboardingV2CreateInFlight = true;
      } else if (opts.mode === "create" && opts.fromOnboarding) {
        state.onboardingStep = "models";
        state.profilePromptOpen = true;
        state.profilePromptDismissed = false;
        state.modelConfigStatusMsg = "";
        // v0.42 A11: creating a profile no longer resets the tour flag for every profile on this install.
      } else {
        state.onboardingStep = null;
        if (!holdPromptModal) state.profilePromptOpen = false;
        if (opts.mode === "import") {
          setOnboardingTourDonePref(true);
          state.onboardingTourStep = null;
        }
        if (opts.closeModalOnSuccess) {
          state.profilePromptDismissed = false;
        }
      }
      const importedDisplayName =
        res.importedProfileName || res.profile.active_profile?.name || res.importedProfileId || matchedProfName;
      state.profileStatusMessage =
        opts.mode === "create"
          ? t("main.profile_created", { name: opts.name ?? "" })
          : opts.mode === "import"
            ? res.importAction === "merge"
              ? t("main.profile_merged", { name: importedDisplayName })
              : t("main.profile_imported", { name: importedDisplayName })
            : opts.mode === "keychain"
              ? t("main.profile_unlocked_keychain", { id: opts.profileId ?? "" })
              : t("main.profile_unlocked", { id: opts.profileId ?? "" });
      state.profileUnlocking = false;
      state.profileUnlockLabel = "";
      markUnlockServerPhaseDone();
      await apiDeleteEphemeralConversations();
      if (state.lock.guestSession) {
        state.lock.guestSession = false;
      }
      const unlockedPid =
        res.profile.active_profile?.id ?? res.profile.active_profile_id ?? null;
      if (lockedScreenActive) {
        await replayPendingSavesOnUnlock(unlockedPid);
      }
      let handedOff = false;
      let runAborted = false;
      try {
        // A required Brain failure waits inside the brain task (panel with Try again, no shake); it only throws
        // when the run was aborted (lock) or no panel can offer Try again.
        try {
          await syncAfterProfileAuthChange(true);
        } catch (err) {
          if (liveUnlockRun()) throw err;
        }
        handedOff = Boolean(liveUnlockRun()?.handedOff);
        runAborted = !liveUnlockRun();
        if (handedOff) {
          const pending = recordUnlockHandoffTelemetry();
          if (isLockScreenEnabled() && state.lock.locked) await playLockScreenUnlockSuccess(pending);
          else await playPromptUnlockSuccess(pending);
        }
      } finally {
        if (holdPromptModal) state.profilePromptOpen = false;
        clearUnlockOverlayState();
      }
      if (isOnboardingV2Enabled() && (opts.mode === "create" || opts.mode === "import")) {
        const pinForUnlock = onboardingV2CreatedPin;
        onboardingV2CreatedPin = "";
        if (opts.mode === "create") onboardingV2AfterProfileCreated(pinForUnlock);
        else if (opts.fromOnboarding) await onboardingV2AfterProfileImported();
        onboardingV2CreateInFlight = false;
        runDeferredStartupNewsSync();
      }
      // A run aborted by a new lock (sleep, Cmd+Option+L) never exits the lock it was aborted by.
      if (isLockScreenEnabled() && state.lock.locked && !runAborted) {
        // The success transition (check, disc dissolve, layer fade) already played at hand-off.
        await exitLockedState(unlockedPid);
        continueUnlockTail();
        playUnlockLanding();
        return { ok, error: errMsg, cancelled, retryAfterSeconds, lockoutUntil };
      }
      continueUnlockTail();
      if (handedOff) window.setTimeout(playUnlockLanding, 0);
    } else {
      if (opts.mode === "create") disarmCreatePhoto();
      if (opts.mode === "create" && isOnboardingV2Enabled() && !isOnboardingV2FlowOpen()) {
        setOnboardingNetworkHold(false);
        deferredStartupNewsSync = false;
      }
      clearUnlockOverlayState();
      if (!lockedScreenActive && (prevPromptOpen || opts.closeModalOnSuccess)) {
        state.profilePromptOpen = prevPromptOpen;
      }
      errMsg =
        res.error ??
        (opts.mode === "create"
          ? t("main.profile_err_create")
          : opts.mode === "import"
            ? t("main.profile_err_import")
            : opts.mode === "keychain"
              ? t("main.profile_err_keychain")
              : t("mail.err_invalid_pin"));
      if (opts.mode === "import" && state.profileImportDraft && errMsg.toLowerCase().includes("local pin")) {
        state.profileImportDraft = { ...state.profileImportDraft, needLocalPin: true };
      }
      state.profileStatusMessage = `${t("common.error_prefix")} ${errMsg}`;
      if (lockedScreenActive) {
        const freshKb = await sidecarFetchKnowledge();
        if (freshKb) {
          state.knowledge = freshKb;
          const selPid = state.lock.selectedProfileId || opts.profileId || null;
          const freshProf = freshKb.profile?.profiles.find((p) => p.id === selPid) ?? null;
          const rem = Number(freshProf?.retry_after_seconds ?? 0);
          if (rem > 0) {
            retryAfterSeconds = Math.max(retryAfterSeconds ?? 0, rem);
            lockoutUntil = Date.now() + retryAfterSeconds * 1000;
          }
        }
      } else {
        await syncAfterProfileAuthChange(false);
      }
    }
    recordClientTelemetry("profile", opts.mode, {
      ok,
      errorCode: ok ? "" : errMsg,
    });
  } finally {
    state.profileUnlocking = false;
    state.profileUnlockLabel = "";
    clearUnlockOverlayState();
  }
  renderProfilePromptOrOnboarding();
  renderAllRegions();
  scheduleWebviewLayoutSync();
  return { ok, error: errMsg, cancelled, retryAfterSeconds, lockoutUntil };
}

function decodeBase64ToBytes(b64: string): Uint8Array {
  const bin = atob(b64);
  const len = bin.length;
  const out = new Uint8Array(len);
  for (let i = 0; i < len; i += 1) {
    out[i] = bin.charCodeAt(i);
  }
  return out;
}

function encodeBytesToBase64(bytes: Uint8Array): string {
  const chunkSize = 0x2000;
  let binary = "";
  for (let i = 0; i < bytes.length; i += chunkSize) {
    const slice = bytes.subarray(i, Math.min(i + chunkSize, bytes.length));
    binary += String.fromCharCode(...slice);
  }
  return btoa(binary);
}

function formatExportByteSize(sizeBytes: number): string {
  if (sizeBytes < 1024) return `${sizeBytes} B`;
  const kb = sizeBytes / 1024;
  if (kb < 1024) return `${kb.toFixed(1)} KB`;
  return `${(kb / 1024).toFixed(2)} MB`;
}

type ExportSaveOutcome =
  | { status: "saved"; filename: string; path?: string }
  | { status: "cancelled" }
  | { status: "error"; error: string };

async function tryBrowserPickerSave(opts: {
  filename: string;
  filterName: string;
  extension: string;
  mimeType: string;
  bytes: Uint8Array;
  allowAnchorDownload: boolean;
}): Promise<{ saved: boolean; aborted: boolean; error?: string }> {
  const blob = new Blob([opts.bytes.buffer as ArrayBuffer], { type: opts.mimeType });
  const pickerFn = (
    window as unknown as {
      showSaveFilePicker?: (pickerOpts: {
        suggestedName?: string;
        types?: Array<{ description?: string; accept: Record<string, string[]> }>;
      }) => Promise<{
        createWritable: () => Promise<{ write: (data: Blob) => Promise<void>; close: () => Promise<void> }>;
      }>;
    }
  ).showSaveFilePicker;
  if (typeof pickerFn === "function") {
    try {
      const extWithDot = `.${opts.extension.replace(/^\./, "")}`;
      const handle = await pickerFn({
        suggestedName: opts.filename,
        types: [{ description: opts.filterName, accept: { [opts.mimeType]: [extWithDot] } }],
      });
      const writable = await handle.createWritable();
      await writable.write(blob);
      await writable.close();
      return { saved: true, aborted: false };
    } catch (err) {
      if ((err as { name?: string })?.name === "AbortError") {
        return { saved: false, aborted: true };
      }
      if (!opts.allowAnchorDownload) {
        return { saved: false, aborted: false, error: String(err) };
      }
    }
  }
  if (!opts.allowAnchorDownload) {
    return { saved: false, aborted: false };
  }
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = opts.filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 4000);
  return { saved: true, aborted: false };
}

function openExportSaveModal(opts: {
  filename: string;
  filterName: string;
  extension: string;
  mimeType: string;
  contentB64: string;
  bytes: Uint8Array;
  nativeError?: string;
  allowAnchorDownload: boolean;
}): Promise<ExportSaveOutcome> {
  return new Promise((resolve) => {
    document.getElementById("export-save-overlay")?.remove();
    const overlay = document.createElement("div");
    overlay.id = "export-save-overlay";
    overlay.className = "modal-backdrop";
    document.body.appendChild(overlay);
    scheduleWebviewLayoutSync();

    let settled = false;
    let busy = false;
    let modalError = opts.nativeError ? opts.nativeError.trim() : "";

    const cleanupAndResolve = (outcome: ExportSaveOutcome) => {
      if (settled) return;
      settled = true;
      window.removeEventListener("keydown", onKeyDown, true);
      overlay.remove();
      scheduleWebviewLayoutSync();
      resolve(outcome);
    };

    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !busy) {
        e.preventDefault();
        e.stopPropagation();
        cleanupAndResolve({ status: "cancelled" });
      }
    };
    window.addEventListener("keydown", onKeyDown, true);

    const hasPicker =
      typeof (window as unknown as { showSaveFilePicker?: unknown }).showSaveFilePicker === "function";
    const showChooseBtn = hasPicker || opts.allowAnchorDownload;

    const renderModal = () => {
      const dis = busy ? "disabled" : "";
      const safeFile = escapeHtml(opts.filename);
      const safeSize = escapeHtml(formatExportByteSize(opts.bytes.byteLength));
      overlay.innerHTML = `
        <div id="export-save-modal" class="card profile-modal" role="dialog" aria-modal="true" aria-label="${escapeHtml(t("export.modal_title"))}">
          <div class="card-h">
            ${icon("folder", "ico-sm")}
            <b>${escapeHtml(t("export.modal_title"))}</b>
            <button id="export-modal-close-btn" type="button" class="btn btn--ghost btn--s end" ${dis}>${escapeHtml(t("common.cancel"))}</button>
          </div>
          <div class="section">
            <div class="muted">${escapeHtml(t("export.modal_hint"))}</div>
            <div class="unlock-loading-row">
              <b>${safeFile}</b>
              <span class="end muted">${safeSize}</span>
            </div>
            ${modalError ? `<div class="banner danger">${escapeHtml(modalError)}</div>` : ""}
            <div class="form-row">
              <button id="export-modal-downloads-btn" type="button" class="btn btn--primary" ${dis}>
                ${busy ? `<span class="satz-spinner" aria-hidden="true"></span>` : ""}
                <span>${escapeHtml(busy ? t("export.saving_short") : t("export.save_downloads_btn"))}</span>
              </button>
              ${
                showChooseBtn
                  ? `<button id="export-modal-picker-btn" type="button" class="btn" ${dis}>${escapeHtml(t("export.choose_location_btn"))}</button>`
                  : ""
              }
              <button id="export-modal-cancel-btn" type="button" class="btn btn--ghost btn--s end" ${dis}>${escapeHtml(t("common.cancel"))}</button>
            </div>
          </div>
        </div>
      `;

      overlay.querySelector("#export-modal-close-btn")?.addEventListener("click", () => {
        if (!busy) cleanupAndResolve({ status: "cancelled" });
      });
      overlay.querySelector("#export-modal-cancel-btn")?.addEventListener("click", () => {
        if (!busy) cleanupAndResolve({ status: "cancelled" });
      });
      overlay.querySelector("#export-modal-downloads-btn")?.addEventListener("click", async () => {
        if (busy) return;
        busy = true;
        modalError = "";
        renderModal();
        const dlRes = await sidecarSaveExportToDownloads({
          filename: opts.filename,
          contentB64: opts.contentB64,
        });
        busy = false;
        if (dlRes.ok && dlRes.saved_to) {
          cleanupAndResolve({
            status: "saved",
            filename: dlRes.filename || opts.filename,
            path: dlRes.saved_to,
          });
          return;
        }
        modalError = `${t("common.error_prefix")} ${dlRes.error ?? t("export.err_failed")}`;
        renderModal();
      });
      overlay.querySelector("#export-modal-picker-btn")?.addEventListener("click", async () => {
        if (busy) return;
        const pickRes = await tryBrowserPickerSave({
          filename: opts.filename,
          filterName: opts.filterName,
          extension: opts.extension,
          mimeType: opts.mimeType,
          bytes: opts.bytes,
          allowAnchorDownload: opts.allowAnchorDownload,
        });
        if (pickRes.saved) {
          cleanupAndResolve({ status: "saved", filename: opts.filename });
          return;
        }
        if (pickRes.aborted) {
          return;
        }
        if (pickRes.error) {
          modalError = `${t("common.error_prefix")} ${pickRes.error}`;
          renderModal();
        }
      });
    };

    overlay.addEventListener("click", (e) => {
      if (e.target === overlay && !busy) {
        cleanupAndResolve({ status: "cancelled" });
      }
    });
    renderModal();
  });
}

async function saveExportedFileToDisk(opts: {
  filename: string;
  filterName: string;
  extension: string;
  mimeType: string;
  contentB64: string;
  bytes: Uint8Array;
}): Promise<ExportSaveOutcome> {
  const nativeRes = await saveExportedFileViaTauri({
    defaultFilename: opts.filename,
    filterName: opts.filterName,
    extension: opts.extension,
    contentB64: opts.contentB64,
  });

  if (nativeRes.available) {
    if (nativeRes.result) {
      if (nativeRes.result.cancelled) {
        return { status: "cancelled" };
      }
      if (nativeRes.result.ok && nativeRes.result.saved && nativeRes.result.path) {
        return {
          status: "saved",
          filename: opts.filename,
          path: nativeRes.result.path,
        };
      }
    }
    return await openExportSaveModal({
      ...opts,
      nativeError: nativeRes.error || nativeRes.result?.error || undefined,
      allowAnchorDownload: false,
    });
  }

  return await openExportSaveModal({
    ...opts,
    allowAnchorDownload: true,
  });
}

function noteExportSizeBucket(bytes: number): string {
  if (bytes < 10 * 1024) return "<10KB";
  if (bytes < 1024 * 1024) return "10KB-1MB";
  if (bytes < 10 * 1024 * 1024) return "1MB-10MB";
  return ">10MB";
}

function emitNoteExportTelemetry(params: {
  fmt: "md" | "zip";
  bytes: number;
  isPrivate: boolean;
  outcome: "saved" | "copied" | "shared" | "cancelled" | "unsupported" | "error";
}): void {
  void sidecarRecordTelemetryEvent({
    subsystem: "notes",
    event_name: "notes.export",
    ok: params.outcome !== "error" && params.outcome !== "unsupported",
    error_code: params.outcome === "error" || params.outcome === "unsupported" ? params.outcome : "",
    metrics: {
      fmt: params.fmt,
      size_bucket: noteExportSizeBucket(params.bytes),
      private: Boolean(params.isPrivate),
      outcome: params.outcome,
    },
  });
}

async function handleExportNoteAction(opts: {
  note: import("./types").NoteDetail;
  action: NoteExportAction;
  confirmedPrivate?: boolean;
  anchor?: { x: number; y: number; w: number; h: number };
}): Promise<void> {
  const { note, action, confirmedPrivate, anchor } = opts;
  const fmt: "md" | "zip" =
    action === "save-zip" || (action === "native-share" && (note.assets?.length ?? 0) > 0)
      ? "zip"
      : "md";
  const isPrivLocal = Boolean(note.private || String(note.sensitive_reasons || "").trim());

  await flushPendingNoteSaveV2();
  const res = await sidecarExportNoteV2({
    note_id: note.note_id,
    fmt,
    include_frontmatter: true,
    confirmed_private: Boolean(confirmedPrivate),
  });

  if (res.status === 409 || res.confirm_required || res.error === "confirm_required") {
    state.notesExportConfirm = {
      action,
      noteId: note.note_id,
      privateFlag: Boolean(res.private ?? note.private),
      reasons: String(res.sensitive_reasons ?? note.sensitive_reasons ?? ""),
      anchor,
    };
    renderViewportRegion();
    return;
  }

  if (!res.ok || !res.data_b64) {
    const msg =
      res.status === 413 || res.error === "too_large"
        ? t("notes.export.too_large_toast")
        : res.message || res.error || t("notes.status_error");
    showAppToast(msg, "danger");
    emitNoteExportTelemetry({ fmt, bytes: 0, isPrivate: isPrivLocal, outcome: "error" });
    return;
  }

  const rawBytes = decodeBase64ToBytes(res.data_b64);
  const filename = res.filename || (fmt === "zip" ? "note.zip" : "note.md");
  const isPrivFinal = Boolean(res.private ?? isPrivLocal);
  const hasImgWarn = Boolean(res.warnings && res.warnings.length > 0);

  if (action === "copy-md") {
    try {
      const mdText = new TextDecoder().decode(rawBytes);
      await navigator.clipboard.writeText(mdText);
      showAppToast(
        hasImgWarn
          ? `${t("notes.export.copied_toast")} (${t("notes.export.images_warning")})`
          : t("notes.export.copied_toast"),
        "info"
      );
      emitNoteExportTelemetry({ fmt, bytes: rawBytes.length, isPrivate: isPrivFinal, outcome: "copied" });
    } catch (err) {
      showAppToast(String(err || t("notes.status_error")), "danger");
      emitNoteExportTelemetry({ fmt, bytes: rawBytes.length, isPrivate: isPrivFinal, outcome: "error" });
    }
    return;
  }

  if (action === "native-share") {
    const shareRes = await shareFileViaTauri({
      filename,
      dataB64: res.data_b64,
      anchor,
    });
    if (shareRes.available) {
      if (shareRes.result?.unsupported) {
        showAppToast(t("notes.export.unsupported_toast"), "info");
        emitNoteExportTelemetry({ fmt, bytes: rawBytes.length, isPrivate: isPrivFinal, outcome: "unsupported" });
        return;
      }
      if (shareRes.result?.ok) {
        showAppToast(t("notes.export.shared_toast"), "info");
        emitNoteExportTelemetry({ fmt, bytes: rawBytes.length, isPrivate: isPrivFinal, outcome: "shared" });
        return;
      }
      showAppToast(shareRes.error || shareRes.result?.error || t("notes.status_error"), "danger");
      emitNoteExportTelemetry({ fmt, bytes: rawBytes.length, isPrivate: isPrivFinal, outcome: "error" });
      return;
    }
  }

  const outcome = await saveExportedFileToDisk({
    filename,
    filterName: fmt === "zip" ? "ZIP Archive" : "Markdown",
    extension: fmt,
    mimeType: res.mime || (fmt === "zip" ? "application/zip" : "text/markdown"),
    contentB64: res.data_b64,
    bytes: rawBytes,
  });
  if (outcome.status === "saved") {
    const savedMsg = t("notes.export.saved_toast", { filename: outcome.filename || filename });
    showAppToast(
      hasImgWarn ? `${savedMsg} (${t("notes.export.images_warning")})` : savedMsg,
      "info"
    );
    emitNoteExportTelemetry({ fmt, bytes: rawBytes.length, isPrivate: isPrivFinal, outcome: "saved" });
  } else if (outcome.status === "cancelled") {
    emitNoteExportTelemetry({ fmt, bytes: rawBytes.length, isPrivate: isPrivFinal, outcome: "cancelled" });
  } else {
    showAppToast(outcome.error || t("notes.status_error"), "danger");
    emitNoteExportTelemetry({ fmt, bytes: rawBytes.length, isPrivate: isPrivFinal, outcome: "error" });
  }
}

async function openTrustCheckpointDialog(
  sha256Hex: string,
  filePath: string
): Promise<boolean> {
  return await new Promise((resolve) => {
    const overlay = document.createElement("div");
    overlay.className = "modal-overlay";
    const cleanup = (ok: boolean) => {
      window.removeEventListener("keydown", onKeyDown, true);
      overlay.remove();
      resolve(ok);
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        cleanup(false);
      }
    };
    window.addEventListener("keydown", onKeyDown, true);
    overlay.innerHTML = `
      <div class="card profile-modal" role="dialog" aria-modal="true" aria-label="${escapeHtml(t("settings.lm_trust_modal_title"))}">
        <div class="card-h">
          ${icon("lock", "ico-sm")}
          <b>${escapeHtml(t("settings.lm_trust_modal_title"))}</b>
          <button id="lm-trust-close-btn" type="button" class="btn btn--ghost btn--s end">${escapeHtml(t("common.cancel"))}</button>
        </div>
        <div class="section">
          <div class="muted">${escapeHtml(t("settings.lm_trust_modal_body"))}</div>
          <div class="muted"><code>${escapeHtml(filePath)}</code></div>
          <input class="input" type="text" readonly value="${escapeHtml(sha256Hex)}" />
          <div class="form-row">
            <button id="lm-trust-confirm-btn" type="button" class="btn btn--danger">${escapeHtml(t("settings.lm_trust_confirm_btn"))}</button>
            <button id="lm-trust-cancel-btn" type="button" class="btn btn--ghost">${escapeHtml(t("common.cancel"))}</button>
          </div>
        </div>
      </div>
    `;
    overlay.querySelector("#lm-trust-close-btn")?.addEventListener("click", () => cleanup(false));
    overlay.querySelector("#lm-trust-cancel-btn")?.addEventListener("click", () => cleanup(false));
    overlay.querySelector("#lm-trust-confirm-btn")?.addEventListener("click", () => cleanup(true));
    overlay.addEventListener("click", (e) => {
      if (e.target === overlay) cleanup(false);
    });
    document.body.appendChild(overlay);
  });
}

async function openProfileDeleteDialog(
  profileId: string,
  initialPin?: string
): Promise<{ status: "confirmed"; pin: string } | { status: "cancelled" }> {
  return await new Promise((resolve) => {
    const profName =
      state.knowledge?.profile?.profiles?.find((p) => p.id === profileId)?.name || profileId;
    const overlay = document.createElement("div");
    overlay.className = "modal-overlay";
    let busy = false;
    let modalError = "";
    let pinVal = "";
    let pinInit = (initialPin ?? "").trim();

    const cleanupAndResolve = (res: { status: "confirmed"; pin: string } | { status: "cancelled" }) => {
      window.removeEventListener("keydown", onKeyDown, true);
      overlay.remove();
      resolve(res);
    };

    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !busy) {
        e.preventDefault();
        e.stopPropagation();
        cleanupAndResolve({ status: "cancelled" });
      }
    };
    window.addEventListener("keydown", onKeyDown, true);

    const renderModal = () => {
      const dis = busy ? "disabled" : "";
      const activePin = pinVal || pinInit;
      overlay.innerHTML = `
        <div id="profile-delete-modal" class="card profile-modal" role="dialog" aria-modal="true" aria-label="${escapeHtml(t("profile.delete_modal_title"))}">
          <div class="card-h">
            ${icon("trash", "ico-sm")}
            <b>${escapeHtml(t("profile.delete_modal_title"))}</b>
            <button id="prof-del-close-btn" type="button" class="btn btn--ghost btn--s end" ${dis}>${escapeHtml(t("common.cancel"))}</button>
          </div>
          <div class="section">
            <div class="muted">${escapeHtml(t("profile.delete_modal_body", { name: profName }))}</div>
            <ul class="muted">
              <li>${escapeHtml(t("profile.delete_item_vault"))}</li>
              <li>${escapeHtml(t("profile.delete_item_brain"))}</li>
              <li>${escapeHtml(t("profile.delete_item_mail"))}</li>
              <li>${escapeHtml(t("profile.delete_item_notes"))}</li>
            </ul>
            <input id="prof-del-pin-input" class="input pin" type="password" inputmode="numeric" maxlength="6" spellcheck="false" autocorrect="off" autocapitalize="off" placeholder="${escapeHtml(t("profile.delete_pin_ph"))}" value="${escapeHtml(activePin)}" ${dis} />
            ${modalError ? `<div class="banner danger" role="alert">${escapeHtml(modalError)}</div>` : ""}
            <div class="form-row">
              <button id="prof-del-confirm-btn" type="button" class="btn btn--danger" ${dis}>${escapeHtml(t("profile.delete_confirm_btn"))}</button>
              <button id="prof-del-cancel-btn" type="button" class="btn btn--ghost" ${dis}>${escapeHtml(t("common.cancel"))}</button>
            </div>
          </div>
        </div>
      `;
      const pinEl = overlay.querySelector("#prof-del-pin-input") as HTMLInputElement | null;
      pinEl?.addEventListener("input", () => {
        pinVal = pinEl.value.trim();
        pinInit = "";
        modalError = "";
      });
      overlay.querySelector("#prof-del-close-btn")?.addEventListener("click", () => {
        if (!busy) cleanupAndResolve({ status: "cancelled" });
      });
      overlay.querySelector("#prof-del-cancel-btn")?.addEventListener("click", () => {
        if (!busy) cleanupAndResolve({ status: "cancelled" });
      });
      overlay.querySelector("#prof-del-confirm-btn")?.addEventListener("click", () => {
        if (busy) return;
        const chosenPin = (pinEl?.value ?? activePin).trim();
        if (!/^\d{6}$/.test(chosenPin)) {
          modalError = t("profile.delete_pin_required");
          renderModal();
          return;
        }
        cleanupAndResolve({ status: "confirmed", pin: chosenPin });
      });
    };

    overlay.addEventListener("click", (e) => {
      if (e.target === overlay && !busy) {
        cleanupAndResolve({ status: "cancelled" });
      }
    });
    document.body.appendChild(overlay);
    renderModal();
  });
}

async function openProfileExportDialog(
  profileId: string,
  initialPin?: string
): Promise<
  | { cancelled: true }
  | {
      cancelled: false;
      bundleB64: string;
      filename: string;
      profileName: string;
      bytes: Uint8Array;
    }
> {
  return new Promise((resolve) => {
    const overlay = document.createElement("div");
    overlay.className = "modal-overlay";
    let mode: "recovery" | "passphrase" = "recovery";
    let pinVal = (initialPin ?? "").trim();
    let passphraseVal = "";
    // v0.41: "Include browsing history" (default on) when history.v1 is on.
    let includeHistory = true;
    let needsPin = !pinVal && Date.now() >= state.passwordsReauthUntilMs;
    let busy = false;
    let modalError = "";
    let recoveryCode = "";
    let pendingExport: {
      bundleB64: string;
      filename: string;
      profileName: string;
      bytes: Uint8Array;
    } | null = null;

    const cleanup = (res: Parameters<typeof resolve>[0]) => {
      window.removeEventListener("keydown", onKeyDown, true);
      overlay.remove();
      resolve(res);
    };

    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !busy) {
        e.preventDefault();
        e.stopPropagation();
        cleanup({ cancelled: true });
      }
    };
    window.addEventListener("keydown", onKeyDown, true);

    const renderDialog = () => {
      const dis = busy ? "disabled" : "";
      if (pendingExport && recoveryCode) {
        overlay.innerHTML = `
          <div id="profile-export-modal" class="card profile-modal" role="dialog" aria-modal="true" aria-label="${escapeHtml(t("profile.export_modal_title"))}">
            <div class="card-h">
              ${icon("lock", "ico-sm")}
              <b>${escapeHtml(t("profile.export_modal_title"))}</b>
            </div>
            <div class="section">
              <div class="banner">${escapeHtml(t("profile.export_recovery_notice"))}</div>
              <div class="form-row">
                <input id="prof-exp-recovery-code" class="input" type="text" readonly value="${escapeHtml(recoveryCode)}" />
                <button id="prof-exp-copy-rec-btn" type="button" class="btn">${escapeHtml(t("profile.export_recovery_copy_btn"))}</button>
              </div>
              <div class="form-row">
                <button id="prof-exp-save-rec-btn" type="button" class="btn btn--primary">${escapeHtml(t("profile.export_continue_save_btn"))}</button>
              </div>
            </div>
          </div>
        `;
        overlay.querySelector("#prof-exp-copy-rec-btn")?.addEventListener("click", async () => {
          const copied = await apiCopySecretToClipboard(recoveryCode, 60);
          if (copied !== null) {
            showAppToast(t("profile.export_recovery_copied"), "info");
          }
        });
        overlay.querySelector("#prof-exp-save-rec-btn")?.addEventListener("click", () => {
          if (pendingExport) cleanup({ cancelled: false, ...pendingExport });
        });
        return;
      }

      overlay.innerHTML = `
        <div id="profile-export-modal" class="card profile-modal" role="dialog" aria-modal="true" aria-label="${escapeHtml(t("profile.export_modal_title"))}">
          <div class="card-h">
            ${icon("lock", "ico-sm")}
            <b>${escapeHtml(t("profile.export_modal_title"))}</b>
            <button id="prof-exp-close-btn" type="button" class="btn btn--ghost btn--s end" ${dis}>${escapeHtml(t("common.cancel"))}</button>
          </div>
          <div class="section">
            <div class="muted">${escapeHtml(t("profile.export_modal_hint"))}</div>
            <div class="form-row">
              <button id="prof-exp-mode-rec" type="button" class="btn ${mode === "recovery" ? "btn--primary" : ""}" ${dis}>${escapeHtml(t("profile.export_mode_recovery"))}</button>
              <button id="prof-exp-mode-pass" type="button" class="btn ${mode === "passphrase" ? "btn--primary" : ""}" ${dis}>${escapeHtml(t("profile.export_mode_passphrase"))}</button>
            </div>
            ${
              mode === "passphrase"
                ? `<div class="form-row"><input id="prof-exp-passphrase" class="input" type="password" maxlength="256" placeholder="${escapeHtml(t("profile.export_passphrase_ph"))}" value="${escapeHtml(passphraseVal)}" ${dis} /></div>`
                : ""
            }
            ${
              needsPin
                ? `<div class="form-row"><input id="prof-exp-pin" class="input pin" type="password" inputmode="numeric" maxlength="6" placeholder="${escapeHtml(t("profile.export_pin_ph"))}" value="${escapeHtml(pinVal)}" ${dis} /></div>`
                : ""
            }
            ${
              isHistoryV1Enabled()
                ? `<label class="kb-tel-toggle"><input id="prof-exp-include-history" type="checkbox" ${includeHistory ? "checked" : ""} ${dis} /><span>${escapeHtml(t("history.export_include"))}</span></label>`
                : ""
            }
            ${modalError ? `<div class="banner danger">${escapeHtml(modalError)}</div>` : ""}
            <div class="form-row">
              <button id="prof-exp-submit-btn" type="button" class="btn btn--primary" ${dis}>
                ${busy ? `<span class="satz-spinner" aria-hidden="true"></span>` : ""}
                <span>${escapeHtml(busy ? t("profile.exporting_short") : t("profile.export_start_btn"))}</span>
              </button>
              <button id="prof-exp-cancel-btn" type="button" class="btn btn--ghost btn--s end" ${dis}>${escapeHtml(t("common.cancel"))}</button>
            </div>
          </div>
        </div>
      `;

      overlay.querySelector("#prof-exp-close-btn")?.addEventListener("click", () => {
        if (!busy) cleanup({ cancelled: true });
      });
      overlay.querySelector("#prof-exp-include-history")?.addEventListener("change", (ev) => {
        includeHistory = (ev.target as HTMLInputElement).checked;
      });
      overlay.querySelector("#prof-exp-cancel-btn")?.addEventListener("click", () => {
        if (!busy) cleanup({ cancelled: true });
      });
      overlay.querySelector("#prof-exp-mode-rec")?.addEventListener("click", () => {
        if (busy) return;
        mode = "recovery";
        modalError = "";
        renderDialog();
      });
      overlay.querySelector("#prof-exp-mode-pass")?.addEventListener("click", () => {
        if (busy) return;
        mode = "passphrase";
        modalError = "";
        renderDialog();
      });
      const syncInputs = () => {
        const pEl = overlay.querySelector("#prof-exp-passphrase") as HTMLInputElement | null;
        if (pEl) passphraseVal = pEl.value;
        const pinEl = overlay.querySelector("#prof-exp-pin") as HTMLInputElement | null;
        if (pinEl) pinVal = pinEl.value.trim();
        const histEl = overlay.querySelector("#prof-exp-include-history") as HTMLInputElement | null;
        if (histEl) includeHistory = histEl.checked;
      };
      overlay.querySelector("#prof-exp-submit-btn")?.addEventListener("click", async () => {
        if (busy) return;
        syncInputs();
        if (mode === "passphrase" && passphraseVal.trim().length < 12) {
          modalError = t("profile.export_passphrase_min");
          renderDialog();
          return;
        }
        if (needsPin && !/^\d{6}$/.test(pinVal)) {
          modalError = t("profile.export_pin_required");
          renderDialog();
          return;
        }
        busy = true;
        modalError = "";
        renderDialog();
        const res = await sidecarExportProfile(profileId, {
          ...(pinVal ? { pin: pinVal } : {}),
          ...(isHistoryV1Enabled() ? { includeHistory } : {}),
          ...(mode === "passphrase"
            ? { passphrase: passphraseVal.trim() }
            : { useRecoveryCode: true }),
        });
        busy = false;
        if (!res.ok || !res.bundle_b64) {
          if (res.reauth_required) {
            needsPin = true;
          }
          modalError = res.error || t("main.profile_err_export");
          renderDialog();
          return;
        }
        state.passwordsReauthUntilMs = Date.now() + 60000;
        const filename = res.filename || `${profileId}.satzprofile`;
        const bytes = decodeBase64ToBytes(res.bundle_b64);
        const ready = {
          bundleB64: res.bundle_b64,
          filename,
          profileName: res.profile_name || profileId,
          bytes,
        };
        if (res.recovery_code) {
          recoveryCode = res.recovery_code;
          pendingExport = ready;
          renderDialog();
          return;
        }
        cleanup({ cancelled: false, ...ready });
      });
    };

    document.body.appendChild(overlay);
    renderDialog();
  });
}

async function handleExportProfile(profileId: string, pin?: string): Promise<void> {
  if (state.profileExportBusyId || state.profileUnlocking) return;
  state.profileExportBusyId = profileId;
  renderViewportRegion();
  try {
    const prep = await openProfileExportDialog(profileId, pin);
    if (prep.cancelled) {
      return;
    }
    const saveOutcome = await saveExportedFileToDisk({
      filename: prep.filename,
      filterName: "Satz Profile Backup",
      extension: "satzprofile",
      mimeType: "application/octet-stream",
      contentB64: prep.bundleB64,
      bytes: prep.bytes,
    });

    if (saveOutcome.status === "cancelled") {
      const cancelMsg = t("main.profile_export_cancelled");
      state.profileStatusMessage = cancelMsg;
      showAppToast(cancelMsg, "info");
      return;
    }
    if (saveOutcome.status === "error") {
      const errMsg = `${t("common.error_prefix")} ${saveOutcome.error}`;
      state.profileStatusMessage = errMsg;
      showAppToast(errMsg, "danger");
      return;
    }

    const okMsg = saveOutcome.path
      ? t("main.profile_exported_path", {
          name: prep.profileName,
          path: saveOutcome.path,
        })
      : t("main.profile_exported", {
          name: prep.profileName,
          filename: saveOutcome.filename,
        });
    state.profileStatusMessage = okMsg;
    showAppToast(okMsg, "info", 4500);
  } finally {
    state.profileExportBusyId = null;
    renderViewportRegion();
  }
}

// v0.23 device unlock: refresh Touch ID / Windows Hello availability + per-profile enrollment for rendering.
async function refreshDeviceAuthStatus(): Promise<void> {
  // Prune deleted profiles only when the profile list is actually loaded: an early call (sidecar not ready yet)
  // must not wipe every enrollment and hide Touch ID / Windows Hello on the startup lock.
  const profiles = state.knowledge?.profile?.profiles;
  const ids = (profiles ?? []).map((p) => p.id);
  try {
    if (await refreshDeviceAuth(ids, { prune: Array.isArray(profiles) })) renderAllRegions();
    maybeAutoOfferDeviceUnlock();
  } catch {
    /* status is best-effort; buttons stay hidden on failure */
  }
}

// Offer Touch ID / Windows Hello by default (once per lock) when an unlock surface is shown; PIN stays the fallback.
let deviceAutoOfferedFor = "";
let lastManualLockAt = 0;

function preferredDeviceUnlockProfileId(): string {
  const profiles = state.knowledge.profile?.profiles ?? [];
  return profiles.find((p) => deviceUnlockReady(p.id))?.id ?? "";
}

function maybeAutoOfferDeviceUnlock(): void {
  if (isAppLocked()) return;
  const prof = state.knowledge.profile;
  if (!prof || prof.unlocked) {
    deviceAutoOfferedFor = "";
    return;
  }
  if (state.profileUnlocking || !deviceAuthAvailable()) return;
  if (Date.now() - lastManualLockAt < 4000) return; // never pop a prompt right after the user locked on purpose
  if (typeof document !== "undefined" && document.visibilityState !== "visible") return;
  const pid = preferredDeviceUnlockProfileId();
  if (!pid || deviceAutoOfferedFor === pid) return;
  deviceAutoOfferedFor = pid;
  void performProfileUnlockOrCreate({ mode: "keychain", profileId: pid, closeModalOnSuccess: true }).then((res) => {
    if (res.ok) showAppToast(state.profileStatusMessage);
  });
}

// Bumped on every local profile auth change so in-flight polls can detect that their snapshot is stale.
let profileAuthGeneration = 0;

async function syncAfterProfileAuthChange(unlocked: boolean): Promise<void> {
  profileAuthGeneration += 1;
  // v0.41: history caches belong to one profile; reload per-profile history settings.
  void syncHistoryAfterProfileChange(unlocked);
  // v0.42: per-profile onboarding record (checklist, whatsnew); cleared while locked or in a guest session.
  if (isOnboardingV2Enabled()) {
    void loadProfileOnboardingState().then(() => {
      if (!state.activeDetail && !state.showKnowledgeView && !state.showBrainView) renderViewportRegion();
    });
  }
  const activeProfileId = unlocked ? (state.knowledge.profile?.active_profile?.id ?? null) : null;
  void apiSetNotificationsActiveProfile(activeProfileId).then(async () => {
    // Locking or unlocking starts a fresh session: everything received so far counts as seen,
    // so the bell shows only notifications that arrive from now on.
    state.notifUnreadCount = await apiMarkNotificationsRead({ all: true });
    void bootstrapNotificationsState();
  });
  if (unlocked) deviceAutoOfferedFor = "";
  void refreshDeviceAuthStatus();
  state.digestRevision = null;
  state.digestItems = [];
  state.digestSections = null;
  state.digestNextCursor = null;
  state.digestLoadingMore = false;
  state.digestHiddenIds = {};
  state.digestDoneIds = {};
  state.feedLearning = false;
  state.feedMenuOpenId = null;
  state.feedWhyOpenId = null;
  startupSyncKey = "";
  state.mailMessageShowOriginal = {};
  state.newsStoryShowOriginal = {};
  state.tabTranslationState = {};
  state.contentTranslationStatusMsg = "";
  state.mailMessageDetails = {};
  state.mailMessageHtml = {};
  if (!unlocked) {
    void apiAudioStopCapture();
    state.audioRecording = null;
    state.audioVoiceTarget = null;
    state.audioMicRms = 0;
    state.audioSystemRms = 0;
    state.recPopoverOpen = false;
    state.notesTotalCount = 0;
    state.notesList = [];
    state.notesCounts = { all: 0, meeting: 0, thought: 0, manual: 0, pinned: 0 };
    state.notesSelectedId = null;
    state.notesActiveDetail = null;
    state.notesSearchQuery = "";
    state.notesSaveStatus = "";
    state.notesDeleteConfirmId = null;
    resetComposeOutboxTrackers();
    stopTaskPolling();
    state.inlineChatDrafts = {};
    state.mailComposeDrafts = {};
    state.mailComposeModalDraft = null;
    state.mailComposeModalOpen = false;
    state.pendingSettingsCardIds = {};
    state.pendingTaskIds = {};
    state.messageUiCards = {};
    state.messageCloudDisclosures = {};
    state.messageSearchRewrites = {};
    state.messageProposals = {};
    state.drivesStatus = null;
    state.drivesItems = [];
    state.drivesCreateTargets = [];
    state.drivesNavStack = [];
    state.drivesFolderKey = "";
    state.drivesParentKey = null;
    state.drivesBreadcrumbs = [{ key: "", name: "Drives" }];
    state.newsFollowedStories = [];
    state.newsPendingTopicKeys = {};
    state.newsPendingFeedKeys = {};
    state.newsPendingTrustDomains = {};
    state.newsPerspectivesDetail = null;
    state.newsPerspectivesStream = null;
    state.googleOAuthSessionId = null;
    state.googleOAuthMessage = "";
    state.pendingPasswords = [];
    state.pendingPasswordChoiceById = {};
    state.tabLoginMatches = {};
    state.loginChooserOpen = false;
    state.loginChooserTabId = null;
    clearPasswordManagerSensitiveState();
    renderPasswordBarRegion();
    const [kb, mCfg, pol] = await Promise.all([
      sidecarFetchKnowledge(),
      sidecarGetModelConfig(),
      sidecarFetchRoutingPolicy(),
      refreshContentTranslationConfig(false),
      refreshMailState(),
      refreshLists(),
      refreshDigest(null),
    ]);
    if (kb) state.knowledge = kb;
    if (mCfg) {
    syncConfiguredChatModel(mCfg, false);
    ensureHfDownloadPolling();
  }
    if (pol && pol.ok) state.routingPolicy = pol;
    state.providerRegistry = null;
    state.googleOAuthStatus = null;
    state.providerCredOpenId = "";
    state.providerInferredDraft = {};
    renderRailRegion();
    return;
  }

  if (state.postUnlockLoading && !liveUnlockRun()) {
    initPostUnlockHydrationSteps(
      state.knowledge.profile?.active_profile?.name ??
        state.knowledge.profile?.active_profile_id ??
        ""
    );
  }

  // v0.45: the mail indexing poll feeds the Mail row (real `done/total` counts) until that row settles, also in the
  // shell chip after hand-off.
  const pollRun = liveUnlockRun();
  // v0.45: these tasks feed only the run that started them. After a re-lock (run aborted) a late reply from an old
  // task must never write into the next unlock's rows (stale "Indexing" details).
  const step: typeof updateUnlockStep = (...args) => {
    if (liveUnlockRun() === pollRun) updateUnlockStep(...args);
  };
  let liveMailPollId: number | null = null;
  const stopMailPoll = () => {
    if (liveMailPollId !== null) window.clearInterval(liveMailPollId);
    liveMailPollId = null;
  };
  if (pollRun) {
    liveMailPollId = window.setInterval(async () => {
      const mailRow = state.unlockSteps.find((x) => x.id === "mail");
      if (liveUnlockRun() !== pollRun || !mailRow || isUnlockStepSettled(mailRow)) {
        stopMailPoll();
        return;
      }
      try {
        const st = await sidecarGetMailStatus();
        if (liveUnlockRun() !== pollRun || !st.unlocked) return;
        if ((st.processing_total ?? 0) > (st.processing_done ?? 0)) {
          const done = String(st.processing_done ?? 0);
          const total = String(st.processing_total ?? 0);
          step(
            "mail",
            "running",
            t("profile.detail_mail_indexing", { done, total }),
            t("profile.status_indexing_mail", { done, total }),
            { countDetail: true }
          );
        }
      } catch {
        // Ignore transient status poll errors
      }
    }, 550);
  }

  try {
    const mailTask = (async () => {
      step(
        "mail",
        "running",
        t("profile.detail_mail_accounts"),
        t("profile.status_loading_mail")
      );
      try {
        await refreshMailState((detail, headline) =>
          step("mail", "running", detail, headline)
        );
        step("mail", "done", t("profile.detail_ready"));
      } catch (err) {
        step("mail", "error");
        throw err;
      } finally {
        stopMailPoll();
      }
    })();

    const newsTask = (async () => {
      step(
        "news",
        "running",
        t("profile.detail_news_fetch"),
        t("profile.status_loading_news")
      );
      try {
        await refreshNewsState(state.newsActiveLane || "stories", (detail, headline) =>
          step("news", "running", detail, headline)
        );
        step("news", "done", t("profile.detail_ready"));
      } catch (err) {
        step("news", "error");
        throw err;
      }
    })();

    const drivesTask = (async () => {
      step(
        "drives",
        "running",
        t("profile.detail_drives_sync"),
        t("profile.status_loading_drives")
      );
      try {
        await refreshDrivesState(false);
        step("drives", "done", t("profile.detail_ready"));
      } catch (err) {
        step("drives", "error");
        throw err;
      }
    })();

    // Required Brain row. A failure (the knowledge store did not answer) keeps the panel with Try again, no shake;
    // Try again re-runs only this task, then the hand-off rule continues as usual.
    const runBrainCore = async () => {
      step(
        "brain",
        "running",
        t("profile.detail_hydrating_brain"),
        t("profile.status_hydrating_brain")
      );
      const res = await Promise.all([
        sidecarFetchKnowledge(),
        sidecarGetModelConfig(),
        sidecarFetchHealth(),
        refreshContentTranslationConfig(true),
        refreshLists(),
        sidecarFetchRoutingPolicy().catch(() => null),
        sidecarGetProviders().catch(() => null),
      ]);
      // No panel to offer Try again (background hydration): keep the pre-v0.45 tolerance of a missing reply.
      if (!res[0] && unlockProgressPrefixes().length > 0) throw new Error("brain_unavailable");
      return res;
    };
    const brainCoreTask = (async () => {
      for (;;) {
        try {
          const res = await runBrainCore();
          // Done once `store done` also arrived (the caller marks the server phase done on an accepted PIN).
          if (pollRun && liveUnlockRun() === pollRun) {
            pollRun.brainCoreDone = true;
            maybeFinishBrainRow();
          }
          return res;
        } catch (err) {
          if (!pollRun || liveUnlockRun() !== pollRun) throw err;
          step("brain", "error");
          const retry = await showUnlockRetry();
          if (!retry || liveUnlockRun() !== pollRun) throw err;
          step("brain", "running", t("profile.detail_hydrating_brain"), t("profile.status_hydrating_brain"), {
            reopen: true,
          });
        }
      }
    })();

    // v0.45: For you leaves the critical path; it is a hidden optional row (chip after hand-off).
    const digestTask = (async () => {
      step(
        "digest",
        "running",
        t("profile.detail_digest_build"),
        t("profile.status_building_digest")
      );
      try {
        await refreshDigest(null);
        step("digest", "done", t("profile.detail_ready"));
      } catch {
        step("digest", "error");
      }
    })();
    void digestTask;

    const heavyHydratePromise = Promise.allSettled([mailTask, newsTask, drivesTask]);
    const [coreRes, acctsRes, gStatus] = await Promise.all([
      brainCoreTask,
      sidecarGetMailAccounts(),
      sidecarFetchGoogleOAuthStatus().catch(() => null),
    ]);
    // Hand-off rule replaces the 4.5 s cap: required rows done, then optional rows settled or the grace window.
    if (liveUnlockRun()) await waitForUnlockHandoff();

    const [kb, mCfg, healthRes, , , pol, provReg] = coreRes;
    if (kb) state.knowledge = kb;
    if (mCfg) syncConfiguredChatModel(mCfg, true);
    if (gStatus !== undefined) state.googleOAuthStatus = gStatus;
    if (pol && pol.ok) state.routingPolicy = pol;
    if (provReg !== undefined) {
      state.providerRegistry = provReg;
      state.providerCredOpenId = "";
      state.providerInferredDraft = {};
    }
    if (healthRes.online) {
      state.sidecar = healthRes;
      if (healthRes.mail?.counts) state.mailCounts = healthRes.mail.counts;
      if (healthRes.drives && !state.drivesStatus) state.drivesStatus = healthRes.drives;
      if (healthRes.notes) {
        state.notesTotalCount = Number(healthRes.notes.total_notes ?? 0);
      }
    }
    if (isPasswordsV2Enabled()) {
      void refreshPendingPasswords();
      void refreshPasswordsManagerState();
    }
    if (acctsRes.unlocked && state.mailAccounts.length === 0) {
      state.mailAccounts = acctsRes.accounts ?? [];
      if (acctsRes.presets?.length) state.mailPresets = acctsRes.presets;
      const totalAcctUnread = state.mailAccounts.reduce(
        (acc, a) => acc + (a.inbox_unread ?? 0),
        0
      );
      if (totalAcctUnread > 0 && state.mailCounts.inbox_unread === 0) {
        state.mailCounts = { ...state.mailCounts, inbox_unread: totalAcctUnread };
      }
    }
    const syncKey = `unlocked:${state.knowledge.profile?.active_profile?.id ?? "default"}`;
    triggerStartupSyncIfNeeded(syncKey);

    // The lock cleared the notes list; if Notes is the open view, reload it now instead of waiting
    // for the user to navigate away and back.
    if (state.activeDetail?.conversation.origin === "notes" && !state.lock.locked) {
      await refreshNotesWorkspace(true);
      renderViewportRegion();
    }

    void heavyHydratePromise.then(() => {
      renderRailRegion();
      renderStatusLine();
      if (!state.activeDetail && !state.showKnowledgeView && !state.showBrainView) {
        renderViewportRegion();
      }
    });
  } catch (err) {
    stopMailPoll();
    throw err;
  }
}

let i18nBootSynced = false;
let i18nAutoSyncKey = "";

function renderRegionsPreservingOverrideInput(): void {
  const activeEl = document.activeElement as HTMLElement | null;
  if (activeEl?.closest("#kb-app-language-slot .kb-app-lang-editor")) {
    renderRailRegion();
    renderTabStripRegion();
    renderStatusLine();
    return;
  }
  renderAllRegions();
}

function getCatalogManifestRecord(): Record<
  string,
  { text: string; one?: string; hint?: string }
> {
  const rec: Record<string, { text: string; one?: string; hint?: string }> = {};
  for (const item of exportCatalogManifest()) {
    rec[item.key] = {
      text: item.text,
      ...(item.one !== undefined ? { one: item.one } : {}),
      ...(item.hint !== undefined ? { hint: item.hint } : {}),
    };
  }
  return rec;
}

async function handleTranslateUiLanguage(
  rawLang: string,
  force = false,
  silent = false,
  cardCtx?: { msgId: string; cardId: string }
): Promise<void> {
  if (state.i18nTranslating) return;
  const manifest = getCatalogManifestRecord();
  const totalManifestKeys = Object.keys(manifest).length;
  state.i18nTranslating = true;
  state.i18nTranslatingLang = rawLang.trim();
  state.i18nTranslateCompleted = 0;
  state.i18nTranslateTotal = force ? totalManifestKeys : 0;
  if (!silent) {
    state.i18nStatusMsg = "";
  }
  renderRegionsPreservingOverrideInput();

  let streamLang = rawLang.trim();
  let streamLabel = streamLang;
  let streamDir: "ltr" | "rtl" = "ltr";
  let lastRenderAt = 0;

  try {
    await sidecarTranslateI18nStream(
      {
        lang: streamLang,
        catalog: manifest,
        only_missing: !force,
        force,
        activate: true,
      },
      {
        onStart: (ev) => {
          streamLang = ev.lang || streamLang;
          state.i18nTranslatingLang = streamLang;
          streamLabel = ev.label || streamLang;
          streamDir = ev.dir === "rtl" ? "rtl" : "ltr";
          state.i18nTranslateTotal = force
            ? totalManifestKeys
            : Math.max(1, (ev.missing || 0) + (ev.stale || 0));
          switchActiveLocale(streamLang, streamLabel, streamDir);
          void sidecarGetI18nBundle(streamLang).then((b) => {
            if (b?.ok) {
              setActiveLocaleBundle(
                streamLang,
                b.label || streamLabel,
                b.dir === "rtl" ? "rtl" : "ltr",
                b.entries ?? {}
              );
              renderRegionsPreservingOverrideInput();
            }
          });
        },
        onBatch: (ev) => {
          mergeActiveLocaleEntries(
            streamLang,
            streamLabel,
            streamDir,
            ev.entries ?? {},
            true
          );
          state.i18nTranslateCompleted = ev.completed;
          state.i18nTranslateTotal = Math.max(ev.total || state.i18nTranslateTotal, 1);
          const now = Date.now();
          if (now - lastRenderAt > 250 || ev.batch === ev.total_batches) {
            lastRenderAt = now;
            renderRegionsPreservingOverrideInput();
          }
        },
        onDone: async (ev) => {
          state.i18nTranslating = false;
          if (ev.lang && ev.lang !== "en") {
            setActiveLocaleBundle(
              ev.lang,
              ev.label || streamLabel,
              ev.dir === "rtl" ? "rtl" : "ltr",
              ev.entries ?? {}
            );
          } else {
            switchActiveLocale("en");
          }
          const refreshedStatus = await sidecarGetI18nStatus(ev.lang);
          if (refreshedStatus) state.i18nStatus = refreshedStatus;
          if (ev.error) {
            state.i18nStatusMsg = `${t("common.error_prefix")} ${ev.error}`;
          } else if (ev.cancelled) {
            if (!silent) {
              state.i18nStatusMsg = t("i18n.status_cancelled", {
                done: ev.translated_now,
              });
            }
          } else if (!silent) {
            state.i18nStatusMsg = t("i18n.status_translated_done", {
              count: ev.translated_now,
              label: ev.label,
              model: ev.model,
            });
          }
          if (cardCtx) {
            if (ev.ok && !ev.cancelled && !ev.error) {
              updateSettingsCardState(cardCtx.msgId, cardCtx.cardId, (c) => ({
                ...c,
                resolved: true,
                error: undefined,
                resolution_note: t("i18n.card_done", {
                  label: ev.label,
                  count: Object.keys(ev.entries ?? {}).length,
                }),
                resolution_note_key: "i18n.card_done",
                resolution_note_vars: {
                  label: ev.label,
                  count: Object.keys(ev.entries ?? {}).length,
                },
              }));
            } else if (ev.error) {
              updateSettingsCardState(cardCtx.msgId, cardCtx.cardId, (c) => ({
                ...c,
                error: ev.error,
              }));
            } else if (ev.cancelled) {
              updateSettingsCardState(cardCtx.msgId, cardCtx.cardId, (c) => ({
                ...c,
                error: undefined,
                subtitle: t("i18n.status_cancelled", { done: ev.translated_now }),
              }));
            }
          }
          renderAllRegions();
          if (!silent || ev.error) {
            showAppToast(state.i18nStatusMsg, ev.error ? "danger" : "info");
          }
        },
        onError: (err) => {
          state.i18nTranslating = false;
          state.i18nTranslatingLang = "";
          state.i18nStatusMsg = `${t("common.error_prefix")} ${err}`;
          if (cardCtx) {
            updateSettingsCardState(cardCtx.msgId, cardCtx.cardId, (c) => ({
              ...c,
              error: err,
            }));
          }
          renderAllRegions();
          showAppToast(state.i18nStatusMsg, "danger");
        },
      }
    );
  } catch (err) {
    state.i18nTranslating = false;
    state.i18nTranslatingLang = "";
    if (!silent) {
      state.i18nStatusMsg = `${t("common.error_prefix")} ${String(err)}`;
    }
    if (cardCtx) {
      updateSettingsCardState(cardCtx.msgId, cardCtx.cardId, (c) => ({
        ...c,
        error: String(err),
      }));
    }
    renderAllRegions();
    if (!silent) {
      showAppToast(state.i18nStatusMsg, "danger");
    }
  } finally {
    state.i18nTranslating = false;
    state.i18nTranslatingLang = "";
  }
}

async function handleSelectUiLanguage(
  rawLang: string,
  cardCtx?: { msgId: string; cardId: string }
): Promise<void> {
  const manifest = getCatalogManifestRecord();
  const res = await sidecarSwitchI18nLanguage({
    lang: rawLang,
    catalog: manifest,
    sync_missing: false,
  });
  if (!res.ok) {
    state.i18nStatusMsg = `${t("common.error_prefix")} ${res.error ?? "failed"}`;
    renderAllRegions();
    showAppToast(state.i18nStatusMsg, "danger");
    return;
  }
  state.i18nStatus = res;
  if (res.active_locale === "en") {
    switchActiveLocale("en");
  } else {
    const bundle = await sidecarGetI18nBundle(res.active_locale);
    setActiveLocaleBundle(
      res.active_locale,
      res.active_label || res.active_locale,
      res.active_dir === "rtl" ? "rtl" : "ltr",
      bundle?.entries ?? {}
    );
  }
  state.i18nStatusMsg = t("i18n.status_switched", { label: res.active_label });
  if (cardCtx) {
    updateSettingsCardState(cardCtx.msgId, cardCtx.cardId, (c) => ({
      ...c,
      resolved: true,
      resolution_note: t("i18n.status_switched", { label: res.active_label }),
    }));
  }
  renderAllRegions();
  showAppToast(state.i18nStatusMsg);

  const missingOrStale =
    (res.target?.missing ?? 0) + (res.target?.stale ?? 0);
  if (res.active_locale !== "en" && missingOrStale > 0 && !state.i18nTranslating) {
    const syncKey = `${res.active_locale}:${res.default_model}:${res.target.missing}:${res.target.stale}`;
    i18nAutoSyncKey = syncKey;
    void handleTranslateUiLanguage(res.active_locale, false, true);
  }
}

async function syncAppI18nState(
  triggerBackgroundIfNeeded = true,
  syncLocaleFromServer = false
): Promise<void> {
  const st = await sidecarGetI18nStatus();
  if (!st || !st.ok) return;
  state.i18nStatus = st;
  const serverLocale = st.active_locale || "en";
  if (serverLocale !== "en") {
    const bundle = await sidecarGetI18nBundle(serverLocale);
    setActiveLocaleBundle(
      serverLocale,
      st.active_label || serverLocale,
      st.active_dir === "rtl" ? "rtl" : "ltr",
      bundle?.entries ?? {}
    );
    renderRegionsPreservingOverrideInput();
    if (
      triggerBackgroundIfNeeded &&
      !state.i18nTranslating &&
      !st.job?.running &&
      (st.target.missing > 0 || st.target.stale > 0)
    ) {
      const syncKey = `${serverLocale}:${st.default_model}:${st.target.missing}:${st.target.stale}`;
      if (i18nAutoSyncKey !== syncKey) {
        i18nAutoSyncKey = syncKey;
        void handleTranslateUiLanguage(serverLocale, false, true);
      }
    }
  } else if (syncLocaleFromServer && getUiLocale() !== "en") {
    switchActiveLocale("en");
    renderRegionsPreservingOverrideInput();
  }
}

let googleOAuthPollTimer: number | null = null;
let drivesOAuthPollTimer: number | null = null;
let drivesRefreshSeq = 0;
let taskPollTimer: number | null = null;
let taskPollConvId = "";

async function refreshDrivesState(
  renderAfter = false,
  opts?: { showLoading?: boolean; renderImmediately?: boolean }
): Promise<void> {
  const showLoading = opts?.showLoading ?? renderAfter;
  const renderImmediately = opts?.renderImmediately ?? showLoading;
  const seq = ++drivesRefreshSeq;
  if (showLoading) {
    state.drivesLoading = true;
    if (
      renderImmediately &&
      state.activeDetail?.conversation.origin === "drives" &&
      state.activeTabId.startsWith("drives-lane:")
    ) {
      renderViewportRegion();
    }
  }
  try {
    const [statusRes, listRes, createTargets] = await Promise.all([
      sidecarFetchDrivesStatus(),
      sidecarFetchDrivesList({
        folder_key: state.drivesFolderKey,
        provider: state.drivesProviderFilter,
        file_type: state.drivesFileTypeFilter,
        owner: state.drivesOwnerFilter,
        query: state.drivesSearchQuery,
      }),
      sidecarFetchDriveCreateTargets(),
    ]);
    if (seq !== drivesRefreshSeq) {
      return;
    }
    if (statusRes) {
      state.drivesStatus = statusRes;
    }
    if (listRes && listRes.ok) {
      state.drivesFolderKey = listRes.folder_key;
      state.drivesParentKey = listRes.parent_key;
      state.drivesBreadcrumbs = listRes.breadcrumbs;
      state.drivesItems = listRes.items;
      state.drivesFacets = listRes.facets;
      state.drivesScope = listRes.scope;
    }
    state.drivesCreateTargets = createTargets;
  } finally {
    if (seq === drivesRefreshSeq) {
      state.drivesLoading = false;
      if (renderAfter) {
        renderAllRegions();
      }
    }
  }
}

function stepDrivesBack(): void {
  const prev = state.drivesNavStack.pop();
  if (!prev) return;
  state.drivesFolderKey = prev.folderKey;
  state.drivesProviderFilter = prev.provider;
  state.drivesFileTypeFilter = prev.fileType;
  state.drivesOwnerFilter = prev.owner;
  state.drivesSearchQuery = prev.query;
  void refreshDrivesState(true);
}

function stepDrivesUp(): void {
  if (state.drivesParentKey === null || state.drivesFolderKey === "") return;
  pushDrivesNavHistory();
  state.drivesFolderKey = state.drivesParentKey;
  state.drivesSearchQuery = "";
  void refreshDrivesState(true);
}

async function handleStartDrivesOAuthFlow(
  provider: "gdrive" | "onedrive",
  payload: {
    client_secret_json?: string;
    client_id?: string;
    tenant_id?: string;
    login_hint?: string;
  }
): Promise<void> {
  if (drivesOAuthPollTimer !== null) {
    window.clearInterval(drivesOAuthPollTimer);
    drivesOAuthPollTimer = null;
  }
  state.drivesStatusMessage = t("main.oauth_preparing_session");
  renderViewportRegion();

  const res =
    provider === "gdrive"
      ? await sidecarConnectGoogleDrive({
          client_secret_json: payload.client_secret_json,
          login_hint: payload.login_hint,
          hd: "hellofresh.com",
        })
      : await sidecarStartOneDriveConnect({
          client_id: payload.client_id,
          tenant_id: payload.tenant_id,
          login_hint: payload.login_hint,
        });

  if (!res.ok || !res.auth_url || !res.session_id) {
    state.drivesStatusMessage = `${t("common.error_prefix")} ${res.error ?? t("main.oauth_err_start")}`;
    renderViewportRegion();
    return;
  }

  const sessionId = res.session_id;
  const authUrl = res.auth_url;
  const tabTitle =
    provider === "gdrive" ? "Google Drive Sign-In" : "OneDrive Sign-In";

  const drivesConv =
    state.conversations.find((c) => c.origin === "drives") ??
    (await apiEnsureDrivesConversation());
  const authTab = await apiOpenTab(drivesConv.id, authUrl, tabTitle);
  markTabOpening(authTab.id);
  state.activeDetail = await apiGetConversation(drivesConv.id);
  state.activeTabId = authTab.id;
  state.compareMode = false;
  syncDefaultAgentRailForActiveView();
  state.drivesStatusMessage = t("main.oauth_complete_tab", {
    uri: res.redirect_uri ?? "loopback",
  });
  renderAllRegions();

  const startedAt = Date.now();
  drivesOAuthPollTimer = window.setInterval(() => {
    void (async () => {
      if (Date.now() - startedAt > 300_000) {
        if (drivesOAuthPollTimer !== null) {
          window.clearInterval(drivesOAuthPollTimer);
          drivesOAuthPollTimer = null;
        }
        state.drivesStatusMessage = t("main.oauth_timeout");
        renderAllRegions();
        showAppToast(state.drivesStatusMessage, "danger");
        return;
      }
      const st =
        provider === "gdrive"
          ? await sidecarFetchDrivesStatus(sessionId, "")
          : await sidecarFetchDrivesStatus("", sessionId);
      if (!st) return;
      state.drivesStatus = st;
      const sess = provider === "gdrive" ? st.google.session : st.onedrive.session;
      if (!sess || sess.status === "pending") return;

      if (drivesOAuthPollTimer !== null) {
        window.clearInterval(drivesOAuthPollTimer);
        drivesOAuthPollTimer = null;
      }

      if (sess.status === "authorized") {
        state.drivesStatusMessage = "";
        state.drivesAccountsOpen = false;
        try {
          await apiCloseTab(authTab.id);
        } catch {
          // Ignore if user already closed callback tab
        }
        if (state.activeDetail?.conversation.id === drivesConv.id) {
          state.activeDetail = await apiGetConversation(drivesConv.id);
          state.activeTabId = "drives-lane:files";
        }
        await sidecarSyncDrives({
          providers: [provider],
          blocking: true,
        });
        await refreshDrivesState(false);
        await refreshLists();
        renderAllRegions();
        showAppToast(
          t("main.oauth_drives_connected_toast", {
            provider: provider === "gdrive" ? "Google Drive" : "OneDrive",
          })
        );
      } else {
        state.drivesStatusMessage = `${t("common.error_prefix")} ${sess.error || "Authorization failed."}`;
        renderAllRegions();
        showAppToast(state.drivesStatusMessage, "danger");
      }
    })();
  }, 1100);
}

async function handleStartGoogleOAuthInBrowserTab(payload?: {
  client_id?: string;
  client_secret?: string;
  client_secret_json?: string;
  scopes?: string[] | string;
  connect_gmail?: boolean;
  connect_drive?: boolean;
  connect_contacts?: boolean;
  redirect_port?: number;
  existing_session_id?: string;
  existing_auth_url?: string;
}): Promise<void> {
  if (googleOAuthPollTimer !== null) {
    window.clearInterval(googleOAuthPollTimer);
    googleOAuthPollTimer = null;
  }

  let sessionId = payload?.existing_session_id ?? "";
  let authUrl = payload?.existing_auth_url ?? "";
  let redirectUri = "";

  if (!sessionId || !authUrl) {
    state.googleOAuthMessage = t("main.oauth_preparing_session");
    state.mailStatusMessage = t("main.oauth_preparing_tab");
    renderViewportRegion();

    const res = await sidecarStartGoogleOAuthLogin(payload ?? {});
    if (!res.ok || !res.auth_url || !res.session_id) {
      const errTxt = `${t("common.error_prefix")} ${res.error ?? t("main.oauth_err_start")}`;
      state.googleOAuthMessage = errTxt;
      state.mailStatusMessage = errTxt;
      renderViewportRegion();
      showAppToast(errTxt, "danger");
      return;
    }
    sessionId = res.session_id;
    authUrl = res.auth_url;
    redirectUri = res.redirect_uri ?? "loopback";
  }

  state.googleOAuthSessionId = sessionId;
  state.googleOAuthMessage = t("main.oauth_complete_tab", { uri: redirectUri || "loopback" });
  state.mailStatusMessage = t("main.oauth_opened_mail");

  // Open Google consent URL in a real live Satz Browser tab (stay inside Settings if opened from Settings Chat)
  let openedAuthConvId = "";
  let openedAuthTabId = "";
  const oauthOrigin = state.activeDetail?.conversation.origin;
  if (state.activeDetail && (oauthOrigin === "settings" || oauthOrigin === "news_settings")) {
    const cid = state.activeDetail.conversation.id;
    const tab = await apiOpenTab(cid, authUrl, t("main.oauth_google_signin_tab"));
    markTabOpening(tab.id);
    openedAuthConvId = cid;
    openedAuthTabId = tab.id;
    state.activeDetail = await apiGetConversation(cid);
    state.activeTabId = tab.id;
    state.compareMode = false;
    renderAllRegions();
  } else {
    await startDirectBrowsing(authUrl, t("main.oauth_google_signin_tab"));
  }

  const startedAt = Date.now();
  googleOAuthPollTimer = window.setInterval(() => {
    void (async () => {
      if (Date.now() - startedAt > 300_000) {
        if (googleOAuthPollTimer !== null) {
          window.clearInterval(googleOAuthPollTimer);
          googleOAuthPollTimer = null;
        }
        state.googleOAuthMessage = t("main.oauth_timeout");
        renderAllRegions();
        showAppToast(state.googleOAuthMessage, "danger");
        return;
      }
      const st = await sidecarFetchGoogleOAuthStatus(sessionId);
      if (!st) return;
      state.googleOAuthStatus = st;
      const sess = st.session;
      if (!sess || sess.status === "pending") return;

      if (googleOAuthPollTimer !== null) {
        window.clearInterval(googleOAuthPollTimer);
        googleOAuthPollTimer = null;
      }
      if (sess.status === "authorized") {
        state.googleOAuthMessage = t("main.oauth_signed_in", {
          email: sess.email,
          gmail: sess.gmail_connected ? t("main.oauth_gmail_suffix") : "",
        });
        state.mailStatusMessage = sess.gmail_connected
          ? t("main.oauth_gmail_connected_syncing", { email: sess.email })
          : t("main.oauth_google_signed_in_short", { email: sess.email });
        if (openedAuthTabId) {
          try {
            await apiCloseTab(openedAuthTabId);
          } catch {
            // Ignore if user already closed callback tab
          }
          if (state.activeDetail?.conversation.id === openedAuthConvId) {
            state.activeDetail = await apiGetConversation(openedAuthConvId);
            if (state.activeTabId === openedAuthTabId) {
              state.activeTabId = "chat";
            }
          }
        }
        const kb = await sidecarFetchKnowledge();
        if (kb) state.knowledge = kb;
        await refreshMailState();
        await refreshLists();
        renderAllRegions();
        showAppToast(state.googleOAuthMessage, "info");
      } else {
        state.googleOAuthMessage = `${t("common.error_prefix")} ${sess.error || t("main.oauth_auth_failed")}`;
        state.mailStatusMessage = state.googleOAuthMessage;
        renderAllRegions();
        showAppToast(state.googleOAuthMessage, "danger");
      }
    })();
  }, 1200);
}

async function handleOpenDigestUrl(
  url: string,
  title?: string,
  convId?: string,
  meta?: { kind?: string; domain?: string; id?: string }
): Promise<void> {
  void sidecarSendDigestFeedback({
    action: "open",
    item_id: meta?.id || convId || url,
    kind: meta?.kind || "",
    domain: meta?.domain || extractDomain(url),
    url,
    title: (title || "").trim(),
  });
  if (url.startsWith("satzmail://message/")) {
    const mid = url.replace("satzmail://message/", "").split("/")[0].trim();
    if (mid) {
      await openEmailMessageTab(mid, (title || "").trim() || "mail");
    }
    return;
  }
  if (url.startsWith("satzmail://thread/")) {
    const mailConv =
      state.conversations.find((c) => c.origin === "mail") ??
      (await apiEnsureMailConversation());
    await selectConversation(mailConv.id);
    return;
  }
  if (url.startsWith("satznote://")) {
    const nid = url.replace("satznote://", "").split("/")[0].trim();
    await openNotesWorkspace(nid || undefined);
    return;
  }
  if (url.startsWith("satznews://")) {
    await openNewsHome("stories");
    return;
  }
  if (url.startsWith("satzbrain://entity/")) {
    const slug = url.replace("satzbrain://entity/", "").split("/")[0].trim();
    state.highlightedBrainSlug = slug || null;
    state.showBrainView = true;
    state.showKnowledgeView = false;
    const kb = await sidecarFetchKnowledge();
    if (kb) state.knowledge = kb;
    renderAllRegions();
    return;
  }
  if (url.startsWith("satzwatch://")) {
    if (convId) {
      await selectConversation(convId);
    }
    return;
  }
  await startDirectBrowsing(url);
}

function resetToNewConversation(clearInput = false): void {
  stopTaskPolling();
  state.activeDetail = null;
  state.showKnowledgeView = false;
  state.showBrainView = false;
  state.compareMode = false;
  state.commandBarOpen = false;
  state.webSearchEnabled = true;
  if (clearInput) {
    state.commandBarInput = "";
  }
  syncConfiguredChatModel(null, true);
  renderAllRegions();
  void refreshDigest();
  if (clearInput) {
    window.requestAnimationFrame(() => {
      const startInput = document.getElementById("start-main-input") as HTMLInputElement | null;
      startInput?.focus();
    });
  }
}

const AUTO_UPDATE_CHECK_INTERVAL_MS = 4 * 60 * 60 * 1000;
const AUTO_UPDATE_ONLINE_COOLDOWN_MS = 15 * 60 * 1000;
let autoUpdateIntervalId: number | null = null;

function syncLocalAppPrefsToSidecar(): void {
  void sidecarUpdateAppPreferences({
    auto_check_updates: getAutoUpdateCheckPref(),
    auto_download_updates: getAutoUpdateDownloadPref(),
    ui_theme: getUiThemePref(),
    ui_layout: getUiLayoutPref(),
  });
}

function isSettingsSurfaceVisible(): boolean {
  return (
    state.showKnowledgeView ||
    state.activeTabId === "settings-manual" ||
    state.activeTabId === "passwords-lane" ||
    state.activeTabId === "news-settings-manual" ||
    state.activeDetail?.conversation.origin === "settings"
  );
}

function refreshUpdateUiSurface(progressOnly = false): void {
  if (progressOnly) {
    if (!isSettingsSurfaceVisible()) return;
    const statusText = state.appUpdateStatus.error || state.appUpdateStatus.message;
    const pctWidth = `${Math.max(0, Math.min(100, state.appUpdateStatus.progressPct))}%`;
    const statusEl = document.getElementById("kb-app-update-status-text");
    const fillEl = document.getElementById("kb-app-update-progress-fill") as HTMLElement | null;
    if (statusEl && fillEl) {
      statusEl.textContent = statusText;
      fillEl.style.width = pctWidth;
      return;
    }
    if (state.activeDetail?.conversation.origin === "settings") {
      const chatCardStatusEls = document.querySelectorAll("[data-sc-update-status]");
      const chatCardFillEls = document.querySelectorAll("[data-sc-update-progress]");
      if (chatCardFillEls.length > 0) {
        chatCardStatusEls.forEach((el) => {
          el.textContent = statusText;
        });
        chatCardFillEls.forEach((el) => {
          (el as HTMLElement).style.width = pctWidth;
        });
        return;
      }
    }
  }
  renderRailRegion();
  if (isSettingsSurfaceVisible()) {
    renderViewportRegion();
  }
}

function applySettingsCardSideEffects(cards: import("./types").SettingsUiCard[]): void {
  for (const c of cards) {
    const d = (c.data ?? {}) as Record<string, unknown>;
    if (c.kind === "app_updates_card") {
      let prefChanged = false;
      if (Boolean(d.apply_prefs)) {
        if (typeof d.auto_check_updates === "boolean") {
          setAutoUpdateCheckPref(d.auto_check_updates);
          prefChanged = true;
        }
        if (typeof d.auto_download_updates === "boolean") {
          setAutoUpdateDownloadPref(d.auto_download_updates);
          prefChanged = true;
        }
      }
      if (prefChanged) {
        syncLocalAppPrefsToSidecar();
        showAppToast(t("settings.saved_toast"));
      }
      const reqAction = String(d.requested_action || "status");
      if (reqAction === "check") {
        void runAppUpdateCheck(false);
      } else if (reqAction === "install") {
        if (state.appUpdateStatus.downloadedVersion || state.appUpdateStatus.availableVersion) {
          void runAppUpdateInstall();
        } else {
          void runAppUpdateCheck(false);
        }
      } else if (
        prefChanged &&
        getAutoUpdateCheckPref() &&
        getAutoUpdateDownloadPref() &&
        state.appUpdateStatus.availableVersion &&
        !state.appUpdateStatus.downloadedVersion &&
        !state.appUpdateStatus.downloading
      ) {
        void runBackgroundAppUpdateDownload(true);
      }
      refreshUpdateUiSurface(false);
    } else if (c.kind === "appearance_card") {
      const themeChanged = Boolean(d.apply_theme) && (d.theme === "system" || d.theme === "light" || d.theme === "dark");
      const layoutChanged = Boolean(d.apply_layout) && (d.layout === "floating" || d.layout === "flush");
      if (themeChanged) setUiThemePref(d.theme as UiThemePref);
      if (layoutChanged) setUiLayoutPref(d.layout as UiLayoutPref);
      if (themeChanged || layoutChanged) {
        syncLocalAppPrefsToSidecar();
        renderRailRegion();
        scheduleWebviewLayoutSync();
        renderStatusLine();
        showAppToast(t("settings.saved_toast"));
      }
    } else if (c.kind === "telemetry_feedback_card") {
      if (Boolean(d.open_feedback)) {
        const fbKind = (String(d.feedback_kind || "bug") as "bug" | "feature" | "support");
        const fbSubj = String(d.feedback_subject || "").trim() || undefined;
        openFeedbackDialog({ kind: fbKind, subject: fbSubj, includeTelemetry: fbKind === "bug" });
      }
    } else if (c.kind === "device_unlock_card") {
      // Refresh live Touch ID / Windows Hello status so the card shows the real state (on, off or unavailable).
      const duPid = String(d.profile_id ?? "").trim();
      void refreshDeviceAuth(duPid ? [duPid] : [], { prune: false })
        .then((changed) => {
          if (changed) renderAllRegions();
        })
        .catch(() => {
          /* best-effort: the card falls back to the cached status */
        });
    } else if (c.kind === "settings_status_card" && Boolean(d.apply_models)) {
      state.userOverrodeModelInSession = false;
      void loadSettingsPanelData(true).then(() => {
        renderRailRegion();
        renderViewportRegion();
        renderStatusLine();
      });
    } else if (c.kind === "settings_status_card" && Boolean(d.open_passwords_lane)) {
      const targetMode = String(d.mode || "view");
      if (
        targetMode === "view" ||
        targetMode === "add" ||
        targetMode === "import" ||
        targetMode === "export" ||
        targetMode === "never_save"
      ) {
        state.passwordsMode = targetMode;
      }
      if (typeof d.query === "string") {
        state.passwordsQuery = d.query;
      }
      void openSettingsConversation(isPasswordsV2Enabled() ? "passwords-lane" : "settings-manual");
    }
  }
}

async function runBackgroundAppUpdateDownload(silent = true): Promise<void> {
  const targetVer = state.appUpdateStatus.availableVersion;
  if (
    !targetVer ||
    !getAutoUpdateDownloadPref() ||
    state.appUpdateStatus.downloading ||
    state.appUpdateStatus.installing ||
    state.appUpdateStatus.downloadedVersion === targetVer
  ) {
    return;
  }

  state.appUpdateStatus.downloading = true;
  state.appUpdateStatus.progressPct = 0;
  state.appUpdateStatus.error = "";
  state.appUpdateStatus.message = t("settings.app_downloading_bg_progress", {
    version: targetVer,
    pct: 0,
  });
  refreshUpdateUiSurface(false);

  let lastReportedPct = -1;
  const res = await downloadPendingAppUpdate((pct) => {
    if (!state.appUpdateStatus.downloading) return;
    state.appUpdateStatus.progressPct = pct;
    state.appUpdateStatus.message = t("settings.app_downloading_bg_progress", {
      version: targetVer,
      pct,
    });
    if (pct === 0 || pct === 100 || Math.abs(pct - lastReportedPct) >= 2) {
      lastReportedPct = pct;
      refreshUpdateUiSurface(true);
    }
  });

  state.appUpdateStatus.downloading = false;
  if (res.ok) {
    const ver = res.version || targetVer;
    state.appUpdateStatus.downloadedVersion = ver;
    state.appUpdateStatus.progressPct = 100;
    state.appUpdateStatus.message = t("settings.app_update_ready", { version: ver });
    recordClientTelemetry("updater", "download", {
      ok: true,
      metrics: { version: ver, silent },
    });
    showAppToast(t("settings.app_update_ready_toast", { version: ver }));
    emitUpdateReadyNotification(ver);
  } else {
    state.appUpdateStatus.downloadedVersion = null;
    if (!silent) {
      state.appUpdateStatus.error = t("settings.app_update_err", {
        error: res.error ?? "failed",
      });
      state.appUpdateStatus.message = "";
      showAppToast(state.appUpdateStatus.error, "danger");
    } else {
      state.appUpdateStatus.error = "";
      state.appUpdateStatus.message = t("settings.app_update_available", {
        version: targetVer,
      });
    }
    recordClientTelemetry("updater", "download", {
      ok: false,
      errorCode: res.error ?? "failed",
      metrics: { target: targetVer, silent },
    });
  }
  refreshUpdateUiSurface(false);
}

async function runAppUpdateCheck(silent = false): Promise<void> {
  if (state.appUpdateStatus.checking || state.appUpdateStatus.installing) return;
  if (silent && state.appUpdateStatus.downloading) return;
  state.appUpdateStatus.checking = true;
  state.appUpdateStatus.error = "";
  state.appUpdateStatus.lastCheckedAt = Date.now();
  if (!silent) {
    state.appUpdateStatus.message = t("settings.app_checking_update");
    refreshUpdateUiSurface(false);
  }
  const res = await checkForAppUpdate();
  state.appUpdateStatus.checking = false;
  state.appUpdateStatus.currentVersion = res.currentVersion;
  state.appUpdateStatus.availableVersion = res.availableVersion;
  state.appUpdateStatus.downloadedVersion = res.downloadedVersion;
  state.appUpdateStatus.notes = res.notes;

  if (res.error) {
    state.appUpdateStatus.error = silent ? "" : t("settings.app_update_err", { error: res.error });
    state.appUpdateStatus.message = res.downloadedVersion
      ? t("settings.app_update_ready", { version: res.downloadedVersion })
      : "";
    recordClientTelemetry("updater", "check", {
      ok: false,
      errorCode: res.error,
      metrics: { version: res.currentVersion, silent },
    });
  } else if (res.availableVersion) {
    if (res.downloadedVersion === res.availableVersion) {
      state.appUpdateStatus.message = t("settings.app_update_ready", {
        version: res.availableVersion,
      });
      emitUpdateReadyNotification(res.availableVersion);
      if (!silent) {
        showAppToast(t("settings.app_update_ready_toast", { version: res.availableVersion }));
      }
    } else {
      state.appUpdateStatus.message = t("settings.app_update_available", {
        version: res.availableVersion,
      });
      recordClientTelemetry("updater", "check", {
        ok: true,
        metrics: { version: res.currentVersion, available: res.availableVersion },
      });
      if (getAutoUpdateDownloadPref()) {
        refreshUpdateUiSurface(false);
        void runBackgroundAppUpdateDownload(silent);
        return;
      }
      showAppToast(state.appUpdateStatus.message);
    }
  } else {
    state.appUpdateStatus.downloadedVersion = null;
    state.appUpdateStatus.message = silent
      ? ""
      : t("settings.app_up_to_date", { version: res.currentVersion });
  }
  if (!silent || res.availableVersion) {
    refreshUpdateUiSurface(false);
  }
}

async function runAppUpdateInstall(): Promise<void> {
  if (state.appUpdateStatus.installing) return;
  const targetVer = state.appUpdateStatus.downloadedVersion || state.appUpdateStatus.availableVersion || "";
  const alreadyReady =
    Boolean(state.appUpdateStatus.downloadedVersion) &&
    state.appUpdateStatus.downloadedVersion === targetVer;
  state.appUpdateStatus.installing = true;
  state.appUpdateStatus.error = "";
  state.appUpdateStatus.progressPct = alreadyReady
    ? 100
    : state.appUpdateStatus.downloading
      ? state.appUpdateStatus.progressPct
      : 0;
  state.appUpdateStatus.message = alreadyReady
    ? t("settings.app_installing_update")
    : t("settings.app_updating_progress", { pct: state.appUpdateStatus.progressPct });
  refreshUpdateUiSurface(false);
  recordClientTelemetry("updater", "install_start", {
    metrics: { target: targetVer, predownloaded: alreadyReady },
  });

  const res = await downloadAndInstallAppUpdate((pct) => {
    state.appUpdateStatus.progressPct = pct;
    state.appUpdateStatus.message =
      pct >= 100 ? t("settings.app_installing_update") : t("settings.app_updating_progress", { pct });
    refreshUpdateUiSurface(true);
  });
  if (!res.ok) {
    state.appUpdateStatus.installing = false;
    state.appUpdateStatus.downloading = false;
    state.appUpdateStatus.downloadedVersion = null;
    state.appUpdateStatus.error = t("settings.app_update_err", {
      error: res.error ?? "failed",
    });
    state.appUpdateStatus.message = "";
    recordClientTelemetry("updater", "install_error", {
      ok: false,
      errorCode: res.error ?? "failed",
    });
    showAppToast(state.appUpdateStatus.error, "danger");
    refreshUpdateUiSurface(false);
  }
}

function startAutoUpdateScheduler(): void {
  window.setTimeout(() => {
    if (getAutoUpdateCheckPref()) {
      void runAppUpdateCheck(true);
    }
  }, 5000);

  if (autoUpdateIntervalId !== null) {
    window.clearInterval(autoUpdateIntervalId);
  }
  autoUpdateIntervalId = window.setInterval(() => {
    if (getAutoUpdateCheckPref() && !state.appUpdateStatus.downloadedVersion) {
      void runAppUpdateCheck(true);
    }
  }, AUTO_UPDATE_CHECK_INTERVAL_MS);

  window.addEventListener("online", () => {
    if (!getAutoUpdateCheckPref() || state.appUpdateStatus.availableVersion) return;
    const last = state.appUpdateStatus.lastCheckedAt ?? 0;
    if (Date.now() - last >= AUTO_UPDATE_ONLINE_COOLDOWN_MS) {
      void runAppUpdateCheck(true);
    }
  });
}

function applyLockSettingsToMonitor(cfg: ProfileAutolockConfig): void {
  state.lockSettings = {
    autolock_minutes: Number(cfg.autolock_minutes ?? 30),
    backstop_minutes: cfg.backstop_minutes,
    lock_on_sleep: cfg.lock_on_sleep !== false,
    keep_unlocked_media: cfg.keep_unlocked_media !== false,
  };
  void apiLockMonitorConfigSet({
    enabled: isLockScreenEnabled(),
    autolock_minutes: state.lockSettings.autolock_minutes,
    lock_on_sleep: state.lockSettings.lock_on_sleep,
    keep_unlocked_media: state.lockSettings.keep_unlocked_media,
  });
}

async function handleUserUpdateLockSettings(
  patch: Partial<Pick<ProfileAutolockConfig, "autolock_minutes" | "lock_on_sleep" | "keep_unlocked_media">>
): Promise<void> {
  const res = await sidecarUpdateAutolockSettings(patch);
  if (!res.ok) {
    showAppToast(`${t("common.error_prefix")} ${res.error ?? "failed"}`, "danger");
    return;
  }
  applyLockSettingsToMonitor({
    autolock_minutes: Number(res.autolock_minutes ?? state.lockSettings.autolock_minutes),
    backstop_minutes: res.backstop_minutes,
    lock_on_sleep: res.lock_on_sleep ?? state.lockSettings.lock_on_sleep,
    keep_unlocked_media: res.keep_unlocked_media ?? state.lockSettings.keep_unlocked_media,
  });
  renderAllRegions();
  showAppToast(t("settings.lock_saved_toast"));
}

async function handleUserUpdatePersonalization(
  patch: Partial<
    Pick<
      ProfilePersonalizationSettings,
      | "learn_from_activity"
      | "share_interest_summary_cloud"
      | "search_personalization"
      | "mail_notes_summary_mode"
    >
  >
): Promise<void> {
  state.personalizationBusy = true;
  try {
    const res = await sidecarUpdatePersonalizationSettings(patch);
    if (!res.ok) {
      showAppToast(`${t("common.error_prefix")} ${res.error ?? "failed"}`, "danger");
      return;
    }
    state.personalizationSettings = {
      learn_from_activity: res.learn_from_activity !== false,
      pause_learning: Boolean(res.pause_learning),
      share_interest_summary_cloud: res.share_interest_summary_cloud !== false,
      search_personalization: res.search_personalization !== false,
      mail_notes_summary_mode:
        res.mail_notes_summary_mode === "local_only" ? "local_only" : "selected_model",
      interest_count: Number(res.interest_count ?? state.personalizationSettings.interest_count),
      profile_age_days: Number(res.profile_age_days ?? state.personalizationSettings.profile_age_days),
    };
    state.knowledge = {
      ...state.knowledge,
      pause_learning: state.personalizationSettings.pause_learning,
    };
    showAppToast(t("settings.pers_saved_toast"));
  } finally {
    state.personalizationBusy = false;
    renderAllRegions();
  }
}

async function handleUserResetLearnedInterests(): Promise<void> {
  state.personalizationBusy = true;
  try {
    const res = await sidecarResetLearnedInterests();
    if (!res.ok) {
      showAppToast(`${t("common.error_prefix")} ${res.error ?? "failed"}`, "danger");
      return;
    }
    state.personalizationResetConfirmOpen = false;
    state.personalizationSettings = {
      ...state.personalizationSettings,
      interest_count: 0,
    };
    state.digestRevision = null;
    void refreshDigest(null);
    showAppToast(t("settings.pers_reset_toast"));
  } finally {
    state.personalizationBusy = false;
    renderAllRegions();
  }
}

function clearSensitiveClientStateBeforeLock(): void {
  state.revealedPasswords = {};
  state.profileImportDraft = null;
  clearPasswordManagerSensitiveState();
}

function dismissLockWarningBar(): void {
  if (state.lock.warningUntil === null) return;
  state.lock.warningUntil = null;
  renderLockSoonBar();
  scheduleWebviewLayoutSync();
  void apiLockMonitorStayUnlocked();
}

async function lockProfileFromUserAction(): Promise<void> {
  lastManualLockAt = Date.now();
  state.lock.warningUntil = null;
  if (isLockScreenEnabled()) {
    if (await apiLockApp("manual")) {
      return;
    }
    await flushBeforeLock(3000);
    clearSensitiveClientStateBeforeLock();
    enterLockedState("manual");
    await sidecarLockProfile("manual");
    return;
  }
  clearSensitiveClientStateBeforeLock();
  await sidecarLockProfile("manual");
  state.profileStatusMessage = t("main.profile_locked");
  await syncAfterProfileAuthChange(false);
  renderAllRegions();
}

async function initApp(): Promise<void> {
  applyUiPreferences();
  mountShellSkeleton();
  registerProfilePhotoHost({
    onProfilesChanged: () => {
      renderAllRegions();
    },
    onNotice: (text, tone) => {
      showAppToast(text, tone === "danger" ? "danger" : "info", 6000);
    },
  });
  registerLockHooks({
    onRenderAllRegions: renderAllRegions,
    onRenderNotifBanners: renderNotifBanners,
    onRenderNotifFeed: () => renderNotifFeed(),
    onRenderProfilePromptOrOnboarding: renderProfilePromptOrOnboarding,
    onStopTaskPolling: stopTaskPolling,
    onSyncAfterProfileAuthChange: syncAfterProfileAuthChange,
    onRestoreConversation: async (convId: string) => {
      try {
        state.activeDetail = await apiGetConversation(convId);
      } catch {
        // Keep current activeDetail if conversation is unavailable
      }
    },
    onRefreshNotesWorkspace: async () => {
      await refreshNotesWorkspace(true);
    },
    onResetToHomeOnDifferentProfile: () => {
      stopTaskPolling();
      state.activeDetail = null;
      state.activeTabId = "chat";
      state.compareMode = false;
      state.compareTabIds = [];
      state.showKnowledgeView = false;
      state.showBrainView = false;
      state.inlineChatDrafts = {};
      state.mailComposeDrafts = {};
      state.mailComposeModalDraft = null;
      state.mailComposeModalOpen = false;
      state.notesSelectedId = null;
      state.notesActiveDetail = null;
      state.notesSaveStatus = "";
      state.commandBarOpen = false;
      syncConfiguredChatModel(null, true);
    },
    onUnlockSubmit: async (opts) =>
      await performProfileUnlockOrCreate({
        mode: opts.mode,
        profileId: opts.profileId,
        pin: opts.pin,
        closeModalOnSuccess: true,
      }),
    onScheduleWebviewLayoutSync: scheduleWebviewLayoutSync,
    onStayUnlocked: dismissLockWarningBar,
    onLockNow: () => {
      void lockProfileFromUserAction();
    },
    onStartupGuest: () => {
      void startGuestSession();
    },
    onStartupCreateProfile: () => {
      startOnboardingFromStartupLock("create");
    },
    onStartupImportProfile: () => {
      startOnboardingFromStartupLock("upload");
    },
  });
  initClientTelemetryListeners(() => {
    renderStatusLine();
  });
  setErrorLogReportHandler((seed) => {
    openFeedbackDialog({
      kind: "bug",
      subject: seed,
      includeTelemetry: true,
    });
  });

  void getInstalledAppVersion().then((ver) => {
    state.appUpdateStatus.currentVersion = ver;
  });
  startAutoUpdateScheduler();
  window.setTimeout(() => void refreshDeviceAuthStatus(), 1500);

  void fontsReady().then(async () => {
    await document.fonts.ready;
    if (!document.fonts.check("700 16px Besley")) {
      state.uiErrors.push({
        ts: Math.floor(Date.now() / 1000),
        scope: "fonts",
        message: "Bundled Besley 700 font unavailable; using fallback display font.",
      });
      renderStatusLine();
    }
  });

  registerHistoryViewActions({
    onOpenUrl: (url, title, newTab) => {
      const cur = state.activeDetail?.conversation;
      if (newTab && cur && cur.origin !== "settings" && cur.origin !== "news_settings" && cur.origin !== "mail") {
        void handleOpenUrlAsTab(url, title || extractDomain(url), false, "suggestion");
      } else {
        void startDirectBrowsing(url, title || undefined, "suggestion");
      }
    },
    onRerunQuery: (query, route) => {
      void executeHistorySuggestRoute({
        kind: "history_query",
        label: query,
        destination: "",
        privacy: t("privacy.local_only"),
        leaves_machine: false,
        query,
        history_route: route,
      });
    },
    onReopenClosed: (item) => {
      void (async () => {
        if (typeof item.id === "number") {
          await sidecarHistoryDelete("closed", [item.id]);
        }
        await reopenClosedTabItem({ url: item.url || "", title: item.title, conversation_id: item.conversation_id });
      })();
    },
    onOpenSettings: () => {
      state.settingsAccordionOpen.history = true;
      void openSettingsConversation("settings-manual");
    },
    onWebviewSync: () => scheduleWebviewLayoutSync(),
    onToast: (msg) => showAppToast(msg, "info"),
  });

  bindKeyboardShortcuts({
    onOpenHome: () => {
      resetToNewConversation(false);
    },
    onNewConversation: () => {
      resetToNewConversation(true);
    },
    onFilterConversations: () => {
      if (
        isNotesV2Enabled() &&
        state.activeDetail?.conversation.origin === "notes" &&
        !state.commandBarOpen
      ) {
        let notesSearch = document.getElementById("nv2-cmd-input") as HTMLInputElement | null;
        if (notesSearch && !notesSearch.offsetParent && state.notesPhonePane !== "library") {
          state.notesPhonePane = "library";
          renderViewportRegion();
          notesSearch = document.getElementById("nv2-cmd-input") as HTMLInputElement | null;
        }
        if (notesSearch && document.activeElement !== notesSearch) {
          notesSearch.focus();
          notesSearch.select();
          return;
        }
      }
      handleToggleCommandBar();
    },
    onNewTab: () => {
      void handleCreateNewTab();
    },
    onReopenClosedTab: () => {
      if (!isHistoryV1Enabled()) {
        // Pre-v0.41 behaviour: Mod+Shift+T opened a new tab.
        void handleCreateNewTab();
        return;
      }
      void handleReopenClosedTab();
    },
    onOpenHistory: () => {
      if (!isHistoryV1Enabled()) return false;
      if (isHistoryViewOpen()) closeHistoryView();
      else openHistoryView();
      return true;
    },
    onCloseTab: () => {
      void handleCloseOrArchiveShortcut(false);
    },
    onArchiveConversation: () => {
      void handleCloseOrArchiveShortcut(true);
    },
    onSelectTabByNumber: (num: number) => {
      if (!state.activeDetail) return;
      if (num === 1) {
        state.compareMode = false;
        state.activeTabId = "chat";
        syncDefaultAgentRailForActiveView();
        renderWorkspaceRegions();
        return;
      }
      const openTabs = state.activeDetail.tabs.filter((t) => t.is_open);
      const target = openTabs[num - 2];
      if (target) {
        state.compareMode = false;
        state.activeTabId = target.id;
        syncDefaultAgentRailForActiveView();
        renderWorkspaceRegions();
      }
    },
    onFocusAddressBar: () => {
      const input = document.querySelector(
        ".address-input"
      ) as HTMLInputElement | null;
      input?.focus();
      input?.select();
    },
    onFillLogin: () => {
      void handleFillShortcutForActiveTab();
    },
    onToggleAgentRail: () => {
      toggleAgentRail();
    },
    onToggleCompare: () => {
      handleToggleCompareMode();
    },
    onBookmarkCurrentPage: () => {
      void handleBookmarkCurrentPage();
    },
    onToggleBrain: () => {
      void handleToggleBrainView();
    },
    onFindInPage: () => openFindBar(),
    onFindStep: (direction) => findStep(direction),
    onToggleVoicePrompt: () => {
      const target: "chat" | "command_start" | "command_overlay" = state.commandBarOpen
        ? "command_overlay"
        : !state.activeDetail && !state.showKnowledgeView && !state.showBrainView
          ? "command_start"
          : "chat";
      if (target === "chat" && state.activeDetail && state.activeTabId !== "chat") {
        state.activeTabId = "chat";
        state.compareMode = false;
        renderWorkspaceRegions();
      }
      void toggleVoicePromptDictation(target, getAudioUiCallbacks());
    },
    onLockApp: () => {
      if (isLockScreenEnabled() && !isAppLocked()) {
        void lockProfileFromUserAction();
      }
    },
    onNewNote: () => {
      void createNewNoteFromShortcut();
    },
    onEscape: () => {
      if (cancelProfilePhotoCropDialog()) {
        return;
      }
      if (state.addressSuggestOpen) {
        closeAddressSuggest({ revertInline: true });
        return;
      }
      if (handleHistoryEscape()) {
        return;
      }
      if (state.whisperPromptModalOpen) {
        closeWhisperSetupModal(getAudioUiCallbacks());
        return;
      }
      if (state.recPopoverOpen) {
        state.recPopoverOpen = false;
        renderTopBarRegion();
        scheduleWebviewLayoutSync();
        return;
      }
      if (state.loginChooserOpen) {
        state.loginChooserOpen = false;
        state.loginChooserTabId = null;
        renderTopBarRegion();
        scheduleWebviewLayoutSync();
        return;
      }
      if (isFindBarOpen() && document.activeElement?.closest?.("#satz-find-bar")) {
        closeFindBar();
        return;
      }
      if (state.chatImagePreview) {
        state.chatImagePreview = null;
        renderChatImagePreviewOverlay();
        return;
      }
      if (state.feedbackModalOpen) {
        closeFeedbackModal();
        renderFeedbackModalRegion();
        renderRailRegion();
        return;
      }
      if (state.profilePromptOpen) {
        if (isOnboardingV2Enabled() && isOnboardingV2FlowOpen()) {
          onboardingV2HandleEscape();
          scheduleWebviewLayoutSync();
          return;
        }
        if (state.onboardingStep === "models") {
          finishOnboardingModelSetup();
        } else if (isGuestSession() && state.onboardingStep === "welcome") {
          // A guest who opened Create from the session keeps the session (and its chats) on Escape.
          state.onboardingStep = null;
          state.profilePromptOpen = false;
          state.profilePromptDismissed = true;
          renderProfilePromptOrOnboarding();
          scheduleWebviewLayoutSync();
        } else if (
          isLockScreenEnabled() &&
          (state.knowledge.profile?.profiles.length ?? 0) > 0 &&
          !state.knowledge.profile?.unlocked
        ) {
          state.onboardingStep = null;
          state.profilePromptOpen = false;
          state.profileImportDraft = null;
          enterLockedState("startup");
        } else if (state.onboardingStep === "welcome") {
          enterOnboardingDemoMode();
        } else {
          state.profilePromptOpen = false;
          state.profilePromptDismissed = true;
          renderProfilePromptOrOnboarding();
          scheduleWebviewLayoutSync();
        }
        return;
      }
      if (state.onboardingTourStep !== null) {
        setOnboardingTourStep(null);
        return;
      }
      if (state.mailComposeModalOpen) {
        state.mailComposeModalOpen = false;
        renderComposeModalRegion();
        scheduleWebviewLayoutSync();
        return;
      }
      if (state.commandModelMenuOpen !== null) {
        const prevMenu = state.commandModelMenuOpen;
        state.commandModelMenuOpen = null;
        if (prevMenu === "overlay" && state.commandBarOpen) {
          renderCommandBarOverlay(getStartScreenActions());
        } else if (prevMenu === "start" && document.getElementById("start-command-bar-box")) {
          renderViewportRegion();
        }
        return;
      }
      if (state.commandBarOpen) {
        state.commandBarOpen = false;
        state.commandModelMenuOpen = null;
        renderCommandBarOverlay(getStartScreenActions());
        return;
      }
      if (
        state.openMenuConvId !== null ||
        state.openMenuBookmarkId !== null ||
        state.openCodesPopoverTabId !== null ||
        state.siteNotifMenuOpenTabId !== null ||
        state.renamingConvId !== null ||
        state.renamingBookmarkId !== null
      ) {
        state.openMenuConvId = null;
        state.openMenuBookmarkId = null;
        state.openCodesPopoverTabId = null;
        state.siteNotifMenuOpenTabId = null;
        state.renamingConvId = null;
        state.renamingBookmarkId = null;
        renderAllRegions();
        scheduleWebviewLayoutSync();
        return;
      }
      if (state.telemetryOpen || state.profileMenuOpen) {
        const hadTelemetry = state.telemetryOpen;
        state.telemetryOpen = false;
        state.profileMenuOpen = false;
        renderRailRegion();
        if (hadTelemetry) scheduleWebviewLayoutSync();
        return;
      }
      if (state.notifFeedMenuOpen) {
        state.notifFeedMenuOpen = false;
        renderRailRegion();
        return;
      }
      if (state.notifFeedOpen) {
        closeNotifFeed();
        return;
      }
      if (state.composerModelMenuOpen) {
        state.composerModelMenuOpen = false;
        refreshChatContextIfVisible();
        return;
      }
      if (state.drivesCreateMenuOpen) {
        state.drivesCreateMenuOpen = false;
        if (state.activeTabId.startsWith("drives-lane:")) {
          renderViewportRegion();
        }
        return;
      }
      if (state.newsStoryMenuId !== null) {
        state.newsStoryMenuId = null;
        if (state.activeTabId.startsWith("news-lane:")) {
          renderViewportRegion();
        }
        return;
      }
      if (state.openMsgMoreId !== null) {
        state.openMsgMoreId = null;
        document.querySelectorAll(".more-wrap .menu.is-open").forEach((m) => m.classList.remove("is-open"));
        document.querySelectorAll("[data-toggle-msg-more]").forEach((b) => b.setAttribute("aria-expanded", "false"));
        return;
      }
      if (state.showErrorLog) {
        state.showErrorLog = false;
        renderStatusLine();
        scheduleWebviewLayoutSync();
        return;
      }
      if (state.showBrainView) {
        state.showBrainView = false;
        state.highlightedBrainSlug = null;
        renderAllRegions();
        return;
      }
      if (state.showKnowledgeView) {
        state.showKnowledgeView = false;
        renderAllRegions();
        return;
      }
      if (state.compareMode) {
        state.compareMode = false;
        renderWorkspaceRegions();
        return;
      }
      const activeConvId = state.activeDetail?.conversation.id ?? "";
      if (activeConvId && isConvStreaming(activeConvId)) {
        const ae = document.activeElement as HTMLElement | null;
        const inComposerOrChat =
          !ae ||
          ae === document.body ||
          Boolean(ae.closest("#chat-composer-box, #region-chat, #region-agent"));
        if (inComposerOrChat) {
          stopStreamingTurn(activeConvId);
        }
      }
    },
  });

  window.addEventListener("click", (e: MouseEvent) => {
    const target = e.target as HTMLElement | null;
    if (!target) return;
    let changed = false;
    let railChanged = false;
    if (
      (state.openMenuConvId !== null || state.openMenuBookmarkId !== null) &&
      !target.closest(".row-menu-pop") &&
      !target.closest("[data-menu-conv-id]") &&
      !target.closest("[data-menu-bookmark-id]")
    ) {
      state.openMenuConvId = null;
      state.openMenuBookmarkId = null;
      railChanged = true;
    }
    if (
      state.telemetryOpen &&
      !target.closest("#telemetry-popover") &&
      !target.closest("#rail-telemetry-btn") &&
      !target.closest("#region-error-log-overlay")
    ) {
      state.telemetryOpen = false;
      railChanged = true;
      scheduleWebviewLayoutSync();
    }
    if (
      state.profileMenuOpen &&
      !target.closest("#rail-profile-menu") &&
      !target.closest("#rail-profile-btn")
    ) {
      state.profileMenuOpen = false;
      railChanged = true;
    }
    if (
      state.notifFeedOpen &&
      !target.closest("#notif-feed-popover") &&
      !target.closest("#rail-notifications-btn") &&
      !target.closest("#notif-banners-more-btn")
    ) {
      closeNotifFeed();
    }
    if (
      state.showErrorLog &&
      !target.closest("#region-error-log-overlay") &&
      !target.closest("#status-error-log-btn")
    ) {
      state.showErrorLog = false;
      renderStatusLine();
      scheduleWebviewLayoutSync();
    }
    if (
      state.openCodesPopoverTabId !== null &&
      !target.closest("[data-codes-pill-tab]") &&
      !target.closest("[data-copy-promo-code]")
    ) {
      state.openCodesPopoverTabId = null;
      changed = true;
    }
    if (
      state.siteNotifMenuOpenTabId !== null &&
      !target.closest(".notif-site-anchor") &&
      !target.closest("#top-notif-quiet-chip")
    ) {
      state.siteNotifMenuOpenTabId = null;
      renderTopBarRegion();
      scheduleWebviewLayoutSync();
    }
    if (
      state.recPopoverOpen &&
      !target.closest(".rec-anchor")
    ) {
      state.recPopoverOpen = false;
      renderTopBarRegion();
      scheduleWebviewLayoutSync();
    }
    if (
      state.loginChooserOpen &&
      !target.closest(".pw-chooser-anchor")
    ) {
      state.loginChooserOpen = false;
      state.loginChooserTabId = null;
      renderTopBarRegion();
      scheduleWebviewLayoutSync();
    }
    if (
      state.composerModelMenuOpen &&
      !target.closest(".model-chip-anchor")
    ) {
      state.composerModelMenuOpen = false;
      refreshChatContextIfVisible();
    }
    if (
      state.drivesCreateMenuOpen &&
      !target.closest(".drives-create-anchor")
    ) {
      state.drivesCreateMenuOpen = false;
      if (state.activeTabId.startsWith("drives-lane:")) {
        renderViewportRegion();
      }
    }
    if (
      state.newsStoryMenuId !== null &&
      !target.closest(".story-more-anchor")
    ) {
      state.newsStoryMenuId = null;
      if (state.activeTabId.startsWith("news-lane:")) {
        renderViewportRegion();
      }
    }
    if (
      state.openMsgMoreId !== null &&
      !target.closest(".more-wrap")
    ) {
      state.openMsgMoreId = null;
      document.querySelectorAll(".more-wrap .menu.is-open").forEach((m) => m.classList.remove("is-open"));
      document.querySelectorAll("[data-toggle-msg-more]").forEach((b) => b.setAttribute("aria-expanded", "false"));
    }
    if (
      state.commandModelMenuOpen !== null &&
      !target.closest(".model-chip-anchor")
    ) {
      const prevMenu = state.commandModelMenuOpen;
      state.commandModelMenuOpen = null;
      if (prevMenu === "overlay" && state.commandBarOpen) {
        renderCommandBarOverlay(getStartScreenActions());
      } else if (prevMenu === "start" && document.getElementById("start-command-bar-box")) {
        renderViewportRegion();
      }
    }
    if (changed) {
      renderAllRegions();
    } else if (railChanged) {
      renderRailRegion();
    }
  });

  window.addEventListener("keydown", (e: KeyboardEvent) => {
    if (
      state.activeDetail?.conversation.origin === "drives" &&
      state.activeTabId === "drives-lane:files" &&
      e.altKey &&
      !e.ctrlKey &&
      !e.metaKey
    ) {
      if (e.key === "ArrowLeft") {
        e.preventDefault();
        stepDrivesBack();
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        stepDrivesUp();
      }
    }
  });

  window.matchMedia?.("(prefers-color-scheme: dark)")?.addEventListener("change", () => {
    if (getUiThemePref() === "system") {
      renderRailRegion();
      paintLockScreenWordmark();
      paintNewsWordmark();
      if (document.querySelector(".email-frame")) {
        renderViewportRegion();
      }
    }
  });

  if (typeof MutationObserver !== "undefined") {
    const themeObserver = new MutationObserver(() => {
      paintLockScreenWordmark();
      paintNewsWordmark();
      if (document.querySelector(".email-frame")) {
        renderViewportRegion();
      }
    });
    themeObserver.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ["data-theme"],
    });
  }

  window.addEventListener("keydown", (e: KeyboardEvent) => {
    void handleMailSingleKeyShortcuts(e);
  });

  document.addEventListener("paste", (e: ClipboardEvent) => {
    if (e.defaultPrevented) return;
    if (
      state.showKnowledgeView ||
      state.showBrainView ||
      state.commandBarOpen ||
      state.profilePromptOpen ||
      state.mailComposeModalOpen ||
      state.chatImagePreview ||
      document.querySelector(".modal-backdrop")
    ) {
      return;
    }
    const convId = state.activeDetail?.conversation.id ?? "";
    if (!convId || isConvStreaming(convId)) return;
    const composerInput = document.getElementById("chat-composer-input");
    if (!composerInput) return;

    const target = e.target as HTMLElement | null;
    if (target?.closest?.("#chat-composer-box")) return;

    const active = document.activeElement as HTMLElement | null;
    if (
      active &&
      (active.tagName === "INPUT" ||
        active.tagName === "TEXTAREA" ||
        active.tagName === "SELECT" ||
        active.isContentEditable)
    ) {
      return;
    }

    const files = extractImageFilesFromDataTransfer(e.clipboardData);
    if (files.length === 0) return;

    const plainText = e.clipboardData?.getData("text/plain") ?? "";
    if (!plainText.trim()) {
      e.preventDefault();
    }

    const panelContainer = composerInput.closest(
      "#chat-main-container, #site-tab-agent-rail, #compare-agent-rail"
    ) as HTMLElement | null;
    void addChatImageFiles(files, convId, panelContainer, getChatActions());
  });

  window.addEventListener("resize", () => {
    applyUiSidebarWidths();
    scheduleWebviewLayoutSync();
    if (state.notifBanners.length > 0) {
      renderNotifBanners();
    }
    if (state.onboardingTourStep !== null) {
      renderOnboardingTour();
    }
  });

  resizeObserver = new ResizeObserver(() => {
    scheduleWebviewLayoutSync();
  });

  chromeResizeObserver?.disconnect();
  chromeResizeObserver = new ResizeObserver(() => {
    scheduleWebviewLayoutSync();
  });
  const chromeEl = document.getElementById("region-chrome");
  const viewportEl = document.getElementById("region-viewport");
  if (chromeEl) chromeResizeObserver.observe(chromeEl);
  if (viewportEl) chromeResizeObserver.observe(viewportEl);

  await listen<TabPageEvent>("tab-page-event", (event) => {
    void handleTabPageEvent(event.payload);
  });

  await listen<{ tab_id?: string; fullscreen?: boolean }>("tab-fullscreen-changed", () => {
    scheduleWebviewLayoutSync();
  });

  const applyAudioSnapshot = (payload?: {
    audible_tab_ids?: string[];
    audible_conversation_ids?: string[];
  }) => {
    const nextTabs = Array.isArray(payload?.audible_tab_ids) ? payload.audible_tab_ids : [];
    const nextConvs = Array.isArray(payload?.audible_conversation_ids)
      ? payload.audible_conversation_ids
      : [];
    const changed =
      nextTabs.length !== state.audibleTabIds.length ||
      nextConvs.length !== state.audibleConvIds.length ||
      nextTabs.some((id, idx) => state.audibleTabIds[idx] !== id) ||
      nextConvs.some((id, idx) => state.audibleConvIds[idx] !== id);
    if (!changed) return;
    state.audibleTabIds = nextTabs;
    state.audibleConvIds = nextConvs;
    renderRailRegion();
    renderTabStripRegion();
  };

  await listen<{
    audible_tab_ids?: string[];
    audible_conversation_ids?: string[];
  }>("tab-audio-changed", (event) => {
    applyAudioSnapshot(event.payload);
  });
  void apiGetAudioState().then(applyAudioSnapshot);

  await listen<TabNewWindowEvent>("tab-new-window-requested", (event) => {
    const payload = event.payload;
    if (!payload?.url || !state.activeDetail) return;
    if (
      payload.source_tab_id &&
      !state.activeDetail.tabs.some((t) => t.id === payload.source_tab_id)
    ) {
      return;
    }
    const activate = payload.background !== true;
    void handleOpenUrlAsTab(payload.url, extractDomain(payload.url), activate);
  });

  await listen<{ url?: string }>("satz-email-link-open", (event) => {
    const rawUrl = String(event.payload?.url ?? "").trim();
    const safeUrl = normalizeEmailLinkUrl(rawUrl);
    if (!safeUrl || consumeRecentEmailLinkOpen(safeUrl)) return;
    const title = findEmailIframeLinkLabel(safeUrl) || extractDomain(safeUrl);
    if (state.activeDetail?.conversation.origin === "mail") {
      void openUrlInMailClientTab(safeUrl, title, true);
    } else {
      void handleOpenUrlAsTab(safeUrl, title, true);
    }
  });

  await listen<{ uri?: string }>("satz-email-mailto-open", (event) => {
    const rawUri = String(event.payload?.uri ?? "").trim();
    if (!/^mailto:/i.test(rawUri)) return;
    void openComposeTab(parseMailtoHref(rawUri));
  });

  await listen<string>("menu-shortcut", (event) => {
    handleMenuShortcut(event.payload);
  });

  await listen<string>("tab-list-updated", async (event) => {
    const targetCid = String(event.payload || "").trim();
    const curCid = state.activeDetail?.conversation.id ?? "";
    if (!curCid || (targetCid && targetCid !== curCid)) return;
    await refreshTabsAndActivateAdded(curCid);
  });

  await listen<{
    request_id: string;
    tab_id: string;
    origin: string;
    kind: "camera" | "microphone" | "camera_microphone" | "clipboard_read";
  }>("tab-media-permission-request", (event) => {
    const pl = event.payload;
    if (!pl || !pl.tab_id || !pl.request_id || !pl.origin) return;
    state.mediaPermissionRequestsByTab[pl.tab_id] = pl;
    if (state.activeTabId === pl.tab_id) {
      renderViewportRegion();
      scheduleWebviewLayoutSync();
    }
  });

  await listen<{
    request_id?: string;
    tab_id: string;
    origin?: string;
  }>("tab-media-permission-resolved", (event) => {
    const pl = event.payload;
    if (!pl || !pl.tab_id) return;
    const existing = state.mediaPermissionRequestsByTab[pl.tab_id];
    if (existing && (!pl.request_id || existing.request_id === pl.request_id)) {
      delete state.mediaPermissionRequestsByTab[pl.tab_id];
      if (state.activeTabId === pl.tab_id) {
        renderViewportRegion();
        scheduleWebviewLayoutSync();
      }
    }
  });

  await listen<{ code?: number | null }>("sidecar-crashed", (event) => {
    const exitCode = event.payload?.code ?? "unknown";
    pushClientUiError(
      "sidecar_crash",
      `Sidecar process exited unexpectedly (code=${String(exitCode)}) and is restarting.`
    );
    renderStatusLine();
  });

  await listen<{
    tab_id?: string;
    locked?: boolean;
    pending?: import("./types").PendingLoginItem;
  }>("satz://password-pending", (event) => {
    if (!isPasswordsV2Enabled()) return;
    const p = event.payload?.pending;
    if (p && p.pending_id) {
      const mergedItem: import("./types").PendingLoginItem = {
        ...p,
        tab_id: event.payload?.tab_id,
        locked: Boolean(event.payload?.locked ?? p.locked),
      };
      state.pendingPasswords = [
        mergedItem,
        ...state.pendingPasswords.filter((it) => it.pending_id !== mergedItem.pending_id),
      ];
      renderPasswordBarRegion();
    } else {
      void refreshPendingPasswords();
    }
  });

  registerNotificationCallbacks({
    onSelectConversation: async (conversationId, targetTabId) => {
      await selectConversation(
        conversationId,
        targetTabId ? { targetTabId } : undefined
      );
    },
    onRefreshActiveDetail: async (conversationId) => {
      if (state.activeDetail?.conversation.id === conversationId) {
        const detail = await apiGetConversation(conversationId);
        if (detail) {
          state.activeDetail = detail;
          renderAllRegions();
        }
      }
    },
    onOpenSettings: async (section) => {
      if (section === "models") {
        state.settingsAccordionOpen.models = true;
      } else if (section === "notifications") {
        state.settingsAccordionOpen.notifications = true;
      }
      await openSettingsConversation("settings-manual");
      if (section === "notifications") {
        await refreshNotificationSettingsAndPerms();
        renderAllRegions();
        window.setTimeout(() => {
          document.getElementById("settings-notifications-acc")?.scrollIntoView({ block: "nearest" });
        }, 40);
      }
    },
    onFocusTab: (tabId) => {
      focusSiteTabSoon(tabId);
    },
    onOpenMailMessage: async (messageId, title) => {
      await openEmailMessageTab(messageId, title || "mail");
    },
    onOpenMailLane: async (lane) => {
      const mailConv =
        state.conversations.find((c) => c.origin === "mail") ?? (await apiEnsureMailConversation());
      if (mailConv) {
        await selectConversation(mailConv.id, { targetTabId: `lane:${lane}` });
      }
    },
    onRenderRail: () => {
      renderRailRegion();
    },
    onToast: (msg, variant) => {
      showAppToast(msg, variant ?? "info");
    },
  });

  await listen<import("./types").NotificationAddedEvent>("notification-added", (event) => {
    handleNotificationAddedEvent(event.payload);
  });

  await listen<import("./types").NotificationActivateResult>("notification-activated", (event) => {
    void handleNotificationActivatedEvent(event.payload);
  });

  await listen<import("./types").PendingNotificationPermRequest>(
    "notification-permission-requested",
    (event) => {
      handleNotificationPermissionRequested(event.payload, () => {
        renderNotifPermBarRegion();
        renderTopBarRegion();
      });
    }
  );

  await listen<{ tab_id?: string; origin?: string }>("notification-permission-quiet", (event) => {
    if (!isNotificationsV1Enabled()) return;
    const tid = String(event.payload?.tab_id || "").trim();
    const orig = String(event.payload?.origin || "").trim();
    if (!tid || !orig) return;
    state.notifQuietBlockedByTab[tid] = orig;
    if (state.activeTabId === tid) {
      renderTopBarRegion();
    }
  });

  await listen<{ tab_id?: string }>("notification-permission-cleared", (event) => {
    const tid = String(event.payload?.tab_id || "").trim();
    if (!tid) return;
    handleNotificationPermissionCleared(tid, () => {
      renderNotifPermBarRegion();
      renderTopBarRegion();
    });
  });

  await listen<{ id?: string; unread_count?: number }>("notification-dismissed", (event) => {
    const nid = String(event.payload?.id || "").trim();
    if (nid) {
      handleNotificationDismissedEvent(nid, Number(event.payload?.unread_count ?? 0));
    }
  });

  await listen<{ origin?: string; state?: string }>("notification-site-permission-updated", () => {
    if (!isNotificationsV1Enabled()) return;
    void refreshNotificationSettingsAndPerms().then(() => {
      const curTab = state.activeDetail?.tabs.find((t) => t.id === state.activeTabId && t.kind === "site");
      if (curTab?.url) {
        void syncTabNotificationPermission(curTab.id, curTab.url).then(() => renderTopBarRegion());
      } else {
        renderTopBarRegion();
      }
      if (isSettingsSurfaceVisible()) {
        renderViewportRegion();
      }
    });
  });

  await listen<{ reason?: string }>("notification-os-permission-hint", (event) => {
    if (!isNotificationsV1Enabled() || state.notifSettings?.os_permission_hint_dismissed) return;
    state.notifOsHintReason = String(event.payload?.reason || "os_denied");
    if (isSettingsSurfaceVisible()) {
      renderViewportRegion();
    }
  });

  await listen<{ seconds?: number }>("lock-warning", (event) => {
    if (!isLockScreenEnabled() || isAppLocked()) return;
    const secs = Math.max(1, Number(event.payload?.seconds ?? 60));
    state.lock.warningUntil = Date.now() + secs * 1000;
    renderLockSoonBar();
    scheduleWebviewLayoutSync();
  });

  await listen("lock-warning-cleared", () => {
    if (state.lock.warningUntil === null) return;
    state.lock.warningUntil = null;
    renderLockSoonBar();
    scheduleWebviewLayoutSync();
  });

  await listen<LockImminentEvent>("lock-imminent", async (event) => {
    if (!isLockScreenEnabled()) return;
    const reason = (event.payload?.reason ?? "manual") as LockReason;
    if (reason === "manual") {
      lastManualLockAt = Date.now();
    }
    state.lock.warningUntil = null;
    await flushBeforeLock(Number(event.payload?.budget_ms ?? 3000));
    clearSensitiveClientStateBeforeLock();
    enterLockedState(reason);
    if (event.payload?.token) {
      await apiLockMonitorAckFlush(event.payload.token);
    }
  });

  await listen<ProfileLockedEvent>("profile-locked", (event) => {
    if (!isLockScreenEnabled()) return;
    const reason = (event.payload?.reason ?? "manual") as LockReason;
    if (!isAppLocked()) {
      clearSensitiveClientStateBeforeLock();
      enterLockedState(reason);
    }
  });

  await apiSetNotificationsFeatureEnabled(isNotificationsV1Enabled());
  applyLockSettingsToMonitor(state.lockSettings);
  void sidecarGetAutolockSettings().then((cfg) => {
    if (cfg) applyLockSettingsToMonitor(cfg);
  });
  await ensureSystemConversationsAndRefreshLists();
  void initAudioCaptureListeners(getAudioUiCallbacks());
  renderAllRegions();
  void bootstrapNotificationsState();

  void pollSidecarState();
}

function focusSiteTabSoon(tabId: string): void {
  window.setTimeout(() => {
    const activeEl = document.activeElement as HTMLElement | null;
    if (
      activeEl &&
      (activeEl.tagName === "INPUT" ||
        activeEl.tagName === "TEXTAREA" ||
        activeEl.isContentEditable)
    ) {
      return;
    }
    if (
      state.activeTabId === tabId &&
      !state.compareMode &&
      !state.commandBarOpen &&
      !state.showBrainView &&
      !state.showKnowledgeView &&
      !state.profilePromptOpen
    ) {
      void apiFocusWebview(tabId);
    }
  }, 45);
}

function handleMenuShortcut(cmd: string): void {
  if (cmd === "open_home") {
    void apiFocusWebview(null);
    resetToNewConversation();
  } else if (cmd === "new_conversation") {
    void apiFocusWebview(null);
    resetToNewConversation();
  } else if (cmd === "toggle_brain") {
    void apiFocusWebview(null);
    void handleToggleBrainView();
  } else if (cmd === "filter_conversations") {
    void apiFocusWebview(null);
    handleToggleCommandBar();
  } else if (cmd === "new_tab") {
    void apiFocusWebview(null);
    void handleCreateNewTab();
  } else if (cmd === "close_tab") {
    void handleCloseOrArchiveShortcut(false);
  } else if (cmd === "archive_conversation") {
    void handleCloseOrArchiveShortcut(true);
  } else if (cmd === "tab_chat") {
    void apiFocusWebview(null);
    if (state.activeDetail) {
      state.compareMode = false;
      state.activeTabId = "chat";
      syncDefaultAgentRailForActiveView();
      renderWorkspaceRegions();
    }
  } else if (cmd.startsWith("tab_")) {
    const num = Number(cmd.replace("tab_", ""));
    if (state.activeDetail && num >= 2) {
      const openTabs = state.activeDetail.tabs.filter((t) => t.is_open);
      const target = openTabs[num - 2];
      if (target) {
        state.compareMode = false;
        state.activeTabId = target.id;
        syncDefaultAgentRailForActiveView();
        renderWorkspaceRegions();
        focusSiteTabSoon(target.id);
      }
    }
  } else if (cmd === "focus_address") {
    void apiFocusWebview(null);
    const input = document.querySelector(
      ".address-input"
    ) as HTMLInputElement | null;
    input?.focus();
    input?.select();
  } else if (cmd === "toggle_agent_rail") {
    toggleAgentRail();
  } else if (cmd === "toggle_compare") {
    handleToggleCompareMode();
  } else if (cmd === "bookmark_current") {
    void handleBookmarkCurrentPage();
  } else if (cmd === "find_in_page") {
    openFindBar();
  } else if (cmd === "find_next") {
    findStep("next");
  } else if (cmd === "find_previous") {
    findStep("prev");
  } else if (cmd === "fill_login") {
    void handleFillShortcutForActiveTab();
  } else if (cmd === "lock_satz") {
    if (isLockScreenEnabled() && !isAppLocked()) {
      void apiFocusWebview(null);
      void lockProfileFromUserAction();
    }
  } else if (cmd === "new_note") {
    void apiFocusWebview(null);
    void createNewNoteFromShortcut();
  }
}

/** 0.7.11 hotkey (Cmd+Option+N / Ctrl+Alt+N): open Notes and start a new manual note, from anywhere. */
async function createNewNoteFromShortcut(): Promise<void> {
  if (isAppLocked()) return;
  await openNotesWorkspace();
  // Without an unlocked profile Notes shows its unlock gate; do not try to save a note behind it.
  if (!state.knowledge.profile?.unlocked) return;
  state.notesPhonePane = "editor";
  await getNotesViewActions().onCreateManualNote();
}

function getRailSignature(): string {
  const acctSig = state.mailAccounts
    .map((a) => `${a.id}:${a.inbox_unread ?? 0}:${a.message_count ?? 0}`)
    .join(",");
  return [
    Boolean(state.knowledge.profile?.unlocked),
    state.mailCounts.inbox_unread,
    state.sidecar.mail?.inbox_unread ?? 0,
    acctSig,
    state.newsStories.length,
    state.sidecar.news?.clusters ?? 0,
    state.drivesStatus?.total_files ?? 0,
    state.sidecar.drives?.total_files ?? 0,
    state.conversations.length,
  ].join("|");
}

let autolockSettingsSyncedOnce = false;
let lastPowerPushAt = 0;

async function pollSidecarState(): Promise<void> {
  if (sidecarPollInFlight) return;
  sidecarPollInFlight = true;
  // A local unlock/lock that completes while this poll is in flight makes its /health snapshot stale;
  // reconciling a stale "locked" against a fresh "unlocked" would re-run the lock cleanup (empty notes, relock).
  const authGenAtStart = profileAuthGeneration;
  let modelChanged = false;
  const prevRailSig = getRailSignature();
  try {
    // Fast-path startup: /knowledge reads SQLite in <5 ms without triggering PyTorch/CUDA init,
    // so probing /knowledge with a short connect timeout surfaces the Unlock Profile modal immediately.
    let earlyKb = null;
    if (!state.knowledge.profile) {
      earlyKb = await sidecarFetchKnowledge(!state.sidecar.online ? 450 : undefined);
      if (earlyKb) {
        state.knowledge = earlyKb;
        if (!earlyKb.profile?.unlocked && !state.profilePromptDismissed) {
          openProfileGateOrOnboarding();
        }
        renderRailRegion();
        if (!state.activeDetail && !state.showKnowledgeView && !state.showBrainView) {
          renderViewportRegion();
        }
      } else if (!state.sidecar.online) {
        renderStatusLine();
        return;
      }
    }

    // Once /knowledge responds (or after initial boot), allow full /health completion for cold torch probe.
    const healthTimeout = !state.sidecar.online && !earlyKb ? 2000 : undefined;
    state.sidecar = await sidecarFetchHealth(healthTimeout);
    if (state.sidecar.online) {
      flushPendingClientTelemetry();
      if (!autolockSettingsSyncedOnce) {
        void sidecarGetAutolockSettings().then((cfg) => {
          if (cfg) {
            autolockSettingsSyncedOnce = true;
            applyLockSettingsToMonitor(cfg);
          }
        });
        void sidecarGetPersonalizationSettings().then((p) => {
          if (p) {
            state.personalizationSettings = p;
          }
        });
      }
      const nowPowerPush = Date.now();
      if (nowPowerPush - lastPowerPushAt >= 15000) {
        lastPowerPushAt = nowPowerPush;
        void apiGetPowerIdleState().then((st) => {
          if (st) void sidecarPostPowerState(st);
        });
      }
      if (syncConfiguredChatModel(state.sidecar.model_config ?? null)) {
        modelChanged = true;
      }
      if (state.doctorRoles.length === 0) {
        state.doctorRoles = await sidecarFetchDoctor();
      }
      if (!state.routingPolicy) {
        void refreshRoutingPolicy();
      }
      if (!i18nBootSynced) {
        i18nBootSynced = true;
        void syncAppI18nState(true, false);
      }
      if (state.sidecar.mail?.counts) {
        state.mailCounts = state.sidecar.mail.counts;
      }
      void sidecarSyncBookmarks(state.bookmarks);
      void ensureBookmarkFaviconsResolved();

      const kb = earlyKb ?? state.knowledge;
      if (state.sidecar.drives && !state.drivesStatus) {
        state.drivesStatus = state.sidecar.drives;
      }
      // v0.45: never start a second hydration while an unlock run streams (it would replace the live run).
      if (!state.profileUnlocking && !state.postUnlockLoading) {
        if (!kb.profile) {
          const [freshKb, mCfg] = await Promise.all([
            sidecarFetchKnowledge(),
            sidecarGetModelConfig(),
          ]);
          if (mCfg && syncConfiguredChatModel(mCfg, Boolean(freshKb?.profile?.unlocked))) {
            modelChanged = true;
          }
          if (freshKb) {
            state.knowledge = freshKb;
            if (freshKb.profile?.unlocked) {
              if (state.onboardingStep !== "models") {
                state.profilePromptOpen = false;
              }
              state.postUnlockLoading = true;
              initPostUnlockHydrationSteps(
                freshKb.profile?.active_profile?.name ?? freshKb.profile?.active_profile_id ?? ""
              );
              renderProfilePromptOrOnboarding();
              scheduleWebviewLayoutSync();
              try {
                await syncAfterProfileAuthChange(true);
              } finally {
                clearUnlockOverlayState();
                continueUnlockTail();
              }
              renderAllRegions();
              scheduleWebviewLayoutSync();
            } else if (!state.profilePromptDismissed) {
              openProfileGateOrOnboarding();
            }
            renderRailRegion();
            if (!state.activeDetail && !state.showKnowledgeView && !state.showBrainView) {
              renderViewportRegion();
            }
          }
        } else if (earlyKb) {
          if (earlyKb.profile?.unlocked) {
            if (state.onboardingStep !== "models") {
              state.profilePromptOpen = false;
            }
            state.postUnlockLoading = true;
            initPostUnlockHydrationSteps(
              earlyKb.profile?.active_profile?.name ?? earlyKb.profile?.active_profile_id ?? ""
            );
            renderProfilePromptOrOnboarding();
            scheduleWebviewLayoutSync();
            try {
              await syncAfterProfileAuthChange(true);
            } finally {
              clearUnlockOverlayState();
              continueUnlockTail();
            }
            renderAllRegions();
            scheduleWebviewLayoutSync();
          }
        } else if (
          state.sidecar.profile &&
          authGenAtStart === profileAuthGeneration &&
          (Boolean(state.sidecar.profile.unlocked) !== Boolean(kb.profile.unlocked) ||
            (state.sidecar.profile.active_profile_id ?? null) !==
              (kb.profile.active_profile_id ?? null))
        ) {
          const backendUnlocked = Boolean(state.sidecar.profile.unlocked);
          if (backendUnlocked) {
            if (state.onboardingStep !== "models") {
              state.profilePromptOpen = false;
            }
            state.postUnlockLoading = true;
            initPostUnlockHydrationSteps(
              state.knowledge.profile?.profiles.find(
                (p) => p.id === state.sidecar.profile?.active_profile_id
              )?.name ??
                state.sidecar.profile?.active_profile_id ??
                ""
            );
            renderProfilePromptOrOnboarding();
            scheduleWebviewLayoutSync();
          }
          if (
            isLockScreenEnabled() &&
            !backendUnlocked &&
            ((kb.profile.profiles?.length ?? 0) > 0 || Boolean(kb.profile.active_profile_id))
          ) {
            const backendReason =
              (state.sidecar.profile.lock_reason as LockReason | undefined) || "backstop";
            const alreadyLocked = state.lock.locked;
            if (!alreadyLocked) {
              await flushBeforeLock(800, kb.profile.active_profile_id);
            }
            enterLockedState(backendReason);
            clearUnlockOverlayState();
            if (alreadyLocked) {
              await syncAfterProfileAuthChange(false);
            }
          } else {
            const polledPid = state.sidecar.profile.active_profile_id ?? null;
            if (backendUnlocked && isLockScreenEnabled() && state.lock.locked) {
              await replayPendingSavesOnUnlock(polledPid);
            }
            try {
              await syncAfterProfileAuthChange(backendUnlocked);
            } finally {
              clearUnlockOverlayState();
              continueUnlockTail();
            }
            if (backendUnlocked && isLockScreenEnabled() && state.lock.locked) {
              await exitLockedState(polledPid);
            }
          }
          renderAllRegions();
          scheduleWebviewLayoutSync();
        } else if (
          state.knowledge.profile?.unlocked &&
          state.profilePromptOpen &&
          state.onboardingStep !== "models"
        ) {
          state.profilePromptOpen = false;
          const mCfg = await sidecarGetModelConfig();
          if (mCfg && syncConfiguredChatModel(mCfg, true)) {
            modelChanged = true;
          }
          renderProfilePromptOrOnboarding();
          scheduleWebviewLayoutSync();
        } else if (state.knowledge.profile?.unlocked) {
          if ((state.sidecar.mail?.accounts_count ?? 0) > 0 && state.mailAccounts.length === 0) {
            const acctsRes = await sidecarGetMailAccounts();
            if (acctsRes.unlocked && acctsRes.accounts?.length) {
              state.mailAccounts = acctsRes.accounts;
            }
          }
          if ((state.sidecar.news?.clusters ?? 0) > 0 && state.newsStories.length === 0) {
            await refreshNewsState("stories");
          }
        }
      }

      const curRev = state.sidecar.digest_revision ?? null;
      const activeUnlocked = Boolean(state.knowledge.profile?.unlocked);
      const syncKey = activeUnlocked
        ? `unlocked:${state.knowledge.profile?.active_profile?.id ?? "default"}`
        : "locked";
      if (startupSyncKey !== syncKey) {
        triggerStartupSyncIfNeeded(syncKey);
      } else if (
        !state.digestRefreshing &&
        (state.digestUpdatedAt === 0 ||
          (curRev !== null && curRev !== state.digestRevision))
      ) {
        await refreshDigest(curRev);
      }
    }
    if (getRailSignature() !== prevRailSig) {
      renderRailRegion();
    }
    if (modelChanged && !isConvStreaming(state.activeDetail?.conversation.id)) {
      renderViewportRegion();
    }
    renderStatusLine();
  } finally {
    sidecarPollInFlight = false;
    const elapsedMs = Date.now() - sidecarBootStartedAt;
    const nextDelayMs = state.sidecar.online
      ? 6000
      : elapsedMs < 15000
        ? 120
        : 1500;
    scheduleSidecarPoll(nextDelayMs);
  }
}

function isTabsAgentContext(): boolean {
  const isCompare = state.compareMode && state.compareTabIds.length >= 2;
  if (isCompare) return true;
  const tabId = state.activeTabId;
  return (
    Boolean(tabId) &&
    tabId !== "chat" &&
    tabId !== "settings-manual" &&
    tabId !== "passwords-lane" &&
    tabId !== "news-settings-manual" &&
    !tabId.startsWith("lane:") &&
    !tabId.startsWith("news-lane:") &&
    !tabId.startsWith("drives-lane:")
  );
}

function syncDefaultAgentRailForActiveView(): void {
  const orig = state.activeDetail?.conversation.origin;
  if (orig === "settings" || orig === "news_settings") {
    state.agentRailOpen = false;
    return;
  }
  state.agentRailOpen = isTabsAgentContext()
    ? !getUiTabAgentFoldedPref()
    : !getUiAgentFoldedPref();
}

function setShellAgentFolded(folded: boolean): void {
  if (!folded) {
    applyUiSidebarWidths(false);
  }
  const shell = document.getElementById("region-shell");
  if (shell) {
    shell.classList.toggle("agent-folded", folded);
  }
}

function toggleAgentRail(): void {
  const orig = state.activeDetail?.conversation.origin;
  if (orig === "settings" || orig === "news_settings") {
    return;
  }
  state.agentRailOpen = !state.agentRailOpen;
  if (isTabsAgentContext()) {
    setUiTabAgentFoldedPref(!state.agentRailOpen);
  } else {
    setUiAgentFoldedPref(!state.agentRailOpen);
  }
  setShellAgentFolded(!state.agentRailOpen);
  renderTopBarRegion();
  renderViewportRegion();
}

function mountAgentPanel(
  title: string,
  bodyId: string,
  isChatBody: boolean
): HTMLElement | null {
  if (isAppLocked()) {
    clearAgentPanel();
    return null;
  }
  const agent = document.getElementById("region-agent");
  if (!agent) return null;
  agent.innerHTML = `
    <div class="ag-h">
      <span class="label">${escapeHtml(title)}</span>
    </div>
    <div class="ag-body ${isChatBody ?"ag-chat" : ""}" id="${escapeHtml(bodyId)}"></div>
  `;
  agent.querySelector("#agent-fold-btn")?.addEventListener("click", () => {
    toggleAgentRail();
  });
  setShellAgentFolded(!state.agentRailOpen);
  return document.getElementById(bodyId);
}

function clearAgentPanel(): void {
  const agent = document.getElementById("region-agent");
  if (agent) {
    agent.innerHTML = "";
  }
  setShellAgentFolded(true);
}

function bindSidebarResizer(
  shell: HTMLElement,
  handle: HTMLElement,
  kind: SidebarPanelKind
): void {
  const cssVar = kind === "rail" ? "--rail-w" : "--agent-w";
  const minW = kind === "rail" ? MIN_RAIL_WIDTH_PX : MIN_AGENT_WIDTH_PX;
  const maxW = kind === "rail" ? MAX_RAIL_WIDTH_PX : MAX_AGENT_WIDTH_PX;
  const defaultW = kind === "rail" ? DEFAULT_RAIL_WIDTH_PX : DEFAULT_AGENT_WIDTH_PX;

  handle.setAttribute("aria-valuemin", String(minW));
  handle.setAttribute("aria-valuemax", String(maxW));
  handle.setAttribute("aria-valuenow", String(getUiSidebarWidthPref(kind)));

  let dragging = false;
  let startX = 0;
  let startWidth = defaultW;
  let otherWidth = 0;
  let isRtl = false;
  let lastWidth = defaultW;
  let activePointerId: number | null = null;
  let dragRaf: number | null = null;
  let lastSyncTs = 0;

  const triggerLiveWebviewSync = () => {
    const now = performance.now();
    if (now - lastSyncTs >= 24) {
      lastSyncTs = now;
      void syncWebviewsNow();
      return;
    }
    if (dragRaf === null) {
      dragRaf = window.requestAnimationFrame(() => {
        dragRaf = null;
        lastSyncTs = performance.now();
        void syncWebviewsNow();
      });
    }
  };

  const applyLiveWidth = (nextRaw: number) => {
    lastWidth = clampSidebarWidth(kind, nextRaw, window.innerWidth, otherWidth);
    document.documentElement.style.setProperty(cssVar, `${lastWidth}px`);
    handle.setAttribute("aria-valuenow", String(lastWidth));
    triggerLiveWebviewSync();
  };

  const onPointerMove = (e: PointerEvent) => {
    if (!dragging) return;
    if (activePointerId !== null && e.pointerId !== activePointerId) return;
    const widensRightward = isRtl ? kind === "agent" : kind === "rail";
    const delta = widensRightward ? e.clientX - startX : startX - e.clientX;
    applyLiveWidth(startWidth + delta);
  };

  const finishDrag = () => {
    if (!dragging) return;
    dragging = false;
    shell.classList.remove("resizing-panels");
    handle.classList.remove("dragging");
    if (dragRaf !== null) {
      window.cancelAnimationFrame(dragRaf);
      dragRaf = null;
    }
    if (activePointerId !== null) {
      try {
        if (handle.hasPointerCapture(activePointerId)) {
          handle.releasePointerCapture(activePointerId);
        }
      } catch {
        // Ignore release failures on detached elements
      }
      activePointerId = null;
    }
    window.removeEventListener("pointermove", onPointerMove, true);
    window.removeEventListener("pointerup", finishDrag, true);
    window.removeEventListener("pointercancel", finishDrag, true);
    window.removeEventListener("blur", finishDrag);
    const saved = setUiSidebarWidthPref(kind, lastWidth);
    handle.setAttribute("aria-valuenow", String(saved));
    scheduleWebviewLayoutSync();
  };

  handle.addEventListener("pointerdown", (e: PointerEvent) => {
    if (e.button !== 0) return;
    e.preventDefault();
    dragging = true;
    startX = e.clientX;
    isRtl = getComputedStyle(shell).direction === "rtl";
    otherWidth =
      kind === "rail"
        ? shell.classList.contains("agent-folded")
          ? 0
          : getUiSidebarWidthPref("agent")
        : getUiSidebarWidthPref("rail");
    startWidth = getUiSidebarWidthPref(kind);
    lastWidth = startWidth;
    activePointerId = e.pointerId;
    try {
      handle.setPointerCapture(e.pointerId);
    } catch {
      // Ignore synthetic events lacking active pointers
    }
    shell.classList.add("resizing-panels");
    handle.classList.add("dragging");
    window.addEventListener("pointermove", onPointerMove, true);
    window.addEventListener("pointerup", finishDrag, true);
    window.addEventListener("pointercancel", finishDrag, true);
    window.addEventListener("blur", finishDrag);
  });

  handle.addEventListener("lostpointercapture", finishDrag);

  handle.addEventListener("dblclick", (e: MouseEvent) => {
    e.preventDefault();
    const saved = setUiSidebarWidthPref(kind, defaultW);
    handle.setAttribute("aria-valuenow", String(saved));
    scheduleWebviewLayoutSync();
  });

  handle.addEventListener("keydown", (e: KeyboardEvent) => {
    const rtl = getComputedStyle(shell).direction === "rtl";
    const widensRightward = rtl ? kind === "agent" : kind === "rail";
    const step = e.shiftKey ? 48 : 16;
    if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
      e.preventDefault();
      const dir = e.key === "ArrowRight" ? 1 : -1;
      const signed = widensRightward ? dir * step : -dir * step;
      const saved = setUiSidebarWidthPref(kind, getUiSidebarWidthPref(kind) + signed);
      handle.setAttribute("aria-valuenow", String(saved));
      scheduleWebviewLayoutSync();
    } else if (e.key === "Home") {
      e.preventDefault();
      const saved = setUiSidebarWidthPref(kind, defaultW);
      handle.setAttribute("aria-valuenow", String(saved));
      scheduleWebviewLayoutSync();
    }
  });
}

function mountShellSkeleton(): void {
  const app = document.getElementById("app");
  if (!app) return;
  applyUiSidebarWidths();
  const railResizeLabel = t("main.resize_rail_title");
  const agentResizeLabel = t("main.resize_agent_title");
  app.innerHTML = `
    <div class="shell agent-folded app" id="region-shell">
      <aside class="side" id="region-rail"></aside>
      <main class="main">
        <div id="region-lock-soon" class="lock-soon-bar hidden" role="region" aria-live="polite"></div>
        <div id="region-chrome">
          <header class="top hidden" id="region-top"></header>
          <div class="tabs hidden" id="region-tab-strip"></div>
          <div class="pw-save-bar hidden" id="region-pw-bar" role="region"></div>
          <div class="notif-perm-bar hidden" id="region-notif-perm-bar" role="region"></div>
        </div>
        <div class="workspace-body stage" id="region-viewport"></div>
        <div id="region-toast" class="toast-host" aria-live="polite" aria-atomic="true"></div>
      </main>
      <aside class="agent" id="region-agent"></aside>
      <div
        class="shell-resizer shell-resizer-rail"
        data-resize-panel="rail"
        role="separator"
        aria-orientation="vertical"
        tabindex="0"
        title="${escapeHtml(railResizeLabel)}"
        aria-label="${escapeHtml(railResizeLabel)}"
      ></div>
      <div
        class="shell-resizer shell-resizer-agent"
        data-resize-panel="agent"
        role="separator"
        aria-orientation="vertical"
        tabindex="0"
        title="${escapeHtml(agentResizeLabel)}"
        aria-label="${escapeHtml(agentResizeLabel)}"
      ></div>
    </div>
    <div id="region-lock" class="hidden"></div>
  `;
  const shell = document.getElementById("region-shell");
  if (shell) {
    const railHandle = shell.querySelector('[data-resize-panel="rail"]') as HTMLElement | null;
    const agentHandle = shell.querySelector('[data-resize-panel="agent"]') as HTMLElement | null;
    if (railHandle) bindSidebarResizer(shell, railHandle, "rail");
    if (agentHandle) bindSidebarResizer(shell, agentHandle, "agent");
  }
  shell?.addEventListener("transitionend", (e) => {
    if ((e as TransitionEvent).propertyName === "grid-template-columns") {
      scheduleWebviewLayoutSync();
    }
  });
}

const faviconResolveInFlight = new Set<string>();
const faviconResolveAttempted = new Set<string>();

async function ensureBookmarkFaviconsResolved(): Promise<void> {
  const reqItems: Array<{
    url: string;
    icon_url?: string | null;
  }> = [];
  const seenUrls = new Set<string>();
  let uiUpdated = false;

  for (const b of state.bookmarks) {
    const origin = getOriginFromUrl(b.url);
    const savedIcon = b.favicon_url?.trim() || "";
    if (savedIcon && !state.failedFaviconSrcs[savedIcon]) {
      cacheSiteFavicon(b.url, savedIcon);
      if (savedIcon.startsWith("data:image/")) {
        continue;
      }
    }

    const cachedLocal =
      state.siteFavicons[b.url] ||
      (origin ? state.siteFavicons[origin] : "") ||
      "";
    if (
      cachedLocal &&
      !state.failedFaviconSrcs[cachedLocal] &&
      cachedLocal.startsWith("data:image/")
    ) {
      b.favicon_url = cachedLocal;
      uiUpdated = true;
      void apiSetBookmarkFavicon(b.id, cachedLocal);
      continue;
    }

    if (
      state.sidecar.online &&
      !faviconResolveInFlight.has(b.url) &&
      !faviconResolveAttempted.has(b.url) &&
      !seenUrls.has(b.url)
    ) {
      seenUrls.add(b.url);
      const hint =
        savedIcon && !state.failedFaviconSrcs[savedIcon]
          ? savedIcon
          : cachedLocal && !state.failedFaviconSrcs[cachedLocal]
            ? cachedLocal
            : null;
      reqItems.push({ url: b.url, icon_url: hint });
    }
  }

  for (const t of state.activeDetail?.tabs ?? []) {
    if (
      !t.is_open ||
      t.kind === "mail" ||
      t.kind === "compose" ||
      !t.url ||
      t.url === "about:blank" ||
      t.url.startsWith("satzmail://")
    ) {
      continue;
    }
    const origin = getOriginFromUrl(t.url);
    const cached =
      state.siteFavicons[t.url] ||
      (origin ? state.siteFavicons[origin] : "") ||
      "";
    if (
      (!cached || !cached.startsWith("data:image/")) &&
      state.sidecar.online &&
      !faviconResolveInFlight.has(t.url) &&
      !faviconResolveAttempted.has(t.url) &&
      !seenUrls.has(t.url)
    ) {
      seenUrls.add(t.url);
      reqItems.push({
        url: t.url,
        icon_url: cached && !state.failedFaviconSrcs[cached] ? cached : null,
      });
    }
  }

  if (uiUpdated) {
    renderRailRegion();
    renderTabStripRegion();
  }

  if (reqItems.length === 0 || !state.sidecar.online) return;

  for (const it of reqItems) {
    faviconResolveInFlight.add(it.url);
    faviconResolveAttempted.add(it.url);
  }

  try {
    const res = await sidecarResolveFavicons(reqItems);
    let anyNew = false;
    for (const b of state.bookmarks) {
      const origin = getOriginFromUrl(b.url);
      const resolved =
        res.icons[b.url] ?? (origin ? res.by_origin[origin] : undefined);
      if (resolved && resolved !== b.favicon_url) {
        b.favicon_url = resolved;
        cacheSiteFavicon(b.url, resolved);
        anyNew = true;
        void apiSetBookmarkFavicon(b.id, resolved);
      }
    }
    for (const it of reqItems) {
      const origin = getOriginFromUrl(it.url);
      const resolved =
        res.icons[it.url] ?? (origin ? res.by_origin[origin] : undefined);
      if (resolved) {
        cacheSiteFavicon(it.url, resolved);
        anyNew = true;
      }
    }
    if (anyNew) {
      renderRailRegion();
      renderTabStripRegion();
    }
  } finally {
    for (const it of reqItems) {
      faviconResolveInFlight.delete(it.url);
    }
  }
}

async function ensureSystemConversationsAndRefreshLists(): Promise<void> {
  if (!isGuestSession()) {
    try {
      await apiEnsureMailConversation();
      await apiEnsureNewsConversation();
      await apiEnsureDrivesConversation();
      await apiEnsureNotesConversation();
      await apiEnsureSettingsConversation();
      await apiEnsureNewsSettingsConversation();
      await apiEnsureNewsPerspectivesConversation();
    } catch {
      // Non-fatal if DB call fails in browser-only Vite dev preview
    }
  }
  await refreshLists();
}

async function refreshLists(): Promise<void> {
  // v0.42 SATZ-54: guest, demo and startup-lock onboarding never list saved conversations or bookmarks.
  if (isGuestSession() || isNoProfileUnlockedShell()) {
    state.conversations = await apiListConversations("guest");
    state.bookmarks = [];
    return;
  }
  const [convs, bookmarks] = await Promise.all([
    apiListConversations("saved"),
    apiListBookmarks(),
  ]);
  state.conversations = convs;
  for (const b of bookmarks) {
    const origin = getOriginFromUrl(b.url);
    const saved = b.favicon_url?.trim() || "";
    if (saved) {
      cacheSiteFavicon(b.url, saved);
    } else {
      const cached =
        state.siteFavicons[b.url] ||
        (origin ? state.siteFavicons[origin] : "") ||
        "";
      if (cached && !state.failedFaviconSrcs[cached]) {
        b.favicon_url = cached;
      }
    }
  }
  state.bookmarks = bookmarks;
  if (state.sidecar.online) {
    void sidecarSyncBookmarks(bookmarks);
  }
  void ensureBookmarkFaviconsResolved();
}

async function handleTabPageEvent(payload: TabPageEvent): Promise<void> {
  if (!state.activeDetail) return;
  const tab = state.activeDetail.tabs.find((t) => t.id === payload.tab_id);
  if (!tab) return;

  if (payload.url && payload.url !== tab.url) {
    tab.url = payload.url;
    delete state.tabTranslationState[tab.id];
    const addrEl = document.getElementById(
      `address-input-${tab.id}`
    ) as HTMLInputElement | null;
    if (addrEl && document.activeElement !== addrEl) {
      addrEl.value = payload.url;
    }
  } else if (
    payload.event_type === "load_finished" &&
    state.tabTranslationState[tab.id]?.status !== "translating"
  ) {
    delete state.tabTranslationState[tab.id];
  }
  if (payload.title && payload.title !== tab.title) {
    tab.title = payload.title;
  }

  if (payload.favicon_url && tab.url) {
    const cachedChanged = cacheSiteFavicon(tab.url, payload.favicon_url);
    const tabOrigin = getOriginFromUrl(tab.url);
    let bookmarkUpdated = false;
    for (const b of state.bookmarks) {
      const bmOrigin = getOriginFromUrl(b.url);
      if (b.url === tab.url || (tabOrigin && bmOrigin === tabOrigin)) {
        if (!b.favicon_url || !b.favicon_url.startsWith("data:image/")) {
          b.favicon_url = payload.favicon_url;
          bookmarkUpdated = true;
          void apiSetBookmarkFavicon(b.id, payload.favicon_url);
        }
      }
    }
    if (cachedChanged || bookmarkUpdated) {
      renderRailRegion();
      renderTabStripRegion();
    }
    if (!payload.favicon_url.startsWith("data:image/") && state.sidecar.online) {
      faviconResolveAttempted.delete(tab.url);
      void ensureBookmarkFaviconsResolved();
    }
  }

  if (typeof payload.has_password_field === "boolean") {
    state.tabHasPasswordField[tab.id] = payload.has_password_field;
    const prevCanFill = Boolean(state.tabCanFillLogin[tab.id]);
    if (isPasswordsV2Enabled() && tab.url) {
      const m = await sidecarMatchLogins(tab.url);
      if (m) state.tabLoginMatches[tab.id] = m;
      state.tabCanFillLogin[tab.id] = Boolean(
        m && ((m.primary?.length ?? 0) + (m.related?.length ?? 0) > 0 || m.legacy_available)
      );
    } else if (payload.has_password_field && tab.url) {
      const matched = await sidecarMatchPasswordForUrl(tab.url);
      state.tabCanFillLogin[tab.id] = matched;
    } else {
      state.tabCanFillLogin[tab.id] = false;
    }
    if (prevCanFill !== Boolean(state.tabCanFillLogin[tab.id]) || isPasswordsV2Enabled()) {
      renderTopBarRegion();
    }
  }

  if (payload.event_type === "load_finished") {
    if (isNotificationsV1Enabled() && tab.url && tab.kind === "site") {
      void syncTabNotificationPermission(tab.id, tab.url).then(() => {
        if (state.activeTabId === tab.id) renderTopBarRegion();
      });
    }
    if (isPasswordsV2Enabled() && tab.url && tab.kind === "site") {
      void sidecarMatchLogins(tab.url).then((m) => {
        if (!m) return;
        state.tabLoginMatches[tab.id] = m;
        state.tabCanFillLogin[tab.id] = Boolean(
          (m.primary?.length ?? 0) + (m.related?.length ?? 0) > 0 || m.legacy_available
        );
        if (state.activeTabId === tab.id) renderTopBarRegion();
      });
    }
    const refreshed = await apiGetConversation(
      state.activeDetail.conversation.id
    );
    if (refreshed) {
      state.activeDetail = refreshed;
      await refreshLists();
      renderRailRegion();
      renderTopBarRegion();
      renderTabStripRegion();
      renderStatusLine();
      refreshChatContextIfVisible();
    }
  } else {
    renderTopBarRegion();
    renderTabStripRegion();
    refreshChatContextIfVisible();
  }
}

function refreshChatContextIfVisible(): void {
  if (isConvStreaming(state.activeDetail?.conversation.id)) return;
  const chatEl =
    document.getElementById("chat-main-container") ??
    document.getElementById("site-tab-agent-rail") ??
    document.getElementById("compare-agent-rail");
  if (chatEl) {
    renderChatPanel(chatEl, getChatActions());
  }
}

function stopTaskPolling(): void {
  if (taskPollTimer !== null) {
    window.clearInterval(taskPollTimer);
    taskPollTimer = null;
  }
  taskPollConvId = "";
}

function setConversationTasksAndNotify(
  convId: string,
  nextTasks: import("./types").AgentTaskCard[],
  opts?: { notifyTransitions?: boolean }
): void {
  const prevTasks = state.conversationTasks[convId] ?? [];
  if (opts?.notifyTransitions) {
    for (const nt of nextTasks) {
      const prev = prevTasks.find((p) => p.id === nt.id);
      if (prev && prev.status === "running" && nt.status !== "running") {
        if (nt.status === "completed") {
          showAppToast(t("chat.toast_task_completed", { goal: nt.goal }), "info");
        } else if (nt.status === "stopped" || nt.status === "cancelled") {
          showAppToast(t("chat.toast_task_failed", { goal: nt.goal }), "danger");
        }
      }
    }
  }
  state.conversationTasks[convId] = nextTasks;
  syncTaskPollingForConv(convId);
}

function syncTaskPollingForConv(convId: string): void {
  const hasRunning = (state.conversationTasks[convId] ?? []).some(
    (tk) => tk.status === "running"
  );
  if (!hasRunning || state.activeDetail?.conversation.id !== convId) {
    if (taskPollConvId === convId || !hasRunning) {
      stopTaskPolling();
    }
    return;
  }
  if (taskPollTimer !== null && taskPollConvId === convId) return;
  stopTaskPolling();
  taskPollConvId = convId;
  taskPollTimer = window.setInterval(() => {
    void (async () => {
      if (!state.activeDetail || state.activeDetail.conversation.id !== convId) {
        stopTaskPolling();
        return;
      }
      const next = await sidecarListTasks(convId);
      if (state.activeDetail?.conversation.id !== convId) {
        stopTaskPolling();
        return;
      }
      const prevSig = JSON.stringify(state.conversationTasks[convId] ?? []);
      const nextSig = JSON.stringify(next);
      setConversationTasksAndNotify(convId, next, { notifyTransitions: true });
      if (prevSig !== nextSig) {
        renderViewportRegion();
      }
    })();
  }, 1200);
}

async function persistMessageExtrasPatch(
  msgId: string,
  patch: Record<string, unknown>
): Promise<void> {
  if (!msgId) return;
  const targetMsg = state.activeDetail?.messages.find((m) => m.id === msgId);
  let baseObj: Record<string, unknown> = {};
  if (targetMsg?.extras_json) {
    try {
      const parsed = JSON.parse(targetMsg.extras_json);
      if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
        baseObj = parsed as Record<string, unknown>;
      }
    } catch {
      baseObj = {};
    }
  }
  const merged = { ...baseObj, ...patch };
  const serialized = JSON.stringify(merged);
  if (targetMsg) {
    targetMsg.extras_json = serialized;
    if ("email_draft" in patch) {
      targetMsg.email_draft = patch.email_draft as typeof targetMsg.email_draft;
    }
    if ("ui_cards" in patch) {
      targetMsg.ui_cards = patch.ui_cards as typeof targetMsg.ui_cards;
    }
    if ("proposals" in patch) {
      targetMsg.proposals = patch.proposals as typeof targetMsg.proposals;
    }
  }
  try {
    await apiUpdateMessageExtras(msgId, serialized);
  } catch {
    // Best-effort persistence; in-memory state stays updated
  }
}

async function withPendingTask(
  taskId: string,
  fn: () => Promise<void>
): Promise<void> {
  if (!taskId || state.pendingTaskIds[taskId]) return;
  state.pendingTaskIds[taskId] = true;
  renderViewportRegion();
  try {
    await fn();
  } finally {
    delete state.pendingTaskIds[taskId];
    renderViewportRegion();
  }
}

async function withPendingSettingsCard(
  cardId: string,
  fn: () => Promise<void>
): Promise<void> {
  if (!cardId || state.pendingSettingsCardIds[cardId]) return;
  state.pendingSettingsCardIds[cardId] = true;
  renderViewportRegion();
  try {
    await fn();
  } finally {
    delete state.pendingSettingsCardIds[cardId];
    renderViewportRegion();
  }
}

function handleComposeMailDelivered(): void {
  void refreshMailState().then(() => {
    renderRailRegion();
  });
}

function renderComposeModalRegion(): void {
  renderMailComposeModalOverlay({
    onChanged: () => {
      renderComposeModalRegion();
    },
    onClose: () => {
      state.mailComposeModalOpen = false;
      renderComposeModalRegion();
      scheduleWebviewLayoutSync();
    },
    onToast: showAppToast,
    onSent: handleComposeMailDelivered,
  });
}

function showAppToast(
  message: string,
  variant: "info" | "danger" = "info",
  durationMs = 2600
): void {
  if (isAppLocked()) return;
  const host = document.getElementById("region-toast");
  const clean = message.trim();
  if (!host || !clean) return;
  while (host.children.length >= 3) {
    host.firstElementChild?.remove();
  }
  const toast = document.createElement("div");
  toast.className = variant === "danger" ? "toast danger" : "toast";
  toast.textContent = clean;
  let gone = false;
  const dismiss = () => {
    if (gone) return;
    gone = true;
    toast.classList.add("leaving");
    setTimeout(() => toast.remove(), 180);
  };
  toast.addEventListener("click", dismiss);
  host.appendChild(toast);
  setTimeout(dismiss, durationMs);
}

function renderFeedbackModalRegion(): void {
  renderFeedbackModalOverlay({
    onChanged: () => {
      renderFeedbackModalRegion();
    },
    onClose: () => {
      closeFeedbackModal();
      renderFeedbackModalRegion();
      renderRailRegion();
    },
    onToast: (msg, tone) => {
      showAppToast(msg, tone);
    },
    onOpenProfileUnlock: () => {
      closeFeedbackModal();
      renderFeedbackModalRegion();
      state.profilePromptDismissed = false;
      openProfileGateOrOnboarding();
      renderRailRegion();
    },
    onOpenMailSettings: () => {
      closeFeedbackModal();
      renderFeedbackModalRegion();
      renderRailRegion();
      void openAddMailAccountSettings();
    },
    onOpenWebmailTab: async (url, title) => {
      await startDirectBrowsing(url, title);
    },
    onSaveReportTxt: async (filename, content, opts) => {
      const bytes = new TextEncoder().encode(content);
      const b64 = encodeBytesToBase64(bytes);
      const outcome = await saveExportedFileToDisk({
        filename,
        filterName: opts?.filterName || "Satz Feedback Report",
        extension: opts?.extension || "txt",
        mimeType: opts?.mimeType || "text/plain",
        contentB64: b64,
        bytes,
      });
      if (outcome.status === "saved") {
        showAppToast(
          t("feedback.report_saved_toast", {
            path: outcome.path || outcome.filename || filename,
          })
        );
      }
    },
  });
}

function openFeedbackDialog(opts?: {
  kind?: FeedbackKind;
  subject?: string;
  description?: string;
  includeTelemetry?: boolean;
  openExternal?: boolean;
}): void {
  openFeedbackModal(opts, () => {
    renderFeedbackModalRegion();
  });
  renderRailRegion();
  renderStatusLine();
  renderFeedbackModalRegion();
}

function renderAllRegions(): void {
  renderLockRegion();
  renderRailRegion();
  renderWorkspaceRegions();
  renderStatusLine();
  renderCommandBarOverlay(getStartScreenActions());
  renderHistoryView();
  renderComposeModalRegion();
  renderFeedbackModalRegion();
  renderOnboardingTour();
}

function renderWorkspaceRegions(): void {
  renderTopBarRegion();
  renderTabStripRegion();
  renderPasswordBarRegion();
  renderViewportRegion();
  renderStatusLine();
}

async function refreshPendingPasswords(): Promise<void> {
  if (!isPasswordsV2Enabled()) {
    state.pendingPasswords = [];
    renderPasswordBarRegion();
    return;
  }
  const res = await sidecarGetPendingLogins();
  if (res.ok) {
    if (!res.unlocked && res.locked_slot) {
      state.pendingPasswords = [{ ...res.locked_slot, locked: true }];
    } else {
      state.pendingPasswords = res.pending ?? [];
    }
    renderPasswordBarRegion();
  }
}

let passwordCopyIntervalId: number | null = null;

function clearPasswordManagerSensitiveState(): void {
  if (passwordCopyIntervalId !== null) {
    window.clearInterval(passwordCopyIntervalId);
    passwordCopyIntervalId = null;
  }
  state.passwordsList = [];
  state.passwordsNeverSave = [];
  state.passwordsSelectedId = null;
  state.passwordsMode = "view";
  state.passwordsReauthUntilMs = 0;
  state.passwordsReauthPromptFor = null;
  state.passwordsRevealedById = {};
  state.passwordsCopyCountdown = null;
  state.passwordsImportPreview = null;
  state.passwordsGenDraft = null;
  state.passwordsStatusMsg = "";
  state.passwordsDeleteConfirmId = null;
}

function startPasswordCopyCountdown(loginId: string, field: "password"): void {
  if (passwordCopyIntervalId !== null) {
    window.clearInterval(passwordCopyIntervalId);
    passwordCopyIntervalId = null;
  }
  state.passwordsCopyCountdown = { loginId, field, remainingSecs: 30 };
  passwordCopyIntervalId = window.setInterval(() => {
    const cur = state.passwordsCopyCountdown;
    if (!cur || cur.remainingSecs <= 1) {
      if (passwordCopyIntervalId !== null) {
        window.clearInterval(passwordCopyIntervalId);
        passwordCopyIntervalId = null;
      }
      state.passwordsCopyCountdown = null;
    } else {
      state.passwordsCopyCountdown = { ...cur, remainingSecs: cur.remainingSecs - 1 };
    }
    if (state.activeTabId === "passwords-lane") {
      renderViewportRegion();
    }
  }, 1000);
}

async function refreshPasswordsManagerState(): Promise<void> {
  if (!isPasswordsV2Enabled() || !state.knowledge.profile?.unlocked) {
    clearPasswordManagerSensitiveState();
    return;
  }
  const res = await sidecarListLogins({ sort: state.passwordsSort });
  if (!res.ok) return;
  state.passwordsList = res.logins;
  state.passwordsNeverSave = res.never_save;
  state.passwordsReauthUntilMs =
    res.reauth_grace_seconds > 0 ? Date.now() + res.reauth_grace_seconds * 1000 : 0;
  if (
    state.passwordsSelectedId &&
    !state.passwordsList.some((x) => x.id === state.passwordsSelectedId)
  ) {
    state.passwordsSelectedId = state.passwordsList[0]?.id ?? null;
  } else if (!state.passwordsSelectedId && state.passwordsList.length > 0) {
    state.passwordsSelectedId = state.passwordsList[0].id;
  }
  if (state.activeTabId === "passwords-lane") {
    renderViewportRegion();
  }
}

function getPasswordsLaneActions(): PasswordsLaneActions {
  return {
    onRefresh: async () => {
      await refreshPasswordsManagerState();
      renderViewportRegion();
    },
    onUnlockProfile: () => {
      state.profilePromptDismissed = false;
      openProfileGateOrOnboarding();
      renderAllRegions();
    },
    onOpenOriginUrl: (url, title) => {
      void handleOpenUrlAsTab(url, title || extractDomain(url), true);
    },
    onCreateLogin: async (payload) => {
      const res = await sidecarCreateLogin(payload);
      if (res.ok) {
        state.passwordsGenDraft = null;
        state.passwordsMode = "view";
        state.passwordsSelectedId = res.login?.id ?? null;
        state.passwordsStatusMsg = "";
        await refreshPasswordsManagerState();
        showAppToast(t("pw.mgr.saved_toast"), "info");
        renderViewportRegion();
        return true;
      }
      state.passwordsStatusMsg = res.error || t("pw.mgr.save_failed");
      showAppToast(state.passwordsStatusMsg, "danger");
      renderViewportRegion();
      return false;
    },
    onUpdateLogin: async (payload) => {
      const res = await sidecarUpdateLogin(payload);
      if (res.ok) {
        state.passwordsGenDraft = null;
        delete state.passwordsRevealedById[payload.id];
        state.passwordsMode = "view";
        state.passwordsStatusMsg = "";
        await refreshPasswordsManagerState();
        showAppToast(t("pw.mgr.updated_toast"), "info");
        renderViewportRegion();
        return true;
      }
      state.passwordsStatusMsg = res.error || t("pw.mgr.save_failed");
      showAppToast(state.passwordsStatusMsg, "danger");
      renderViewportRegion();
      return false;
    },
    onDeleteLogin: async (id) => {
      const res = await sidecarDeleteLogin(id);
      if (res.ok) {
        delete state.passwordsRevealedById[id];
        if (state.passwordsSelectedId === id) {
          state.passwordsSelectedId = null;
        }
        state.passwordsMode = "view";
        state.passwordsStatusMsg = "";
        await refreshPasswordsManagerState();
        showAppToast(t("pw.mgr.deleted_toast"), "info");
        renderViewportRegion();
        return true;
      }
      state.passwordsStatusMsg = res.error || t("pw.mgr.save_failed");
      showAppToast(state.passwordsStatusMsg, "danger");
      renderViewportRegion();
      return false;
    },
    onRevealLogin: async (id, pin) => {
      const res = await sidecarRevealLoginSecret(id, pin ?? "");
      if (res.ok && res.password !== undefined) {
        state.passwordsRevealedById[id] = {
          password: res.password,
          history: res.history ?? [],
        };
        if (res.reauth_grace_seconds && res.reauth_grace_seconds > 0) {
          state.passwordsReauthUntilMs = Date.now() + res.reauth_grace_seconds * 1000;
        }
        return { ok: true };
      }
      if (res.reauth_required) {
        return { ok: false, reauthRequired: true };
      }
      return { ok: false, error: res.error || t("pw.mgr.reauth_failed") };
    },
    onReauthWithPin: async (pin) => {
      const res = await sidecarReauthVault(pin);
      if (res.ok) {
        state.passwordsReauthUntilMs =
          Date.now() + (res.reauth_grace_seconds ?? 300) * 1000;
        return { ok: true };
      }
      return { ok: false, error: res.error || t("pw.mgr.reauth_failed") };
    },
    onCopyText: async (loginId, field, pin) => {
      if (field === "username") {
        const entry = state.passwordsList.find((x) => x.id === loginId);
        if (!entry) return { ok: false, error: t("pw.mgr.save_failed") };
        const copied = await apiCopySecretToClipboard(entry.username, 0);
        if (copied !== null) {
          showAppToast(t("pw.mgr.copied_user_toast"), "info");
          return { ok: true };
        }
        return { ok: false, error: t("pw.mgr.copy_failed") };
      }
      let secret = state.passwordsRevealedById[loginId]?.password;
      if (secret === undefined) {
        const rev = await sidecarRevealLoginSecret(loginId, pin ?? "");
        if (!rev.ok || rev.password === undefined) {
          if (rev.reauth_required) return { ok: false, reauthRequired: true };
          return { ok: false, error: rev.error || t("pw.mgr.reauth_failed") };
        }
        secret = rev.password;
      }
      const copied = await apiCopySecretToClipboard(secret, 30);
      if (copied !== null) {
        startPasswordCopyCountdown(loginId, "password");
        showAppToast(t("pw.mgr.copied_pw_toast"), "info");
        renderViewportRegion();
        return { ok: true };
      }
      return { ok: false, error: t("pw.mgr.copy_failed") };
    },
    onGeneratePassword: async (opts) => {
      const res = await sidecarGeneratePassword({
        mode: opts.mode,
        length: opts.length,
        word_count: opts.wordCount,
        digits: opts.digits,
        symbols: opts.symbols,
        avoid_ambiguous: opts.avoidAmbiguous,
      });
      if (res) {
        state.passwordsGenDraft = {
          mode: opts.mode,
          length: opts.length,
          wordCount: opts.wordCount,
          digits: opts.digits,
          symbols: opts.symbols,
          avoidAmbiguous: opts.avoidAmbiguous,
          password: res.password,
          entropyBits: res.entropy_bits,
          score: res.score,
          label: res.label,
        };
        renderViewportRegion();
      }
    },
    onPickAndPreviewCsv: async () => {
      const path = await apiPickPasswordImportCsvFile();
      if (!path) return;
      const prev = await sidecarPreviewPasswordCsvImport({ path });
      if (prev.ok) {
        state.passwordsImportPreview = prev;
        state.passwordsStatusMsg = "";
      } else {
        state.passwordsStatusMsg = prev.error || t("pw.mgr.import_failed");
      }
      renderViewportRegion();
    },
    onPreviewCsvText: async (csvText) => {
      const prev = await sidecarPreviewPasswordCsvImport({ csv_text: csvText });
      if (prev.ok) {
        state.passwordsImportPreview = prev;
        state.passwordsStatusMsg = "";
      } else {
        state.passwordsStatusMsg = prev.error || t("pw.mgr.import_failed");
      }
      renderViewportRegion();
    },
    onCommitCsvImport: async (previewId, policy, shred) => {
      const res = await sidecarCommitPasswordCsvImport({
        preview_id: previewId,
        conflict_policy: policy,
        shred_source: shred,
      });
      if (res.ok) {
        state.passwordsImportPreview = null;
        state.passwordsMode = "view";
        state.passwordsStatusMsg = "";
        await refreshPasswordsManagerState();
        showAppToast(
          t("pw.mgr.import_done_toast", {
            added: res.added ?? 0,
            updated: res.updated ?? 0,
          }),
          "info"
        );
        renderViewportRegion();
      } else {
        state.passwordsStatusMsg = res.error || t("pw.mgr.import_failed");
        renderViewportRegion();
      }
    },
    onDiscardCsvImport: async (previewId) => {
      await sidecarDiscardPasswordCsvImport(previewId);
      state.passwordsImportPreview = null;
      renderViewportRegion();
    },
    onExportCsv: async (pin) => {
      const res = await sidecarExportPasswordsCsv(pin ?? "");
      if (res.ok && res.csv !== undefined) {
        const fname = res.filename || "satz-passwords.csv";
        const blob = new Blob([res.csv], { type: "text/csv;charset=utf-8" });
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = fname;
        document.body.appendChild(a);
        a.click();
        a.remove();
        window.setTimeout(() => URL.revokeObjectURL(url), 1000);
        state.passwordsMode = "view";
        state.passwordsStatusMsg = "";
        showAppToast(t("pw.mgr.exported_toast", { count: res.count ?? 0 }), "info");
        renderViewportRegion();
        return { ok: true };
      }
      if (res.reauth_required) {
        return { ok: false, reauthRequired: true, error: res.error || t("pw.mgr.reauth_failed") };
      }
      state.passwordsStatusMsg = res.error || t("pw.mgr.reauth_failed");
      showAppToast(state.passwordsStatusMsg, "danger");
      renderViewportRegion();
      return { ok: false, error: res.error };
    },
    onRemoveNeverSave: async (origin) => {
      await sidecarRemoveNeverSave(origin);
      await refreshPasswordsManagerState();
      renderViewportRegion();
    },
  };
}

function renderPasswordBarRegion(): void {
  renderPasswordSaveBar({
    onCommit: (pendingId, opts) => {
      const target = state.pendingPasswords.find((it) => it.pending_id === pendingId);
      void (async () => {
        const res = await sidecarCommitPendingLogin({
          pending_id: pendingId,
          username: opts.username,
          create_new: opts.createNew,
          login_id: opts.loginId,
        });
          if (res.ok) {
            delete state.pendingPasswordChoiceById[pendingId];
            state.pendingPasswords = state.pendingPasswords.filter((it) => it.pending_id !== pendingId);
            renderPasswordBarRegion();
            void refreshPasswordsManagerState();
          const host = target?.host || target?.origin || "";
          showAppToast(
            res.action === "updated" ? t("pw.bar.updated_toast", { host }) : t("pw.bar.saved_toast", { host }),
            "info"
          );
          if (state.activeDetail) {
            const activeTab = state.activeDetail.tabs.find((tb) => tb.id === state.activeTabId);
            if (activeTab?.url) {
              const matched = await sidecarMatchPasswordForUrl(activeTab.url);
              state.tabCanFillLogin[activeTab.id] = matched;
              renderTopBarRegion();
            }
          }
        } else if (res.error) {
          showAppToast(res.error, "danger");
        }
      })();
    },
    onDismiss: (pendingId) => {
      delete state.pendingPasswordChoiceById[pendingId];
      state.pendingPasswords = state.pendingPasswords.filter((it) => it.pending_id !== pendingId);
      renderPasswordBarRegion();
      void sidecarDismissPendingLogin(pendingId);
    },
    onNeverSave: (pendingId, origin) => {
      const target = state.pendingPasswords.find((it) => it.pending_id === pendingId);
      delete state.pendingPasswordChoiceById[pendingId];
      state.pendingPasswords = state.pendingPasswords.filter((it) => it.pending_id !== pendingId);
      renderPasswordBarRegion();
      void (async () => {
        const res = await sidecarNeverSavePendingLogin({ pending_id: pendingId, origin });
        if (res.ok) {
          showAppToast(
            t("pw.bar.never_saved_toast", { host: target?.host || origin }),
            "info"
          );
        }
      })();
    },
    onUnlock: () => {
      state.profilePromptDismissed = false;
      openProfileGateOrOnboarding();
      renderAllRegions();
    },
  });
  renderNotifPermBarRegion();
}

function renderNotifPermBarRegion(): void {
  renderNotifPermBar({
    onSyncChrome: () => {
      syncChromeContainer();
    },
    onAfterResolve: () => {
      renderTopBarRegion();
      if (isSettingsSurfaceVisible()) {
        renderViewportRegion();
      }
    },
  });
}

async function handleToggleBrainView(): Promise<void> {
  state.showBrainView = !state.showBrainView;
  if (state.showBrainView) {
    state.showKnowledgeView = false;
    const kb = await sidecarFetchKnowledge();
    if (kb) state.knowledge = kb;
  } else {
    state.highlightedBrainSlug = null;
  }
  renderAllRegions();
}

function renderRailRegion(): void {
  renderRail({
    onOpenHome: () => {
      resetToNewConversation(false);
    },
    onSelectConversation: (id) => {
      void selectConversation(id);
    },
    onSelectMailAccount: (convId, accountId) => {
      state.mailActiveAccountId = accountId;
      state.mailSearchRows = null;
      void selectConversation(convId);
    },
    onNewConversation: () => {
      resetToNewConversation(true);
    },
    onTogglePin: async (id) => {
      await apiPinConversation(id);
      await refreshLists();
      if (state.activeDetail?.conversation.id === id) {
        state.activeDetail = await apiGetConversation(id);
      }
      renderRailRegion();
    },
    onPinBookmark: async (bookmark) => {
      const existingConv = findConversationForBookmarkUrl(bookmark.url);
      if (existingConv) {
        await apiPinConversation(existingConv.id);
        await refreshLists();
        if (state.activeDetail?.conversation.id === existingConv.id) {
          state.activeDetail = await apiGetConversation(existingConv.id);
        }
        renderRailRegion();
        return;
      }
      const url = normalizeUrl(bookmark.url);
      const title = (bookmark.title || "").trim() || extractDomain(url);
      const conv = await apiCreateConversation(title, "direct");
      await apiOpenTab(conv.id, url, title);
      await apiPinConversation(conv.id);
      await refreshLists();
      renderRailRegion();
    },
    onBookmarkConversation: (id) => {
      void handleBookmarkConversation(id);
    },
    onRenameConversation: async (id, newTitle) => {
      await apiRenameConversation(id, newTitle);
      await refreshLists();
      if (state.activeDetail?.conversation.id === id) {
        state.activeDetail = await apiGetConversation(id);
      }
      renderRailRegion();
    },
    onRenameBookmark: async (id, newTitle) => {
      await apiRenameBookmark(id, newTitle);
      await refreshLists();
      renderRailRegion();
    },
    onToggleArchive: async (id, archived) => {
      await apiArchiveConversation(id, archived);
      await refreshLists();
      if (state.activeDetail?.conversation.id === id && archived) {
        state.activeDetail = null;
      }
      renderAllRegions();
      scheduleWebviewLayoutSync();
    },
    onDeleteConversation: async (id) => {
      await apiDeleteConversation(id);
      await refreshLists();
      if (state.activeDetail?.conversation.id === id) {
        state.activeDetail = null;
      }
      renderAllRegions();
      scheduleWebviewLayoutSync();
    },
    onOpenBookmark: (url) => {
      void startDirectBrowsing(url, undefined, "bookmark");
    },
    onOpenBookmarkInNewTab: (url, title) => {
      if (state.activeDetail && state.activeDetail.conversation.origin !== "mail") {
        void handleOpenUrlAsTab(url, title || extractDomain(url), false, "bookmark");
      } else {
        void startDirectBrowsing(url, title, "bookmark");
      }
    },
    onBookmarkCurrent: () => {
      void handleBookmarkCurrentPage();
    },
    onRemoveBookmark: async (id) => {
      await apiRemoveBookmark(id);
      await refreshLists();
      renderRailRegion();
    },
    onReorderBookmarks: (bookmarkIds) => {
      renderRailRegion();
      void apiReorderBookmarks(bookmarkIds);
    },
    onOpenHistoryView: () => {
      state.profileMenuOpen = false;
      renderRailRegion();
      openHistoryView();
    },
    onOpenProfilePhotoSettings: () => {
      // v0.43: rail profile menu "Add a photo" / "Change photo" opens Settings > Profiles at the photo control.
      state.profileMenuOpen = false;
      state.settingsAccordionOpen.profiles = true;
      requestProfilePhotoFocus();
      void openSettingsConversation("settings-manual");
    },
    onOpenBrainView: () => {
      void handleToggleBrainView();
    },
    onOpenCommandBar: () => {
      handleToggleCommandBar();
    },
    onOpenKnowledgeView: async () => {
      if (state.activeDetail?.conversation.origin === "settings" && !state.showBrainView) {
        resetToNewConversation();
        return;
      }
      await openSettingsConversation("chat");
    },
    onOpenProfileUnlock: () => {
      state.profilePromptDismissed = false;
      state.onboardingStep = null;
      if (isGuestSession() && (state.knowledge.profile?.profiles.length ?? 0) === 0) {
        // v0.42 D4: 0 profiles, guest session: create a profile from here and offer to keep the chats.
        state.onboardingStep = "welcome";
        state.onboardingMode = "create";
        state.profilePromptOpen = true;
        renderProfilePromptOrOnboarding();
        renderRailRegion();
        scheduleWebviewLayoutSync();
        return;
      }
      if (isGuestSession()) {
        enterLockedState("startup");
        return;
      }
      openProfileGateOrOnboarding();
      renderRailRegion();
    },
    onReplayOnboardingTour: () => {
      startOnboardingTourFromHome();
    },
    onOpenFeedbackModal: () => {
      openFeedbackDialog();
    },
    onInstallAppUpdate: () => {
      void runAppUpdateInstall();
    },
    onChangeAppearance: () => {
      applyUiPreferences();
      syncLocalAppPrefsToSidecar();
      renderRailRegion();
      renderViewportRegion();
      scheduleWebviewLayoutSync();
      renderStatusLine();
    },
    onLockProfile: async () => {
      await lockProfileFromUserAction();
    },
  });
}

async function handleTranslateTab(tabId: string, force = false): Promise<void> {
  const tab = state.activeDetail?.tabs.find((t) => t.id === tabId);
  if (!tab || !tab.url || tab.kind !== "site") return;
  const cur = state.tabTranslationState[tabId];
  if (cur?.status === "translating") return;

  if (!force && cur?.status === "translated" && cur.url === tab.url) {
    const nextShowing = cur.showingTranslated === false;
    const res = await apiApplyTabTranslationSegments(
      tabId,
      nextShowing ? "reapply" : "restore"
    );
    if (res.ok) {
      cur.showingTranslated = nextShowing;
      renderTopBarRegion();
      return;
    }
  }

  const targetLang = state.contentTranslationConfig?.primary_language || "en";
  state.tabTranslationState[tabId] = {
    status: "translating",
    url: tab.url,
    targetLang,
    blocksDone: 0,
    blocksTotal: 0,
  };
  renderTopBarRegion();

  const dom = await apiExtractTabTranslationDom(tabId);
  if (!dom.ok) {
    state.tabTranslationState[tabId] = {
      status: "error",
      url: tab.url,
      errorMsg: dom.error || "DOM extraction failed",
    };
    renderTopBarRegion();
    return;
  }

  if (dom.already_extracted && dom.has_cached_translation && !force) {
    const nextShowing = dom.showing_translated === false;
    const res = await apiApplyTabTranslationSegments(
      tabId,
      nextShowing ? "reapply" : "restore"
    );
    if (res.ok) {
      state.tabTranslationState[tabId] = {
        status: "translated",
        url: tab.url,
        sourceLang: cur?.sourceLang || dom.html_lang || "?",
        targetLang: cur?.targetLang || targetLang,
        showingTranslated: nextShowing,
        blocksDone: dom.block_count ?? dom.blocks?.length ?? 0,
        blocksTotal: dom.block_count ?? dom.blocks?.length ?? 0,
      };
      renderTopBarRegion();
      return;
    }
  }

  const blocks = dom.blocks ?? [];
  if (blocks.length === 0) {
    state.tabTranslationState[tabId] = { status: "idle", url: tab.url };
    renderTopBarRegion();
    return;
  }

  state.tabTranslationState[tabId] = {
    status: "translating",
    url: tab.url,
    sourceLang: dom.html_lang || undefined,
    targetLang,
    blocksDone: 0,
    blocksTotal: blocks.length,
  };
  renderTopBarRegion();

  let doneCount = 0;
  let applyChain: Promise<void> = Promise.resolve();
  let detectedSource = dom.html_lang || "?";
  let resolvedTarget = targetLang;
  let modelUsed = "";

  const finalEv = await sidecarTranslatePageStream(
    {
      url: dom.url || tab.url,
      title: dom.title || tab.title || "",
      html_lang: dom.html_lang || "",
      blocks,
      force,
    },
    (ev) => {
      if (ev.source_lang) detectedSource = ev.source_lang;
      if (ev.target_lang) resolvedTarget = ev.target_lang;
      if (ev.model) modelUsed = ev.model;

      if (ev.phase === "batch" && ev.translations) {
        const segMap = ev.translations;
        const nApplied = Object.keys(segMap).length;
        if (nApplied > 0) {
          applyChain = applyChain.then(async () => {
            await apiApplyTabTranslationSegments(tabId, "apply", segMap);
            doneCount += nApplied;
            const liveSt = state.tabTranslationState[tabId];
            if (liveSt && liveSt.status === "translating") {
              liveSt.blocksDone = Math.min(blocks.length, doneCount);
              liveSt.sourceLang = detectedSource;
              liveSt.targetLang = resolvedTarget;
              renderTopBarRegion();
            }
          });
        }
      }
    }
  );

  await applyChain;

  if (finalEv.skipped_allowed) {
    state.tabTranslationState[tabId] = {
      status: "allowed_notice",
      url: tab.url,
      sourceLang: finalEv.source_lang || detectedSource,
      targetLang: finalEv.target_lang || resolvedTarget,
    };
  } else if (finalEv.ok === false || finalEv.phase === "error") {
    state.tabTranslationState[tabId] = {
      status: "error",
      url: tab.url,
      errorMsg: finalEv.error || "translation failed",
    };
  } else {
    state.tabTranslationState[tabId] = {
      status: "translated",
      url: tab.url,
      sourceLang: finalEv.source_lang || detectedSource,
      targetLang: finalEv.target_lang || resolvedTarget,
      showingTranslated: true,
      model: finalEv.model || modelUsed,
      blocksDone: blocks.length,
      blocksTotal: blocks.length,
    };
  }
  renderTopBarRegion();
  renderStatusLine();
}

async function openNotesWorkspace(noteId?: string): Promise<void> {
  const notesConv =
    state.conversations.find((c) => c.origin === "notes") ??
    (await apiEnsureNotesConversation());
  if (noteId) {
    state.notesSelectedId = noteId;
  }
  await selectConversation(notesConv.id, {
    targetTabId: "chat",
    skipRender: true,
  });
  await refreshNotesWorkspace(true);
  renderAllRegions();
}

function getAudioUiCallbacks(): AudioUiCallbacks {
  return {
    onRenderAll: () => {
      renderAllRegions();
    },
    onRenderChrome: () => {
      renderRailRegion();
      renderTopBarRegion();
      renderTabStripRegion();
    },
    onRenderViewport: () => {
      renderViewportRegion();
    },
    onSyncWebviews: () => {
      scheduleWebviewLayoutSync();
    },
    onOpenNoteById: async (noteId: string) => {
      await openNotesWorkspace(noteId);
    },
    onOpenSettingsModels: async () => {
      await openSettingsConversation("settings-manual");
    },
    onPromptUnlock: () => {
      state.profilePromptDismissed = false;
      openProfileGateOrOnboarding();
      renderAllRegions();
    },
    onToast: (msg, variant = "info") => {
      showAppToast(msg, variant);
    },
  };
}

function getNotesViewActions() {
  return {
    onRefreshNotes: async (preserveSelection = true) => {
      await refreshNotesWorkspace(preserveSelection);
      renderRailRegion();
      renderTabStripRegion();
      renderViewportRegion();
    },
    onCreateManualNote: async () => {
      const res = await sidecarSaveNoteV2({
        mode: "manual",
        kind: "note",
        schema_version: 2,
        title: "",
      });
      if (res.ok && res.note) {
        state.notesSelectedId = res.note.note_id;
        state.notesActiveDetail = res.note;
        await refreshNotesWorkspace(true);
        renderRailRegion();
        renderTabStripRegion();
        renderViewportRegion();
        notesEditorApi.focusEnd();
      } else {
        showAppToast(res.error || t("notes.status_error"), "danger");
      }
    },
    onStartRecording: async (mode: "meeting" | "thought") => {
      await startRecordingFlow(mode, getAudioUiCallbacks(), {
        conversationId: state.activeDetail?.conversation.id ?? "",
      });
    },
    onPauseResumeRecording: () => {
      void pauseOrResumeRecordingFlow(getAudioUiCallbacks());
    },
    onStopRecording: () => {
      void stopRecordingFlow(getAudioUiCallbacks());
    },
    onClipActivePageToNote: (noteId: string) => {
      const openSite = state.activeDetail?.tabs.find((tab) => tab.kind === "site" && tab.is_open);
      if (!openSite) {
        showAppToast(t("notes.empty_search"), "info");
        return;
      }
      void handleClipTabToNote(openSite.id, noteId);
    },
    onSelectNote: async (noteId: string) => {
      state.notesSelectedId = noteId;
      const res = await sidecarGetNoteDetailV2(noteId);
      if (res.ok && res.note) {
        state.notesActiveDetail = res.note;
      }
      renderViewportRegion();
    },
    onDeleteNote: async (noteId: string) => {
      const res = await sidecarBulkNotesAction({ note_ids: [noteId], action: "soft_delete" });
      if (res.ok) {
        if (state.notesSelectedId === noteId) {
          state.notesSelectedId = null;
          state.notesActiveDetail = null;
        }
        await refreshNotesWorkspace(false);
        renderAllRegions();
      } else {
        showAppToast(res.error || t("notes.status_error"), "danger");
      }
    },
    onExportNote: async (opts: {
      note: import("./types").NoteDetail;
      action: NoteExportAction;
      confirmedPrivate?: boolean;
      anchor?: { x: number; y: number; w: number; h: number };
    }) => {
      await handleExportNoteAction(opts);
    },
    onDraftFollowUpEmail: (note: { title: string; summary: string; action_items: Array<{ text: string; done: boolean }> }) => {
      const openTasks = (note.action_items ?? []).filter((a) => !a.done && a.text.trim());
      const parts: string[] = [];
      if (note.summary.trim()) {
        parts.push(note.summary.trim());
      }
      if (openTasks.length > 0) {
        parts.push("Next steps:\n" + openTasks.map((a) => `- ${a.text.trim()}`).join("\n"));
      }
      void openComposeTab({
        subject: `Follow-up: ${note.title || t("notes.untitled")}`,
        body: parts.join("\n\n"),
      });
    },
    onOpenSourceUrl: (url: string, title: string) => {
      void handleOpenUrlAsTab(url, title, true);
    },
    onUnlockProfile: async (profileId: string, pin: string) => {
      await performProfileUnlockOrCreate({
        mode: "unlock",
        profileId,
        pin,
        closeModalOnSuccess: false,
      });
      await refreshNotesWorkspace(true);
      renderAllRegions();
    },
    onUnlockProfileKeychain: async (profileId: string) => {
      await performProfileUnlockOrCreate({
        mode: "keychain",
        profileId,
        pin: "",
        closeModalOnSuccess: false,
      });
      await refreshNotesWorkspace(true);
      renderAllRegions();
    },
    onCreateProfile: async (name: string, pin: string) => {
      await performProfileUnlockOrCreate({
        mode: "create",
        name,
        pin,
        closeModalOnSuccess: false,
      });
      await refreshNotesWorkspace(true);
      renderAllRegions();
    },
    onImportProfileFile: async (bundleB64: string, pin: string, localPin = "") => {
      await performProfileUnlockOrCreate({
        mode: "import",
        bundleB64,
        pin,
        localPin,
        closeModalOnSuccess: false,
      });
      await refreshNotesWorkspace(true);
      renderAllRegions();
    },
    onToast: (msg: string, variant: "info" | "danger" = "info") => {
      showAppToast(msg, variant);
    },
  };
}

async function handleFillShortcutForActiveTab(): Promise<void> {
  if (!state.activeDetail || state.activeTabId === "chat") return;
  const tab = state.activeDetail.tabs.find((tb) => tb.id === state.activeTabId && tb.is_open);
  if (!tab || tab.kind !== "site" || !tab.url) return;

  if (!isPasswordsV2Enabled()) {
    await apiAutofillTabCredentials(tab.id, false);
    return;
  }
  if (!state.knowledge.profile?.unlocked) {
    state.profilePromptDismissed = false;
    openProfileGateOrOnboarding();
    renderAllRegions();
    return;
  }
  const match = await sidecarMatchLogins(tab.url);
  if (match) state.tabLoginMatches[tab.id] = match;
  if (match && match.primary.length === 1 && match.related.length === 0) {
    const filled = await apiAutofillTabCredentials(tab.id, false, match.primary[0].id);
    if (filled) showAppToast(t("pw.fill.filled_toast"), "info");
    return;
  }
  state.loginChooserOpen = true;
  state.loginChooserTabId = tab.id;
  renderTopBarRegion();
  scheduleWebviewLayoutSync();
}

function renderTopBarRegion(): void {
  renderTopBar({
    onNavTab: (tabId, action) => {
      void apiControlTab(tabId, action);
    },
    onNavigateAddress: (tabId, rawVal, navOpts) => {
      void (async () => {
        if (!state.activeDetail) return;
        const targetUrl = normalizeUrl(rawVal);
        if (isSearchLikeAddressInput(rawVal)) {
          // v0.41: address text that became a search is also a web_search query.
          void sidecarHistoryRecordQuery(rawVal, "web_search", state.activeDetail.conversation.id);
        }
        recordClientTelemetry("nav", "address_bar", {
          metrics: { domain: extractDomain(targetUrl) },
        });
        void sidecarLogBehaviorEvent({
          event_type: "typed_url",
          domain: extractDomain(targetUrl),
          url: targetUrl,
          query: rawVal.trim().slice(0, 200),
          subject_type: "url",
          subject_key: extractDomain(targetUrl) || targetUrl,
          weight: 2.5,
          provenance: "user_typed",
        });
        await apiNavigateTab(tabId, targetUrl, navOpts?.navSource ?? "typed");
        state.activeDetail = await apiGetConversation(
          state.activeDetail.conversation.id
        );
        await refreshLists();
        renderRailRegion();
        renderTopBarRegion();
        renderTabStripRegion();
        renderViewportRegion();
        renderStatusLine();
        if (state.activeTabId === tabId && !state.commandBarOpen) {
          void apiFocusWebview(tabId);
        }
      })();
    },
    onSwitchToTab: (tabId) => {
      if (!state.activeDetail?.tabs.some((tb) => tb.id === tabId && tb.is_open)) return;
      state.compareMode = false;
      state.activeTabId = tabId;
      syncDefaultAgentRailForActiveView();
      renderWorkspaceRegions();
    },
    onTranslateTab: (tabId, force = false) => {
      void handleTranslateTab(tabId, force);
    },
    onWatchTab: (tabId) => {
      const tab = state.activeDetail?.tabs.find((t) => t.id === tabId);
      if (tab && state.activeDetail) {
        void handleWatchTarget(
          state.activeDetail.conversation.id,
          tab.url,
          tab.title || extractDomain(tab.url)
        );
      }
    },
    onClipTabToNote: (tabId) => {
      void handleClipTabToNote(tabId);
    },
    onAutofillTab: (tabId, loginId) => {
      state.loginChooserOpen = false;
      state.loginChooserTabId = null;
      renderTopBarRegion();
      scheduleWebviewLayoutSync();
      void apiAutofillTabCredentials(tabId, false, loginId).then((filled) => {
        if (filled && isPasswordsV2Enabled()) {
          showAppToast(t("pw.fill.filled_toast"), "info");
        }
      });
    },
    onToggleFillChooser: (tabId) => {
      const opening = !(state.loginChooserOpen && state.loginChooserTabId === tabId);
      state.loginChooserOpen = opening;
      state.loginChooserTabId = opening ? tabId : null;
      state.recPopoverOpen = false;
      state.openCodesPopoverTabId = null;
      renderTopBarRegion();
      scheduleWebviewLayoutSync();
      if (opening) {
        const tab = state.activeDetail?.tabs.find((tb) => tb.id === tabId);
        if (tab?.url) {
          void sidecarMatchLogins(tab.url).then((m) => {
            if (!m) return;
            state.tabLoginMatches[tabId] = m;
            if (state.loginChooserOpen && state.loginChooserTabId === tabId) {
              renderTopBarRegion();
            }
          });
        }
      }
    },
    onGeneratePasswordTab: (tabId) => {
      state.loginChooserOpen = false;
      state.loginChooserTabId = null;
      renderTopBarRegion();
      scheduleWebviewLayoutSync();
      void apiFillGeneratedPasswordInTab(tabId).then((ok) => {
        if (ok) {
          showAppToast(t("pw.fill.generated_toast"), "info");
          void refreshPendingPasswords();
        }
      });
    },
    onOpenPasswordsLane: () => {
      state.loginChooserOpen = false;
      state.loginChooserTabId = null;
      renderTopBarRegion();
      scheduleWebviewLayoutSync();
      void openSettingsConversation(isPasswordsV2Enabled() ? "passwords-lane" : "settings-manual");
    },
    onUnlockForPasswords: () => {
      state.loginChooserOpen = false;
      state.loginChooserTabId = null;
      state.profilePromptDismissed = false;
      openProfileGateOrOnboarding();
      renderAllRegions();
    },
    onToggleCodesPopover: (tabId) => {
      const opening = state.openCodesPopoverTabId !== tabId;
      state.openCodesPopoverTabId = opening ? tabId : null;
      if (opening) {
        const tab = state.activeDetail?.tabs.find((t) => t.id === tabId);
        if (tab?.url) {
          void sidecarLogBehaviorEvent({
            event_type: "codes_check",
            domain: extractDomain(tab.url),
            url: tab.url,
          });
        }
      }
      renderTopBarRegion();
    },
    onToggleSiteNotifMenu: (tabId) => {
      const opening = state.siteNotifMenuOpenTabId !== tabId;
      state.siteNotifMenuOpenTabId = opening ? tabId : null;
      state.loginChooserOpen = false;
      state.recPopoverOpen = false;
      state.openCodesPopoverTabId = null;
      renderTopBarRegion();
      scheduleWebviewLayoutSync();
      if (opening) {
        const tab = state.activeDetail?.tabs.find((tb) => tb.id === tabId);
        if (tab?.url) {
          void syncTabNotificationPermission(tab.id, tab.url).then(() => {
            if (state.siteNotifMenuOpenTabId === tabId) renderTopBarRegion();
          });
        }
      }
    },
    onSetSiteNotifPerm: (tabId, origin, perm) => {
      state.siteNotifMenuOpenTabId = null;
      void applySiteNotificationPermissionChange(origin, perm).then(() => {
        state.tabNotifPermByTab[tabId] = { origin, state: perm };
        if (perm === "block") {
          showAppToast(t("notif.muted_site_toast", { site: extractDomain(origin) }), "info");
        }
        renderTopBarRegion();
        scheduleWebviewLayoutSync();
        if (isSettingsSurfaceVisible()) {
          renderViewportRegion();
        }
      });
    },
    onRunComparer: () => {
      void handleRunComparer("compare these");
    },
    onExitCompare: () => {
      state.compareMode = false;
      syncDefaultAgentRailForActiveView();
      renderWorkspaceRegions();
    },
    onToggleCompareMode: () => {
      handleToggleCompareMode();
    },
    onToggleAgentRail: () => {
      toggleAgentRail();
    },
    onNewTab: () => {
      void handleCreateNewTab();
    },
    onOpenCommandBar: () => {
      handleToggleCommandBar();
    },
    onClearDrivesSearch: () => {
      if (!state.drivesSearchQuery) return;
      state.drivesSearchQuery = "";
      void refreshDrivesState(true);
    },
    onToggleRecMenu: () => {
      state.recPopoverOpen = !state.recPopoverOpen;
      renderTopBarRegion();
      scheduleWebviewLayoutSync();
    },
    onStartRecording: (mode, sourceUrl, sourceTitle) => {
      void startRecordingFlow(mode, getAudioUiCallbacks(), {
        sourceUrl: sourceUrl ?? "",
        sourceTitle: sourceTitle ?? "",
        conversationId: state.activeDetail?.conversation.id ?? "",
      });
    },
    onPauseResumeRecording: () => {
      void pauseOrResumeRecordingFlow(getAudioUiCallbacks());
    },
    onStopRecording: () => {
      void stopRecordingFlow(getAudioUiCallbacks());
    },
    onOpenRecordingNote: (noteId) => {
      void openNotesWorkspace(noteId);
    },
  });
}

function selectMailAccountFilter(accountId: string | null): void {
  state.mailActiveAccountId = accountId;
  state.mailSearchRows = null;
  state.mailSelectedRowIdx = 0;
  if (!state.activeTabId.startsWith("lane:") && state.activeTabId !== "chat") {
    state.activeTabId = `lane:${state.mailActiveLane || "inbox"}`;
  }
  void (async () => {
    await refreshMailState();
    renderAllRegions();
  })();
}

async function refreshTelemetrySummaryState(): Promise<void> {
  const today = getLocalDateString();
  const tzOffsetMin = getLocalTzOffsetMinutes();
  const [tel, evalSum] = await Promise.all([
    sidecarFetchTelemetrySummary(),
    sidecarFetchEvalLogsSummary({
      startDate: today,
      endDate: today,
      tzOffsetMin,
    }),
  ]);
  if (tel && tel.ok) {
    state.telemetrySummary = tel;
    state.telemetryEnabledDraft = Boolean(tel.instance?.hosted_sync_enabled);
    state.telemetryEndpointDraft = tel.instance?.hosted_endpoint ?? "";
  }
  if (evalSum && evalSum.ok) {
    state.evalLogsSummary = evalSum;
  }
}

async function loadSettingsPanelData(forceModelSync = false): Promise<void> {
  if (isHistoryV1Enabled()) await loadHistorySettings();
  const today = getLocalDateString();
  const tzOffsetMin = getLocalTzOffsetMinutes();
  const [kb, docRoles, mCfg, gStatus, dStatus, pol, provReg, trCfg, telSum, evalSum, lockCfg, persCfg] = await Promise.all([
    sidecarFetchKnowledge(),
    sidecarFetchDoctor(),
    sidecarGetModelConfig(),
    sidecarFetchGoogleOAuthStatus(),
    sidecarFetchDrivesStatus(),
    sidecarFetchRoutingPolicy(),
    sidecarGetProviders(),
    sidecarGetTranslationConfig(),
    sidecarFetchTelemetrySummary(),
    sidecarFetchEvalLogsSummary({
      startDate: today,
      endDate: today,
      tzOffsetMin,
    }),
    sidecarGetAutolockSettings(),
    sidecarGetPersonalizationSettings(),
  ]);
  if (lockCfg) applyLockSettingsToMonitor(lockCfg);
  if (persCfg) state.personalizationSettings = persCfg;
  if (kb) state.knowledge = kb;
  state.doctorRoles = docRoles;
  if (mCfg) {
    syncConfiguredChatModel(mCfg, forceModelSync);
    ensureHfDownloadPolling();
  }
  state.googleOAuthStatus = gStatus;
  if (dStatus) state.drivesStatus = dStatus;
  if (pol && pol.ok) state.routingPolicy = pol;
  if (telSum && telSum.ok) {
    state.telemetrySummary = telSum;
    if (state.telemetryEnabledDraft === null) {
      state.telemetryEnabledDraft = Boolean(telSum.instance?.hosted_sync_enabled);
    }
    if (!state.telemetryEndpointDraft) {
      state.telemetryEndpointDraft = telSum.instance?.hosted_endpoint ?? "";
    }
  }
  if (evalSum && evalSum.ok) {
    state.evalLogsSummary = evalSum;
  }
  if (kb?.profile && !kb.profile.unlocked) {
    state.providerRegistry = null;
    state.contentTranslationConfig = null;
  } else {
    if (provReg) state.providerRegistry = provReg;
    if (trCfg && trCfg.ok) state.contentTranslationConfig = trCfg;
  }
  await Promise.all([
    refreshMailState(),
    syncAppI18nState(true, true),
    refreshNotificationSettingsAndPerms(),
  ]);
  if (state.knowledge.profile?.unlocked) {
    try {
      await refreshNewsState("settings");
      if (state.activeDetail?.conversation.origin === "news_settings") {
        await seedNewsSettingsOnboardingIfEmpty(state.activeDetail.conversation.id);
      }
    } catch {
      // Non-fatal if sidecar warming
    }
  }
  syncLocalAppPrefsToSidecar();
}

async function openSettingsConversation(
  targetTab = "chat",
  opts?: { seedNewsOnboard?: boolean }
): Promise<void> {
  const settingsConv =
    state.conversations.find((c) => c.origin === "settings") ??
    (await apiEnsureSettingsConversation());
  if (state.activeDetail?.conversation.id === settingsConv.id && !opts?.seedNewsOnboard) {
    state.showKnowledgeView = false;
    state.showBrainView = false;
    state.compareMode = false;
    state.activeTabId = targetTab;
    renderAllRegions();
    if (targetTab === "settings-manual") {
      void loadSettingsPanelData().then(() => renderAllRegions());
    } else if (targetTab === "passwords-lane") {
      void refreshPasswordsManagerState().then(() => renderAllRegions());
    } else if (targetTab === "news-settings-manual") {
      void refreshNewsState("settings")
        .catch(() => {})
        .then(() => renderAllRegions());
    }
    return;
  }
  await selectConversation(settingsConv.id);
  try {
    await refreshNewsState("settings");
  } catch {
    // Profile may be locked
  }
  if (targetTab !== "chat") {
    state.activeTabId = targetTab;
    state.compareMode = false;
    renderAllRegions();
    if (targetTab === "settings-manual") {
      await loadSettingsPanelData();
    } else if (targetTab === "passwords-lane") {
      await refreshPasswordsManagerState();
    } else if (targetTab === "news-settings-manual") {
      try {
        await refreshNewsState("settings");
      } catch {
        // Profile may be locked
      }
    }
    if (
      state.activeDetail?.conversation.origin === "settings" &&
      state.activeTabId === targetTab
    ) {
      renderAllRegions();
    }
    return;
  }
  if (opts?.seedNewsOnboard) {
    await seedNewsSettingsOnboardingIfEmpty(settingsConv.id);
  }
  renderAllRegions();
}

async function seedNewsSettingsOnboardingIfEmpty(convId: string): Promise<void> {
  const detail = state.activeDetail;
  if (
    !detail ||
    detail.conversation.id !== convId ||
    detail.messages.length > 0 ||
    !state.knowledge.profile?.unlocked
  ) {
    return;
  }
  const ob = await sidecarFetchNewsSettingsOnboard();
  if (!ob.ok || !ob.needs_onboarding || !ob.prompt_text) {
    return;
  }
  if ((state.activeDetail?.messages.length ?? 0) > 0) return;
  const savedMsg = await apiAddMessage(
    convId,
    "assistant",
    ob.prompt_text,
    "news-settings-onboard",
    JSON.stringify([]),
    null,
    null,
    null,
    JSON.stringify({ ui_cards: ob.ui_cards ?? [] })
  );
  if (ob.ui_cards && ob.ui_cards.length > 0) {
    state.messageUiCards[savedMsg.id] = ob.ui_cards;
  }
  state.activeDetail = await apiGetConversation(convId);
  renderAllRegions();
}

async function openNewsSettingsConversation(targetTab = "news-settings-manual"): Promise<void> {
  await openSettingsConversation(targetTab || "news-settings-manual", {
    seedNewsOnboard: targetTab === "chat",
  });
}

async function compareNewsUrlPairs(
  pairs: Array<{ url: string; title: string }>
): Promise<void> {
  if (!state.activeDetail) return;
  const cid = state.activeDetail.conversation.id;
  const compareIds: string[] = [];
  for (const p of pairs.slice(0, 4)) {
    const existing = state.activeDetail.tabs.find(
      (t) => t.is_open && t.url === p.url
    );
    if (existing) {
      compareIds.push(existing.id);
    } else {
      const tab = await apiOpenTab(cid, p.url, p.title);
      markTabOpening(tab.id);
      compareIds.push(tab.id);
    }
  }
  state.activeDetail = await apiGetConversation(cid);
  if (compareIds.length >= 2) {
    state.compareTabIds = compareIds;
    state.compareMode = true;
  }
  renderAllRegions();
}

async function openChatNewsReader(
  articleId: string,
  clusterId?: string
): Promise<void> {
  const activeMsgs = [
    ...(state.activeDetail?.messages ?? []),
    ...(state.newsPerspectivesDetail?.messages ?? []),
  ];
  let matchedCluster: NewsStoryCluster | undefined;
  for (const m of activeMsgs) {
    const shape = state.messageResultShape[m.id] ?? m.result_shape;
    if (shape?.kind !== "news_stories") continue;
    for (const st of shape.stories ?? []) {
      if (
        (clusterId && st.cluster_id === clusterId) ||
        st.articles.some((a) => a.article_id === articleId)
      ) {
        matchedCluster = st;
        break;
      }
    }
    if (matchedCluster) break;
  }
  await openNewsHome("stories");
  if (
    matchedCluster &&
    !state.newsStories.some((s) => s.articles.some((a) => a.article_id === articleId))
  ) {
    state.newsStories = [matchedCluster, ...state.newsStories];
  }
  const targetCluster =
    state.newsStories.find(
      (s) =>
        (clusterId && s.cluster_id === clusterId) ||
        s.articles.some((a) => a.article_id === articleId)
    ) ?? matchedCluster;
  const targetCid = targetCluster?.cluster_id || clusterId || "";
  if (targetCid) {
    state.newsExpandedClusterIds.add(targetCid);
    state.newsClusterShowArticle[targetCid] = true;
    const key = `c:${targetCid}`;
    state.newsSourcesExpanded[key] = true;
    if (articleId) {
      if (!state.newsExpandedSourceIds[key]) {
        state.newsExpandedSourceIds[key] = new Set<string>();
      }
      state.newsExpandedSourceIds[key].add(`a${articleId}`);
    }
    if (!state.newsClusterArticles[targetCid]?.article && !state.newsClusterArticles[targetCid]?.loading) {
      state.newsClusterArticles[targetCid] = { loading: true };
      renderAllRegions();
      const res = await sidecarFetchStoryArticle({ clusterId: targetCid });
      state.newsClusterArticles[targetCid] = res.ok && res.article
        ? { loading: false, article: res.article, cached: res.cached, stale: res.stale }
        : { loading: false, error: res.error || t("main.err_news_query") };
      if (articleId && res.ok && res.article) {
        const matchedRef = res.article.refs.find((r) => r.article_id === articleId || r.id === `a${articleId}`);
        if (matchedRef) {
          state.newsExpandedSourceIds[key].add(matchedRef.id);
        }
      }
    }
  }
  renderAllRegions();
}

async function openTopicPerspectivesInNews(
  topic: string,
  clusterId?: string,
  followedStoryId?: string
): Promise<void> {
  if (followedStoryId) {
    await openNewsHome("tracked");
    const hasStory = state.newsFollowedStories.some((s) => s.story_id === followedStoryId);
    if (hasStory) {
      state.newsExpandedStoryIds.add(followedStoryId);
      const key = `s:${followedStoryId}`;
      state.newsPerspectivesOpenKey = key;
      triggerLoadStoryPerspectives(key);
    } else {
      state.newsPerspectivesOpenKey = null;
      state.newsStatusMessage = t("news.persp_no_matching_story");
      showAppToast(t("news.persp_no_matching_story"));
    }
    renderAllRegions();
    return;
  }

  await openNewsHome("stories");
  const cleanTopic = topic.trim();
  const qLow = cleanTopic.toLowerCase();
  const stopWords = new Set(["the", "and", "for", "with", "about", "from", "this", "that", "current", "news", "latest", "story", "stories"]);
  const tokens = qLow
    .split(/[^a-z0-9]+/i)
    .map((w) => w.trim())
    .filter((w) => w.length >= 2 && !stopWords.has(w));

  const scoreCluster = (s: (typeof state.newsStories)[number]): number => {
    const hay = [
      s.headline,
      s.summary_md,
      ...(s.topic_tags ?? []),
      ...(s.articles ?? []).flatMap((a) => [a.title, a.snippet ?? ""]),
    ]
      .join(" ")
      .toLowerCase();
    let score = qLow && hay.includes(qLow) ? 50 : 0;
    for (const tok of tokens) {
      if (hay.includes(tok)) score += 10;
    }
    return score;
  };

  let matched = clusterId ? state.newsStories.find((s) => s.cluster_id === clusterId) : undefined;
  if (!matched) {
    let bestScore = 0;
    for (const cl of state.newsStories) {
      const sc = scoreCluster(cl);
      if (sc > bestScore) {
        bestScore = sc;
        matched = cl;
      }
    }
  }
  if (!matched && cleanTopic) {
    const topicRes = await sidecarFetchNewsStories("stories", cleanTopic);
    const candidates = topicRes?.stories ?? [];
    if (candidates.length > 0) {
      let bestScore = 0;
      for (const cl of candidates) {
        const sc = scoreCluster(cl);
        if (sc > bestScore) {
          bestScore = sc;
          matched = cl;
        }
      }
      if (!matched) matched = candidates[0];
      if (matched && !state.newsStories.some((s) => s.cluster_id === matched!.cluster_id)) {
        state.newsStories = [matched, ...state.newsStories];
      }
    }
  }

  if (matched) {
    const key = `c:${matched.cluster_id}`;
    state.newsExpandedClusterIds.add(matched.cluster_id);
    state.newsPerspectivesOpenKey = key;
    triggerLoadStoryPerspectives(key);
  } else {
    state.newsPerspectivesOpenKey = null;
    state.newsStatusMessage = t("news.persp_no_matching_story");
    showAppToast(t("news.persp_no_matching_story"));
  }
  renderAllRegions();
}

async function openNewsHome(lane: NewsLane = "stories"): Promise<void> {
  const safeLane: NewsLane = lane === "tracked" ? "tracked" : "stories";
  const newsConv =
    state.conversations.find((c) => c.origin === "news") ??
    (await apiEnsureNewsConversation());
  state.newsActiveLane = safeLane;
  await selectConversation(newsConv.id, { targetTabId: `news-lane:${safeLane}` });
  await refreshNewsState(safeLane);
  renderAllRegions();
}

let hfDownloadPollTimer: number | null = null;
const hfNotifiedDownloads = new Set<string>();
const updateNotifiedVersions = new Set<string>();

function emitUpdateReadyNotification(ver: string): void {
  const clean = (ver || "").trim();
  if (!clean || !isNotificationsV1Enabled() || updateNotifiedVersions.has(clean)) return;
  updateNotifiedVersions.add(clean);
  void apiIngestInternalNotification("system", {
    source_id: "update",
    title: t("notif.sys_update_ready_title", { version: clean }),
    body: t("notif.sys_update_ready_body"),
    tag: `update:${clean}`,
  });
}

function ensureHfDownloadPolling(): void {
  const hasRunning = state.hfDownloads.some(
    (d) => d.state === "queued" || d.state === "downloading"
  );
  if (!hasRunning) {
    if (hfDownloadPollTimer !== null) {
      window.clearInterval(hfDownloadPollTimer);
      hfDownloadPollTimer = null;
    }
    return;
  }
  if (hfDownloadPollTimer !== null) return;
  hfDownloadPollTimer = window.setInterval(() => {
    void (async () => {
      const res = await sidecarListHfDownloads();
      if (!res.ok) return;
      state.hfDownloads = res.downloads;
      let finishedNow = false;
      for (const dl of res.downloads) {
        if (dl.state === "completed" && !hfNotifiedDownloads.has(dl.download_id)) {
          hfNotifiedDownloads.add(dl.download_id);
          finishedNow = true;
          state.modelConfigStatusMsg = t("main.lm_dl_done", { repo: dl.repo_id });
          showAppToast(state.modelConfigStatusMsg);
          if (isNotificationsV1Enabled()) {
            const isVoice = /whisper/i.test(dl.repo_id);
            void apiIngestInternalNotification("system", {
              source_id: isVoice ? "voice_download" : "model_download",
              title: isVoice
                ? t("notif.sys_voice_done_title", { repo: dl.repo_id })
                : t("notif.sys_model_done_title", { repo: dl.repo_id }),
              body: isVoice ? t("notif.sys_voice_done_body") : t("notif.sys_model_done_body"),
              tag: `dl:${dl.download_id}`,
            });
          }
        } else if (dl.state === "error" && !hfNotifiedDownloads.has(dl.download_id)) {
          hfNotifiedDownloads.add(dl.download_id);
          finishedNow = true;
          state.modelConfigStatusMsg = t("main.lm_dl_failed", {
            repo: dl.repo_id,
            error: dl.error || "error",
          });
          showAppToast(state.modelConfigStatusMsg, "danger");
          if (isNotificationsV1Enabled()) {
            const isVoice = /whisper/i.test(dl.repo_id);
            void apiIngestInternalNotification("system", {
              source_id: isVoice ? "voice_download" : "model_download",
              title: isVoice
                ? t("notif.sys_voice_err_title")
                : t("notif.sys_model_err_title", { repo: dl.repo_id }),
              body: dl.error || "",
              tag: `dl:${dl.download_id}`,
            });
          }
        }
      }
      const stillRunning = res.downloads.some(
        (d) => d.state === "queued" || d.state === "downloading"
      );
      if (!stillRunning && hfDownloadPollTimer !== null) {
        window.clearInterval(hfDownloadPollTimer);
        hfDownloadPollTimer = null;
      }
      if (finishedNow) {
        const [docRoles, mCfg, health] = await Promise.all([
          sidecarFetchDoctor(),
          sidecarGetModelConfig(),
          sidecarFetchHealth(),
        ]);
        state.doctorRoles = docRoles;
        state.sidecar = health;
        if (mCfg) syncConfiguredChatModel(mCfg, true);
        if (state.onboardingStep === "models") {
          renderOnboardingOverlay(getOnboardingActions());
        }
      }
      if (state.onboardingStep === "models") {
        updateOnboardingDownloadsInPlace(getOnboardingActions());
      }
      renderViewportRegion();
    })();
  }, 1000);
}

async function openAddMailAccountSettings(): Promise<void> {
  state.settingsAccordionOpen.mail = true;
  await openSettingsConversation("settings-manual");
}

async function openModelsSettings(): Promise<void> {
  state.settingsAccordionOpen.models = true;
  await openSettingsConversation("settings-manual");
}

function renderTabStripRegion(): void {
  renderTabStrip({
    onSelectTab: (tabId) => {
      state.openMenuConvId = null;
      state.openMenuBookmarkId = null;
      state.compareMode = false;
      state.activeTabId = tabId;
      syncDefaultAgentRailForActiveView();
      if (tabId === "chat") {
        state.chatPinToBottom = true;
      }
      if (tabId === "settings-manual") {
        renderWorkspaceRegions();
        void loadSettingsPanelData().then(() => {
          if (
            state.activeDetail?.conversation.origin === "settings" &&
            state.activeTabId === "settings-manual"
          ) {
            renderWorkspaceRegions();
          }
        });
        return;
      }
      if (tabId === "passwords-lane") {
        renderWorkspaceRegions();
        void refreshPasswordsManagerState().then(() => {
          if (
            state.activeDetail?.conversation.origin === "settings" &&
            state.activeTabId === "passwords-lane"
          ) {
            renderWorkspaceRegions();
          }
        });
        return;
      }
      if (tabId === "news-settings-manual") {
        renderWorkspaceRegions();
        void refreshNewsState("settings").then(() => {
          const origNow = state.activeDetail?.conversation.origin;
          if (
            (origNow === "settings" || origNow === "news_settings") &&
            state.activeTabId === "news-settings-manual"
          ) {
            renderWorkspaceRegions();
          }
        });
        return;
      }
      if (tabId.startsWith("lane:")) {
        const laneName = tabId.slice(5) as "inbox" | "pings" | "orders" | "promos";
        state.mailActiveLane = laneName;
        state.mailContactsOpen = false;
        void (async () => {
          await refreshMailState();
          renderWorkspaceRegions();
        })();
        return;
      }
      if (tabId.startsWith("news-lane:")) {
        const rawLane = tabId.slice(10);
        const nLane: NewsLane = rawLane === "tracked" ? "tracked" : "stories";
        state.newsActiveLane = nLane;
        if (rawLane === "perspectives") {
          state.activeTabId = "news-lane:stories";
        }
        void (async () => {
          await refreshNewsState(nLane);
          renderWorkspaceRegions();
        })();
        return;
      }
      if (tabId.startsWith("drives-lane:")) {
        state.drivesLoading = true;
        renderWorkspaceRegions();
        void refreshDrivesState(true, { showLoading: true, renderImmediately: false });
        return;
      }
      renderWorkspaceRegions();
      if (tabId !== "chat") {
        const tab = state.activeDetail?.tabs.find((tb) => tb.id === tabId && tb.kind === "site");
        if (tab?.url && isNotificationsV1Enabled()) {
          void syncTabNotificationPermission(tab.id, tab.url).then(() => {
            if (state.activeTabId === tab.id) renderTopBarRegion();
          });
        }
        focusSiteTabSoon(tabId);
      }
    },
    onToggleCompareCandidate: (tabId) => {
      const idx = state.compareTabIds.indexOf(tabId);
      if (idx >= 0) {
        state.compareTabIds.splice(idx, 1);
      } else if (state.compareTabIds.length < 4) {
        state.compareTabIds.push(tabId);
      }
      renderTabStripRegion();
    },
    onNewTab: () => {
      void handleCreateNewTab();
    },
    onCloseTab: (tabId) => {
      void handleCloseTab(tabId);
    },
    onToggleCompareMode: () => {
      handleToggleCompareMode();
    },
    onOpenNewsSettings: (targetTab = "chat") => {
      void openNewsSettingsConversation(targetTab);
    },
    onOpenNewsHome: () => {
      state.newsStoriesFilterQuery = "";
      void openNewsHome("stories");
    },
  });
}

function renderBrainViewBlock(viewport: HTMLElement): void {
  renderBrainView(viewport, {
      onTogglePauseLearning: async (paused) => {
        const updated = await sidecarSetPauseLearning(paused);
        state.knowledge.pause_learning = updated;
        state.sidecar.pause_learning = updated;
        renderViewportRegion();
        renderStatusLine();
        showAppToast(
          t("settings.pause_learning", {
            state: updated ? t("common.on") : t("common.off"),
          })
        );
      },
      onDeletePassage: async (passageId) => {
        await sidecarDeletePassage(passageId);
        const kb = await sidecarFetchKnowledge();
        if (kb) state.knowledge = kb;
        if (state.brainSearchQuery) {
          state.brainSearchResults = await sidecarSearchBrain(state.brainSearchQuery);
        }
        renderViewportRegion();
      },
      onSetBrainEntityPrivacy: async (slug, change) => {
        const res = await sidecarSetBrainEntityPrivacy(slug, change);
        if (!res.ok) showAppToast(t("brain.privacy_failed"), "danger");
        const kb = await sidecarFetchKnowledge();
        if (kb) state.knowledge = kb;
        if (state.brainSearchQuery) {
          state.brainSearchResults = await sidecarSearchBrain(state.brainSearchQuery);
        }
        renderViewportRegion();
      },
      onDeleteBrainEntity: async (slug) => {
        await sidecarDeleteBrainEntity(slug);
        const kb = await sidecarFetchKnowledge();
        if (kb) state.knowledge = kb;
        if (state.brainSearchQuery) {
          state.brainSearchResults = await sidecarSearchBrain(state.brainSearchQuery);
        }
        renderViewportRegion();
      },
      onSearchBrain: async (query) => {
        state.brainSearchQuery = query;
        if (!query) {
          state.brainSearchResults = null;
        } else {
          state.brainSearchResults = await sidecarSearchBrain(query);
        }
        renderViewportRegion();
      },
      onSetDomainTrust: async (domain, personalScore) => {
        await sidecarSetDomainTrust(domain, personalScore);
        const kb = await sidecarFetchKnowledge();
        if (kb) state.knowledge = kb;
        renderViewportRegion();
      },
      onOpenSourceUrl: (url, title) => {
        state.showBrainView = false;
        state.highlightedBrainSlug = null;
        if (url.startsWith("satzmail://message/")) {
          const mid = url.replace("satzmail://message/", "").split("/")[0].trim();
          if (mid) {
            void openEmailMessageTab(mid, (title || "").trim() || "mail");
            return;
          }
        }
        void startDirectBrowsing(url, title);
      },
      onSwitchToSettings: async () => {
        await openSettingsConversation("chat");
      },
      onMineSkillProposals: async () => {
        await sidecarMineSkillProposals();
        const kb = await sidecarFetchKnowledge();
        if (kb) state.knowledge = kb;
        renderViewportRegion();
      },
      onAcceptSkillProposal: async (proposalId) => {
        const res = await sidecarAcceptSkillProposal(proposalId);
        if (!res.ok && res.error) {
          state.redteamAuditSummary = res.error;
        }
        const kb = await sidecarFetchKnowledge();
        if (kb) state.knowledge = kb;
        renderViewportRegion();
      },
      onRejectSkillProposal: async (proposalId) => {
        await sidecarRejectSkillProposal(proposalId);
        const kb = await sidecarFetchKnowledge();
        if (kb) state.knowledge = kb;
        renderViewportRegion();
      },
      onRunRedteamAudit: async () => {
        state.redteamAuditSummary = "Running prompt-injection red-team suite across skills, proposals, and recipes...";
        renderViewportRegion();
        const res = await sidecarRunSkillRedteam();
        state.redteamAuditSummary = res.ok
          ? t("main.eval_redteam_pass", {
              passed: res.passed_count ?? 0,
              total: res.audited_count ?? 0,
            })
          : t("main.eval_redteam_alert", {
              failed: res.failed_count ?? 1,
              error: res.error ?? t("main.eval_check_rules"),
            });
        renderViewportRegion();
      },
      onRunEvalSuite: async (evalId, mode = "deterministic") => {
        if (state.evalRunning) return;
        if (!evalId && (state.knowledge.evals?.length ?? 0) === 0) {
          state.evalSuiteRun = null;
          state.evalStatusMsg = t("main.eval_no_fixtures");
          renderViewportRegion();
          return;
        }
        const modeLabel = mode === "live" ? t("main.eval_mode_live") : t("main.eval_mode_mocked");
        state.evalRunning = true;
        state.evalStatusMsg = evalId
          ? t("main.eval_running_one", { id: evalId, mode: modeLabel })
          : t("main.eval_running_suite", { mode: modeLabel });
        renderViewportRegion();
        try {
          const res = await sidecarRunEvals(evalId ? { eval_id: evalId, mode } : { mode });
          if (evalId && res.results?.length === 1) {
            const updated = res.results[0];
            const prev = (state.evalSuiteRun?.results ?? []).filter((r) => r.eval_id !== updated.eval_id);
            const merged = [updated, ...prev];
            state.evalSuiteRun = {
              ok: merged.every((r) => r.passed),
              total: merged.length,
              passed: merged.filter((r) => r.passed).length,
              failed: merged.filter((r) => !r.passed).length,
              mode,
              ran_at: res.ran_at,
              results: merged,
            };
            state.evalStatusMsg = res.error
              ? t("main.eval_run_failed", { error: res.error })
              : t("main.eval_single_done", {
                  mode: modeLabel,
                  id: updated.title || evalId,
                  status: updated.passed ? "PASS" : "FAIL",
                });
          } else if (res.empty || res.total === 0) {
            state.evalSuiteRun = null;
            state.evalStatusMsg = res.error
              ? t("main.eval_run_failed", { error: res.error })
              : t("main.eval_no_fixtures");
          } else {
            state.evalSuiteRun = res;
            state.evalStatusMsg = res.error
              ? t("main.eval_run_failed", { error: res.error })
              : mode === "live"
                ? t("main.eval_live_done", { passed: res.passed, total: res.total })
                : t("main.eval_suite_done", { passed: res.passed, total: res.total });
          }
          const kb = await sidecarFetchKnowledge();
          if (kb) state.knowledge = kb;
        } finally {
          state.evalRunning = false;
          renderViewportRegion();
        }
      },
      onDeleteEvalCase: async (evalId) => {
        const ok = await sidecarDeleteEval(evalId);
        if (ok) {
          state.evalStatusMsg = t("main.eval_deleted", { id: evalId });
          const kb = await sidecarFetchKnowledge();
          if (kb) state.knowledge = kb;
          renderViewportRegion();
        }
      },
      onOpenEvalLogsExport: () => {
        openFeedbackDialog({ kind: "eval" });
      },
      onRunSkill: async (slug) => {
        let cid = state.activeDetail?.conversation.id ?? "";
        if (!cid) {
          const conv = state.conversations.find((c) => c.status !== "archived") ?? (await apiCreateConversation(`Skill: ${slug}`, "chat"));
          await selectConversation(conv.id);
          cid = conv.id;
        }
        state.showBrainView = false;
        state.showKnowledgeView = false;
        const runRes = await sidecarRunSkill(slug, cid);
        state.conversationTasks[cid] = await sidecarListTasks(cid);
        if (runRes.ok && runRes.task?.result_md && runRes.status === "completed") {
          await apiAddMessage(cid, "assistant", runRes.task.result_md, `skill:${slug}`, JSON.stringify([]));
          await refreshCompletedConversation(cid);
        } else {
          renderAllRegions();
        }
      },
      onCreateProfile: async () => {},
      onUnlockProfile: async () => {},
      onUnlockProfileKeychain: async () => {},
      onLockProfile: async () => {},
      onDeleteProfile: async () => {},
      onUpsertPassword: async () => {},
      onSaveRawEnv: async () => {},
      onImportEnvFile: async () => {},
      onDeletePassword: async () => {},
      onRevealPassword: async () => {},
      onAutofillActiveTab: async () => {},
      onMailChanged: async () => {},
      onCloseKnowledgeView: () => {
        state.showBrainView = false;
        state.highlightedBrainSlug = null;
        renderAllRegions();
      },
    });
}

function getInlineProfileGateHandlers() {
  return {
    onUnlockProfile: async (profileId: string, pin: string) => {
      const res = await performProfileUnlockOrCreate({
        mode: "unlock",
        profileId,
        pin,
        closeModalOnSuccess: true,
      });
      showAppToast(state.profileStatusMessage, res.ok ? "info" : "danger");
    },
    onUnlockProfileKeychain: async (profileId: string) => {
      const res = await performProfileUnlockOrCreate({
        mode: "keychain",
        profileId,
        closeModalOnSuccess: true,
      });
      showAppToast(state.profileStatusMessage, res.ok ? "info" : "danger");
    },
    onCreateProfile: async (name: string, pin: string) => {
      const res = await performProfileUnlockOrCreate({
        mode: "create",
        name,
        pin,
        closeModalOnSuccess: true,
      });
      showAppToast(state.profileStatusMessage, res.ok ? "info" : "danger");
    },
    onImportProfileFile: async (bundleB64: string, pin: string, localPin?: string) => {
      const res = await performProfileUnlockOrCreate({
        mode: "import",
        bundleB64,
        pin,
        localPin,
        closeModalOnSuccess: true,
      });
      showAppToast(state.profileStatusMessage, res.ok ? "info" : "danger");
    },
  };
}

function getKnowledgeActions(): KnowledgeActions {
  return {
      onReplayTour: () => {
        startOnboardingTourFromHome();
      },
      onSetupAgain: () => {
        void openOnboardingSetupAgain();
      },
      onOpenOnboarding: () => {
        state.profilePromptDismissed = false;
        state.onboardingStep = "welcome";
        state.onboardingMode = "create";
        openProfileGateOrOnboarding();
      },
      onTogglePauseLearning: async (paused) => {
        const updated = await sidecarSetPauseLearning(paused);
        state.knowledge.pause_learning = updated;
        state.sidecar.pause_learning = updated;
        renderViewportRegion();
        renderStatusLine();
        showAppToast(
          t("settings.pause_learning", {
            state: updated ? t("common.on") : t("common.off"),
          })
        );
      },
      onDeletePassage: async (passageId) => {
        await sidecarDeletePassage(passageId);
        const kb = await sidecarFetchKnowledge();
        if (kb) state.knowledge = kb;
        renderViewportRegion();
      },
      onSetBrainEntityPrivacy: async (slug, change) => {
        const res = await sidecarSetBrainEntityPrivacy(slug, change);
        if (!res.ok) showAppToast(t("brain.privacy_failed"), "danger");
        const kb = await sidecarFetchKnowledge();
        if (kb) state.knowledge = kb;
        if (state.brainSearchQuery) {
          state.brainSearchResults = await sidecarSearchBrain(state.brainSearchQuery);
        }
        renderViewportRegion();
      },
      onDeleteBrainEntity: async (slug) => {
        await sidecarDeleteBrainEntity(slug);
        const kb = await sidecarFetchKnowledge();
        if (kb) state.knowledge = kb;
        renderViewportRegion();
      },
      onCreateProfile: async (name, pin) => {
        const res = await performProfileUnlockOrCreate({
          mode: "create",
          name,
          pin,
          closeModalOnSuccess: true,
        });
        showAppToast(state.profileStatusMessage, res.ok ? "info" : "danger");
      },
      onUnlockProfile: async (profileId, pin) => {
        const res = await performProfileUnlockOrCreate({
          mode: "unlock",
          profileId,
          pin,
          closeModalOnSuccess: true,
        });
        showAppToast(state.profileStatusMessage, res.ok ? "info" : "danger");
      },
      onUnlockProfileKeychain: async (profileId) => {
        const res = await performProfileUnlockOrCreate({
          mode: "keychain",
          profileId,
          closeModalOnSuccess: true,
        });
        showAppToast(state.profileStatusMessage, res.ok ? "info" : "danger");
      },
      onLockProfile: async () => {
        const wasUnlocked = Boolean(state.knowledge.profile?.unlocked);
        await lockProfileFromUserAction();
        if (!isLockScreenEnabled() && wasUnlocked) {
          showAppToast(state.profileStatusMessage);
        }
      },
      onUpdateLockSettings: handleUserUpdateLockSettings,
      onUpdatePersonalization: handleUserUpdatePersonalization,
      onResetLearnedInterests: handleUserResetLearnedInterests,
      onEnableDeviceUnlock: async (profileId: string, pin: string) => {
        const method = deviceUnlockLabel();
        if (!/^\d{6}$/.test(pin)) {
          showAppToast(deviceAuthErrorMessage("invalid_pin"), "danger");
          return;
        }
        // Verify the PIN first (re-unlocks the active profile) so a typo is never stored.
        const check = await sidecarUnlockProfile(profileId, pin);
        if (!check.ok) {
          showAppToast(`${t("common.error_prefix")} ${check.error ?? t("device.err_invalid_pin")}`, "danger");
          return;
        }
        const res = await deviceAuthEnroll(profileId, pin);
        await refreshDeviceAuthStatus();
        renderAllRegions();
        showAppToast(
          res.ok ? t("device.enabled_toast", { method }) : deviceAuthErrorMessage(res.code ?? ""),
          res.ok ? "info" : "danger"
        );
      },
      onDisableDeviceUnlock: async (profileId: string) => {
        const method = deviceUnlockLabel();
        await deviceAuthRemove(profileId);
        await refreshDeviceAuthStatus();
        renderAllRegions();
        showAppToast(t("device.disabled_toast", { method }));
      },
      onDeleteProfile: async (profileId, pin) => {
        const confirmRes = await openProfileDeleteDialog(profileId, pin);
        if (confirmRes.status !== "confirmed") return;
        state.revealedPasswords = {};
        const res = await sidecarDeleteProfile(profileId, confirmRes.pin);
        if (res.ok) {
          await deviceAuthRemove(profileId);
          void apiPurgeProfileNotifications(profileId);
          void refreshDeviceAuthStatus();
        }
        state.profileStatusMessage = res.ok
          ? t("main.profile_deleted", { id: profileId })
          : `${t("common.error_prefix")} ${res.error ?? t("main.profile_err_delete")}`;
        const kb = await sidecarFetchKnowledge();
        if (kb) state.knowledge = kb;
        renderAllRegions();
        showAppToast(state.profileStatusMessage, res.ok ? "info" : "danger");
      },
      onExportProfile: async (profileId, pin) => {
        await handleExportProfile(profileId, pin);
      },
      onImportProfileFile: async (bundleB64, pin, localPin) => {
        const res = await performProfileUnlockOrCreate({
          mode: "import",
          bundleB64,
          pin,
          localPin,
          closeModalOnSuccess: true,
        });
        showAppToast(state.profileStatusMessage, res.ok ? "info" : "danger");
      },
      onUpsertPassword: async (payload) => {
        const res = await sidecarUpsertPassword(payload);
        state.profileStatusMessage = res.ok
          ? t("main.vault_saved_cred", { service: payload.service })
          : `${t("common.error_prefix")} ${res.error ?? t("main.vault_err_save_cred")}`;
        const kb = await sidecarFetchKnowledge();
        if (kb) state.knowledge = kb;
        renderViewportRegion();
        showAppToast(state.profileStatusMessage, res.ok ? "info" : "danger");
      },
      onSaveRawEnv: async (rawEnv) => {
        const res = await sidecarSaveRawEnv(rawEnv);
        state.profileStatusMessage = res.ok
          ? t("main.vault_merged_env")
          : `${t("common.error_prefix")} ${res.error ?? t("main.vault_err_save")}`;
        const kb = await sidecarFetchKnowledge();
        if (kb) state.knowledge = kb;
        renderViewportRegion();
        showAppToast(state.profileStatusMessage, res.ok ? "info" : "danger");
      },
      onImportEnvFile: async (path) => {
        const res = await sidecarImportEnvFile(path);
        state.profileStatusMessage = res.ok
          ? t("main.vault_imported_env", { path })
          : `${t("common.error_prefix")} ${res.error ?? t("main.vault_err_import")}`;
        const kb = await sidecarFetchKnowledge();
        if (kb) state.knowledge = kb;
        renderViewportRegion();
        showAppToast(state.profileStatusMessage, res.ok ? "info" : "danger");
      },
      onDeletePassword: async (service) => {
        await sidecarDeletePassword(service);
        state.profileStatusMessage = t("main.vault_deleted_cred", { service });
        const kb = await sidecarFetchKnowledge();
        if (kb) state.knowledge = kb;
        renderViewportRegion();
        showAppToast(state.profileStatusMessage);
      },
      onRevealPassword: async (service, field, pin) => {
        if (!pin) {
          state.profileStatusMessage = t("main.vault_enter_pin_first");
          renderViewportRegion();
          return;
        }
        const res = await sidecarRevealPassword(service, field, pin);
        if (res.ok && res.value !== undefined) {
          state.revealedPasswords[`${service}:${field}`] = res.value;
          state.profileStatusMessage = t("main.vault_revealed", { service, field });
        } else {
          state.profileStatusMessage = `${t("common.error_prefix")} ${res.error ?? t("main.vault_err_reveal")}`;
        }
        renderViewportRegion();
      },
      onAutofillActiveTab: async () => {
        const openTab = state.activeDetail?.tabs.find((t) => t.is_open);
        if (openTab) {
          const ok = await apiAutofillTabCredentials(openTab.id, false);
          state.profileStatusMessage = ok
            ? t("main.vault_filled_login", { domain: extractDomain(openTab.url) })
            : t("main.vault_no_match", { domain: extractDomain(openTab.url) });
          renderViewportRegion();
        }
      },
      onOpenPasswordsLane: () => {
        void openSettingsConversation(isPasswordsV2Enabled() ? "passwords-lane" : "settings-manual");
      },
      passwordsActions: getPasswordsLaneActions(),
      onSaveGoogleOAuthConfig: async (payload) => {
        const st = await sidecarSaveGoogleOAuthConfig(payload);
        state.googleOAuthStatus = st;
        state.googleOAuthMessage = st.ok
          ? t("main.oauth_saved_client", { id: st.masked_client_id })
          : `${t("common.error_prefix")} ${st.error ?? t("main.oauth_err_save_cfg")}`;
        const kb = await sidecarFetchKnowledge();
        if (kb) state.knowledge = kb;
        renderViewportRegion();
        showAppToast(state.googleOAuthMessage, st.ok ? "info" : "danger");
      },
      onStartGoogleOAuth: async (payload) => {
        await handleStartGoogleOAuthInBrowserTab(payload);
      },
      onRefreshGoogleOAuth: async () => {
        const st = await sidecarRefreshGoogleOAuth();
        if (st) state.googleOAuthStatus = st;
        state.googleOAuthMessage = st?.ok
          ? t("main.oauth_refreshed", { email: st.email })
          : `${t("common.error_prefix")} ${st?.error ?? t("main.oauth_err_refresh")}`;
        renderViewportRegion();
        showAppToast(state.googleOAuthMessage, st?.ok ? "info" : "danger");
      },
      onDisconnectGoogleOAuth: async (clearCfg) => {
        const st = await sidecarDisconnectGoogleOAuth(clearCfg);
        state.googleOAuthStatus = st;
        state.googleOAuthMessage = t("main.oauth_disconnected");
        const kb = await sidecarFetchKnowledge();
        if (kb) state.knowledge = kb;
        renderViewportRegion();
        showAppToast(state.googleOAuthMessage);
      },
      onConnectGmailOAuth: async () => {
        const res = await sidecarConnectGmailOAuth();
        if (res.ok) {
          await apiEnsureMailConversation();
          state.googleOAuthMessage = t("main.oauth_connected_gmail");
          await refreshMailState();
          await refreshLists();
        } else {
          state.googleOAuthMessage = `${t("common.error_prefix")} ${res.error ?? t("main.oauth_err_link_gmail")}`;
        }
        renderAllRegions();
        showAppToast(state.googleOAuthMessage, res.ok ? "info" : "danger");
      },
      onMailChanged: async () => {
        await refreshLists();
        renderAllRegions();
        showAppToast(t("settings.saved_toast"));
      },
      onConnectGoogleDrive: (payload) => {
        void handleStartDrivesOAuthFlow("gdrive", payload);
      },
      onConnectOneDrive: (payload) => {
        void handleStartDrivesOAuthFlow("onedrive", payload);
      },
      onDisconnectDriveProvider: async (provider) => {
        await sidecarDisconnectDrive(provider, true, false);
        state.drivesFolderKey = "";
        state.drivesNavStack = [];
        await refreshDrivesState(false);
        renderAllRegions();
      },
      onSaveModelConfig: async (payload) => {
        const res = await sidecarUpdateModelConfig(payload);
        if (res.ok) {
          syncConfiguredChatModel(
            res,
            "role_chat" in payload || Boolean(payload.clear_key)
          );
          state.modelConfigStatusMsg =
            res.test_message || t("main.model_cfg_saved");
        } else {
          state.modelConfigStatusMsg = `${t("common.error_prefix")} ${res.error ?? t("main.model_cfg_err")}`;
        }
        state.sidecar = await sidecarFetchHealth();
        if (state.sidecar.model_config) {
          syncConfiguredChatModel(state.sidecar.model_config, false);
        }
        if ("role_chat" in payload && getUiLocale() !== "en") {
          void syncAppI18nState(true, false);
        }
        renderAllRegions();
        showAppToast(state.modelConfigStatusMsg, res.ok ? "info" : "danger");
      },
      onSearchHfModels: async (query) => {
        const res = await sidecarSearchHfModels(query, 10);
        if (res.ok) {
          state.hfSearchResults = res.results ?? [];
        } else {
          state.modelConfigStatusMsg = `${t("common.error_prefix")} ${res.error ?? "search failed"}`;
          showAppToast(state.modelConfigStatusMsg, "danger");
        }
        renderViewportRegion();
      },
      onInspectHfRepo: async (repoId, token) => {
        const res = await sidecarInspectHfRepo(repoId, token ?? "");
        if (res.ok) {
          state.hfInspectResult = {
            repo_id: res.repo_id || repoId,
            gated: res.gated,
            total_bytes: res.total_bytes,
            file_count: res.file_count,
          };
        } else {
          state.hfInspectResult = { repo_id: repoId, error: res.error ?? "inspect failed" };
        }
        renderViewportRegion();
      },
      onStartHfDownload: async (payload) => {
        const res = await sidecarStartHfDownload(payload);
        if (res.ok && res.download) {
          const existing = state.hfDownloads.filter(
            (d) => d.download_id !== res.download!.download_id
          );
          state.hfDownloads = [res.download, ...existing];
          state.modelConfigStatusMsg = t("main.lm_dl_started", {
            repo: res.download.repo_id,
          });
          ensureHfDownloadPolling();
          showAppToast(state.modelConfigStatusMsg);
        } else {
          state.modelConfigStatusMsg = `${t("common.error_prefix")} ${res.error ?? "download failed"}`;
          showAppToast(state.modelConfigStatusMsg, "danger");
        }
        renderViewportRegion();
      },
      onCancelHfDownload: async (downloadId) => {
        const res = await sidecarCancelHfDownload(downloadId);
        if (res.ok) {
          const dlRes = await sidecarListHfDownloads();
          if (dlRes.ok) state.hfDownloads = dlRes.downloads;
          ensureHfDownloadPolling();
        }
        renderViewportRegion();
      },
      onPointLocalModel: async (payload) => {
        let res = await sidecarPointLocalModel(payload);
        if (!res.ok && res.requires_trust_confirmation && res.sha256) {
          const accepted = await openTrustCheckpointDialog(
            res.sha256,
            res.path || payload.path
          );
          if (accepted) {
            res = await sidecarPointLocalModel({
              ...payload,
              trust_unverified: true,
            });
          }
        }
        if (res.ok) {
          syncConfiguredChatModel(res, Boolean(payload.set_active));
          state.localModelPathDraft = "";
          state.modelConfigStatusMsg =
            res.message || t("main.lm_linked_ok", { path: payload.path });
          showAppToast(state.modelConfigStatusMsg);
        } else {
          state.modelConfigStatusMsg = `${t("common.error_prefix")} ${res.error ?? "failed to link model"}`;
          showAppToast(state.modelConfigStatusMsg, "danger");
        }
        const [docRoles, health] = await Promise.all([
          sidecarFetchDoctor(),
          sidecarFetchHealth(),
        ]);
        state.doctorRoles = docRoles;
        state.sidecar = health;
        renderAllRegions();
      },
      onRemoveLocalModel: async (payload) => {
        const res = await sidecarRemoveLocalModel(payload);
        if (res.ok) {
          syncConfiguredChatModel(res, true);
          state.modelConfigStatusMsg = res.message || t("main.lm_removed_ok");
          showAppToast(state.modelConfigStatusMsg);
        } else {
          state.modelConfigStatusMsg = `${t("common.error_prefix")} ${res.error ?? "failed"}`;
          showAppToast(state.modelConfigStatusMsg, "danger");
        }
        const [docRoles, health] = await Promise.all([
          sidecarFetchDoctor(),
          sidecarFetchHealth(),
        ]);
        state.doctorRoles = docRoles;
        state.sidecar = health;
        renderAllRegions();
      },
      onSaveHfToken: async (token, clear = false) => {
        const res = await sidecarSaveHfToken(token, clear);
        if (res.ok) {
          syncConfiguredChatModel(res, false);
          state.modelConfigStatusMsg = clear
            ? t("main.lm_hf_token_cleared")
            : t("main.lm_hf_token_saved");
          showAppToast(state.modelConfigStatusMsg);
        } else {
          state.modelConfigStatusMsg = `${t("common.error_prefix")} ${res.error ?? "failed"}`;
          showAppToast(state.modelConfigStatusMsg, "danger");
        }
        renderViewportRegion();
      },
      onBrowseLocalModelPath: async (mode, title) => {
        const res = await sidecarBrowseLocalModel(mode, title);
        if (!res.ok && !res.cancelled && res.error) {
          showAppToast(`${t("common.error_prefix")} ${res.error}`, "danger");
          return null;
        }
        return res.path?.trim() || null;
      },
      onResetRoutingTelemetry: async (queryType?: string) => {
        const res = await sidecarResetRoutingTelemetry(queryType);
        if (res.ok) {
          if (res.policy) state.routingPolicy = res.policy;
          state.modelConfigStatusMsg = t("main.routing_reset_ok", { count: res.deleted ?? 0 });
        } else {
          state.modelConfigStatusMsg = t("main.routing_reset_err");
        }
        renderAllRegions();
        showAppToast(state.modelConfigStatusMsg, res.ok ? "info" : "danger");
      },
      onInferProvider: async (input, categoryId) => {
        const res = await sidecarInferProvider(input, categoryId);
        if (res.ok) {
          state.providerInferredDraft[categoryId] = {
            display_name: String(res.display_name || ""),
            domains: res.domains ?? [],
            url_template: String(res.url_template || ""),
            mode: (res.mode as "search_api" | "web_account") || "web_account",
            api_driver: String(res.api_driver || ""),
            vault_service: String(res.vault_service || ""),
            auth_status: String(res.auth_status || "none"),
            masked_auth_label: String(res.masked_auth_label || ""),
            auth_ready: Boolean(res.auth_ready),
          };
          state.providerStatusMsg = t("main.prov_detected", {
            name: res.display_name || input,
            linked: res.auth_ready
              ? t("main.prov_linked_suffix", { label: res.masked_auth_label })
              : "",
          });
        } else {
          state.providerStatusMsg = `${t("common.error_prefix")} ${res.error ?? t("main.prov_err_detect")}`;
        }
        renderAllRegions();
        if (!res.ok) showAppToast(state.providerStatusMsg, "danger");
      },
      onUpsertProvider: async (payload) => {
        const res = await sidecarUpsertProvider(payload);
        if (res.ok) {
          state.providerRegistry = res;
          state.providerCredOpenId = "";
          state.providerStatusMsg = t("main.prov_saved", { name: payload.display_name });
          const kb = await sidecarFetchKnowledge();
          if (kb) state.knowledge = kb;
        } else {
          state.providerStatusMsg = `${t("common.error_prefix")} ${res.error ?? t("main.prov_err_save")}`;
        }
        renderAllRegions();
        showAppToast(state.providerStatusMsg, res.ok ? "info" : "danger");
      },
      onReorderProviders: async (categoryId, orderedIds) => {
        const res = await sidecarReorderProviders(categoryId, orderedIds);
        if (res.ok) {
          state.providerRegistry = res;
          state.providerStatusMsg = t("main.prov_reordered");
        } else {
          state.providerStatusMsg = `${t("common.error_prefix")} ${res.error ?? t("main.prov_err_reorder")}`;
        }
        renderAllRegions();
        showAppToast(state.providerStatusMsg, res.ok ? "info" : "danger");
      },
      onDeleteProvider: async (providerId, deleteCredentials) => {
        const res = await sidecarDeleteProvider(providerId, Boolean(deleteCredentials));
        if (res.ok) {
          state.providerRegistry = res;
          state.providerStatusMsg = t("main.prov_removed");
        } else {
          state.providerStatusMsg = `${t("common.error_prefix")} ${res.error ?? t("main.prov_err_remove")}`;
        }
        renderAllRegions();
        showAppToast(state.providerStatusMsg, res.ok ? "info" : "danger");
      },
      onTestProvider: async (providerId) => {
        const res = await sidecarTestProvider(providerId);
        state.providerStatusMsg = res.ok
          ? res.message || t("main.prov_verified", { url: res.preview_url || t("main.prov_ready") })
          : `${t("common.error_prefix")} ${res.error ?? t("main.prov_err_test")}`;
        renderAllRegions();
        showAppToast(state.providerStatusMsg, res.ok ? "info" : "danger");
      },
      onUpsertProviderCategory: async (payload) => {
        const res = await sidecarUpsertProviderCategory(payload);
        if (res.ok) {
          state.providerRegistry = res;
          if (res.category_id) state.providerExpandedCategoryId = res.category_id;
          state.providerStatusMsg = t("main.prov_cat_added", { label: payload.label });
        } else {
          state.providerStatusMsg = `${t("common.error_prefix")} ${res.error ?? t("main.prov_err_cat_add")}`;
        }
        renderAllRegions();
        showAppToast(state.providerStatusMsg, res.ok ? "info" : "danger");
      },
      onDeleteProviderCategory: async (categoryId) => {
        const res = await sidecarDeleteProviderCategory(categoryId);
        if (res.ok) {
          state.providerRegistry = res;
          if (state.providerExpandedCategoryId === categoryId) {
            state.providerExpandedCategoryId = "";
          }
          state.providerStatusMsg = t("main.prov_cat_deleted");
        } else {
          state.providerStatusMsg = `${t("common.error_prefix")} ${res.error ?? t("main.prov_err_cat_del")}`;
        }
        renderAllRegions();
        showAppToast(state.providerStatusMsg, res.ok ? "info" : "danger");
      },
      onResolveProviderSuggestion: async (suggestionId, action) => {
        const res = await sidecarResolveProviderSuggestion(suggestionId, action);
        if (res.ok) {
          state.providerRegistry = res;
          state.providerStatusMsg =
            action === "accept" ? t("main.prov_sugg_promoted") : t("main.prov_sugg_dismissed");
        } else {
          state.providerStatusMsg = `${t("common.error_prefix")} ${res.error ?? t("main.prov_err_sugg")}`;
        }
        renderAllRegions();
        showAppToast(state.providerStatusMsg, res.ok ? "info" : "danger");
      },
      onCloseKnowledgeView: () => {
        state.showKnowledgeView = false;
        if (state.activeDetail?.conversation.origin === "settings") {
          resetToNewConversation();
        } else {
          renderAllRegions();
        }
      },
      onChangeAppearance: () => {
        syncLocalAppPrefsToSidecar();
        renderRailRegion();
        scheduleWebviewLayoutSync();
        renderStatusLine();
        showAppToast(t("settings.saved_toast"));
      },
      onCheckAppUpdate: async () => {
        await runAppUpdateCheck(false);
      },
      onInstallAppUpdate: async () => {
        await runAppUpdateInstall();
      },
      onToggleAutoUpdateCheck: async (enabled: boolean) => {
        syncLocalAppPrefsToSidecar();
        recordClientTelemetry("updater", "auto_check_toggle", {
          metrics: { enabled },
        });
        if (!enabled && !state.appUpdateStatus.availableVersion && !state.appUpdateStatus.downloading) {
          state.appUpdateStatus.message = "";
          state.appUpdateStatus.error = "";
        }
        refreshUpdateUiSurface(false);
        showAppToast(t("settings.saved_toast"));
        if (enabled) {
          await runAppUpdateCheck(true);
        }
      },
      onToggleAutoDownloadUpdates: async (enabled: boolean) => {
        syncLocalAppPrefsToSidecar();
        recordClientTelemetry("updater", "auto_download_toggle", {
          metrics: { enabled },
        });
        refreshUpdateUiSurface(false);
        showAppToast(t("settings.saved_toast"));
        if (
          enabled &&
          getAutoUpdateCheckPref() &&
          state.appUpdateStatus.availableVersion &&
          !state.appUpdateStatus.downloadedVersion &&
          !state.appUpdateStatus.downloading
        ) {
          await runBackgroundAppUpdateDownload(true);
        }
      },
      onRefreshTelemetry: async () => {
        if (state.telemetryBusy) return;
        state.telemetryBusy = true;
        renderAllRegions();
        try {
          await refreshTelemetrySummaryState();
          state.telemetryStatusMsg = "";
        } finally {
          state.telemetryBusy = false;
          renderAllRegions();
        }
      },
      onSaveTelemetryConfig: async (enabled: boolean, endpoint: string) => {
        if (state.telemetryBusy) return;
        state.telemetryBusy = true;
        renderAllRegions();
        try {
          const res = await sidecarSetTelemetryConfig({
            hosted_sync_enabled: enabled,
            hosted_endpoint: endpoint,
          });
          if (!res.ok) {
            state.telemetryStatusMsg = `${t("common.error_prefix")} ${res.error ?? "failed"}`;
            showAppToast(state.telemetryStatusMsg, "danger");
            return;
          }
          await refreshTelemetrySummaryState();
          state.telemetryStatusMsg = t("settings.telemetry_saved");
          showAppToast(state.telemetryStatusMsg);
        } finally {
          state.telemetryBusy = false;
          renderAllRegions();
        }
      },
      onSyncTelemetry: async () => {
        if (state.telemetryBusy) return;
        state.telemetryBusy = true;
        renderAllRegions();
        try {
          const res = await sidecarSyncTelemetry(200);
          await refreshTelemetrySummaryState();
          if (!res.ok) {
            state.telemetryStatusMsg = `${t("common.error_prefix")} ${res.error ?? "failed"}`;
            showAppToast(state.telemetryStatusMsg, "danger");
            return;
          }
          state.telemetryStatusMsg = tCount("settings.telemetry_synced_n", res.uploaded ?? 0, {
            remaining: res.remaining ?? 0,
          });
          showAppToast(state.telemetryStatusMsg);
        } finally {
          state.telemetryBusy = false;
          renderAllRegions();
        }
      },
      onOpenSettingsChat: () => {
        state.activeTabId = "chat";
        state.compareMode = false;
        renderAllRegions();
      },
      onOpenFeedbackModal: () => {
        openFeedbackDialog();
      },
      onOpenEvalLogsExport: () => {
        openFeedbackDialog({ kind: "eval" });
      },
      onToggleEvalCapture: async (enabled: boolean) => {
        if (state.telemetryBusy) return;
        state.telemetryBusy = true;
        renderAllRegions();
        try {
          const res = await sidecarSetEvalLogsConfig({ enabled });
          await refreshTelemetrySummaryState();
          if (!res.ok) {
            state.telemetryStatusMsg = `${t("common.error_prefix")} ${res.error ?? "failed"}`;
            showAppToast(state.telemetryStatusMsg, "danger");
            return;
          }
          state.telemetryStatusMsg = t("settings.eval_config_saved");
          showAppToast(state.telemetryStatusMsg);
        } finally {
          state.telemetryBusy = false;
          renderAllRegions();
        }
      },
      onClearEvalLogs: async () => {
        if (state.telemetryBusy) return;
        state.telemetryBusy = true;
        renderAllRegions();
        try {
          const isUnlocked = Boolean(state.knowledge.profile?.unlocked);
          const res = await sidecarClearEvalLogs({ scope: isUnlocked ? "both" : "preunlock" });
          await refreshTelemetrySummaryState();
          if (!res.ok) {
            state.telemetryStatusMsg = `${t("common.error_prefix")} ${res.error ?? "failed"}`;
            showAppToast(state.telemetryStatusMsg, "danger");
            return;
          }
          state.telemetryStatusMsg = tCount("settings.eval_cleared_n", res.deleted ?? 0);
          showAppToast(state.telemetryStatusMsg);
        } finally {
          state.telemetryBusy = false;
          renderAllRegions();
        }
      },
      onSelectUiLanguage: async (lang: string) => {
        await handleSelectUiLanguage(lang);
      },
      onTranslateUiLanguage: async (lang: string, force = false) => {
        await handleTranslateUiLanguage(lang, force, false);
      },
      onCancelUiTranslate: async (lang?: string) => {
        await sidecarCancelI18nTranslate(lang);
        renderAllRegions();
      },
      onOverrideUiTranslation: async (
        lang: string,
        key: string,
        text?: string,
        reset = false
      ) => {
        const res = await sidecarOverrideI18n({
          lang,
          key,
          text,
          reset,
          catalog: getCatalogManifestRecord(),
        });
        if (!res.ok) {
          state.i18nStatusMsg = `${t("common.error_prefix")} ${res.error ?? "failed"}`;
          renderAllRegions();
          showAppToast(state.i18nStatusMsg, "danger");
          return;
        }
        const [bundle, st] = await Promise.all([
          sidecarGetI18nBundle(lang),
          sidecarGetI18nStatus(lang),
        ]);
        if (bundle?.ok) {
          setActiveLocaleBundle(
            lang,
            bundle.label || lang,
            bundle.dir === "rtl" ? "rtl" : "ltr",
            bundle.entries ?? {}
          );
        }
        if (st) state.i18nStatus = st;
        state.i18nStatusMsg = reset
          ? t("i18n.status_override_reset", { key })
          : t("i18n.status_override_saved", { key });
        renderAllRegions();
        showAppToast(state.i18nStatusMsg);
      },
      onExportUiPack: async (lang: string) => {
        const res = await sidecarExportI18n(lang);
        if (!res.ok || !res.pack) {
          state.i18nStatusMsg = `${t("common.error_prefix")} ${res.error ?? "failed"}`;
          renderAllRegions();
          showAppToast(state.i18nStatusMsg, "danger");
          return;
        }
        const rawJson = JSON.stringify(res.pack, null, 2);
        const bytes = new TextEncoder().encode(rawJson);
        const saveOutcome = await saveExportedFileToDisk({
          filename: `satz-i18n-${lang}.json`,
          filterName: "Satz UI Translation Pack",
          extension: "json",
          mimeType: "application/json",
          contentB64: encodeBytesToBase64(bytes),
          bytes,
        });
        if (saveOutcome.status === "cancelled") {
          return;
        }
        if (saveOutcome.status === "error") {
          state.i18nStatusMsg = `${t("common.error_prefix")} ${saveOutcome.error}`;
          renderViewportRegion();
          showAppToast(state.i18nStatusMsg, "danger");
          return;
        }
        state.i18nStatusMsg = t("i18n.status_exported", { lang });
        renderViewportRegion();
        showAppToast(state.i18nStatusMsg);
      },
      onImportUiPack: async (rawJson: string) => {
        let parsed: Record<string, unknown> | null = null;
        try {
          parsed = JSON.parse(rawJson) as Record<string, unknown>;
        } catch {
          parsed = null;
        }
        if (!parsed || typeof parsed !== "object") {
          state.i18nStatusMsg = `${t("common.error_prefix")} ${t("i18n.err_invalid_pack")}`;
          renderViewportRegion();
          showAppToast(state.i18nStatusMsg, "danger");
          return;
        }
        const res = await sidecarImportI18n(parsed, true);
        if (!res.ok || !res.lang) {
          state.i18nStatusMsg = `${t("common.error_prefix")} ${res.error ?? t("i18n.err_invalid_pack")}`;
          renderViewportRegion();
          showAppToast(state.i18nStatusMsg, "danger");
          return;
        }
        setActiveLocaleBundle(
          res.lang,
          res.label || res.lang,
          res.dir === "rtl" ? "rtl" : "ltr",
          res.entries ?? {}
        );
        const st = await sidecarGetI18nStatus(res.lang);
        if (st) state.i18nStatus = st;
        state.i18nStatusMsg = t("i18n.status_imported", {
          count: res.imported ?? 0,
          label: res.label ?? res.lang,
        });
        renderAllRegions();
        showAppToast(state.i18nStatusMsg);
      },
      onUpdateContentTranslation: async (patch) => {
        const res = await sidecarUpdateTranslationConfig(patch);
        if (res.ok) {
          state.contentTranslationConfig = res;
          state.contentTranslationStatusMsg = t("settings.tr_saved_msg");
          renderAllRegions();
          showAppToast(state.contentTranslationStatusMsg);
          await Promise.all([
            refreshMailState(),
            refreshNewsState(state.newsActiveLane),
          ]);
          renderAllRegions();
        } else {
          state.contentTranslationStatusMsg = `${t("common.error_prefix")} ${res.error ?? "failed"}`;
          renderAllRegions();
          showAppToast(state.contentTranslationStatusMsg, "danger");
        }
      },
      onBackfillContentTranslation: async () => {
        const res = await sidecarBackfillTranslations();
        if (res.ok) {
          state.contentTranslationStatusMsg = t("settings.tr_backfill_msg", {
            mail: res.queued_mail ?? 0,
            news: res.translated_articles ?? 0,
          });
          showAppToast(state.contentTranslationStatusMsg);
          await Promise.all([
            refreshMailState(),
            refreshNewsState(state.newsActiveLane),
          ]);
        } else {
          state.contentTranslationStatusMsg = `${t("common.error_prefix")} ${res.error ?? "failed"}`;
          showAppToast(state.contentTranslationStatusMsg, "danger");
        }
        renderAllRegions();
      },
      onNotificationsChanged: (msg, variant) => {
        if (msg) showAppToast(msg, variant ?? "info");
        renderTopBarRegion();
      },
  };
}

function renderViewportRegion(): void {
  renderViewportRegionInner();
  if (isAppLocked()) {
    closeFindBar();
    return;
  }
  // v0.24 F1: keep the find bar docked above the re-rendered webview slot (or close it on tab switch).
  syncFindBarAfterRender();
}

function renderViewportRegionInner(): void {
  const viewport = document.getElementById("region-viewport");
  if (!viewport) return;

  if (isAppLocked()) {
    destroyNotesBodyEditorIfActive();
    if (resizeObserver) {
      resizeObserver.disconnect();
    }
    clearAgentPanel();
    viewport.innerHTML = "";
    return;
  }

  if (
    state.activeTabId !== "chat" ||
    state.activeDetail?.conversation.origin !== "notes" ||
    state.showBrainView ||
    state.showKnowledgeView
  ) {
    destroyNotesBodyEditorIfActive();
  }

  if (resizeObserver) {
    resizeObserver.disconnect();
  }

  if (state.showBrainView) {
    clearAgentPanel();
    renderBrainViewBlock(viewport);
    scheduleWebviewLayoutSync();
    return;
  }

  if (state.showKnowledgeView) {
    clearAgentPanel();
    renderKnowledgeView(viewport, getKnowledgeActions(), null, false);
    scheduleWebviewLayoutSync();
    return;
  }

  if (!state.activeDetail) {
    clearAgentPanel();
    renderStartScreen(viewport, getStartScreenActions());
    scheduleWebviewLayoutSync();
    return;
  }

  if (state.compareMode && state.compareTabIds.length >= 2) {
    renderCompareViewport(viewport);
    scheduleWebviewLayoutSync();
    return;
  }

  if (state.activeTabId === "settings-manual") {
    clearAgentPanel();
    renderKnowledgeView(viewport, getKnowledgeActions(), null, false);
    scheduleWebviewLayoutSync();
    return;
  }

  if (state.activeTabId === "passwords-lane" && isPasswordsV2Enabled()) {
    clearAgentPanel();
    renderKnowledgeView(viewport, getKnowledgeActions(), "passwords", false);
    scheduleWebviewLayoutSync();
    return;
  }

  const getNewsViewActions = () => ({
    onOpenSiteUrl: (url: string, title: string, activate = true) => {
      void handleOpenUrlAsTab(url, title, activate);
    },
    onCompareUrls: async (pairs: Array<{ url: string; title: string }>) => {
      await compareNewsUrlPairs(pairs);
    },
    onAskInNewsChat: async (prompt: string) => {
      state.activeTabId = "chat";
      state.compareMode = false;
      renderWorkspaceRegions();
      await handleSendChatMessage(prompt);
    },
    onOpenNewsSettings: (targetTab = "chat") => {
      void openNewsSettingsConversation(targetTab);
    },
    onOpenNewsHome: () => {
      state.newsStoriesFilterQuery = "";
      void openNewsHome("stories");
    },
    ...getInlineProfileGateHandlers(),
    onRefreshShell: () => {
      renderAllRegions();
    },
  });

  if (state.activeTabId === "news-settings-manual") {
    clearAgentPanel();
    renderNewsSettingsManualView(viewport, getNewsViewActions());
    scheduleWebviewLayoutSync();
    return;
  }

  if (state.activeTabId.startsWith("lane:")) {
    clearAgentPanel();
    renderMailLaneView(viewport, {
      onOpenEmailMessage: (messageId, subject) => {
        void openEmailMessageTab(messageId, subject);
      },
      onOpenComposeTab: (seed) => {
        void openComposeTab(seed);
      },
      onOpenSiteUrl: (url, title, activate = true) => {
        void openUrlInMailClientTab(url, title, activate);
      },
      onSelectMailAccount: (accountId) => {
        selectMailAccountFilter(accountId);
      },
      onAddMailAccount: () => {
        void openAddMailAccountSettings();
      },
      onBindEmailReader: (msgId, detailObj, scopeEl) => {
        bindEmailTabHeaderEvents(scopeEl ?? viewport, msgId, detailObj, scopeEl);
      },
      onStartGoogleOAuth: async (payload) => {
        await handleStartGoogleOAuthInBrowserTab(payload);
      },
      onToast: showAppToast,
      onExportContactsFile: async (filename, format, content) => {
        const bytes = new TextEncoder().encode(content);
        let binary = "";
        for (let i = 0; i < bytes.length; i += 1) {
          binary += String.fromCharCode(bytes[i]);
        }
        const b64 = btoa(binary);
        const res = await saveExportedFileToDisk({
          filename,
          filterName: format === "csv" ? "CSV Contacts" : "vCard Contacts",
          extension: format === "csv" ? "csv" : "vcf",
          mimeType: format === "csv" ? "text/csv" : "text/vcard",
          contentB64: b64,
          bytes,
        });
        if (res.status === "saved") {
          showAppToast(t("mail.status_sync_complete"), "info");
        }
      },
      ...getInlineProfileGateHandlers(),
      onRefreshState: async () => {
        await refreshLists();
        renderAllRegions();
      },
    });
    scheduleWebviewLayoutSync();
    return;
  }

  if (state.activeTabId.startsWith("news-lane:")) {
    clearAgentPanel();
    renderNewsLaneView(viewport, getNewsViewActions());
    scheduleWebviewLayoutSync();
    return;
  }

  if (state.activeTabId.startsWith("drives-lane:")) {
    clearAgentPanel();
    renderDrivesView(viewport, {
      onNavigateFolder: (folderKey, pushHistory = true) => {
        if (pushHistory && folderKey !== state.drivesFolderKey) {
          pushDrivesNavHistory();
        }
        state.drivesFolderKey = folderKey;
        state.drivesSearchQuery = "";
        void refreshDrivesState(true);
      },
      onNavigateBack: () => {
        stepDrivesBack();
      },
      onNavigateUp: () => {
        stepDrivesUp();
      },
      onChangeProviderFilter: (prov) => {
        if (prov === state.drivesProviderFilter) return;
        pushDrivesNavHistory();
        state.drivesProviderFilter = prov;
        void refreshDrivesState(true);
      },
      onChangeFileTypeFilter: (ft) => {
        if (ft === state.drivesFileTypeFilter) return;
        pushDrivesNavHistory();
        state.drivesFileTypeFilter = ft;
        void refreshDrivesState(true);
      },
      onChangeOwnerFilter: (owner) => {
        if (owner === state.drivesOwnerFilter) return;
        pushDrivesNavHistory();
        state.drivesOwnerFilter = owner;
        void refreshDrivesState(true);
      },
      onResetFilters: () => {
        pushDrivesNavHistory();
        state.drivesProviderFilter = "all";
        state.drivesFileTypeFilter = "all";
        state.drivesOwnerFilter = "all";
        state.drivesSearchQuery = "";
        void refreshDrivesState(true);
      },
      onOpenDocumentInTab: (url, title, activate) => {
        void handleOpenUrlAsTab(url, title, activate);
      },
      onTriggerSync: (fullResync = false) => {
        void (async () => {
          state.drivesSyncing = true;
          renderViewportRegion();
          try {
            await sidecarSyncDrives({ full_resync: fullResync, blocking: true });
            await refreshDrivesState(false, { showLoading: true });
          } finally {
            state.drivesSyncing = false;
            renderAllRegions();
          }
        })();
      },
      onConnectGoogleDrive: (payload) => {
        void handleStartDrivesOAuthFlow("gdrive", payload);
      },
      onConnectOneDrive: (payload) => {
        void handleStartDrivesOAuthFlow("onedrive", payload);
      },
      onDisconnectProvider: (provider) => {
        void (async () => {
          state.drivesLoading = true;
          renderViewportRegion();
          try {
            await sidecarDisconnectDrive(provider, true, false);
            state.drivesFolderKey = "";
            state.drivesNavStack = [];
            await refreshDrivesState(true);
          } catch {
            state.drivesLoading = false;
            renderAllRegions();
          }
        })();
      },
      onOpenProfileUnlock: () => {
        state.profilePromptDismissed = false;
        openProfileGateOrOnboarding();
        renderAllRegions();
      },
      ...getInlineProfileGateHandlers(),
    });
    scheduleWebviewLayoutSync();
    return;
  }

  if (state.activeTabId === "chat" && state.activeDetail.conversation.origin === "notes") {
    clearAgentPanel();
    renderNotesView(viewport, getNotesViewActions());
    scheduleWebviewLayoutSync();
    return;
  }

  if (state.activeTabId === "chat") {
    viewport.innerHTML = `
      <div class="chat-view">
        <div class="viewport-primary" id="chat-main-container"></div>
      </div>
    `;
    const chatEl = document.getElementById("chat-main-container");
    if (chatEl) {
      renderChatPanel(chatEl, getChatActions());
    }
    const sourcesEl = mountAgentPanel(
      `Sources (${state.activeDetail.sources.length})`,
      "chat-sources-rail",
      false
    );
    if (sourcesEl) {
      renderSourcesPanel(sourcesEl, {
        onToggleSourceInContext: async (sourceId, inContext) => {
          await apiSetSourceInContext(sourceId, inContext);
          if (state.activeDetail) {
            state.activeDetail = await apiGetConversation(
              state.activeDetail.conversation.id
            );
          }
          renderViewportRegion();
        },
        onJumpToSource: (src) => {
          void handleCitationClick(1, src.id);
        },
        onOpenSourceInNewTab: (url, title, activate = false) => {
          void handleOpenUrlAsTab(url, title, activate);
        },
        onRecaptureTab: () => {
          void handleRecaptureAllTabs();
        },
      });
    }
    scheduleWebviewLayoutSync();
    return;
  }

  renderSiteTabViewport(viewport);
  scheduleWebviewLayoutSync();
}

function renderSiteTabViewport(viewport: HTMLElement): void {
  const detail = state.activeDetail;
  if (!detail) return;
  const tab = detail.tabs.find((t) => t.id === state.activeTabId && t.is_open);
  if (!tab) {
    state.activeTabId = "chat";
    renderViewportRegion();
    return;
  }

  if (tab.kind === "compose") {
    clearAgentPanel();
    renderComposeTabView(
      viewport,
      tab,
      () => {
        renderViewportRegion();
      },
      {
        onToast: showAppToast,
        onSent: handleComposeMailDelivered,
      }
    );
    return;
  }

  if (tab.kind === "mail" || tab.url.startsWith("satzmail://")) {
    const mid = tab.url.replace("satzmail://message/", "").split("/")[0].trim();
    const cachedDetail = state.mailMessageDetails[mid];
    const cachedHtml = state.mailMessageHtml[mid];
    const hasCachedHtml = Boolean(cachedHtml?.html?.trim());
    if ((!cachedDetail || !hasCachedHtml) && mid) {
      void (async () => {
        const [res, htmlRes] = await Promise.all([
          cachedDetail
            ? Promise.resolve(cachedDetail)
            : sidecarGetMailMessage(mid),
          hasCachedHtml
            ? Promise.resolve({ ok: true, ...cachedHtml })
            : sidecarGetMailMessageHtml(mid),
        ]);
        let changed = false;
        if (res.ok && !state.mailMessageDetails[mid]) {
          state.mailMessageDetails[mid] = res;
          changed = true;
        }
        if (htmlRes.ok && htmlRes.html && htmlRes.html.trim() && !state.mailMessageHtml[mid]?.html?.trim()) {
          state.mailMessageHtml[mid] = {
            html: htmlRes.html,
            csp:
              htmlRes.csp ||
              "default-src 'none'; img-src data: cid:; style-src 'unsafe-inline'; font-src data:",
            translated_html: htmlRes.translated_html || undefined,
            translation_source_lang: htmlRes.translation_source_lang || undefined,
            translation_target_lang: htmlRes.translation_target_lang || undefined,
          };
          changed = true;
        }
        if (changed) {
          renderViewportRegion();
        }
      })();
    }

    const msgObj = (cachedDetail?.message ?? cachedDetail ?? {}) as Record<
      string,
      unknown
    >;
    const partsObj = (msgObj.parts ?? {}) as Record<string, string>;
    const plainFallback = String(
      partsObj.new || msgObj.body_text || msgObj.snippet || ""
    );
    const trObj = (msgObj.translation as Record<string, unknown> | undefined) ?? undefined;
    const showOrig = Boolean(mid && state.mailMessageShowOriginal[mid]);
    const trPlain = String(trObj?.new_text || trObj?.snippet || "").trim();
    const effectivePlain = !showOrig && trPlain ? trPlain : plainFallback;
    const effectiveHtml =
      !showOrig && cachedHtml?.translated_html
        ? cachedHtml.translated_html
        : cachedHtml?.html;
    const bodySource = resolveMailBodySource({
      showOriginal: showOrig,
      hasTranslatedHtml: Boolean(cachedHtml?.translated_html),
      hasHtml: Boolean(cachedHtml?.html),
    });
    const msgLinks = Array.isArray(msgObj.links)
      ? (msgObj.links as Array<{ text: string; href: string }>)
      : undefined;
    const defaultCsp =
      "default-src 'none'; img-src data: cid:; style-src 'unsafe-inline'; font-src data:";
    const effectiveCsp = cachedHtml?.csp || defaultCsp;
    const srcdocWithCsp = buildMailIframeSrcdoc(
      effectiveHtml,
      effectivePlain,
      effectiveCsp,
      msgLinks
    );

    viewport.innerHTML = `
      <div class="mail-email-tab">
        ${renderEmailTabHeaderHtml(tab, cachedDetail)}
        <div id="webview-slot-${escapeHtml(tab.id)}" class="webview-slot mail-email-slot">
          ${
            srcdocWithCsp
              ? `<iframe
                  id="email-iframe-${escapeHtml(tab.id)}"
                  class="email-frame"
                  sandbox="allow-same-origin"
                  referrerpolicy="no-referrer"
                  data-body-source="${escapeHtml(bodySource)}"
                  srcdoc="${escapeHtml(srcdocWithCsp)}"
                ></iframe>`
              : `loading ${escapeHtml(tab.url)}...`
          }
        </div>
      </div>
    `;

    const mailRailEl = mountAgentPanel("Email context", "site-tab-agent-rail", false);
    if (mailRailEl) {
      mailRailEl.innerHTML = renderEmailAgentRailCardsHtml(cachedDetail);
    }

    bindMailIframeInteractions(viewport, {
      onOpenUrl: (url, title, activate = true) => {
        void openUrlInMailClientTab(url, title, activate);
      },
      onOpenMailto: (seed) => {
        void openComposeTab(seed);
      },
    });
    bindEmailTabHeaderEvents(
      document.getElementById("region-shell") ?? viewport,
      mid,
      cachedDetail
    );
    bindToolbarEvents(viewport);
    return;
  }

  const tabDomain = extractDomain(tab.url);
  const promoCacheKey = `${tab.id}:${tabDomain}`;
  if (
    tabDomain &&
    tab.url !== "about:blank" &&
    state.siteTabPromoCodes[promoCacheKey] === undefined &&
    state.sidecar.online
  ) {
    state.siteTabPromoCodes[promoCacheKey] = [];
    void (async () => {
      const codes = await sidecarGetMailCodes(tabDomain);
      state.siteTabPromoCodes[promoCacheKey] = codes;
      state.siteTabPromoCodes[tab.id] = codes;
      if (codes.length > 0 && state.activeTabId === tab.id) {
        renderTopBarRegion();
      }
    })();
  }

  const mediaPermReq = state.mediaPermissionRequestsByTab[tab.id];
  const curTabOrigin = (() => {
    try {
      return new URL(tab.url).origin;
    } catch {
      return "";
    }
  })();
  const mediaKindLabel =
    mediaPermReq?.kind === "camera"
      ? t("media.perm_camera")
      : mediaPermReq?.kind === "microphone"
        ? t("media.perm_microphone")
        : mediaPermReq?.kind === "clipboard_read"
          ? t("media.perm_clipboard_read")
          : t("media.perm_camera_microphone");
  const mediaPromptText =
    mediaPermReq?.kind === "clipboard_read"
      ? t("media.perm_prompt_clipboard", { origin: mediaPermReq.origin })
      : t("media.perm_prompt", { origin: mediaPermReq?.origin || "", kind: mediaKindLabel });
  const mediaPermHtml =
    mediaPermReq && (!curTabOrigin || curTabOrigin === mediaPermReq.origin)
      ? `
        <div class="media-perm-bar" role="region" aria-label="${escapeHtml(t("media.perm_bar_aria"))}">
          ${icon(mediaPermReq.kind === "clipboard_read" ? "lock" : "mic", "ico-sm")}
          <span class="media-perm-msg">${escapeHtml(mediaPromptText)}</span>
          <div class="media-perm-actions">
            <button type="button" class="btn btn--primary btn--s" data-media-perm-decide="allow" data-media-perm-req="${escapeHtml(mediaPermReq.request_id)}" data-media-perm-tab="${escapeHtml(tab.id)}">${escapeHtml(t("media.perm_allow"))}</button>
            <button type="button" class="btn btn--secondary btn--s" data-media-perm-decide="block" data-media-perm-req="${escapeHtml(mediaPermReq.request_id)}" data-media-perm-tab="${escapeHtml(tab.id)}">${escapeHtml(t("media.perm_block"))}</button>
          </div>
        </div>
      `
      : "";

  viewport.innerHTML = `
    <div class="chat-view">
      <div class="viewport-primary">
        ${mediaPermHtml}
        <div id="webview-slot-${escapeHtml(tab.id)}" class="webview-slot">
          ${
            tab.url === "about:blank"
              ? escapeHtml(t("main.new_tab_hint"))
              : escapeHtml(t("main.loading_url", { url: tab.url }))
          }
        </div>
      </div>
    </div>
  `;

  const railEl = mountAgentPanel("Assistant", "site-tab-agent-rail", true);
  if (railEl) {
    renderChatPanel(railEl, getChatActions());
  }

  bindToolbarEvents(viewport);
}

function renderCompareViewport(viewport: HTMLElement): void {
  const detail = state.activeDetail;
  if (!detail) return;
  const tabs = state.compareTabIds
    .slice(0, 4)
    .map((id) => detail.tabs.find((t) => t.id === id && t.is_open))
    .filter((t): t is NonNullable<typeof t> => Boolean(t));

  const count = Math.max(2, Math.min(4, tabs.length));

  viewport.innerHTML = `
    <div class="compare-view">
      <div class="compare-grid panes-${count}">
        ${tabs
          .map(
            (tab) => `
          <div class="compare-tile">
            <div class="tile-h">
              <button class="ibtn ibtn--s" type="button" data-nav-btn="back" data-tab="${escapeHtml(tab.id)}" title="${escapeHtml(t("top.back"))}">${icon("back", "ico-sm")}</button>
              <button class="ibtn ibtn--s" type="button" data-nav-btn="forward" data-tab="${escapeHtml(tab.id)}" title="${escapeHtml(t("top.forward"))}">${icon("fwd", "ico-sm")}</button>
              <button class="ibtn ibtn--s" type="button" data-nav-btn="reload" data-tab="${escapeHtml(tab.id)}" title="${escapeHtml(t("top.reload"))}">${icon("reload", "ico-sm")}</button>
              <input
                id="address-input-${escapeHtml(tab.id)}"
                class="address-input tile-addr"
                data-address-tab="${escapeHtml(tab.id)}"
                type="text"
                spellcheck="false"
                autocorrect="off"
                autocapitalize="off"
                placeholder="${escapeHtml(t("main.tile_addr_ph"))}"
                value="${escapeHtml(tab.url === "about:blank" ? "" : tab.url)}"
              />
            </div>
            <div id="webview-slot-${escapeHtml(tab.id)}" class="webview-slot">
              ${escapeHtml(t("main.tile_loading", { target: extractDomain(tab.url) || tab.url }))}
            </div>
          </div>
        `
          )
          .join("")}
      </div>
    </div>
  `;

  const railEl = mountAgentPanel("Assistant", "compare-agent-rail", true);
  if (railEl) {
    renderChatPanel(railEl, getChatActions());
  }

  bindToolbarEvents(viewport);
}

function bindToolbarEvents(viewport: HTMLElement): void {
  viewport.querySelectorAll("[data-nav-btn]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const action = el.getAttribute("data-nav-btn") as
        | "back"
        | "forward"
        | "reload";
      const tabId = el.getAttribute("data-tab");
      if (tabId) {
        void apiControlTab(tabId, action);
      }
    });
  });

  viewport.querySelectorAll("[data-address-tab]").forEach((input) => {
    input.addEventListener("keydown", async (e) => {
      if ((e as KeyboardEvent).key === "Enter") {
        const el = input as HTMLInputElement;
        const tabId = el.getAttribute("data-address-tab");
        if (tabId && state.activeDetail) {
          const targetUrl = normalizeUrl(el.value);
          if (isSearchLikeAddressInput(el.value)) {
            void sidecarHistoryRecordQuery(el.value, "web_search", state.activeDetail.conversation.id);
          }
          void sidecarLogBehaviorEvent({
            event_type: "typed_url",
            domain: extractDomain(targetUrl),
            url: targetUrl,
            query: el.value.trim().slice(0, 200),
            subject_type: "url",
            subject_key: extractDomain(targetUrl) || targetUrl,
            weight: 2.5,
            provenance: "user_typed",
          });
          await apiNavigateTab(tabId, targetUrl, "typed");
          state.activeDetail = await apiGetConversation(
            state.activeDetail.conversation.id
          );
          await refreshLists();
          renderRailRegion();
          renderTabStripRegion();
          renderViewportRegion();
          renderStatusLine();
        }
      }
    });
  });

  viewport
    .querySelector("#toggle-agent-rail-btn")
    ?.addEventListener("click", () => {
      toggleAgentRail();
    });

  viewport.querySelectorAll("[data-media-perm-decide]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const decision = el.getAttribute("data-media-perm-decide");
      const reqId = el.getAttribute("data-media-perm-req");
      const tabId = el.getAttribute("data-media-perm-tab");
      if ((decision === "allow" || decision === "block") && reqId) {
        if (tabId) {
          delete state.mediaPermissionRequestsByTab[tabId];
        }
        renderViewportRegion();
        scheduleWebviewLayoutSync();
        void apiRespondTabMediaPermission(reqId, decision);
      }
    });
  });

  viewport.querySelectorAll("[data-codes-pill-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const tabId = (btn as HTMLElement).getAttribute("data-codes-pill-tab");
      if (!tabId) return;
      const opening = state.openCodesPopoverTabId !== tabId;
      state.openCodesPopoverTabId = opening ? tabId : null;
      if (opening) {
        const tab = state.activeDetail?.tabs.find((t) => t.id === tabId);
        if (tab?.url) {
          void sidecarLogBehaviorEvent({
            event_type: "codes_check",
            domain: extractDomain(tab.url),
            url: tab.url,
          });
        }
      }
      renderViewportRegion();
    });
  });

  viewport.querySelectorAll("[data-copy-promo-code]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const code = el.getAttribute("data-copy-promo-code") || "";
      if (code && navigator.clipboard) {
        void navigator.clipboard.writeText(code);
        el.textContent = t("main.tile_copied_code", { code });
      }
    });
  });

  viewport.querySelectorAll("[data-watch-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const el = btn as HTMLElement;
      const tabId = el.getAttribute("data-watch-tab");
      const tab = state.activeDetail?.tabs.find((t) => t.id === tabId);
      if (tab && state.activeDetail) {
        void handleWatchTarget(
          state.activeDetail.conversation.id,
          tab.url,
          tab.title || extractDomain(tab.url)
        );
        el.textContent = t("main.tile_watching");
      }
    });
  });

  viewport
    .querySelector("#compare-run-comparer-btn")
    ?.addEventListener("click", () => {
      void handleRunComparer("compare these");
    });

  viewport
    .querySelector("#compare-exit-btn")
    ?.addEventListener("click", () => {
      state.compareMode = false;
      renderWorkspaceRegions();
    });

  if (resizeObserver) {
    viewport.querySelectorAll(".webview-slot").forEach((slot) => {
      resizeObserver?.observe(slot);
    });
  }
}

function getChatActions() {
  return {
    onSendMessage: (
      text: string,
      images?: ChatImageAttachment[],
      stagedFiles?: StagedSettingsFile[]
    ) => {
      void handleSendChatMessage(text, images, { stagedFiles });
    },
    onStopStreaming: (convId?: string) => {
      stopStreamingTurn(convId);
    },
    onStageConfigFiles: async (files: File[], convId: string) => {
      const MAX_BYTES = 512 * 1024;
      const existing = [...(state.pendingStagedFilesByConv[convId] ?? [])];
      const notices: string[] = [];
      for (const file of files) {
        if (file.size > MAX_BYTES) {
          notices.push(t("main.stage_size_limit", { filename: file.name }));
          continue;
        }
        try {
          const contentText = await file.text();
          const res = await sidecarStageSettingsFile({
            filename: file.name,
            mime: file.type || "text/plain",
            content_text: contentText,
          });
          if (res.ok && res.staged) {
            if (!existing.some((x) => x.staging_id === res.staged!.staging_id)) {
              existing.push(res.staged);
            }
          } else {
            notices.push(res.error || t("main.stage_err", { filename: file.name }));
          }
        } catch {
          notices.push(t("main.stage_unreadable", { filename: file.name }));
        }
      }
      if (existing.length > 0) {
        state.pendingStagedFilesByConv[convId] = existing;
      }
      state.chatImageNotice = notices.join(" ");
      renderViewportRegion();
    },
    onRetryMessage: (text: string, images?: ChatImageAttachment[], msgId?: string) => {
      const convId = state.activeDetail?.conversation.id ?? "";
      const ctx = getLastTurnTelemetryContext(convId, msgId);
      const prevEffort = state.lastEffortByConv[convId] ?? "minimal";
      const nextEffort = nextEffortTier(prevEffort);
      recordHarnessOutcomeSignal("retry", {
        prompt: text || ctx.prompt,
        modelId: ctx.model,
        sourceCount: ctx.sourceCount,
        charsCut: ctx.charsCut,
        effortLevel: prevEffort,
        hasUntrustedSources: ctx.hasUntrustedSources,
      });
      void handleSendChatMessage(text, images, { minEffort: nextEffort });
    },
    onRerunNoPersonalization: (text: string) => {
      void handleSendChatMessage(text, undefined, { noPersonalization: true });
    },
    onChangeModel: (model: LocalModelId) => {
      const prevModel = state.selectedModel;
      const convId = state.activeDetail?.conversation.id ?? "";
      const lastPrompt = state.lastPromptByConv[convId] ?? "";
      if (model !== prevModel && (lastPrompt || (state.activeDetail?.messages.length ?? 0) > 0)) {
        const ctx = getLastTurnTelemetryContext(convId);
        recordHarnessOutcomeSignal("manual_model_override", {
          prompt: ctx.prompt || lastPrompt,
          modelId: prevModel,
          sourceCount: ctx.sourceCount,
          charsCut: ctx.charsCut,
          targetModel: model,
        });
      }
      state.userOverrodeModelInSession = true;
      state.selectedModel = model;
      renderViewportRegion();
      renderStatusLine();
    },
    onUsePlanckInstead: (text: string, msgId?: string) => {
      const convId = state.activeDetail?.conversation.id ?? "";
      const ctx = getLastTurnTelemetryContext(convId, msgId);
      const openTabs = getActiveTabSources(state.activeDetail);
      const hertzReady =
        state.sidecar.model_config?.local_models?.hertz_ready ??
        (state.sidecar.models.find((m) => m.id === "hertz (reader)")?.state !== "missing");
      const nextPlanckModel: LocalModelId =
        openTabs.length > 0 && !state.webSearchEnabled
          ? hertzReady
            ? "hertz (reader)"
            : "planck (reader)"
          : "planck3 (web)";
      recordHarnessOutcomeSignal("use_planck_instead", {
        prompt: text || ctx.prompt,
        modelId: ctx.model,
        sourceCount: ctx.sourceCount,
        charsCut: ctx.charsCut,
        targetModel: nextPlanckModel,
        hasUntrustedSources: ctx.hasUntrustedSources,
      });
      state.userOverrodeModelInSession = true;
      state.selectedModel = nextPlanckModel;
      renderViewportRegion();
      renderStatusLine();
      void handleSendChatMessage(text, [], { forceCurrentModel: true });
    },
    onApplyRoutingSuggestion: (
      kind: "enable_web" | "enable_mail" | "switch_model",
      model: string,
      prompt: string,
      msgId?: string
    ) => {
      const conv = state.activeDetail?.conversation;
      const convId = conv?.id ?? "";
      if (msgId) {
        delete state.messageRoutingSuggestions[msgId];
        const msgObj = state.activeDetail?.messages.find((m) => m.id === msgId);
        if (msgObj) {
          msgObj.routing_suggestions = undefined;
        }
      }
      if (kind === "enable_web") {
        if (convId && isPrivateChatOrigin(conv?.origin)) {
          state.privateOriginWebEnabled[convId] = true;
        } else {
          state.webSearchEnabled = true;
        }
        recordHarnessOutcomeSignal("manual_context_override", {
          prompt,
          webEnabled: true,
        });
        renderViewportRegion();
        renderStatusLine();
        void handleSendChatMessage(prompt, [], {
          routeOverride: {
            kind: "ask_model",
            label: prompt,
            destination: "chat",
            privacy: "web",
            leaves_machine: true,
            auto_web: true,
          },
        });
      } else if (kind === "enable_mail") {
        state.mailContextEnabled = true;
        recordHarnessOutcomeSignal("manual_context_override", {
          prompt,
          mailEnabled: true,
        });
        renderViewportRegion();
        renderStatusLine();
        void handleSendChatMessage(prompt, [], {
          routeOverride: {
            kind: "ask_model",
            label: prompt,
            destination: "chat",
            privacy: "local only",
            leaves_machine: false,
            auto_mail: true,
          },
        });
      } else if (kind === "switch_model" && model) {
        const prevModel = state.selectedModel;
        const nextModel = model as LocalModelId;
        recordHarnessOutcomeSignal("manual_model_override", {
          prompt,
          modelId: prevModel,
          targetModel: nextModel,
        });
        state.userOverrodeModelInSession = true;
        state.selectedModel = nextModel;
        renderViewportRegion();
        renderStatusLine();
        void handleSendChatMessage(prompt, [], {
          forceCurrentModel: true,
          routeOverride: {
            kind: "ask_model",
            label: prompt,
            destination: `chat (${nextModel})`,
            privacy: nextModel === "planck3 (web)" ? "web" : "cloud",
            leaves_machine: true,
            model: nextModel,
          },
        });
      }
    },
    onOpenModelsSettings: () => {
      void openModelsSettings();
    },
    onFlaggedCitationClick: (_citeLabel: string, _kind: "src" | "brain" | "unsourced", msgId?: string) => {
      const convId = state.activeDetail?.conversation.id ?? "";
      const ctx = getLastTurnTelemetryContext(convId, msgId);
      recordHarnessOutcomeSignal("citation_flagged_click", {
        prompt: ctx.prompt,
        modelId: ctx.model,
        sourceCount: ctx.sourceCount,
        charsCut: ctx.charsCut,
        hasUntrustedSources: ctx.hasUntrustedSources,
      });
    },
    onToggleWeb: () => {
      const conv = state.activeDetail?.conversation;
      const convId = conv?.id ?? "";
      const convOrigin = conv?.origin;
      if (convId && isPrivateChatOrigin(convOrigin)) {
        state.privateOriginWebEnabled[convId] = !Boolean(
          state.privateOriginWebEnabled[convId]
        );
      } else {
        state.webSearchEnabled = !state.webSearchEnabled;
      }
      const webNow = isEffectiveWebEnabledForConv(convId, convOrigin);
      const ctx = getLastTurnTelemetryContext(convId);
      if (webNow && ctx.prompt) {
        recordHarnessOutcomeSignal("manual_context_override", {
          prompt: ctx.prompt,
          modelId: ctx.model,
          sourceCount: ctx.sourceCount,
          charsCut: ctx.charsCut,
          webEnabled: webNow,
          mailEnabled: state.mailContextEnabled,
        });
      }
      renderViewportRegion();
    },
    onToggleMail: () => {
      if (state.activeDetail?.conversation.origin === "mail") {
        return;
      }
      state.mailContextEnabled = !state.mailContextEnabled;
      const convId = state.activeDetail?.conversation.id ?? "";
      const ctx = getLastTurnTelemetryContext(convId);
      if (state.mailContextEnabled && ctx.prompt) {
        recordHarnessOutcomeSignal("manual_context_override", {
          prompt: ctx.prompt,
          modelId: ctx.model,
          sourceCount: ctx.sourceCount,
          charsCut: ctx.charsCut,
          webEnabled: state.webSearchEnabled,
          mailEnabled: state.mailContextEnabled,
        });
      }
      renderViewportRegion();
    },
    onToggleDrives: () => {
      if (state.activeDetail?.conversation.origin === "drives") {
        return;
      }
      state.drivesContextEnabled = !state.drivesContextEnabled;
      renderViewportRegion();
    },
    onOpenDrivesFiles: () => {
      state.activeTabId = "drives-lane:files";
      state.compareMode = false;
      state.drivesLoading = true;
      renderWorkspaceRegions();
      void refreshDrivesState(true, { showLoading: true, renderImmediately: false });
    },
    onOpenNotesList: () => {
      state.activeTabId = "chat";
      state.compareMode = false;
      renderWorkspaceRegions();
      void refreshNotesWorkspace(true).then(() => {
        renderWorkspaceRegions();
      });
    },
    onToggleVoicePrompt: () => {
      void toggleVoicePromptDictation("chat", getAudioUiCallbacks());
    },
    onStartInlineCompose: () => {
      void createInlineComposeInChat();
    },
    onPopoutInlineCompose: (draft: MailComposeDraft) => {
      void openComposeTab({ ...draft });
    },
    onComposeDraftUpdated: (msgId: string, draft: MailComposeDraft) => {
      state.inlineChatDrafts[msgId] = draft;
      void persistMessageExtrasPatch(msgId, { email_draft: draft });
    },
    onComposeSent: () => {
      handleComposeMailDelivered();
    },
    onToast: (msg: string, variant?: "info" | "danger") => {
      showAppToast(msg, variant ?? "info");
    },
    onClickCitation: (citationIndex: number, sourceId: string | null) => {
      void handleCitationClick(citationIndex, sourceId);
    },
    onClickBrainCitation: (slug: string) => {
      void (async () => {
        if (slug.startsWith("note:")) {
          state.showBrainView = false;
          state.showKnowledgeView = false;
          await openNotesWorkspace(slug.slice(5));
          return;
        }
        state.highlightedBrainSlug = slug;
        state.showBrainView = true;
        state.showKnowledgeView = false;
        const kb = await sidecarFetchKnowledge();
        if (kb) state.knowledge = kb;
        renderAllRegions();
      })();
    },
    onOpenUrlAsTab: (url: string, title: string, activate = true) => {
      if (state.activeDetail?.conversation.origin === "mail") {
        void openUrlInMailClientTab(url, title, activate);
      } else {
        void handleOpenUrlAsTab(url, title, activate);
      }
    },
    onSelectTab: (tabId: string) => {
      state.compareMode = false;
      state.activeTabId = tabId;
      renderWorkspaceRegions();
      if (tabId !== "chat") {
        const tab = state.activeDetail?.tabs.find((tb) => tb.id === tabId && tb.kind === "site");
        if (tab?.url && isNotificationsV1Enabled()) {
          void syncTabNotificationPermission(tab.id, tab.url).then(() => {
            if (state.activeTabId === tab.id) renderTopBarRegion();
          });
        }
        focusSiteTabSoon(tabId);
      }
    },
    onCloseTab: (tabId: string) => {
      void handleCloseTab(tabId);
    },
    onNewTab: () => {
      void handleCreateNewTab();
    },
    onRecaptureTab: () => {
      void handleRecaptureAllTabs();
    },
    onRecaptureAllTabs: () => {
      void handleRecaptureAllTabs();
    },
    onAcceptProposal: (proposalId: string, msgId: string) => {
      void (async () => {
        const res = await sidecarAcceptBrainProposal(proposalId);
        if (res.ok) {
          const targetMsg = state.activeDetail?.messages.find((m) => m.id === msgId);
          const list = (state.messageProposals[msgId] ?? targetMsg?.proposals ?? []).map((p) =>
            p.proposal_id === proposalId ? { ...p, status: "accepted" as const } : p
          );
          const accepted = list.find((p) => p.proposal_id === proposalId);
          state.messageProposals[msgId] = list;
          await persistMessageExtrasPatch(msgId, { proposals: list });
          const kb = await sidecarFetchKnowledge();
          if (kb) state.knowledge = kb;
          renderViewportRegion();
          showAppToast(
            t("chat.toast_proposal_accepted", { name: accepted?.name || proposalId }),
            "info"
          );
        } else {
          showAppToast(t("chat.toast_proposal_err"), "danger");
        }
      })();
    },
    onRejectProposal: (proposalId: string, msgId: string) => {
      void (async () => {
        const ok = await sidecarRejectBrainProposal(proposalId);
        if (ok) {
          const targetMsg = state.activeDetail?.messages.find((m) => m.id === msgId);
          const list = (state.messageProposals[msgId] ?? targetMsg?.proposals ?? []).map((p) =>
            p.proposal_id === proposalId ? { ...p, status: "rejected" as const } : p
          );
          const rejected = list.find((p) => p.proposal_id === proposalId);
          state.messageProposals[msgId] = list;
          await persistMessageExtrasPatch(msgId, { proposals: list });
          renderViewportRegion();
          showAppToast(
            t("chat.toast_proposal_rejected", { name: rejected?.name || proposalId }),
            "info"
          );
        } else {
          showAppToast(t("chat.toast_proposal_err"), "danger");
        }
      })();
    },
    onRunComparer: () => {
      void handleRunComparer("compare these");
    },
    onWatchAnswer: (_msgId: string, content: string) => {
      if (!state.activeDetail) return;
      const convId = state.activeDetail.conversation.id;
      const openTab = state.activeDetail.tabs.find((t) => t.is_open);
      const primarySrc = state.activeDetail.sources[0];
      const target =
        openTab?.url && openTab.url !== "about:blank"
          ? openTab.url
          : primarySrc?.url || content.slice(0, 80);
      const title =
        openTab?.title ||
        primarySrc?.title ||
        state.activeDetail.conversation.title;
      void handleWatchTarget(convId, target, title, content.slice(0, 120));
    },
    onSaveMsgToNote: (msgId: string) => {
      const msg = state.activeDetail?.messages.find((m) => m.id === msgId);
      if (!msg || !msg.content.trim()) return;
      const msgs = state.activeDetail?.messages ?? [];
      const idx = msgs.findIndex((m) => m.id === msgId);
      let userPrompt = "";
      for (let i = idx - 1; i >= 0; i -= 1) {
        if (msgs[i].role === "user") {
          userPrompt = msgs[i].content.trim();
          break;
        }
      }
      const primarySrc = state.activeDetail?.sources?.[0];
      void handleSaveChatCaptureToNote({
        origin: "chat",
        noteTitle: (userPrompt || msg.content.split("\n")[0] || "Chat Note").slice(0, 80),
        sourceUrl: primarySrc?.url || "",
        sourceTitle: primarySrc?.title || state.activeDetail?.conversation.title || "",
        quote: msg.content,
      });
    },
    onSaveSourceToNote: (payload: { url: string; title: string; quote: string }) => {
      void handleSaveChatCaptureToNote({
        origin: "chat",
        noteTitle: (payload.title || extractDomain(payload.url) || "Captured Source").slice(0, 80),
        sourceUrl: payload.url,
        sourceTitle: payload.title,
        quote: payload.quote || payload.title,
      });
    },
    onSaveAsSkill: (payload: { taskId?: string; msgId?: string }) => {
      void (async () => {
        const cid = state.activeDetail?.conversation.id ?? "default";
        if (payload.taskId) {
          await sidecarSaveAsSkill({ conversation_id: cid, task_id: payload.taskId });
        } else if (payload.msgId && state.activeDetail) {
          const msgs = state.activeDetail.messages;
          const idx = msgs.findIndex((m) => m.id === payload.msgId);
          const msg = idx >= 0 ? msgs[idx] : undefined;
          let userPrompt = "";
          for (let i = idx - 1; i >= 0; i -= 1) {
            if (msgs[i].role === "user") {
              userPrompt = msgs[i].content;
              break;
            }
          }
          const srcIds = (() => {
            try {
              return JSON.parse(msg?.source_ids_json || "[]") as string[];
            } catch {
              return [];
            }
          })();
          const usedSources = state.activeDetail.sources
            .filter((s) => srcIds.includes(s.id) || srcIds.includes(s.url))
            .map((s) => ({ id: s.id, url: s.url, domain: s.domain, title: s.title }));
          await sidecarSaveAsSkill({
            conversation_id: cid,
            name: (userPrompt || msg?.content || "Saved Skill").slice(0, 60),
            user_prompt: userPrompt,
            assistant_text: msg?.content ?? "",
            sources: usedSources,
          });
        }
        const kb = await sidecarFetchKnowledge();
        if (kb) state.knowledge = kb;
        showAppToast(t("main.toast_skill_saved"), "info");
      })();
    },
    onSaveFailureAsEval: (msgId: string) => {
      void (async () => {
        if (!state.activeDetail) return;
        const cid = state.activeDetail.conversation.id;
        const msgs = state.activeDetail.messages;
        const idx = msgs.findIndex((m) => m.id === msgId);
        const msg = idx >= 0 ? msgs[idx] : undefined;
        if (!msg) return;
        let userPrompt = "";
        let priorMsgs: Array<{ role: string; content: string }> = [];
        for (let i = idx - 1; i >= 0; i -= 1) {
          if (msgs[i].role === "user") {
            userPrompt = msgs[i].content;
            priorMsgs = msgs
              .slice(Math.max(0, i - 4), i)
              .map((m) => ({ role: m.role, content: m.content }));
            break;
          }
        }
        const srcIds = (() => {
          try {
            return JSON.parse(msg.source_ids_json || "[]") as string[];
          } catch {
            return [];
          }
        })();
        const emailCards = msg.email_cards ?? state.messageEmailCards[msg.id] ?? [];
        const attachedSources: Array<Record<string, unknown>> = state.activeDetail.sources
          .filter((s) => srcIds.length === 0 || srcIds.includes(s.id) || srcIds.includes(s.url))
          .slice(0, 10)
          .map((s) => ({
            id: s.id,
            url: s.url,
            domain: s.domain,
            title: s.title,
            is_open_tab: s.in_context,
          }));
        for (const ec of emailCards) {
          if (!attachedSources.some((x) => x.id === ec.source_id || x.id === `mail:${ec.message_id}`)) {
            attachedSources.push({
              id: `mail:${ec.message_id}`,
              url: `satzmail://message/${ec.message_id}`,
              domain: "mail",
              title: ec.subject,
              is_open_tab: true,
              text: ec.body_text || ec.snippet,
              mail_fixture: {
                from_addr: `${ec.from_name} <${ec.from_addr}>`.trim(),
                subject: ec.subject,
                plain_body: ec.body_text || ec.snippet,
              },
            });
          }
        }
        const res = await sidecarCaptureFailureEval({
          user_msg: userPrompt,
          bad_assistant_answer: msg.content,
          sources: attachedSources,
          prior_messages: priorMsgs,
          model_id: msg.model ?? state.selectedModel,
          web_enabled: isEffectiveWebEnabledForConv(
            cid,
            state.activeDetail?.conversation.origin
          ),
          mail_enabled: state.mailContextEnabled,
          tools_used: msg.tools_used,
          citation_check: msg.citation_check as unknown as Array<Record<string, unknown>>,
          tasks: state.conversationTasks[cid] ?? [],
        });
        if (res.ok && res.eval_case) {
          state.savedEvalByMsgId[msgId] = res.eval_case.eval_id;
          state.evalStatusMsg = t("main.eval_captured", { id: res.eval_case.eval_id });
          const kb = await sidecarFetchKnowledge();
          if (kb) state.knowledge = kb;
          showAppToast(state.evalStatusMsg, "info");
        } else {
          showAppToast(t("main.toast_eval_failed"), "danger");
        }
        renderViewportRegion();
      })();
    },
    onStopTask: (taskId: string, stopToken: string) => {
      void withPendingTask(taskId, async () => {
        const res = await sidecarStopTask(taskId, stopToken);
        if (res.ok && state.activeDetail) {
          const cid = state.activeDetail.conversation.id;
          setConversationTasksAndNotify(cid, await sidecarListTasks(cid));
          showAppToast(t("chat.toast_task_stopped"), "info");
        } else if (!res.ok) {
          showAppToast(`${t("common.error_prefix")} ${res.error ?? "failed"}`, "danger");
        }
      });
    },
    onConfirmTaskStep: (taskId: string, stepId: string, confirmToken: string) => {
      void withPendingTask(taskId, () =>
        handleConfirmActorTaskStep(taskId, stepId, confirmToken)
      );
    },
    onCancelTaskStep: (taskId: string, stepId: string) => {
      void withPendingTask(taskId, async () => {
        const res = await sidecarCancelTaskStep(taskId, stepId);
        if (res.ok && state.activeDetail) {
          const cid = state.activeDetail.conversation.id;
          setConversationTasksAndNotify(cid, await sidecarListTasks(cid));
          showAppToast(t("chat.toast_task_cancelled"), "info");
        } else if (!res.ok) {
          showAppToast(`${t("common.error_prefix")} ${res.error ?? "failed"}`, "danger");
        }
      });
    },
    onOpenEmailTab: (messageId: string, subject: string) => {
      void openEmailMessageTab(messageId, subject);
    },
    onOpenComposeTab: (seed?: Parameters<typeof openComposeTab>[0]) => {
      void openComposeTab(seed);
    },
    onBindEmailReader: (messageId: string, detailObj: Record<string, unknown> | undefined, scopeEl?: HTMLElement) => {
      const vp = document.getElementById("region-viewport");
      if (vp) {
        bindEmailTabHeaderEvents(vp, messageId, detailObj, scopeEl);
      }
    },
    onPrepareUnsubscribe: (messageId: string, senderName: string) => {
      void handlePrepareUnsubscribeTask(messageId, senderName);
    },
    onArchiveSenderFromTask: (taskId: string, senderEmail: string) => {
      void withPendingTask(taskId, async () => {
        if (!state.activeDetail) return;
        const cid = state.activeDetail.conversation.id;
        const res = await sidecarHideMailSender(senderEmail, taskId);
        setConversationTasksAndNotify(cid, await sidecarListTasks(cid));
        if (res.ok) {
          await refreshMailState();
          showAppToast(t("chat.toast_sender_archived", { sender: senderEmail }), "info");
        } else {
          showAppToast(`${t("common.error_prefix")} ${res.error ?? "failed"}`, "danger");
        }
        renderAllRegions();
      });
    },
    onPreviewMailAttachment: (messageId: string, partId: string) => {
      void handleToggleAttachmentPreview(messageId, partId);
    },
    onDownloadMailAttachment: (messageId: string, partId: string) => {
      void sidecarSaveMailAttachment(messageId, partId);
    },
    onNewsTrustDelta: (msgId: string, domain: string, delta: number) => {
      void (async () => {
        const curMeta =
          state.messageAnswerMeta[msgId] ??
          state.activeDetail?.messages.find((m) => m.id === msgId)
            ?.answer_meta ??
          state.newsPerspectivesDetail?.messages.find((m) => m.id === msgId)
            ?.answer_meta;
        const srcRow = curMeta?.sources?.find((s) => s.domain === domain);
        const curPersonal =
          srcRow?.trust.personal ?? srcRow?.trust.system ?? 5;
        const nextScore = Math.max(0, Math.min(10, curPersonal + delta));
        await sidecarSetDomainTrust(domain, nextScore);
        const kb = await sidecarFetchKnowledge();
        if (kb) state.knowledge = kb;
        if (curMeta) {
          const updatedMeta = await sidecarReweighNewsMeta(curMeta);
          if (updatedMeta) {
            state.messageAnswerMeta[msgId] = updatedMeta;
            const targetMsg =
              state.activeDetail?.messages.find((m) => m.id === msgId) ??
              state.newsPerspectivesDetail?.messages.find((m) => m.id === msgId);
            if (targetMsg) {
              targetMsg.answer_meta = updatedMeta;
            }
          }
        }
        renderViewportRegion();
      })();
    },
    onOpenNewsLane: (lane: string) => {
      const nl: NewsLane = lane === "tracked" ? "tracked" : "stories";
      if (nl === "stories") state.newsStoriesFilterQuery = "";
      state.newsActiveLane = nl;
      state.activeTabId = `news-lane:${nl}`;
      void refreshNewsState(nl).then(() => renderAllRegions());
      renderAllRegions();
    },
    onShowMoreInNews: (query: string) => {
      state.newsStoriesFilterQuery = query.trim();
      void openNewsHome("stories");
    },
    onCompareNewsUrls: async (pairs: Array<{ url: string; title: string }>) => {
      await compareNewsUrlPairs(pairs);
    },
    onOpenNewsReader: (articleId: string, clusterId?: string) => {
      void openChatNewsReader(articleId, clusterId);
    },
    onAskInNewsChat: async (prompt: string) => {
      await handleSendChatMessage(prompt);
    },
    onOpenNewsSettings: (targetTab = "chat") => {
      void openNewsSettingsConversation(targetTab);
    },
    onSettingsCardCreateProfile: async (msgId: string, cardId: string, name: string, pin: string) => {
      await withPendingSettingsCard(cardId, async () => {
        const res = await performProfileUnlockOrCreate({
          mode: "create",
          name,
          pin,
          closeModalOnSuccess: true,
        });
        updateSettingsCardState(msgId, cardId, (c) => ({
          ...c,
          resolved: res.ok,
          error: res.ok ? undefined : res.error || state.profileStatusMessage,
          resolution_note: res.ok ? t("main.sc_created_note", { name }) : undefined,
        }));
        renderAllRegions();
        showAppToast(
          res.ok ? t("main.sc_created_note", { name }) : state.profileStatusMessage || res.error,
          res.ok ? "info" : "danger"
        );
      });
    },
    onSettingsCardUnlockProfile: async (msgId: string, cardId: string, profileId: string, pin: string, useKeychain = false) => {
      await withPendingSettingsCard(cardId, async () => {
        const res = await performProfileUnlockOrCreate({
          mode: useKeychain ? "keychain" : "unlock",
          profileId,
          pin,
          closeModalOnSuccess: true,
        });
        updateSettingsCardState(msgId, cardId, (c) => ({
          ...c,
          resolved: res.ok,
          error: res.ok ? undefined : res.error || state.profileStatusMessage,
          resolution_note: res.ok ? t("main.sc_unlocked_note", { id: profileId }) : undefined,
        }));
        renderAllRegions();
        showAppToast(state.profileStatusMessage, res.ok ? "info" : "danger");
      });
    },
    onSettingsCardGoogleSaveJson: async (msgId: string, cardId: string, rawJson: string) => {
      await withPendingSettingsCard(cardId, async () => {
        const st = await sidecarSaveGoogleOAuthConfig({ client_secret_json: rawJson });
        state.googleOAuthStatus = st;
        state.googleOAuthMessage = st.ok
          ? t("main.oauth_saved_client", { id: st.masked_client_id })
          : `${t("common.error_prefix")} ${st.error ?? t("main.oauth_err_save_cfg")}`;
        updateSettingsCardState(msgId, cardId, (c) => ({
          ...c,
          error: st.ok ? undefined : st.error ?? t("main.sc_err_google_json"),
          data: {
            ...c.data,
            configured: Boolean(st.configured),
            signed_in: Boolean(st.signed_in),
            email: st.email ?? "",
            masked_client_id: st.masked_client_id ?? "",
          },
          subtitle: st.ok
            ? t("main.sc_google_saved_note", { id: st.masked_client_id })
            : c.subtitle,
        }));
        const kb = await sidecarFetchKnowledge();
        if (kb) state.knowledge = kb;
        renderViewportRegion();
        showAppToast(state.googleOAuthMessage, st.ok ? "info" : "danger");
      });
    },
    onSettingsCardGoogleStartLogin: async (_msgId: string, _cardId: string, existing?: { session_id?: string; auth_url?: string }) => {
      await handleStartGoogleOAuthInBrowserTab(
        existing?.session_id && existing?.auth_url
          ? { existing_session_id: existing.session_id, existing_auth_url: existing.auth_url }
          : undefined
      );
    },
    onSettingsCardGoogleConnectGmail: async (msgId: string, cardId: string) => {
      await withPendingSettingsCard(cardId, async () => {
        const res = await sidecarConnectGmailOAuth();
        if (res.ok) {
          await apiEnsureMailConversation();
          await refreshMailState();
          await refreshLists();
        }
        updateSettingsCardState(msgId, cardId, (c) => ({
          ...c,
          resolved: Boolean(res.ok),
          error: res.ok ? undefined : res.error ?? t("main.sc_err_connect_gmail"),
          resolution_note: res.ok ? t("main.oauth_connected_gmail") : undefined,
        }));
        renderAllRegions();
        showAppToast(
          res.ok
            ? t("main.oauth_connected_gmail")
            : `${t("common.error_prefix")} ${res.error ?? t("main.sc_err_connect_gmail")}`,
          res.ok ? "info" : "danger"
        );
      });
    },
    onSettingsCardGoogleRefresh: async (msgId: string, cardId: string) => {
      await withPendingSettingsCard(cardId, async () => {
        const st = await sidecarRefreshGoogleOAuth();
        if (st) state.googleOAuthStatus = st;
        updateSettingsCardState(msgId, cardId, (c) => ({
          ...c,
          resolved: Boolean(st?.ok),
          error: st?.ok ? undefined : st?.error ?? t("main.oauth_err_refresh"),
          resolution_note: st?.ok ? t("main.sc_refreshed_note", { target: st.email || "ok" }) : undefined,
        }));
        renderViewportRegion();
        showAppToast(
          st?.ok
            ? t("main.sc_refreshed_note", { target: st.email || "ok" })
            : `${t("common.error_prefix")} ${st?.error ?? t("main.oauth_err_refresh")}`,
          st?.ok ? "info" : "danger"
        );
      });
    },
    onSettingsCardSaveApiKey: async (msgId: string, cardId: string, providerId: string, apiKey: string) => {
      await withPendingSettingsCard(cardId, async () => {
        const res = await sidecarUpdateModelConfig({
          provider_id: providerId,
          api_key: apiKey,
          refresh_models: true,
        });
        if (res.ok) {
          syncConfiguredChatModel(res, false);
          state.sidecar = await sidecarFetchHealth();
        }
        await loadSettingsPanelData();
        updateSettingsCardState(msgId, cardId, (c) => ({
          ...c,
          resolved: Boolean(res.ok),
          error: res.ok ? undefined : res.error ?? t("main.sc_err_apikey"),
          resolution_note: res.ok
            ? res.test_message || t("main.sc_apikey_saved_note", { provider: providerId })
            : undefined,
        }));
        renderAllRegions();
        showAppToast(
          res.ok
            ? res.test_message || t("main.sc_apikey_saved_note", { provider: providerId })
            : `${t("common.error_prefix")} ${res.error ?? t("main.sc_err_apikey")}`,
          res.ok ? "info" : "danger"
        );
      });
    },
    onSettingsCardAddMail: async (msgId: string, cardId: string, payload: Record<string, unknown>) => {
      await withPendingSettingsCard(cardId, async () => {
        const res = await sidecarAddMailAccount(payload);
        if (res.ok) {
          await apiEnsureMailConversation();
          await refreshMailState();
          await refreshLists();
        }
        await loadSettingsPanelData();
        updateSettingsCardState(msgId, cardId, (c) => ({
          ...c,
          resolved: Boolean(res.ok),
          error: res.ok ? undefined : res.error ?? t("main.sc_err_mail_verify"),
          resolution_note: res.ok
            ? t("main.sc_mail_connected_note", {
                target: String(payload.email || t("main.sc_mail_acct_fallback")),
              })
            : undefined,
        }));
        renderAllRegions();
        showAppToast(
          res.ok
            ? t("main.sc_mail_connected_note", {
                target: String(payload.email || t("main.sc_mail_acct_fallback")),
              })
            : `${t("common.error_prefix")} ${res.error ?? t("main.sc_err_mail_verify")}`,
          res.ok ? "info" : "danger"
        );
      });
    },
    onSettingsCardSaveProvider: async (msgId: string, cardId: string, payload: Record<string, unknown>) => {
      await withPendingSettingsCard(cardId, async () => {
        const res = await sidecarUpsertProvider(payload as Parameters<typeof sidecarUpsertProvider>[0]);
        if (res.ok) {
          state.providerRegistry = res;
          await loadSettingsPanelData();
        }
        updateSettingsCardState(msgId, cardId, (c) => ({
          ...c,
          resolved: Boolean(res.ok),
          error: res.ok ? undefined : res.error ?? t("main.prov_err_save"),
          resolution_note: res.ok ? t("main.sc_prov_saved_note", { name: String(payload.display_name || "") }) : undefined,
        }));
        renderAllRegions();
        showAppToast(
          res.ok
            ? t("main.sc_prov_saved_note", { name: String(payload.display_name || "") })
            : `${t("common.error_prefix")} ${res.error ?? t("main.prov_err_save")}`,
          res.ok ? "info" : "danger"
        );
      });
    },
    onSettingsCardConfirmGate: async (msgId: string, cardId: string, confirmToken: string, pin?: string, alwaysAllow?: boolean) => {
      await withPendingSettingsCard(cardId, async () => {
        const actionPayload: Record<string, unknown> = {};
        if (pin) actionPayload.pin = pin;
        if (alwaysAllow) actionPayload.always_allow = true;
        const res = await sidecarConfirmSettingsGate({
          confirm_token: confirmToken,
          action_payload: Object.keys(actionPayload).length > 0 ? actionPayload : undefined,
        });
        if (res.ok) {
          if (res.client_tab_commands && res.client_tab_commands.length > 0 && state.activeDetail?.conversation.id) {
            await executeClientTabCommands(
              state.activeDetail.conversation.id,
              res.client_tab_commands,
              new Set<number>()
            );
          }
          if (res.google_oauth) state.googleOAuthStatus = res.google_oauth;
          if (res.refresh_hints?.includes("profile")) {
            await syncAfterProfileAuthChange(Boolean(state.knowledge.profile?.unlocked));
          } else {
            await loadSettingsPanelData();
            await refreshMailState();
            await refreshLists();
          }
          if (res.refresh_hints?.some((h) => h.startsWith("news_"))) {
            await refreshNewsState("settings");
          }
          if (res.refresh_hints?.includes("passwords")) {
            await refreshPasswordsManagerState();
          }
          if (res.refresh_hints?.includes("history")) {
            await refreshHistoryView();
          }
          if (res.refresh_hints?.includes("notifications")) {
            await refreshNotificationSettingsAndPerms();
            const curTab = state.activeDetail?.tabs.find((tb) => tb.id === state.activeTabId && tb.kind === "site");
            if (curTab?.url) {
              await syncTabNotificationPermission(curTab.id, curTab.url);
            }
          }
        }
        updateSettingsCardState(msgId, cardId, (c) => ({
          ...c,
          resolved: Boolean(res.ok),
          error: res.ok ? undefined : res.error ?? t("main.sc_err_confirm"),
          resolution_note: res.ok ? res.message || t("main.sc_confirmed_note") : undefined,
        }));
        renderAllRegions();
        showAppToast(
          res.ok
            ? res.message || t("main.sc_confirmed_note")
            : `${t("common.error_prefix")} ${res.error ?? t("main.sc_err_confirm")}`,
          res.ok ? "info" : "danger"
        );
      });
    },
    onSettingsCardCancelGate: (msgId: string, cardId: string) => {
      updateSettingsCardState(msgId, cardId, (c) => ({
        ...c,
        resolved: true,
        error: undefined,
        resolution_note: t("main.sc_gate_cancelled_toast"),
      }));
      renderViewportRegion();
      showAppToast(t("main.sc_gate_cancelled_toast"), "info");
    },
    onSettingsCardTranslateLanguage: async (msgId: string, cardId: string, lang: string, force = false) => {
      await handleTranslateUiLanguage(lang, force, false, { msgId, cardId });
    },
    onSettingsCardSwitchLanguage: async (msgId: string, cardId: string, lang: string) => {
      await handleSelectUiLanguage(lang, { msgId, cardId });
    },
    onSettingsCardCancelLanguage: async (_msgId: string, _cardId: string, lang: string) => {
      await sidecarCancelI18nTranslate(lang);
      renderAllRegions();
    },
    onSettingsCardToggleAutoCheck: async (_msgId: string, _cardId: string, enabled: boolean) => {
      setAutoUpdateCheckPref(enabled);
      syncLocalAppPrefsToSidecar();
      recordClientTelemetry("updater", "auto_check_toggle", { metrics: { enabled } });
      if (!enabled && !state.appUpdateStatus.availableVersion && !state.appUpdateStatus.downloading) {
        state.appUpdateStatus.message = "";
        state.appUpdateStatus.error = "";
      }
      refreshUpdateUiSurface(false);
      showAppToast(t("settings.saved_toast"));
      if (enabled) {
        await runAppUpdateCheck(true);
      }
    },
    onSettingsCardToggleAutoDownload: async (_msgId: string, _cardId: string, enabled: boolean) => {
      setAutoUpdateDownloadPref(enabled);
      syncLocalAppPrefsToSidecar();
      recordClientTelemetry("updater", "auto_download_toggle", { metrics: { enabled } });
      refreshUpdateUiSurface(false);
      showAppToast(t("settings.saved_toast"));
      if (
        enabled &&
        getAutoUpdateCheckPref() &&
        state.appUpdateStatus.availableVersion &&
        !state.appUpdateStatus.downloadedVersion &&
        !state.appUpdateStatus.downloading
      ) {
        await runBackgroundAppUpdateDownload(true);
      }
    },
    onSettingsCardCheckUpdate: async () => {
      await runAppUpdateCheck(false);
    },
    onSettingsCardInstallUpdate: async () => {
      await runAppUpdateInstall();
    },
    onSettingsCardSetAppearance: (_msgId: string, _cardId: string, patch: { theme?: UiThemePref; layout?: UiLayoutPref }) => {
      if (patch.theme) setUiThemePref(patch.theme);
      if (patch.layout) setUiLayoutPref(patch.layout);
      syncLocalAppPrefsToSidecar();
      renderAllRegions();
      scheduleWebviewLayoutSync();
      showAppToast(t("settings.saved_toast"));
    },
    onSettingsCardOpenFeedback: (kind?: "bug" | "feature" | "support", subject?: string) => {
      openFeedbackDialog({ kind: kind ?? "bug", subject, includeTelemetry: (kind ?? "bug") === "bug" });
    },
    onSettingsCardOpenLockSettings: () => {
      state.settingsAccordionOpen.profiles = true;
      state.settingsScrollTarget = "kb-lock-section";
      void openSettingsConversation("settings-manual");
    },
    onSettingsCardOpenDeviceUnlock: (_profileId: string) => {
      // v0.7.11: deep link to the active profile's Touch ID / Windows Hello control (PIN + OS prompt happen there).
      state.settingsAccordionOpen.profiles = true;
      state.settingsScrollTarget = "kb-device-unlock";
      void openSettingsConversation("settings-manual");
    },
    onSettingsCardOpenSettingsSection: (section: string, target: string) => {
      // v0.7.11: generic chat card deep link (profile photo, history, search engine, notifications, indexing, ...).
      if (section) state.settingsAccordionOpen[section] = true;
      if (target === "kb-profile-photo") requestProfilePhotoFocus();
      else if (target) state.settingsScrollTarget = target;
      void openSettingsConversation("settings-manual");
    },
    onSettingsCardTelemetrySync: async (_msgId: string, _cardId: string, action: "refresh" | "sync" | "disable") => {
      if (state.telemetryBusy) return;
      state.telemetryBusy = true;
      renderViewportRegion();
      try {
        if (action === "sync") {
          const res = await sidecarSyncTelemetry(200);
          showAppToast(
            res.ok
              ? tCount("settings.telemetry_synced_n", res.uploaded ?? 0, { remaining: res.remaining ?? 0 })
              : `${t("common.error_prefix")} ${res.error ?? "failed"}`,
            res.ok ? "info" : "danger"
          );
        } else if (action === "disable") {
          await sidecarSetTelemetryConfig({ hosted_sync_enabled: false, hosted_endpoint: "" });
        }
        await refreshTelemetrySummaryState();
      } finally {
        state.telemetryBusy = false;
        renderViewportRegion();
      }
    },
    onSettingsCardUpdateContentTranslation: async (
      _msgId: string,
      _cardId: string,
      patch: { auto_translate_mail?: boolean; mail_include_promos_pings?: boolean; auto_translate_news?: boolean }
    ) => {
      const res = await sidecarUpdateTranslationConfig(patch);
      if (res && res.ok) {
        state.contentTranslationConfig = res;
        showAppToast(t("settings.tr_saved_msg"));
      } else {
        showAppToast(`${t("common.error_prefix")} ${res?.error ?? "failed"}`, "danger");
      }
      renderViewportRegion();
    },
    onClarifyCardChoice: (
      msgId: string,
      cardId: string,
      choiceValue: string,
      choiceLabel?: string
    ) => {
      const cleanVal = (choiceValue || "").trim();
      if (!cleanVal) return;
      updateSettingsCardState(msgId, cardId, (c) => ({
        ...c,
        resolved: true,
        error: undefined,
        resolution_note: t("chat.clarify_resolved_choice", {
          choice: choiceLabel || cleanVal,
        }),
      }));
      void handleSendChatMessage(cleanVal);
    },
    onSearchAgainShopping: (query: string) => {
      const cleanQ = (query || "").trim();
      if (!cleanQ) return;
      void handleSendChatMessage(`Search again ${cleanQ}`);
    },
    onDismissShopSource: async (_msgId: string, _artifactId: string, domain: string) => {
      const convId = state.activeDetail?.conversation.id ?? "";
      const cleanDom = (domain || "").trim();
      if (!convId || !cleanDom) return;
      try {
        await sidecarDismissShopSource(convId, cleanDom);
        showAppToast(t("settings.saved_toast"));
      } catch {
        // best-effort dismissal persistence
      }
    },
    onNewsSettingsTrackTopic: async (
      _msgId: string,
      _cardId: string,
      name: string,
      keywords: string[]
    ) => {
      const key = name.trim().toLowerCase();
      if (!key || state.newsPendingTopicKeys[key]) return;
      state.newsPendingTopicKeys[key] = true;
      renderViewportRegion();
      let r: { ok: boolean; error?: string } = { ok: false, error: "failed" };
      try {
        r = await sidecarManageNewsTopic({
          action: "add",
          name,
          keywords: keywords.join(", "),
          watch: true,
        });
        await refreshNewsState("settings");
      } catch (err) {
        r = { ok: false, error: String(err) };
      } finally {
        delete state.newsPendingTopicKeys[key];
        renderAllRegions();
      }
      showAppToast(
        r.ok ? t("news.tracked_topic_added", { name }) : `${t("common.error_prefix")} ${r.error ?? ""}`,
        r.ok ? "info" : "danger"
      );
    },
    onOpenTopicPerspectives: async (topic: string, clusterId?: string, followedStoryId?: string) => {
      await openTopicPerspectivesInNews(topic, clusterId, followedStoryId);
    },
    onNewsSettingsToggleFeed: async (
      _msgId: string,
      _cardId: string,
      domain: string,
      enabled: boolean,
      feedUrl?: string,
      title?: string,
      language?: string,
      topicTags?: string[]
    ) => {
      const normDom = domain.trim().toLowerCase().replace(/^www\./, "");
      if (!normDom || state.newsPendingFeedKeys[normDom]) return;
      state.newsPendingFeedKeys[normDom] = true;
      renderViewportRegion();
      let r: { ok: boolean; error?: string } = { ok: false, error: "failed" };
      try {
        const src = state.newsSources.find(
          (s) => s.domain.trim().toLowerCase().replace(/^www\./, "") === normDom
        );
        const fid = src?.feeds?.[0]?.feed_id;
        r = fid
          ? await sidecarManageNewsFeed({ action: "toggle", feed_id: fid, enabled })
          : await sidecarManageNewsFeed({
              domain: normDom,
              feed_url: feedUrl,
              title: title || normDom,
              language: language || undefined,
              topic_tags: topicTags ?? [],
              source_origin: topicTags && topicTags.length > 0 ? "dynamic" : undefined,
              enabled,
            });
        await refreshNewsState("settings");
      } catch (err) {
        r = { ok: false, error: String(err) };
      } finally {
        delete state.newsPendingFeedKeys[normDom];
        renderAllRegions();
      }
      showAppToast(
        r.ok
          ? `${title || normDom}: ${enabled ? t("chat.ns_enabled_badge") : t("chat.ns_disable_feed")}`
          : `${t("common.error_prefix")} ${r.error ?? ""}`,
        r.ok ? "info" : "danger"
      );
    },
    onNewsSettingsSetTrust: async (
      _msgId: string,
      _cardId: string,
      domain: string,
      personalScore: number | null
    ) => {
      const normDom = domain.trim().toLowerCase().replace(/^www\./, "");
      if (!normDom || state.newsPendingTrustDomains[normDom]) return;
      state.newsPendingTrustDomains[normDom] = true;
      renderViewportRegion();
      let ok = false;
      let errMsg = "";
      let effNum: number | null = null;
      try {
        const r = await sidecarSetDomainTrust(normDom, personalScore);
        ok = Boolean(r && r.ok !== false);
        effNum = typeof r?.effective === "number" ? r.effective : null;
        if (!ok && typeof r?.error === "string") errMsg = r.error;
        await refreshNewsState("settings");
      } catch (err) {
        ok = false;
        errMsg = String(err);
      } finally {
        delete state.newsPendingTrustDomains[normDom];
        renderAllRegions();
      }
      showAppToast(
        ok
          ? `${normDom}: ${personalScore === null ? t("chat.ns_reset_trust") : effNum !== null ? `${effNum.toFixed(2)}/10` : t("common.save")}`
          : `${t("common.error_prefix")} ${errMsg}`,
        ok ? "info" : "danger"
      );
    },
    onNewsSettingsSyncFeeds: async () => {
      if (state.newsLoading) return;
      state.newsLoading = true;
      renderViewportRegion();
      try {
        const syncRes = await sidecarRefreshNews(true, false, true);
        await refreshNewsState("settings");
        renderTabStripRegion();
        renderRailRegion();
        renderViewportRegion();
        showAppToast(
          syncRes.ok
            ? t("news.feeds_synced_status", {
                fetched: syncRes.fetched_feeds ?? 0,
                unchanged: syncRes.not_modified ?? 0,
                articles: syncRes.articles_ingested ?? 0,
                clusters: syncRes.clusters ?? 0,
                brain: syncRes.brain_synced ?? 0,
              })
            : `${t("common.error_prefix")} ${syncRes.error ?? t("news.feed_refresh_failed")}`,
          syncRes.ok ? "info" : "danger"
        );
      } catch (err) {
        showAppToast(`${t("common.error_prefix")} ${String(err)}`, "danger");
      } finally {
        state.newsLoading = false;
        renderViewportRegion();
      }
    },
    onNewsSettingsAddFeedUrl: async (
      msgId: string,
      cardId: string,
      feedUrl: string,
      title?: string,
      domain?: string
    ) => {
      const pendingKey = `add:${cardId}`;
      if (state.newsPendingFeedKeys[pendingKey]) return;
      state.newsPendingFeedKeys[pendingKey] = true;
      renderViewportRegion();
      let r: { ok: boolean; error?: string } = { ok: false, error: "failed" };
      try {
        r = await sidecarManageNewsFeed({
          feed_url: feedUrl,
          title: title || undefined,
          domain: domain || undefined,
        });
        await refreshNewsState("settings");
        if (r.ok) {
          updateSettingsCardState(msgId, cardId, (c) => ({
            ...c,
            resolved: true,
            resolution_note: t("news.added_item", { item: title || feedUrl }),
          }));
        }
      } catch (err) {
        r = { ok: false, error: String(err) };
      } finally {
        delete state.newsPendingFeedKeys[pendingKey];
        renderAllRegions();
      }
      showAppToast(
        r.ok ? t("news.added_item", { item: title || feedUrl }) : `${t("common.error_prefix")} ${r.error ?? ""}`,
        r.ok ? "info" : "danger"
      );
    },
  };
}

function updateSettingsCardState(
  msgId: string,
  cardId: string,
  updater: (card: import("./types").SettingsUiCard) => import("./types").SettingsUiCard
): void {
  const list =
    state.messageUiCards[msgId] ??
    state.activeDetail?.messages.find((m) => m.id === msgId)?.ui_cards ??
    [];
  if (!list.length) return;
  const next = list.map((c) => (c.id === cardId ? updater(c) : c));
  state.messageUiCards[msgId] = next;
  const targetMsg = state.activeDetail?.messages.find((m) => m.id === msgId);
  if (targetMsg) {
    targetMsg.ui_cards = next;
  }
  void persistMessageExtrasPatch(msgId, { ui_cards: next });
}

async function handleToggleAttachmentPreview(
  messageId: string,
  partId: string
): Promise<void> {
  const key = `${messageId}:${partId}`;
  if (state.previewedAttachments[key]) {
    delete state.previewedAttachments[key];
    renderViewportRegion();
    return;
  }
  const res = await sidecarGetMailAttachmentData(messageId, partId);
  if (res.ok) {
    state.previewedAttachments[key] = {
      filename: res.filename || "attachment",
      mime: res.mime || "application/octet-stream",
      data_url: res.data_url || "",
      text_preview: res.text_preview || "",
      preview_allowed: res.preview_allowed !== false && Boolean(res.data_url || res.mime === "text/plain"),
      size: res.size || 0,
    };
    renderViewportRegion();
  }
}

async function handleWatchTarget(
  conversationId: string,
  queryOrUrl: string,
  title: string,
  initialValue?: string
): Promise<void> {
  const res = await sidecarAddWatch({
    conversation_id: conversationId,
    query_or_url: queryOrUrl,
    cadence_seconds: 1800,
    condition: "any_change",
    title,
    initial_value: initialValue,
  });
  if (res.ok && res.watch) {
    state.watchStatusNotice = t("main.watch_active_val", {
      title: res.watch.title || queryOrUrl,
      value: res.watch.last_value || t("main.watch_monitoring"),
    });
    const wList = await sidecarListWatches();
    state.watches = wList.watches;
    state.watchBadgeConvIds = wList.watch_badges;
    renderAllRegions();
    showAppToast(
      t("main.toast_watch_started", { title: res.watch.title || queryOrUrl }),
      "info"
    );
    setTimeout(() => {
      state.watchStatusNotice = "";
      renderViewportRegion();
    }, 5000);
  } else if (!res.ok) {
    showAppToast(`${t("common.error_prefix")} ${res.error ?? "watch failed"}`, "danger");
  }
}

async function handleSaveChatCaptureToNote(opts: {
  origin: "chat" | "tab" | "selection";
  noteId?: string;
  noteTitle?: string;
  sourceUrl?: string;
  sourceTitle?: string;
  quote: string;
}): Promise<void> {
  const res = await sidecarCaptureToNote({
    origin: opts.origin,
    note_id: opts.noteId || "",
    title: opts.noteTitle || "",
    source_url: opts.sourceUrl || "",
    source_title: opts.sourceTitle || "",
    quote: opts.quote,
    kind: "capture",
    user_action: true,
  });
  if (res.ok && res.note) {
    state.notesSelectedId = res.note.note_id;
    state.notesActiveDetail = res.note;
    await refreshNotesWorkspace(true);
    renderWorkspaceRegions();
    showAppToast(
      t("main.toast_note_captured", { title: res.note.title || "Note" }),
      "info"
    );
  } else if (res.blocked) {
    showAppToast(
      t("main.toast_note_capture_blocked", { reason: res.blocked_reason || "blocked" }),
      "danger"
    );
  } else {
    showAppToast(
      t("main.toast_note_capture_failed", { error: res.error || "failed" }),
      "danger"
    );
  }
}

async function handleClipTabToNote(tabId: string, targetNoteId = ""): Promise<void> {
  if (!tabId) return;
  const clip = await apiClipActiveTabArticle(tabId);
  if (!clip.ok) {
    if (clip.blocked_reason) {
      showAppToast(
        t("main.toast_note_capture_blocked", { reason: clip.blocked_reason }),
        "danger"
      );
      return;
    }
    showAppToast(
      t("main.toast_note_capture_failed", { error: clip.error || "unavailable" }),
      "danger"
    );
    return;
  }
  const tab = state.activeDetail?.tabs.find((t) => t.id === tabId);
  const res = await sidecarCaptureToNote({
    origin: "tab",
    note_id: targetNoteId || undefined,
    tab_id: tabId,
    is_active_tab: true,
    user_action: true,
    source_url: clip.url || tab?.url || "",
    source_title: clip.title || tab?.title || "",
    selection_text: clip.selection_text || "",
    article_text: clip.article_text || "",
    title: clip.title || tab?.title || "",
  });
  if (res.ok && res.note) {
    state.notesSelectedId = res.note.note_id;
    state.notesActiveDetail = res.note;
    await refreshNotesWorkspace(true);
    renderWorkspaceRegions();
    showAppToast(
      t("main.toast_note_captured", { title: res.note.title || "Note" }),
      "info"
    );
  } else if (res.blocked) {
    showAppToast(
      t("main.toast_note_capture_blocked", { reason: res.blocked_reason || "blocked" }),
      "danger"
    );
  } else {
    showAppToast(
      t("main.toast_note_capture_failed", { error: res.error || "failed" }),
      "danger"
    );
  }
}

async function handleRunComparer(goal = "compare these"): Promise<void> {
  if (!state.activeDetail) return;
  const convId = state.activeDetail.conversation.id;
  if (isConvStreaming(convId)) return;
  const modelSnap = state.selectedModel;
  const compareModeSnap = state.compareMode;
  const compareTabsSnap = [...state.compareTabIds];
  state.agentRailOpen = true;
  startStreamingProgress(
    convId,
    modelSnap,
    "running Comparer agent across open sources...",
    "comparing",
    goal
  );
  renderViewportRegion();

  try {
    await apiCaptureOpenTabs(convId);
    const curDetail = await apiGetConversation(convId);
    if (state.activeDetail?.conversation.id === convId) {
      state.activeDetail = curDetail;
    }
    const activeTabSources = getActiveTabSources(curDetail);
    const compareSources =
      compareModeSnap && compareTabsSnap.length >= 2
        ? activeTabSources.filter((s) => compareTabsSnap.includes(s.tab.id))
        : activeTabSources;
    const chosen = (compareSources.length >= 2 ? compareSources : activeTabSources).map(
      (s) => ({
        id: s.sourceId,
        url: s.url,
        title: s.title,
        domain: s.domain,
      })
    );

    const res = await sidecarRunComparer(convId, chosen, goal);
    stopStreamingProgress(convId);

    if (res.ok && res.table_md) {
      if (res.task) {
        const existing = state.conversationTasks[convId] ?? [];
        setConversationTasksAndNotify(convId, [
          ...existing.filter((t) => t.id !== res.task!.id),
          res.task,
        ]);
      }
      const savedMsg = await apiAddMessage(
        convId,
        "assistant",
        res.table_md,
        "comparer (agent)",
        JSON.stringify(res.source_ids ?? [])
      );
      if (res.cited_sources) {
        state.messageCitedSources[savedMsg.id] = res.cited_sources;
      }
      await refreshCompletedConversation(convId, savedMsg.id);
    }
  } finally {
    stopStreamingProgress(convId);
    if (state.activeDetail?.conversation.id === convId) {
      renderAllRegions();
    } else {
      renderRailRegion();
    }
  }
}

async function handleRunM0Spike(rawPrompt: string): Promise<void> {
  if (!state.activeDetail) return;
  const convId = state.activeDetail.conversation.id;
  if (isConvStreaming(convId)) return;
  const modelSnap = state.selectedModel;
  const extra = rawPrompt.replace(/^\/m0-spike\b/i, "").trim();
  const categories = extra
    ? extra
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean)
    : undefined;

  startStreamingProgress(
    convId,
    modelSnap,
    t("shop.m0_running"),
    "capturing",
    rawPrompt
  );
  renderViewportRegion();

  try {
    const res = await sidecarRunM0Spike({
      conversation_id: convId,
      categories,
      wait_ms: 15000,
      probe_focused_on_empty: true,
      max_sources: 6,
    });
    stopStreamingProgress(convId);
    const outText =
      res.ok && res.markdown
        ? res.markdown
        : t("shop.m0_failed", { error: res.error || t("common.error_prefix") });
    const savedMsg = await apiAddMessage(
      convId,
      "assistant",
      outText,
      modelSnap,
      JSON.stringify([])
    );
    await refreshCompletedConversation(convId, savedMsg.id);
  } finally {
    stopStreamingProgress(convId);
    if (state.activeDetail?.conversation.id === convId) {
      renderAllRegions();
    } else {
      renderRailRegion();
    }
  }
}

const previewBatchEnrichAttempted = new Set<string>();

function seedUrlPreviewCacheFromDetail(
  detail: NonNullable<typeof state.activeDetail>
): void {
  for (const m of detail.messages) {
    if (m.role !== "assistant") continue;
    const am = m.answer_meta ?? state.messageAnswerMeta[m.id];
    if (am?.sources?.length) {
      cacheUrlPreviews(
        am.sources.map((s) => ({
          url: s.url,
          title: s.title,
          domain: s.domain,
          snippet: s.snippet,
          image_url: s.image_url,
          trust: s.trust?.effective,
        }))
      );
    }
    const cited = m.cited_sources ?? state.messageCitedSources[m.id] ?? [];
    if (cited.length > 0) {
      cacheUrlPreviews(cited);
    }
    const fds = m.findings ?? state.messageFindings[m.id] ?? [];
    if (fds.length > 0) {
      cacheUrlPreviews(
        fds
          .filter((f) => f.page_url && f.image_url)
          .map((f) => ({
            url: f.page_url,
            title: f.title || f.page_url,
            image_url: f.image_url,
          }))
      );
    }
  }
}

async function hydrateConversationPreviews(
  detail: NonNullable<typeof state.activeDetail>
): Promise<boolean> {
  for (const m of detail.messages) {
    if (m.answer_meta && !state.messageAnswerMeta[m.id]) {
      state.messageAnswerMeta[m.id] = m.answer_meta;
    }
    if (m.cloud_private_disclosure && !state.messageCloudDisclosures[m.id]) {
      state.messageCloudDisclosures[m.id] = m.cloud_private_disclosure;
    }
    if (m.search_rewrites && m.search_rewrites.length > 0 && !state.messageSearchRewrites[m.id]) {
      state.messageSearchRewrites[m.id] = m.search_rewrites;
    }
    if (m.search_backends && m.search_backends.length > 0 && !state.messageSearchBackends[m.id]) {
      state.messageSearchBackends[m.id] = m.search_backends;
    }
    if (m.routing_suggestions && m.routing_suggestions.length > 0 && !state.messageRoutingSuggestions[m.id]) {
      state.messageRoutingSuggestions[m.id] = m.routing_suggestions;
    }
    if (m.result_shape && !state.messageResultShape[m.id]) {
      state.messageResultShape[m.id] = m.result_shape;
    }
  }
  const convOrigin = String(detail.conversation.origin || "").toLowerCase();
  if (convOrigin === "mail" || convOrigin === "news" || convOrigin === "news_perspectives") {
    return false;
  }
  seedUrlPreviewCacheFromDetail(detail);
  if (!state.sidecar.online || !detail.messages.length) return false;

  const isPreviewEligible = (m: (typeof detail.messages)[number]): boolean => {
    const shape = m.result_shape ?? state.messageResultShape[m.id];
    return !shape || shape.kind === "page_previews";
  };

  let hydratedAny = false;
  const needsHydration = detail.messages.some((m) => {
    if (m.role !== "assistant" || !m.source_ids_json || !isPreviewEligible(m)) return false;
    const hasFindings = Boolean(
      (m.findings && m.findings.length > 0) ||
        (state.messageFindings[m.id] && state.messageFindings[m.id].length > 0)
    );
    return !hasFindings;
  });

  const bySource = needsHydration
    ? await sidecarFetchConversationPreviews(detail.conversation.id)
    : {};

  if (bySource && Object.keys(bySource).length > 0) {
    for (const m of detail.messages) {
      if (m.role !== "assistant" || !m.source_ids_json || !isPreviewEligible(m)) continue;
      let sids: string[] = [];
      try {
        sids = JSON.parse(m.source_ids_json) as string[];
      } catch {
        sids = [];
      }
      if (!Array.isArray(sids) || sids.length === 0) continue;

      if (!m.findings && !state.messageFindings[m.id]) {
        const fList = [];
        const seenImgs = new Set<string>();
        for (const sid of sids) {
          const meta = bySource[sid];
          if (!meta?.findings) continue;
          for (const fd of meta.findings) {
            if (fd.image_url && !seenImgs.has(fd.image_url)) {
              seenImgs.add(fd.image_url);
              fList.push(fd);
              if (fList.length >= 8) break;
            }
          }
          if (fList.length >= 8) break;
        }
        if (fList.length > 0) {
          state.messageFindings[m.id] = fList;
          m.findings = fList;
          hydratedAny = true;
        }
      }

      if (!m.cited_sources && !state.messageCitedSources[m.id]) {
        const cList: Array<{ url: string; title: string }> = [];
        const seenUrls = new Set<string>();
        for (const sid of sids) {
          const meta = bySource[sid];
          const url = meta?.url || (sid.startsWith("http") ? sid : "");
          const title = meta?.title || url;
          if (url.startsWith("http") && !seenUrls.has(url)) {
            seenUrls.add(url);
            cList.push({ url, title });
          }
        }
        if (cList.length > 0) {
          state.messageCitedSources[m.id] = cList;
          m.cited_sources = cList;
          hydratedAny = true;
        }
      }
    }
    seedUrlPreviewCacheFromDetail(detail);
  }

  const enrichItems: Array<{ url: string; title?: string; domain?: string }> = [];
  const seenEnrichKeys = new Set<string>();
  const recentAssistantMsgs = detail.messages
    .filter((m) => m.role === "assistant" && isPreviewEligible(m))
    .slice(-4)
    .reverse();
  for (const m of recentAssistantMsgs) {
    const cited = m.cited_sources ?? state.messageCitedSources[m.id] ?? [];
    for (const cs of cited) {
      if (!cs.url || !/^https?:\/\//i.test(cs.url)) continue;
      const nKey = normalizePreviewUrlKey(cs.url);
      if (seenEnrichKeys.has(nKey) || previewBatchEnrichAttempted.has(nKey)) continue;
      const cached = getCachedUrlPreview(cs.url);
      if (cached?.image_url && cached?.snippet) continue;
      seenEnrichKeys.add(nKey);
      enrichItems.push({ url: cs.url, title: cs.title, domain: cs.domain });
      if (enrichItems.length >= 8) break;
    }
    if (enrichItems.length >= 8) break;
  }

  if (enrichItems.length > 0) {
    for (const it of enrichItems) {
      previewBatchEnrichAttempted.add(normalizePreviewUrlKey(it.url));
    }
    const enriched = await sidecarEnrichUrlPreviews(enrichItems, true);
    const enrichedValues = Object.values(enriched);
    if (enrichedValues.length > 0) {
      cacheUrlPreviews(enrichedValues);
      applyCachedPreviewsToChatDom(enrichedValues);
      hydratedAny = true;
    }
  }

  return hydratedAny;
}

async function selectConversation(
  conversationId: string,
  opts?: { targetTabId?: string; skipRender?: boolean }
): Promise<void> {
  closeChatLinkPreviewPopover();
  state.showKnowledgeView = false;
  state.showBrainView = false;
  state.highlightedBrainSlug = null;
  state.compareMode = false;
  state.compareTabIds = [];
  state.chatPinToBottom = true;
  if (
    state.watchBadgeConvIds.includes(conversationId) ||
    state.sidecar.watch_badges?.includes(conversationId)
  ) {
    state.watchBadgeConvIds = state.watchBadgeConvIds.filter(
      (id) => id !== conversationId
    );
    if (state.sidecar.watch_badges) {
      state.sidecar.watch_badges = state.sidecar.watch_badges.filter(
        (id) => id !== conversationId
      );
    }
    void sidecarAckWatchBadge(conversationId);
  }
  if (state.notifBadgeConvIds.includes(conversationId)) {
    state.notifBadgeConvIds = state.notifBadgeConvIds.filter(
      (id) => id !== conversationId
    );
  }

  const detail = await apiGetConversation(conversationId);
  if (state.activeDetail && state.activeDetail.conversation.id === conversationId && isConvStreaming(conversationId)) {
    // Preserve active live stream state if user re-clicked current conv
  }
  state.activeDetail = detail;
  syncTaskPollingForConv(conversationId);
  if (detail) {
    recordClientTelemetry("nav", "select_conversation", {
      metrics: { origin: detail.conversation.origin || "chat" },
      forwardToSidecar: false,
    });
    for (const m of detail.messages) {
      if (m.answer_meta && !state.messageAnswerMeta[m.id]) {
        state.messageAnswerMeta[m.id] = m.answer_meta;
      }
      if (m.cloud_private_disclosure && !state.messageCloudDisclosures[m.id]) {
        state.messageCloudDisclosures[m.id] = m.cloud_private_disclosure;
      }
      if (m.search_rewrites && m.search_rewrites.length > 0 && !state.messageSearchRewrites[m.id]) {
        state.messageSearchRewrites[m.id] = m.search_rewrites;
      }
      if (m.search_backends && m.search_backends.length > 0 && !state.messageSearchBackends[m.id]) {
        state.messageSearchBackends[m.id] = m.search_backends;
      }
      if (m.ui_cards && !state.messageUiCards[m.id]) {
        state.messageUiCards[m.id] = m.ui_cards;
      }
      if (m.chat_artifacts && !state.messageArtifacts[m.id]) {
        state.messageArtifacts[m.id] = m.chat_artifacts;
      }
    }
    const openTabs = detail.tabs.filter((t) => t.is_open);
    if (opts?.targetTabId) {
      if (detail.conversation.origin === "mail" && opts.targetTabId.startsWith("lane:")) {
        const lane = opts.targetTabId.slice(5);
        if (lane === "inbox" || lane === "pings" || lane === "orders" || lane === "promos") {
          state.mailActiveLane = lane;
        }
      }
      state.activeTabId = opts.targetTabId === "news-lane:perspectives" ? "news-lane:stories" : opts.targetTabId;
      syncDefaultAgentRailForActiveView();
    } else if (detail.conversation.origin === "mail") {
      state.mailActiveLane = "inbox";
      state.activeTabId = "chat";
      syncDefaultAgentRailForActiveView();
    } else if (detail.conversation.origin === "news") {
      state.activeTabId = "chat";
      syncDefaultAgentRailForActiveView();
    } else if (detail.conversation.origin === "drives") {
      state.activeTabId = "chat";
      syncDefaultAgentRailForActiveView();
    } else if (detail.conversation.origin === "notes") {
      state.activeTabId = "chat";
      syncDefaultAgentRailForActiveView();
    } else if (
      detail.conversation.origin === "settings" ||
      detail.conversation.origin === "news_settings"
    ) {
      state.activeTabId = "chat";
      state.agentRailOpen = false;
    } else if (
      openTabs.length > 0 &&
      (detail.messages.length === 0 || detail.conversation.origin === "direct")
    ) {
      state.activeTabId = openTabs[0].id;
      syncDefaultAgentRailForActiveView();
    } else {
      state.activeTabId = "chat";
      syncDefaultAgentRailForActiveView();
    }
  }
  if (!opts?.skipRender) {
    renderAllRegions();
  }

  if (!detail) return;
  void (async () => {
    const bgTasks: Array<Promise<boolean>> = [];
    bgTasks.push(
      sidecarListTasks(conversationId).then((tasks) => {
        setConversationTasksAndNotify(conversationId, tasks);
        return tasks.length > 0;
      })
    );
    bgTasks.push(hydrateConversationPreviews(detail));
    if (detail.conversation.origin === "mail") {
      bgTasks.push(
        refreshMailState().then(() => true)
      );
    } else if (detail.conversation.origin === "news") {
      bgTasks.push(
        Promise.all([
          refreshNewsState("stories"),
          refreshNewsState("topics"),
          refreshNewsState("tracked"),
        ]).then(() => true)
      );
    } else if (detail.conversation.origin === "drives") {
      bgTasks.push(
        refreshDrivesState(false, { showLoading: true }).then(() => true)
      );
    } else if (detail.conversation.origin === "notes") {
      bgTasks.push(
        refreshNotesWorkspace(true).then(() => true)
      );
    } else if (detail.conversation.origin === "settings") {
      bgTasks.push(
        loadSettingsPanelData().then(() => true),
        refreshNewsState("settings")
          .then(() => true)
          .catch(() => false)
      );
    } else if (detail.conversation.origin === "news_settings") {
      bgTasks.push(
        refreshNewsState("settings").then(() => true)
      );
    }
    const results = await Promise.all(bgTasks);
    if (
      state.activeDetail?.conversation.id === conversationId &&
      results.some(Boolean)
    ) {
      renderAllRegions();
    }
  })();
}

function handleToggleCommandBar(): void {
  signalOnboardingChecklist("command_bar");
  if (
    !state.activeDetail &&
    !state.showBrainView &&
    !state.showKnowledgeView &&
    !state.commandBarOpen
  ) {
    const startInput = document.getElementById(
      "start-main-input"
    ) as HTMLInputElement | null;
    if (startInput) {
      void apiFocusWebview(null);
      startInput.focus();
      startInput.select();
      return;
    }
  }
  state.commandBarOpen = !state.commandBarOpen;
  state.commandBarSelectedIdx = 0;
  state.commandModelMenuOpen = null;
  if (state.commandBarOpen) {
    void apiFocusWebview(null);
  }
  renderCommandBarOverlay(getStartScreenActions());
  if (state.commandBarOpen) {
    void refreshDigest();
  }
}

function getProfilePromptActions() {
  return {
    onUnlockProfile: (profileId: string, pin: string) => {
      void performProfileUnlockOrCreate({
        mode: "unlock",
        profileId,
        pin,
        closeModalOnSuccess: true,
      });
    },
    onUnlockProfileKeychain: (profileId: string) => {
      void performProfileUnlockOrCreate({ mode: "keychain", profileId, closeModalOnSuccess: true });
    },
    onCreateProfile: (name: string, pin: string) => {
      void performProfileUnlockOrCreate({
        mode: "create",
        name,
        pin,
        closeModalOnSuccess: true,
      });
    },
    onImportProfileFile: (bundleB64: string, pin: string, localPin?: string) => {
      void performProfileUnlockOrCreate({
        mode: "import",
        bundleB64,
        pin,
        localPin,
        closeModalOnSuccess: true,
      });
    },
    onDismissProfilePrompt: () => {
      if (state.profileUnlocking) return;
      state.profileImportDraft = null;
      state.profilePromptOpen = false;
      state.profilePromptDismissed = true;
      renderProfileUnlockOverlay(getProfilePromptActions());
      scheduleWebviewLayoutSync();
    },
  };
}

function getStartScreenActions() {
  return {
    onSubmitStartInput: (raw: string) => {
      void handleStartSubmission(raw);
    },
    onExecuteCommandRoute: (route: CommandBarRoute, raw: string) => {
      void handleExecuteCommandRoute(route, raw);
    },
    onSelectConversation: (id: string) => {
      void selectConversation(id);
    },
    onOpenDigestUrl: (url: string, title: string, convId?: string, meta?: { kind?: string; domain?: string; id?: string }) => {
      void handleOpenDigestUrl(url, title, convId, meta);
    },
    onChangeModel: (model: LocalModelId) => {
      state.userOverrodeModelInSession = true;
      state.selectedModel = model;
      renderViewportRegion();
      renderStatusLine();
    },
    onToggleWeb: () => {
      state.webSearchEnabled = !state.webSearchEnabled;
      renderViewportRegion();
    },
    onCloseCommandBar: () => {
      state.commandBarOpen = false;
      state.commandModelMenuOpen = null;
      renderCommandBarOverlay(getStartScreenActions());
    },
    onGoHome: () => {
      resetToNewConversation();
    },
    onRefreshDigest: () => {
      void refreshLiveDigestSources();
    },
    onRefreshBrief: () => {
      void refreshDigest(undefined, { refreshBrief: true });
    },
    onLoadMoreDigest: () => {
      if (state.digestNextCursor !== null && !state.digestLoadingMore) {
        void refreshDigest(undefined, {
          cursor: state.digestNextCursor,
          append: true,
        });
      }
    },
    onFeedFeedback: (payload: {
      action: "open" | "dwell" | "hide" | "hide_source" | "done" | "undone";
      item_id?: string;
      kind?: string;
      domain?: string;
      url?: string;
      title?: string;
    }) => {
      const targetKey = (payload.item_id || payload.url || "").trim();
      if (payload.action === "done" && targetKey) {
        state.digestDoneIds = { ...state.digestDoneIds, [targetKey]: true };
      } else if (payload.action === "hide" && targetKey) {
        state.digestHiddenIds = { ...state.digestHiddenIds, [targetKey]: true };
      } else if (payload.action === "hide_source") {
        const dom = (payload.domain || "").trim().toLowerCase();
        const nextHidden = { ...state.digestHiddenIds };
        if (targetKey) nextHidden[targetKey] = true;
        if (dom) {
          for (const it of state.digestItems) {
            if ((it.domain || "").trim().toLowerCase() === dom) {
              const k = (it.id || it.url || "").trim();
              if (k) nextHidden[k] = true;
            }
          }
          if (state.digestSections) {
            for (const it of [...(state.digestSections.needs_you ?? []), ...(state.digestSections.for_you ?? [])]) {
              if ((it.domain || "").trim().toLowerCase() === dom) {
                const k = (it.id || it.url || "").trim();
                if (k) nextHidden[k] = true;
              }
            }
          }
        }
        state.digestHiddenIds = nextHidden;
      }
      if (state.feedMenuOpenId === targetKey) state.feedMenuOpenId = null;
      if (state.feedWhyOpenId === targetKey) state.feedWhyOpenId = null;
      applyDigestUiUpdate();
      void sidecarSendDigestFeedback(payload);
    },
    onToggleVoicePrompt: (target: "command_start" | "command_overlay") => {
      void toggleVoicePromptDictation(target, getAudioUiCallbacks());
    },
    onUnlockProfile: async (profileId: string, pin: string) => {
      await performProfileUnlockOrCreate({
        mode: "unlock",
        profileId,
        pin,
        closeModalOnSuccess: true,
      });
    },
    onUnlockProfileKeychain: async (profileId: string) => {
      const res = await performProfileUnlockOrCreate({ mode: "keychain", profileId, closeModalOnSuccess: true });
      if (res.ok) showAppToast(state.profileStatusMessage);
    },
    onCreateProfile: async (name: string, pin: string) => {
      await performProfileUnlockOrCreate({
        mode: "create",
        name,
        pin,
        closeModalOnSuccess: true,
      });
    },
    onImportProfileFile: async (bundleB64: string, pin: string, localPin?: string) => {
      await performProfileUnlockOrCreate({
        mode: "import",
        bundleB64,
        pin,
        localPin,
        closeModalOnSuccess: true,
      });
    },
    onOpenOnboarding: () => {
      state.profilePromptDismissed = false;
      state.onboardingStep = "welcome";
      state.onboardingMode = "create";
      openProfileGateOrOnboarding();
    },
    onStartTour: () => {
      startOnboardingTourFromHome();
    },
  };
}

/** v0.41: history route recorded for an executed command bar route (null: not a query). */
function historyRouteForCommand(route: CommandBarRoute): HistoryQueryRoute | null {
  switch (route.kind) {
    case "ask_model":
    case "url_and_question":
      return "ask";
    case "search_brain":
      return "brain";
    case "search_news":
      return "news";
    case "search_mail":
      return "mail";
    case "run_command":
      return "command";
    default:
      return null;
  }
}

function recordCommandRouteQuery(route: CommandBarRoute, raw: string): void {
  if (!isHistoryV1Enabled()) return;
  const histRoute = historyRouteForCommand(route);
  if (!histRoute) return;
  const text =
    route.kind === "ask_model"
      ? (route.question ?? raw)
      : route.kind === "url_and_question" || route.kind === "run_command"
        ? raw
        : (route.query ?? raw);
  if (text.trim()) void sidecarHistoryRecordQuery(text.trim(), histRoute);
}

/** v0.41: Enter on a history / suggestion row (command bar and start bar). */
async function executeHistorySuggestRoute(route: CommandBarRoute): Promise<void> {
  // v0.42 ob.checklist "Find anything you visited": the first accepted history suggestion completes it.
  signalOnboardingChecklist("history");
  if (route.kind === "open_tab" && route.tab_id) {
    const cid = route.conversation_id;
    if (state.activeDetail?.tabs.some((tb) => tb.id === route.tab_id && tb.is_open)) {
      state.showBrainView = false;
      state.showKnowledgeView = false;
      state.compareMode = false;
      state.activeTabId = route.tab_id;
      syncDefaultAgentRailForActiveView();
      renderAllRegions();
      return;
    }
    if (cid) {
      await selectConversation(cid, { targetTabId: route.tab_id });
      return;
    }
  }
  if ((route.kind === "history_url" || route.kind === "bookmark" || route.kind === "open_tab") && route.url) {
    await startDirectBrowsing(route.url, route.title || undefined, route.kind === "bookmark" ? "bookmark" : "suggestion");
    return;
  }
  const q = (route.query || route.label || "").trim();
  if (!q) return;
  const histRoute: HistoryQueryRoute =
    route.kind === "remote_suggestion" ? "web_search" : (route.history_route ?? "ask");
  if (histRoute === "web_search") {
    void sidecarHistoryRecordQuery(q, "web_search");
    await startDirectBrowsing(buildEngineSearchUrl(q), q, "suggestion");
    return;
  }
  if (histRoute === "notes") {
    void sidecarHistoryRecordQuery(q, "notes");
    state.notesSearchQuery = q;
    await openNotesWorkspace();
    return;
  }
  const base = rankCommandBarRoutes(q);
  const wantKind: CommandBarRoute["kind"] =
    histRoute === "brain"
      ? "search_brain"
      : histRoute === "news"
        ? "search_news"
        : histRoute === "mail"
          ? "search_mail"
          : histRoute === "command"
            ? "run_command"
            : "ask_model";
  let rerun = base.find((r) => r.kind === wantKind);
  if (!rerun && histRoute === "ask") {
    rerun = base.find((r) => r.kind === "url_and_question");
  }
  if (!rerun) {
    rerun =
      wantKind === "search_brain" || wantKind === "search_news" || wantKind === "search_mail"
        ? { kind: wantKind, label: q, destination: "", privacy: t("privacy.local_only"), leaves_machine: false, query: q }
        : base.find((r) => r.kind === "ask_model") ?? {
            kind: "ask_model",
            label: q,
            destination: "",
            privacy: t("privacy.local_only"),
            leaves_machine: false,
            question: q,
          };
  }
  await handleExecuteCommandRoute(rerun, q);
}

async function handleExecuteCommandRoute(
  route: CommandBarRoute,
  raw: string
): Promise<void> {
  state.commandBarOpen = false;
  state.commandModelMenuOpen = null;
  renderCommandBarOverlay(getStartScreenActions());

  if (
    route.kind === "history_url" ||
    route.kind === "history_query" ||
    route.kind === "open_tab" ||
    route.kind === "bookmark" ||
    route.kind === "remote_suggestion"
  ) {
    await executeHistorySuggestRoute(route);
    return;
  }
  recordCommandRouteQuery(route, raw);

  if (route.kind === "run_command") {
    const cid = route.command_id;
    if (cid === "history") {
      openHistoryView();
      return;
    }
    if (cid === "home" || cid === "new_conversation") {
      resetToNewConversation();
      return;
    }
    if (cid === "bookmark") {
      await handleBookmarkCurrentPage();
      return;
    }
    if (cid === "compare") {
      handleToggleCompareMode();
      return;
    }
    if (cid === "lock") {
      await lockProfileFromUserAction();
      return;
    }
    if (cid === "brain") {
      state.showBrainView = true;
      state.showKnowledgeView = false;
      const kb = await sidecarFetchKnowledge();
      if (kb) state.knowledge = kb;
      renderAllRegions();
      return;
    }
    if (cid === "settings") {
      await openSettingsConversation("chat");
      return;
    }
  }

  if (route.kind === "open_url" && route.url) {
    void sidecarLogBehaviorEvent({
      event_type: "typed_url",
      domain: extractDomain(route.url),
      url: route.url,
      query: raw.trim().slice(0, 200),
      subject_type: "url",
      subject_key: extractDomain(route.url) || route.url,
      weight: 2.5,
      provenance: "user_typed",
    });
    await startDirectBrowsing(route.url, undefined, "typed");
    return;
  }

  if (route.kind === "url_and_question" && route.url && route.question) {
    const title = route.question.slice(0, 60);
    const conv = await apiCreateConversation(title, "chat");
    const tab = await apiOpenTab(conv.id, route.url, extractDomain(route.url));
    markTabOpening(tab.id);
    state.activeDetail = await apiGetConversation(conv.id);
    state.showBrainView = false;
    state.showKnowledgeView = false;
    state.compareMode = false;
    state.activeTabId = tab.id;
    state.agentRailOpen = true;
    await refreshLists();
    renderAllRegions();
    await handleSendChatMessage(route.question, [], {
      preopenedTabId: tab.id,
      preopenedUrl: route.url,
    });
    return;
  }

  if (route.kind === "search_brain") {
    const q = (route.query ?? raw).trim();
    if (q) {
      void sidecarLogBehaviorEvent({
        event_type: "typed_search",
        query: q,
        subject_type: "query",
        weight: 3.0,
        provenance: "user_typed",
      });
    }
    state.showBrainView = true;
    state.showKnowledgeView = false;
    state.brainSearchQuery = q;
    const kb = await sidecarFetchKnowledge();
    if (kb) state.knowledge = kb;
    state.brainSearchResults = q ? await sidecarSearchBrain(q) : null;
    renderAllRegions();
    return;
  }

  if (route.kind === "search_news") {
    const q = (route.query ?? "").trim();
    const perspTopic = parsePerspectivesTopicPrompt(raw) ?? parsePerspectivesTopicPrompt(q);
    if (perspTopic) {
      await openTopicPerspectivesInNews(perspTopic);
      return;
    }
    if (q) {
      void sidecarLogBehaviorEvent({
        event_type: "typed_search",
        query: q,
        subject_type: "query",
        weight: 3.0,
        provenance: "user_typed",
      });
    }
    const newsConv =
      state.conversations.find((c) => c.origin === "news") ??
      (await apiEnsureNewsConversation());
    await selectConversation(newsConv.id);
    if (q) {
      state.activeTabId = "chat";
      renderAllRegions();
      await handleSendChatMessage(q);
    } else {
      state.newsActiveLane = "stories";
      state.activeTabId = "news-lane:stories";
      await refreshNewsState("stories");
      renderAllRegions();
    }
    return;
  }

  if (route.kind === "search_mail") {
    const q = (route.query ?? raw).trim();
    const mailConv =
      state.conversations.find((c) => c.origin === "mail") ??
      (await apiEnsureMailConversation());
    await selectConversation(mailConv.id, {
      targetTabId: q ? "lane:inbox" : "chat",
      skipRender: true,
    });
    state.mailSearchQuery = q;
    if (q) {
      const sRes = await sidecarSearchMail(q);
      state.mailSearchRows = sRes.rows ?? [];
    } else {
      state.mailSearchRows = null;
    }
    renderAllRegions();
    return;
  }

  if (route.kind === "search_drives") {
    const q = (route.query ?? raw).trim();
    const drivesConv =
      state.conversations.find((c) => c.origin === "drives") ??
      (await apiEnsureDrivesConversation());
    await selectConversation(drivesConv.id, {
      targetTabId: "drives-lane:files",
      skipRender: true,
    });
    if (!state.drivesSearchQuery && q) {
      pushDrivesNavHistory();
    }
    state.drivesSearchQuery = q;
    state.drivesLoading = true;
    renderAllRegions();
    await refreshDrivesState(true, { showLoading: true, renderImmediately: false });
    return;
  }

  // Default: ask_model
  const question = (route.question ?? raw).trim();
  if (!question) return;
  const title = question.slice(0, 60);
  const conv = await apiCreateConversation(title, "chat");
  state.activeDetail = await apiGetConversation(conv.id);
  state.showBrainView = false;
  state.showKnowledgeView = false;
  state.activeTabId = "chat";
  syncDefaultAgentRailForActiveView();
  await apiSetNotificationsFeatureEnabled(isNotificationsV1Enabled());
  await ensureSystemConversationsAndRefreshLists();
  renderAllRegions();
  await handleSendChatMessage(question, [], { routeOverride: route });
}

async function handleStartSubmission(raw: string): Promise<void> {
  const parsed = classifyStartInput(raw);
  if (parsed.kind !== "url_only" && raw.trim() && isHistoryV1Enabled()) {
    void sidecarHistoryRecordQuery(raw.trim(), "ask");
  }
  if (parsed.kind === "url_only" && parsed.url) {
    void sidecarLogBehaviorEvent({
      event_type: "typed_url",
      domain: extractDomain(parsed.url),
      url: parsed.url,
      query: raw.trim().slice(0, 200),
      subject_type: "url",
      subject_key: extractDomain(parsed.url) || parsed.url,
      weight: 2.5,
      provenance: "user_typed",
    });
    await startDirectBrowsing(parsed.url, undefined, "typed");
    return;
  }

  if (parsed.kind === "url_and_text" && parsed.url && parsed.question) {
    const title = parsed.question.slice(0, 60);
    const conv = await apiCreateConversation(title, "chat");
    const tab = await apiOpenTab(conv.id, parsed.url, extractDomain(parsed.url));
    markTabOpening(tab.id);
    state.activeDetail = await apiGetConversation(conv.id);
    state.compareMode = false;
    state.activeTabId = tab.id;
    state.agentRailOpen = true;
    await refreshLists();
    renderAllRegions();
    await handleSendChatMessage(parsed.question, [], {
      preopenedTabId: tab.id,
      preopenedUrl: parsed.url,
    });
    return;
  }

  const question = parsed.question || raw;
  const title = question.slice(0, 60);
  const conv = await apiCreateConversation(title, "chat");
  state.activeDetail = await apiGetConversation(conv.id);
  state.activeTabId = "chat";
  syncDefaultAgentRailForActiveView();
  await apiSetNotificationsFeatureEnabled(isNotificationsV1Enabled());
  await ensureSystemConversationsAndRefreshLists();
  renderAllRegions();
  await handleSendChatMessage(question);
}

async function startDirectBrowsing(rawUrl: string, tabTitle?: string, navSource?: NavSource): Promise<void> {
  const url = normalizeUrl(rawUrl);
  const domain = extractDomain(url);
  recordClientTelemetry("nav", "direct_open", {
    metrics: { domain },
  });
  const cleanTitle = (tabTitle || "").trim();
  const conv = await apiCreateConversation(domain, "direct");
  const tab = await apiOpenTab(conv.id, url, cleanTitle || domain, undefined, navSource);
  markTabOpening(tab.id);
  state.activeDetail = await apiGetConversation(conv.id);
  state.showBrainView = false;
  state.showKnowledgeView = false;
  state.compareMode = false;
  state.activeTabId = tab.id;
  syncDefaultAgentRailForActiveView();
  await apiSetNotificationsFeatureEnabled(isNotificationsV1Enabled());
  await ensureSystemConversationsAndRefreshLists();
  renderAllRegions();
}

async function openUrlInMailClientTab(
  rawUrl: string,
  tabTitle?: string,
  activate = true
): Promise<void> {
  const url = normalizeEmailLinkUrl(rawUrl) ?? normalizeUrl(rawUrl);
  if (!/^https?:\/\//i.test(url)) return;
  const domain = extractDomain(url);
  const cleanTitle = (tabTitle || "").trim();
  const mailConv =
    state.activeDetail?.conversation.origin === "mail"
      ? state.activeDetail.conversation
      : state.conversations.find((c) => c.origin === "mail") ??
        (await apiEnsureMailConversation());
  if (!mailConv) return;
  const tab = await apiOpenTab(mailConv.id, url, cleanTitle || domain, "site");
  markTabOpening(tab.id);
  state.activeDetail = await apiGetConversation(mailConv.id);
  state.showBrainView = false;
  state.showKnowledgeView = false;
  if (activate) {
    state.compareMode = false;
    state.activeTabId = tab.id;
    syncDefaultAgentRailForActiveView();
  }
  await apiSetNotificationsFeatureEnabled(isNotificationsV1Enabled());
  await ensureSystemConversationsAndRefreshLists();
  if (activate) {
    renderAllRegions();
    focusSiteTabSoon(tab.id);
  } else {
    renderRailRegion();
    renderTopBarRegion();
    renderTabStripRegion();
    renderStatusLine();
  }
}

async function handleRecaptureAllTabs(): Promise<void> {
  if (!state.activeDetail) return;
  const convId = state.activeDetail.conversation.id;
  await apiCaptureOpenTabs(convId);
  state.activeDetail = await apiGetConversation(convId);
  renderAllRegions();
}

/** v0.41: Mod+Shift+T and "Recently closed" rows reopen a closed tab in its conversation, else the current one. */
async function reopenClosedTabItem(item: { url: string; title: string; conversation_id?: string }): Promise<void> {
  if (!item.url) return;
  const cid = item.conversation_id || "";
  const conv = cid ? state.conversations.find((c) => c.id === cid && c.status !== "archived") : undefined;
  const reusable =
    conv && conv.origin !== "settings" && conv.origin !== "news_settings" && conv.origin !== "mail";
  if (reusable && conv) {
    if (state.activeDetail?.conversation.id !== conv.id) {
      await selectConversation(conv.id, { skipRender: true });
    }
    await handleOpenUrlAsTab(item.url, item.title || extractDomain(item.url), true);
    return;
  }
  const cur = state.activeDetail?.conversation;
  if (cur && cur.origin !== "settings" && cur.origin !== "news_settings" && cur.origin !== "mail") {
    await handleOpenUrlAsTab(item.url, item.title || extractDomain(item.url), true);
    return;
  }
  await startDirectBrowsing(item.url, item.title || undefined);
}

async function handleReopenClosedTab(): Promise<void> {
  if (isAppLocked()) return;
  if (isGuestSession()) {
    showAppToast(t("history.reopened_none"), "info");
    return;
  }
  const item = await sidecarHistoryPopClosedTab();
  if (!item) {
    showAppToast(t("history.reopened_none"), "info");
    return;
  }
  await reopenClosedTabItem(item);
}

/** v0.41 M7: one-time legacy `history_log` copy, only for an install with exactly one profile. */
let legacyHistoryBootstrapTried = false;
async function maybeBootstrapLegacyHistory(): Promise<void> {
  if (legacyHistoryBootstrapTried || !isHistoryV1Enabled() || isAppLocked() || isGuestSession()) return;
  const kb = await sidecarFetchKnowledge();
  const profiles = kb?.profile?.profiles ?? [];
  if (!kb?.profile?.unlocked || profiles.length === 0 || isAppLocked()) return;
  legacyHistoryBootstrapTried = true;
  if (profiles.length !== 1) return;
  const pending = await sidecarHistoryBootstrapStatus();
  if (!pending) return;
  const rows = await apiExportLegacyHistory();
  if (isAppLocked()) return;
  await sidecarHistoryBootstrapLegacy(rows, profiles.length);
  clearHistorySuggestCaches();
}

/** v0.41: (re)load per-profile history state after unlock or a profile switch. */
async function syncHistoryAfterProfileChange(unlocked: boolean): Promise<void> {
  clearHistorySuggestCaches();
  if (!unlocked) {
    resetHistoryViewForLock();
    return;
  }
  if (!isHistoryV1Enabled()) return;
  await loadHistorySettings();
  renderHistoryView();
  void maybeBootstrapLegacyHistory();
}

async function handleCreateNewTab(): Promise<void> {
  if (
    !state.activeDetail ||
    state.activeDetail.conversation.origin === "settings" ||
    state.activeDetail.conversation.origin === "news_settings"
  ) {
    const conv = await apiCreateConversation("new session", "direct");
    state.activeDetail = await apiGetConversation(conv.id);
    state.showBrainView = false;
    state.showKnowledgeView = false;
  }
  if (!state.activeDetail) return;
  const tab = await apiOpenTab(
    state.activeDetail.conversation.id,
    "about:blank",
    "new tab"
  );
  markTabOpening(tab.id);
  state.activeDetail = await apiGetConversation(
    state.activeDetail.conversation.id
  );
  state.compareMode = false;
  state.activeTabId = tab.id;
  syncDefaultAgentRailForActiveView();
  await apiSetNotificationsFeatureEnabled(isNotificationsV1Enabled());
  await ensureSystemConversationsAndRefreshLists();
  renderAllRegions();
  void apiFocusWebview(null);
  window.setTimeout(() => {
    void apiFocusWebview(null);
    const input = document.getElementById(
      `address-input-${tab.id}`
    ) as HTMLInputElement | null;
    input?.focus();
    input?.select();
  }, 30);
}

async function handleCloseTab(tabId: string): Promise<void> {
  if (!state.activeDetail) return;
  const targetTab = state.activeDetail.tabs.find((t) => t.id === tabId);
  if (targetTab) {
    targetTab.is_open = false;
  }
  state.compareTabIds = state.compareTabIds.filter((id) => id !== tabId);
  if (state.activeTabId === tabId) {
    const remaining = state.activeDetail.tabs.filter((t) => t.is_open);
    state.activeTabId = remaining.length > 0 ? remaining[0].id : "chat";
    syncDefaultAgentRailForActiveView();
  }
  scheduleWebviewLayoutSync();
  await apiCloseTab(tabId);
  if (!state.activeDetail) return;
  state.activeDetail = await apiGetConversation(
    state.activeDetail.conversation.id
  );
  state.compareTabIds = state.compareTabIds.filter((id) => id !== tabId);
  if (state.activeTabId === tabId) {
    const remaining = state.activeDetail?.tabs.filter((t) => t.is_open) ?? [];
    state.activeTabId = remaining.length > 0 ? remaining[0].id : "chat";
    syncDefaultAgentRailForActiveView();
  }
  await apiSetNotificationsFeatureEnabled(isNotificationsV1Enabled());
  await ensureSystemConversationsAndRefreshLists();
  renderAllRegions();
}

async function archiveActiveConversation(): Promise<void> {
  const conv = state.activeDetail?.conversation;
  if (
    !conv ||
    conv.origin === "mail" ||
    conv.origin === "news" ||
    conv.origin === "settings" ||
    conv.origin === "news_settings" ||
    conv.origin === "news_perspectives"
  ) {
    return;
  }
  for (const tab of state.activeDetail?.tabs ?? []) {
    tab.is_open = false;
  }
  state.compareMode = false;
  state.compareTabIds = [];
  state.activeTabId = "chat";
  scheduleWebviewLayoutSync();
  await apiArchiveConversation(conv.id, true);
  await refreshLists();
  resetToNewConversation();
}

let lastCloseShortcutAt = 0;

async function handleCloseOrArchiveShortcut(forceArchive: boolean): Promise<void> {
  const nowMs = Date.now();
  if (!forceArchive && nowMs - lastCloseShortcutAt < 80) {
    return;
  }
  if (!forceArchive) {
    lastCloseShortcutAt = nowMs;
  }
  if (state.mailComposeModalOpen) {
    state.mailComposeModalOpen = false;
    renderComposeModalRegion();
    scheduleWebviewLayoutSync();
    return;
  }
  const detail = state.activeDetail;
  if (!detail) return;
  const conv = detail.conversation;
  const isArchivable =
    conv.origin !== "mail" &&
    conv.origin !== "news" &&
    conv.origin !== "drives" &&
    conv.origin !== "notes" &&
    conv.origin !== "settings";

  if (forceArchive) {
    if (isArchivable) {
      await archiveActiveConversation();
    }
    return;
  }

  const openTabs = detail.tabs.filter((t) => t.is_open);
  const activeOpenTab =
    openTabs.find((t) => t.id === state.activeTabId) ??
    (state.compareMode
      ? openTabs.find((t) => state.compareTabIds.includes(t.id))
      : undefined);

  if (activeOpenTab) {
    if (isArchivable && openTabs.length === 1 && detail.messages.length === 0) {
      await archiveActiveConversation();
      return;
    }
    await handleCloseTab(activeOpenTab.id);
    return;
  }

  if (state.activeTabId === "chat" && isArchivable) {
    await archiveActiveConversation();
  }
}

function handleToggleCompareMode(): void {
  if (!state.activeDetail) return;
  if (state.compareMode) {
    state.compareMode = false;
    syncDefaultAgentRailForActiveView();
    renderWorkspaceRegions();
    return;
  }
  const openTabs = state.activeDetail.tabs.filter((t) => t.is_open);
  if (state.compareTabIds.length < 2) {
    state.compareTabIds = openTabs.slice(0, 4).map((t) => t.id);
  }
  if (state.compareTabIds.length >= 2) {
    state.compareMode = true;
    syncDefaultAgentRailForActiveView();
    void sidecarLogBehaviorEvent({
      event_type: "compare_run",
      domain: openTabs[0] ? extractDomain(openTabs[0].url) : "",
      metadata: { urls: openTabs.slice(0, 4).map((t) => t.url) },
    });
    renderWorkspaceRegions();
  }
}

function showBookmarkNotice(notice: string): void {
  state.railAccordion.sources = true;
  setRailAccordionPref(state.railAccordion);
  state.bookmarkTooltipNotice = notice;
  renderRailRegion();
  setTimeout(() => {
    if (state.bookmarkTooltipNotice === notice) {
      state.bookmarkTooltipNotice = "";
      renderRailRegion();
    }
  }, 5000);
}

async function bookmarkUrlIntoSaved(url: string, title: string): Promise<void> {
  if (!/^https?:\/\//i.test(url)) return;
  const dom = extractDomain(url);
  const origin = getOriginFromUrl(url);
  const knownFavicon =
    state.siteFavicons[url] ||
    (origin ? state.siteFavicons[origin] : null) ||
    null;
  const validKnownFavicon =
    knownFavicon && !state.failedFaviconSrcs[knownFavicon] ? knownFavicon : null;
  await apiAddBookmark(title || dom, url, validKnownFavicon);
  await refreshLists();
  showBookmarkNotice(t("main.bookmark_hooked", { domain: dom }));
}

async function handleBookmarkCurrentPage(): Promise<void> {
  if (!state.activeDetail) return;
  const activeTab = state.activeDetail.tabs.find(
    (t) => t.id === state.activeTabId && t.is_open && /^https?:\/\//i.test(t.url)
  );
  const fallbackTab = state.activeDetail.tabs.find(
    (t) => t.is_open && t.kind === "site" && /^https?:\/\//i.test(t.url)
  );
  const fallbackSource = state.activeDetail.sources.find((s) => /^https?:\/\//i.test(s.url));
  const url = activeTab?.url ?? fallbackTab?.url ?? fallbackSource?.url;
  const title = activeTab?.title ?? fallbackTab?.title ?? fallbackSource?.title ?? "";
  if (!url) {
    showBookmarkNotice(t("rail.bookmark_tab_unavailable"));
    return;
  }
  await bookmarkUrlIntoSaved(url, title);
}

async function handleBookmarkConversation(convId: string): Promise<void> {
  const detail =
    state.activeDetail?.conversation.id === convId
      ? state.activeDetail
      : await apiGetConversation(convId);
  const preferredActive =
    state.activeDetail?.conversation.id === convId
      ? detail?.tabs.find((t) => t.id === state.activeTabId && t.is_open && /^https?:\/\//i.test(t.url))
      : undefined;
  const openSiteTab = detail?.tabs.find(
    (t) => t.is_open && t.kind === "site" && /^https?:\/\//i.test(t.url)
  );
  const anySiteTab = detail?.tabs.find(
    (t) => t.kind === "site" && /^https?:\/\//i.test(t.url)
  );
  const firstSource = detail?.sources.find((s) => /^https?:\/\//i.test(s.url));
  const url = preferredActive?.url ?? openSiteTab?.url ?? anySiteTab?.url ?? firstSource?.url;
  const title =
    preferredActive?.title ??
    openSiteTab?.title ??
    anySiteTab?.title ??
    firstSource?.title ??
    detail?.conversation.title ??
    "";
  if (!url) {
    showBookmarkNotice(t("rail.bookmark_tab_unavailable"));
    return;
  }
  await bookmarkUrlIntoSaved(url, title);
}

async function executeClientTabCommands(
  cid: string,
  cmds: ClientTabCommand[],
  alreadyExecuted: Set<number>
): Promise<void> {
  for (let i = 0; i < cmds.length; i += 1) {
    if (alreadyExecuted.has(i)) continue;
    alreadyExecuted.add(i);
    const c = cmds[i];
    const targetTid =
      c.tab_id ||
      (state.activeDetail?.conversation.id === cid && state.activeTabId !== "chat"
        ? state.activeTabId
        : "");
    if (!targetTid) continue;
    if (c.cmd === "navigate" && c.url) {
      await apiNavigateAndCaptureTab(targetTid, c.url, 2400).catch(() => null);
    } else if (c.cmd === "control" && c.action) {
      await apiControlTab(targetTid, c.action, "agent").catch(() => null);
    } else if (c.cmd === "action") {
      await apiExecuteTabAction(targetTid, {
        expected_origin: c.expected_origin,
        eid: c.eid,
        action_kind: c.action_kind || "click",
        value: c.value,
        element_label: c.element_label,
        selector_hint: c.selector_hint,
      }).catch(() => null);
    }
  }
  if (state.activeDetail?.conversation.id === cid) {
    await refreshTabsAndActivateAdded(cid);
  }
}

async function refreshTabsAndActivateAdded(cid: string): Promise<void> {
  if (state.activeDetail?.conversation.id !== cid) return;
  const prevOpenIds = new Set(
    (state.activeDetail.tabs ?? [])
      .filter((t) => t.is_open && t.kind === "site")
      .map((t) => t.id)
  );
  const fresh = await apiGetConversation(cid);
  if (!fresh || state.activeDetail?.conversation.id !== cid) return;
  state.activeDetail = fresh;
  const addedSiteTabs = (fresh.tabs ?? []).filter(
    (t) => t.is_open && t.kind === "site" && !prevOpenIds.has(t.id)
  );
  for (const addedTab of addedSiteTabs) {
    markTabOpening(addedTab.id);
  }
  const newestTab = addedSiteTabs[addedSiteTabs.length - 1];
  if (newestTab && !state.compareMode) {
    state.activeTabId = newestTab.id;
    if (isConvStreaming(cid)) {
      state.agentRailOpen = true;
    } else {
      syncDefaultAgentRailForActiveView();
    }
    renderAllRegions();
    return;
  }
  renderTopBarRegion();
  renderRailRegion();
  renderTabStripRegion();
  renderViewportRegion();
  scheduleWebviewLayoutSync();
}

async function handleOpenUrlAsTab(
  url: string,
  title: string,
  activate = true,
  navSource?: NavSource
): Promise<void> {
  if (!state.activeDetail) return;
  const convId = state.activeDetail.conversation.id;
  const tab = await apiOpenTab(
    convId,
    url,
    title || extractDomain(url),
    undefined,
    navSource
  );
  markTabOpening(tab.id);
  state.activeDetail = await apiGetConversation(convId);
  if (activate) {
    state.compareMode = false;
    state.activeTabId = tab.id;
    syncDefaultAgentRailForActiveView();
  }
  await refreshLists();
  try {
    await apiEnsureNewsConversation();
    await apiEnsureDrivesConversation();
    await apiEnsureNotesConversation();
    await apiEnsureSettingsConversation();
    await apiEnsureNewsSettingsConversation();
    await apiEnsureNewsPerspectivesConversation();
  } catch {
    // Non-fatal if DB call fails in browser-only Vite dev preview
  }
  if (activate) {
    renderAllRegions();
    if (url !== "about:blank") {
      focusSiteTabSoon(tab.id);
    }
  } else {
    renderRailRegion();
    renderTopBarRegion();
    renderTabStripRegion();
    renderStatusLine();
  }
}

async function handleCitationClick(
  citationIndex: number,
  sourceId: string | null
): Promise<void> {
  if (!state.activeDetail) return;

  if (sourceId && sourceId.startsWith("drive:")) {
    const ikey = sourceId.slice(6).trim();
    const matchedDrive = state.drivesItems.find((d) => d.item_key === ikey);
    if (matchedDrive?.web_url) {
      await handleOpenUrlAsTab(matchedDrive.web_url, matchedDrive.name, true);
      return;
    }
  }

  if (sourceId && sourceId.startsWith("mail:")) {
    const mid = sourceId.slice(5).trim();
    if (mid) {
      await openEmailMessageTab(mid, "mail");
      return;
    }
  }

  const activeTabSources = getActiveTabSources(state.activeDetail);
  const byActiveTab =
    activeTabSources.find(
      (item) => item.sourceId === sourceId || item.tab.id === sourceId
    ) ?? activeTabSources[citationIndex - 1];

  if (byActiveTab) {
    state.compareMode = false;
    state.activeTabId = byActiveTab.tab.id;
    syncDefaultAgentRailForActiveView();
    renderWorkspaceRegions();
    return;
  }

  const historicalSource =
    state.activeDetail.sources.find((s) => s.id === sourceId) ??
    state.activeDetail.sources[citationIndex - 1];
  if (!historicalSource) {
    const triageMatch =
      state.mailTriageSources.find((s) => s.id === sourceId) ??
      state.mailTriageSources[citationIndex - 1];
    if (triageMatch && triageMatch.id.startsWith("mail:")) {
      await openEmailMessageTab(
        triageMatch.id.slice(5).trim(),
        triageMatch.title || "mail"
      );
    }
    return;
  }

  if (
    historicalSource.id.startsWith("mail:") ||
    historicalSource.url.startsWith("satzmail://message/")
  ) {
    const mid = historicalSource.id.startsWith("mail:")
      ? historicalSource.id.slice(5).trim()
      : historicalSource.url
          .replace("satzmail://message/", "")
          .split("/")[0]
          .trim();
    if (mid) {
      await openEmailMessageTab(mid, historicalSource.title || "mail");
      return;
    }
  }

  const openTab = state.activeDetail.tabs.find(
    (t) =>
      t.is_open &&
      (t.id === historicalSource.tab_id || t.url === historicalSource.url)
  );
  if (openTab) {
    state.compareMode = false;
    state.activeTabId = openTab.id;
    syncDefaultAgentRailForActiveView();
    renderWorkspaceRegions();
  } else {
    const newTab = await apiOpenTab(
      state.activeDetail.conversation.id,
      historicalSource.url,
      historicalSource.title
    );
    markTabOpening(newTab.id);
    state.activeDetail = await apiGetConversation(
      state.activeDetail.conversation.id
    );
    state.compareMode = false;
    state.activeTabId = newTab.id;
    syncDefaultAgentRailForActiveView();
    await refreshLists();
    renderAllRegions();
  }
}

function detectMailComposeIntent(
  prompt: string,
  _useMailContext: boolean
): boolean {
  const t = prompt.trim();
  if (!t) return false;
  return /^\/compose\b/i.test(t);
}

function resolveReplyMessageIdFromPrompt(
  prompt: string,
  detail: NonNullable<typeof state.activeDetail>
): string {
  const citeMatch = prompt.match(/\[(\d+)\]/);
  const sources = getActiveTabSources(detail);
  const pool =
    sources.length > 0
      ? sources.map((s) => ({ id: s.sourceId, url: s.url }))
      : state.mailTriageSources.map((s) => ({ id: s.id, url: s.url }));
  if (citeMatch) {
    const idx = Number(citeMatch[1]) - 1;
    const hit = pool[idx];
    if (hit) {
      if (hit.id.startsWith("mail:")) return hit.id.slice(5).trim();
      if (hit.url.startsWith("satzmail://message/")) {
        return hit.url.replace("satzmail://message/", "").split("/")[0].trim();
      }
    }
  }
  const mailTab = detail.tabs.find(
    (t) => t.is_open && (t.kind === "mail" || t.url.startsWith("satzmail://message/"))
  );
  if (mailTab) {
    return mailTab.url.replace("satzmail://message/", "").split("/")[0].trim();
  }
  const mailSrc = pool.find(
    (s) => s.id.startsWith("mail:") || s.url.startsWith("satzmail://message/")
  );
  if (mailSrc) {
    return mailSrc.id.startsWith("mail:")
      ? mailSrc.id.slice(5).trim()
      : mailSrc.url.replace("satzmail://message/", "").split("/")[0].trim();
  }
  const laneRow = (state.mailSearchRows ?? state.mailLaneRows)[
    state.mailSelectedRowIdx
  ];
  if (laneRow && /\bthis\s+email\b/i.test(prompt)) {
    return String(laneRow.id ?? laneRow.latest_message_id ?? "").trim();
  }
  return "";
}

async function createInlineComposeInChat(
  seed?: Partial<MailComposeDraft>,
  promptText?: string
): Promise<void> {
  if (!state.activeDetail) return;
  const convId = state.activeDetail.conversation.id;
  if (isConvStreaming(convId)) return;
  const chosenModel = getDefaultComposeModelId();
  const baseDraft: MailComposeDraft = {
    account_id: state.mailActiveAccountId ?? state.mailAccounts[0]?.id ?? "",
    to: seed?.to ?? "",
    cc: seed?.cc ?? "",
    bcc: seed?.bcc ?? "",
    subject: seed?.subject ?? "",
    body: seed?.body ?? "",
    in_reply_to: seed?.in_reply_to ?? "",
    references: seed?.references ?? "",
    reply_to_message_id: seed?.reply_to_message_id ?? "",
    ai_prompt: promptText ?? seed?.ai_prompt ?? "",
    ai_model: chosenModel,
  };

  if (promptText && state.sidecar.online && state.knowledge.profile?.unlocked) {
    startStreamingProgress(
      convId,
      chosenModel,
      `drafting inline email with ${chosenModel}...`,
      "drafting",
      promptText
    );
    if (state.activeDetail?.conversation.id === convId) {
      renderViewportRegion();
    }
    try {
      const res = await sidecarDraftMailReply({
        message_id: baseDraft.reply_to_message_id,
        to: baseDraft.to,
        cc: baseDraft.cc,
        subject: baseDraft.subject,
        instructions: promptText.replace(/^\/compose\s*/i, "").trim(),
        current_body: baseDraft.body,
        model: chosenModel,
        structured: !baseDraft.to || !baseDraft.subject,
      });
      if (res.ok) {
        if (res.to) baseDraft.to = res.to;
        if (res.cc) baseDraft.cc = res.cc;
        if (res.subject) baseDraft.subject = res.subject;
        if (res.body !== undefined) baseDraft.body = res.body;
        baseDraft.status_msg = `Draft ready (${res.model || chosenModel}). Review, edit, or press Send.`;
      } else if (res.error) {
        baseDraft.status_msg = `Draft notice: ${res.error}`;
      }
    } finally {
      stopStreamingProgress(convId);
    }
  } else if (!state.knowledge.profile?.unlocked) {
    baseDraft.status_msg = t("main.draft_unlock_first");
  }

  const savedMsg = await apiAddMessage(
    convId,
    "assistant",
    promptText
      ? t("main.draft_prepared_inline")
      : t("main.draft_created_inline"),
    chosenModel,
    JSON.stringify([]),
    null,
    null,
    null,
    JSON.stringify({ email_draft: baseDraft })
  );
  state.inlineChatDrafts[savedMsg.id] = baseDraft;
  state.activeTabId = "chat";
  await refreshCompletedConversation(convId, savedMsg.id);
}

function extractBalancedJsonSpans(
  raw: string
): Array<{ start: number; end: number; blob: string; parsed: Record<string, unknown> }> {
  const spans: Array<{ start: number; end: number; blob: string; parsed: Record<string, unknown> }> = [];
  let i = 0;
  while (i < raw.length) {
    if (raw[i] !== "{") {
      i += 1;
      continue;
    }
    let depth = 0;
    let inStr = false;
    let escaped = false;
    let j = i;
    let foundEnd = -1;
    while (j < raw.length) {
      const ch = raw[j];
      if (inStr) {
        if (escaped) {
          escaped = false;
        } else if (ch === "\\") {
          escaped = true;
        } else if (ch === '"') {
          inStr = false;
        }
      } else {
        if (ch === '"') {
          inStr = true;
        } else if (ch === "{") {
          depth += 1;
        } else if (ch === "}") {
          depth -= 1;
          if (depth === 0) {
            foundEnd = j + 1;
            break;
          }
        }
      }
      j += 1;
    }
    if (foundEnd > i) {
      const blob = raw.slice(i, foundEnd);
      try {
        const obj = JSON.parse(blob) as unknown;
        if (obj && typeof obj === "object" && !Array.isArray(obj)) {
          spans.push({ start: i, end: foundEnd, blob, parsed: obj as Record<string, unknown> });
          i = foundEnd;
          continue;
        }
      } catch {
        // Not valid JSON
      }
    }
    i += 1;
  }
  return spans;
}

function isGoogleClientSecretObj(obj: Record<string, unknown>): boolean {
  const inner =
    (obj.installed && typeof obj.installed === "object"
      ? (obj.installed as Record<string, unknown>)
      : null) ??
    (obj.web && typeof obj.web === "object"
      ? (obj.web as Record<string, unknown>)
      : obj);
  return Boolean(
    typeof inner.client_id === "string" &&
      inner.client_id.trim() &&
      typeof inner.client_secret === "string" &&
      inner.client_secret.trim()
  );
}

async function extractAndStageInlineSettingsSecrets(
  rawText: string,
  stagedFiles: StagedSettingsFile[]
): Promise<{ cleanText: string; stagedFiles: StagedSettingsFile[] }> {
  let out = rawText;
  const nextStaged = [...stagedFiles];
  const jsonSpans = extractBalancedJsonSpans(out).filter((s) =>
    isGoogleClientSecretObj(s.parsed)
  );
  if (jsonSpans.length > 0) {
    for (let idx = jsonSpans.length - 1; idx >= 0; idx -= 1) {
      const sp = jsonSpans[idx];
      let replacement = "[client_secret JSON redacted locally]";
      if (state.sidecar.online) {
        try {
          const res = await sidecarStageSettingsFile({
            filename: "client_secret_pasted.json",
            mime: "application/json",
            content_text: sp.blob,
          });
          if (res.ok && res.staged) {
            if (!nextStaged.some((x) => x.staging_id === res.staged!.staging_id)) {
              nextStaged.push(res.staged);
            }
            replacement = `[staged client_secret_pasted.json (${res.staged.summary})]`;
          }
        } catch {
          // Keep local redaction fallback even if staging request fails
        }
      }
      out = `${out.slice(0, sp.start)}${replacement}${out.slice(sp.end)}`;
    }
  }

  const envRe =
    /^(?:\s*export\s+)?(GEMINI_API_KEY|GOOGLE_API_KEY|ANTHROPIC_API_KEY|OPENAI_API_KEY|MISTRAL_API_KEY|BRAVE_API_KEY|EXA_API_KEY|TAVILY_API_KEY)\s*=\s*([^\s'"]+|'[^']*'|"[^"]*")\s*$/gm;
  const matchedEnvLines: string[] = [];
  const lineHits = [...out.matchAll(envRe)];
  if (lineHits.length > 0) {
    for (const m of lineHits) {
      matchedEnvLines.push(`${m[1]}=${String(m[2]).replace(/^['"]|['"]$/g, "")}`);
    }
    let envTag = "[env secrets redacted locally]";
    if (state.sidecar.online) {
      try {
        const res = await sidecarStageSettingsFile({
          filename: "pasted.env",
          mime: "text/plain",
          content_text: matchedEnvLines.join("\n"),
        });
        if (res.ok && res.staged) {
          if (!nextStaged.some((x) => x.staging_id === res.staged!.staging_id)) {
            nextStaged.push(res.staged);
          }
          envTag = `[staged pasted.env (${res.staged.summary})]`;
        }
      } catch {
        // Keep redaction placeholder
      }
    }
    out = out.replace(envRe, (_full, keyName) => `${keyName}=${envTag}`);
  }

  return { cleanText: out, stagedFiles: nextStaged };
}

async function handleSendChatMessage(
  text: string,
  images: ChatImageAttachment[] = [],
  sendOpts?: {
    routeOverride?: CommandBarRoute;
    forceCurrentModel?: boolean;
    stagedFiles?: StagedSettingsFile[];
    preopenedTabId?: string;
    preopenedUrl?: string;
    effortOverride?: EffortLevel | string;
    minEffort?: EffortLevel | string;
    noPersonalization?: boolean;
  }
): Promise<void> {
  const detailSnap = state.activeDetail;
  if (!detailSnap) return;
  const convId = detailSnap.conversation.id;
  if (isConvStreaming(convId)) return;

  const hasImages = images.length > 0;
  let stagedFiles = [...(sendOpts?.stagedFiles ?? [])];
  const convOrigin = detailSnap.conversation.origin;
  const isCoreSettingsConv = convOrigin === "settings";
  const isNewsSettingsConv = convOrigin === "news_settings";
  const isSettingsConv = isCoreSettingsConv || isNewsSettingsConv;
  let rawUserText = text;
  if (isSettingsConv && rawUserText.trim()) {
    const extracted = await extractAndStageInlineSettingsSecrets(rawUserText, stagedFiles);
    rawUserText = extracted.cleanText;
    stagedFiles = extracted.stagedFiles;
  }
  const effectiveUserText =
    rawUserText.trim() ||
    (stagedFiles.length > 0
      ? `Analyze staged file(s): ${stagedFiles.map((s) => s.filename).join(", ")}`
      : rawUserText);
  const explicitNav =
    !hasImages && !isSettingsConv && !sendOpts?.preopenedTabId
      ? extractExplicitUrlFromPrompt(effectiveUserText)
      : null;
  const isBareUrlOpen = Boolean(explicitNav && !explicitNav.remainingPrompt);
  const promptForModel =
    isBareUrlOpen && explicitNav
      ? `Summarize what is on ${explicitNav.domain || extractDomain(explicitNav.url)} ([1]) and highlight the main sections or links.`
      : effectiveUserText;

  const initialTabCount = getActiveTabSources(detailSnap).length;
  const routeOverride = sendOpts?.routeOverride;
  const baseModel: LocalModelId =
    routeOverride?.model ?? state.selectedModel;
  const baseWeb = Boolean(
    routeOverride?.auto_web ?? isEffectiveWebEnabledForConv(convId, convOrigin)
  );
  const baseMail = Boolean(
    convOrigin === "mail" || routeOverride?.auto_mail || state.mailContextEnabled
  );
  const manualLocked = Boolean(
    sendOpts?.forceCurrentModel || state.userOverrodeModelInSession || isSettingsConv
  );
  const learnedDecision =
    !hasImages && !routeOverride && !isSettingsConv
      ? resolveLearnedRouteForPrompt(
          text,
          baseModel,
          baseWeb,
          baseMail,
          initialTabCount,
          manualLocked
        )
      : null;

  const routedModel: LocalModelId = learnedDecision?.model ?? baseModel;
  const gemmaReadyForImg = Boolean(
    state.modelConfig?.local_models?.gemma_ready ??
      state.sidecar.model_config?.local_models?.gemma_ready
  );
  const imageFallbackModel: LocalModelId =
    getComposeModelsForPicker().find(
      (m) => m.id !== "gemma-4-e4b" || gemmaReadyForImg
    )?.id ?? "gemma-4-e4b";
  const chosenModel: LocalModelId =
    hasImages &&
    (routedModel === "planck3 (web)" ||
      routedModel === "hertz (reader)" ||
      routedModel === "planck (reader)")
      ? imageFallbackModel
      : routedModel;
  const useWebSearch =
    isSettingsConv ||
    isBareUrlOpen ||
    (Boolean(explicitNav || sendOpts?.preopenedTabId) && chosenModel === "planck3 (web)")
      ? false
      : isPrivateChatOrigin(convOrigin)
        ? baseWeb
        : (learnedDecision?.web_enabled ?? baseWeb);
  const useMailContext = isSettingsConv
    ? false
    : (learnedDecision?.mail_enabled ?? baseMail);
  const useDrivesContext = isSettingsConv
    ? false
    : convOrigin === "drives" || state.drivesContextEnabled;
  const routeEscNote =
    routeOverride?.escalated && routeOverride.escalation_reason
      ? routeOverride.escalation_reason
      : learnedDecision?.escalated
        ? learnedDecision.reason
        : "";
  let activeTabSnap = sendOpts?.preopenedTabId ?? state.activeTabId;

  state.lastPromptByConv[convId] = effectiveUserText;
  if (hasImages) {
    state.lastImagesByConv[convId] = images;
  } else {
    delete state.lastImagesByConv[convId];
  }
  state.chatPinToBottom = true;

  const userExtras: Record<string, unknown> = {};
  if (hasImages) userExtras.images = images;
  if (stagedFiles.length > 0) userExtras.staged_files = stagedFiles;
  const extrasJson =
    Object.keys(userExtras).length > 0 ? JSON.stringify(userExtras) : null;
  await apiAddMessage(convId, "user", effectiveUserText, null, null, null, null, null, extrasJson);
  let workDetail = await apiGetConversation(convId);
  if (state.activeDetail?.conversation.id === convId) {
    state.activeDetail = workDetail;
  }

  let navTabId = sendOpts?.preopenedTabId;
  let navUrl = sendOpts?.preopenedUrl;
  if (explicitNav && workDetail) {
    const normTarget = normalizePreviewUrlKey(explicitNav.url);
    const existingTab = workDetail.tabs.find(
      (t) =>
        t.is_open &&
        t.kind === "site" &&
        normalizePreviewUrlKey(t.url) === normTarget
    );
    const navTab =
      existingTab ??
      (await apiOpenTab(
        convId,
        explicitNav.url,
        explicitNav.domain || extractDomain(explicitNav.url)
      ));
    if (!existingTab) {
      markTabOpening(navTab.id);
    }
    navTabId = navTab.id;
    navUrl = navTab.url || explicitNav.url;
    activeTabSnap = navTab.id;
    workDetail = await apiGetConversation(convId);
    if (state.activeDetail?.conversation.id === convId) {
      state.activeDetail = workDetail;
      state.showBrainView = false;
      state.showKnowledgeView = false;
      state.compareMode = false;
      state.activeTabId = navTab.id;
      if (isBareUrlOpen) {
        syncDefaultAgentRailForActiveView();
      } else {
        state.agentRailOpen = true;
      }
    }
    await refreshLists();
    if (state.activeDetail?.conversation.id === convId) {
      renderAllRegions();
    }
  }

  if (!hasImages && !isSettingsConv) {
    const perspTopic = parsePerspectivesTopicPrompt(effectiveUserText);
    if (perspTopic) {
      await openTopicPerspectivesInNews(perspTopic);
      return;
    }
  }

  if (!hasImages && !isSettingsConv && workDetail && detectMailComposeIntent(effectiveUserText, useMailContext)) {
    const replyMid = resolveReplyMessageIdFromPrompt(effectiveUserText, workDetail);
    await createInlineComposeInChat(
      { reply_to_message_id: replyMid },
      effectiveUserText
    );
    return;
  }

  if (!state.sidecar.online) {
    await apiAddMessage(
      convId,
      "assistant",
      "models [offline]: start the local sidecar service to run gemma, planck3, or hertz.",
      chosenModel,
      JSON.stringify([])
    );
    await refreshCompletedConversation(convId);
    return;
  }

  const normalizedPrompt = text.trim().toLowerCase();
  if (
    !hasImages &&
    (normalizedPrompt === "compare these" || normalizedPrompt === "/compare")
  ) {
    await handleRunComparer(text.trim());
    return;
  }
  if (
    !hasImages &&
    (normalizedPrompt === "/m0-spike" || normalizedPrompt.startsWith("/m0-spike "))
  ) {
    await handleRunM0Spike(text.trim());
    return;
  }

  const turnId =
    typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
      ? crypto.randomUUID()
      : `turn-${Date.now()}-${Math.random().toString(16).slice(2, 10)}`;

  startStreamingProgress(
    convId,
    chosenModel,
    hasImages
      ? t("main.stream_prep_images", { count: images.length })
      : routeEscNote
        ? t("main.stream_auto_routed", { model: chosenModel, reason: routeEscNote })
        : navUrl
          ? t("main.stream_opening_tab", { domain: extractDomain(navUrl) })
          : t("main.stream_capturing"),
    "capturing",
    text,
    turnId
  );
  if (state.activeDetail?.conversation.id === convId) {
    renderViewportRegion();
  }

  const streamAbortCtrl = new AbortController();
  const unregisterStream = registerActiveStreamController(convId, streamAbortCtrl);
  const turnHandle: ActiveChatTurnHandle = {
    turnId,
    abortCtrl: streamAbortCtrl,
    userStopped: false,
    fallbackTimerId: null,
  };
  activeChatTurns.set(convId, turnHandle);
  try {
    if (navTabId && navUrl) {
      updateStreamingStatus(
        convId,
        t("main.stream_opening_tab", { domain: extractDomain(navUrl) }),
        "capturing"
      );
      await apiNavigateAndCaptureTab(navTabId, navUrl, 2200);
      if (streamAbortCtrl.signal.aborted) {
        throw new DOMException("Locked during request", "AbortError");
      }
      workDetail = await apiGetConversation(convId);
      if (state.activeDetail?.conversation.id === convId) {
        state.activeDetail = workDetail;
      }
    }
    // 1. Capture live rendered DOM + visible_text from open HTTP(S) WebView2 tabs when relevant
    const openWebTabs = (workDetail?.tabs ?? []).filter(
      (tab) => tab.is_open && /^https?:/i.test(tab.url)
    );
    const hasOtherOpenWebTabs = navTabId
      ? openWebTabs.some((tab) => tab.id !== navTabId)
      : openWebTabs.length > 0;
    const shouldCaptureTabs =
      hasOtherOpenWebTabs &&
      (convOrigin !== "news" ||
        state.activeTabId !== "chat" ||
        /\b(tab|tabs|page|pages|this\s+article|open\s+tab|attached|above)\b/i.test(text));
    if (shouldCaptureTabs) {
      updateStreamingStatus(convId, t("main.stream_capturing"), "capturing");
      await apiCaptureOpenTabs(convId);
      if (streamAbortCtrl.signal.aborted) {
        throw new DOMException("Locked during request", "AbortError");
      }
      workDetail = await apiGetConversation(convId);
      if (state.activeDetail?.conversation.id === convId) {
        state.activeDetail = workDetail;
      }
    }
    const activeTabSources = getActiveTabSources(workDetail);

    if (convOrigin === "news" && !hasImages) {
      updateStreamingStatus(
        convId,
        t("main.stream_news_weigh"),
        "news_weigh"
      );
      const rolesOverride =
        chosenModel &&
        chosenModel !== "hertz (reader)" &&
        chosenModel !== "planck (reader)" &&
        chosenModel !== "planck3 (web)"
          ? { news_analyzer: chosenModel }
          : undefined;
      const res = await sidecarStreamNewsChat(
        promptForModel,
        activeTabSources.map((s) => ({
          id: s.sourceId,
          url: s.url,
          title: s.title,
          domain: extractDomain(s.url),
        })),
        rolesOverride,
        {
          onDelta: (delta) => {
            appendStreamingDelta(convId, delta);
          },
          onReplaceText: (replacement) => {
            replaceStreamingText(convId, replacement);
          },
          onStatus: (status, phase) => {
            updateStreamingStatus(convId, status, phase);
          },
          onSourceStats: (stats) => {
            for (const st of stats) {
              state.sourceStats[st.id] = st;
            }
          },
        },
        30000,
        streamAbortCtrl.signal
      );
      const streamedNewsSoFar = stopStreamingProgress(convId);
      if (res.aborted) {
        const stopMarker = turnHandle.userStopped ? t("chat.stopped_by_user") : t("lock.stream_stopped");
        const stoppedText = streamedNewsSoFar.trim()
          ? `${streamedNewsSoFar.trimEnd()}\n\n${stopMarker}`
          : stopMarker;
        const savedMsg = await apiAddMessage(
          convId,
          "assistant",
          stoppedText,
          chosenModel,
          JSON.stringify([])
        );
        await refreshCompletedConversation(convId, savedMsg.id);
        return;
      }
      if (res.source_stats) {
        for (const st of res.source_stats) {
          state.sourceStats[st.id] = st;
        }
      }
      const usedModel = res.model || chosenModel;
      const answerText = res.ok
        ? res.annotated_text || res.answer || streamedNewsSoFar
        : `${t("common.error_prefix")} ${res.error || t("main.err_news_query")}`;
      const extrasObj = {
        cited_sources: res.sources ?? [],
        answer_meta: res.answer_meta ?? undefined,
        result_shape: res.result_shape ?? undefined,
      };
      const savedMsg = await apiAddMessage(
        convId,
        "assistant",
        answerText,
        usedModel,
        JSON.stringify((res.sources ?? []).map((s) => s.url)),
        null,
        null,
        null,
        JSON.stringify(extrasObj)
      );
      if (res.sources && res.sources.length > 0) {
        state.messageCitedSources[savedMsg.id] = res.sources;
      }
      if (res.answer_meta) {
        state.messageAnswerMeta[savedMsg.id] = res.answer_meta;
      }
      if (res.result_shape) {
        state.messageResultShape[savedMsg.id] = res.result_shape;
      }
      void refreshNewsState("topics").then(() => {
        renderRailRegion();
      });
      await refreshCompletedConversation(convId, savedMsg.id);
      return;
    }

    if (
      chosenModel === "planck3 (web)" &&
      !hasImages &&
      !isSettingsConv &&
      !useMailContext &&
      !useDrivesContext &&
      !navTabId &&
      (useWebSearch || activeTabSources.length === 0)
    ) {
      updateStreamingStatus(
        convId,
        t("main.stream_web_search"),
        "web_search"
      );
      const result = await sidecarRunAnswer(promptForModel, convId, streamAbortCtrl.signal);
      const partialAnswer = stopStreamingProgress(convId);
      if (result.aborted) {
        const stopMarker = turnHandle.userStopped ? t("chat.stopped_by_user") : t("lock.stream_stopped");
        const stoppedText = partialAnswer.trim()
          ? `${partialAnswer.trimEnd()}\n\n${stopMarker}`
          : stopMarker;
        const savedMsg = await apiAddMessage(
          convId,
          "assistant",
          stoppedText,
          chosenModel,
          JSON.stringify([])
        );
        await refreshCompletedConversation(convId, savedMsg.id);
        return;
      }
      const extrasObj = {
        cited_sources: result.sources ?? [],
        findings: result.findings ?? [],
      };
      const savedMsg = await apiAddMessage(
        convId,
        "assistant",
        `${result.answer}\n\nconfidence: ${result.band}`,
        chosenModel,
        JSON.stringify(result.sources.map((s) => s.url)),
        null,
        null,
        null,
        JSON.stringify(extrasObj)
      );
      if (result.sources && result.sources.length > 0) {
        state.messageCitedSources[savedMsg.id] = result.sources;
      }
      if (result.findings && result.findings.length > 0) {
        state.messageFindings[savedMsg.id] = result.findings;
      }
      await refreshCompletedConversation(convId, savedMsg.id);
      return;
    }

    const readableSources = activeTabSources.filter((s) => s.textChars > 0);
    const refersOpenMailTab =
      /\b(?:this\s+(?:email|mail|message|tab|page)|attached\s+(?:email|tab|source))\b/i.test(
        promptForModel
      );

    if (
      !hasImages &&
      !isSettingsConv &&
      !isBareUrlOpen &&
      (!navTabId || readableSources.length > 0) &&
      (!(useMailContext || convOrigin === "mail") || refersOpenMailTab) &&
      (chosenModel === "hertz (reader)" || chosenModel === "planck (reader)")
    ) {
      updateStreamingStatus(
        convId,
        t("main.stream_reading_tabs", { count: readableSources.length, model: chosenModel }),
        "reading"
      );
      const readerQuery = explicitNav?.remainingPrompt || promptForModel;
      const res = await sidecarRunRead(
        chosenModel,
        readerQuery,
        readableSources.map((s) => ({
          id: s.sourceId,
          url: s.url,
          title: s.title,
        }))
      );
      stopStreamingProgress(convId);
      const savedMsg = await apiAddMessage(
        convId,
        "assistant",
        res.answer,
        chosenModel,
        JSON.stringify(res.source_ids)
      );
      await refreshCompletedConversation(convId, savedMsg.id);
      return;
    }

    // Default: selected local Gemma or cloud provider streaming over sources & web harness
    updateStreamingStatus(
      convId,
      hasImages
        ? t("main.stream_sending_imgs", {
            images: images.length,
            tabs: activeTabSources.length,
            model: chosenModel,
          })
        : t("main.stream_sending_tabs", {
            tabs: activeTabSources.length,
            model: chosenModel,
          }),
      "connecting"
    );

    const allMsgs = workDetail?.messages ?? [];
    const imageMsgIndices = allMsgs
      .map((m, idx) => (m.images && m.images.length > 0 ? idx : -1))
      .filter((idx) => idx >= 0);
    const keepImageDataIndices = new Set(imageMsgIndices.slice(-2));

    const historyPayload = allMsgs.map((m, idx) => {
      const stagedNote =
        m.staged_files && m.staged_files.length > 0
          ? m.staged_files
              .map(
                (sf) =>
                  `[Staged config file: filename="${sf.filename}", kind="${sf.detected_kind}", staging_id="${sf.staging_id}", summary="${sf.summary}"]`
              )
              .join("\n")
          : "";
      const baseMsgContent =
        isBareUrlOpen && idx === allMsgs.length - 1 && m.role === "user"
          ? promptForModel
          : m.content;
      const textWithStaged = stagedNote
        ? `${stagedNote}\n${baseMsgContent}`.trim()
        : baseMsgContent;
      if (m.images && m.images.length > 0) {
        if (keepImageDataIndices.has(idx)) {
          return {
            role: m.role,
            content: textWithStaged,
            images: m.images,
          };
        }
        return {
          role: m.role,
          content: `[Attached ${m.images.length} image(s) earlier]\n${textWithStaged}`.trim(),
        };
      }
      return {
        role: m.role,
        content: textWithStaged,
      };
    });

    const convSummary = workDetail?.conversation.summary ?? "";
    const isMailConv = convOrigin === "mail";
    // v0.22 N1: Settings / News Settings turns never attach unrelated open tabs unless the user explicitly refers to one.
    const settingsRefsOpenTab =
      isSettingsConv && SETTINGS_EXPLICIT_TAB_REF_RE.test(text);
    const initialSources =
      isSettingsConv && !settingsRefsOpenTab
        ? []
        : activeTabSources.map((s) => ({
            id: s.sourceId,
            url: s.url,
            title: s.title,
            domain: s.domain,
            is_open_tab: true,
          }));
    if (
      isMailConv &&
      initialSources.length === 0 &&
      state.mailTriageSources.length > 0 &&
      (/\[\d+\]/.test(text) ||
        !/\b(work|personal|home|private|office|corporate|business|order|orders|package|tracking|invoice|from\s+\S+)\b/i.test(
          text
        ))
    ) {
      initialSources.push(...state.mailTriageSources);
    }

    const openTabsMeta = (isSettingsConv && !settingsRefsOpenTab ? [] : workDetail?.tabs ?? [])
      .filter((t) => t.is_open)
      .map((t) => ({
        tab_id: t.id,
        source_id:
          workDetail?.sources.find((s) => s.tab_id === t.id || s.url === t.url)
            ?.id ?? t.id,
        url: t.url,
        title: t.title,
        domain: extractDomain(t.url),
        is_active: t.id === activeTabSnap,
        is_sleeping: Boolean(t.suspended),
      }));

    const executedClientCmdIdxs = new Set<number>();
    const inTabPanelNow = activeTabSnap !== "chat" && isTabsAgentContext();

    const streamRes = await sidecarStreamChat(
      chosenModel,
      historyPayload,
      initialSources,
      useWebSearch,
      (delta) => {
        appendStreamingDelta(convId, delta);
      },
      (status, phase) => {
        updateStreamingStatus(convId, status, phase);
      },
      (errText) => {
        updateStreamingStatus(convId, `error: ${errText}`, "error");
      },
      convSummary,
      (stats) => {
        for (const st of stats) {
          state.sourceStats[st.id] = st;
        }
      },
      useMailContext,
      hasImages ? 60000 : 30000,
      convId,
      manualLocked,
      openTabsMeta,
      () => {
        void refreshTabsAndActivateAdded(convId);
      },
      convOrigin,
      stagedFiles,
      useDrivesContext,
      {
        effortOverride: sendOpts?.effortOverride,
        minEffort: sendOpts?.minEffort,
        noPersonalization: sendOpts?.noPersonalization,
        turnId,
      },
      (artifacts) => {
        updateStreamingArtifacts(convId, artifacts);
      },
      inTabPanelNow,
      (cmds) => {
        void executeClientTabCommands(convId, cmds, executedClientCmdIdxs);
      },
      streamAbortCtrl.signal
    );

    if (streamRes.stopped || streamRes.aborted) {
      const liveStreamArtifacts = state.streamsByConv[convId]?.artifacts;
      const streamedSoFar = stopStreamingProgress(convId);
      const isUserStop = Boolean(streamRes.stopped || turnHandle.userStopped);
      const stopMarker = isUserStop ? t("chat.stopped_by_user") : t("lock.stream_stopped");
      if (streamRes.tasks && streamRes.tasks.length > 0) {
        const existingTasks = state.conversationTasks[convId] ?? [];
        const merged = [...existingTasks];
        for (const nt of streamRes.tasks) {
          const idx = merged.findIndex((x) => x.id === nt.id);
          if (idx >= 0) merged[idx] = nt;
          else merged.push(nt);
        }
        setConversationTasksAndNotify(convId, merged);
      }
      if (streamRes.source_stats) {
        for (const st of streamRes.source_stats) {
          state.sourceStats[st.id] = st;
        }
      }
      const partialBase = (streamRes.annotated_text || streamedSoFar).trimEnd();
      const stoppedText = partialBase
        ? `${partialBase}\n\n${stopMarker}`
        : stopMarker;
      const stopExtras: Record<string, unknown> = {};
      if (streamRes.cited_sources && streamRes.cited_sources.length > 0) {
        stopExtras.cited_sources = streamRes.cited_sources;
      }
      if (streamRes.findings && streamRes.findings.length > 0) {
        stopExtras.findings = streamRes.findings;
      }
      if (streamRes.brain_sources && streamRes.brain_sources.length > 0) {
        stopExtras.brain_sources = streamRes.brain_sources;
      }
      if (streamRes.email_cards && streamRes.email_cards.length > 0) {
        stopExtras.email_cards = streamRes.email_cards;
      }
      if (streamRes.result_shape) {
        stopExtras.result_shape = streamRes.result_shape;
      }
      const keptArtifacts =
        streamRes.chat_artifacts && streamRes.chat_artifacts.length > 0
          ? streamRes.chat_artifacts
          : liveStreamArtifacts && liveStreamArtifacts.length > 0
            ? liveStreamArtifacts
            : undefined;
      if (keptArtifacts) {
        stopExtras.chat_artifacts = keptArtifacts;
      }
      const stopExtrasJson =
        Object.keys(stopExtras).length > 0 ? JSON.stringify(stopExtras) : null;
      const savedMsg = await apiAddMessage(
        convId,
        "assistant",
        stoppedText,
        streamRes.effective_model || chosenModel,
        JSON.stringify(streamRes.source_ids ?? []),
        typeof streamRes.citations_ok === "number" ? streamRes.citations_ok : null,
        typeof streamRes.citations_flagged === "number" ? streamRes.citations_flagged : null,
        streamRes.citation_check ? JSON.stringify(streamRes.citation_check) : null,
        stopExtrasJson
      );
      if (streamRes.findings && streamRes.findings.length > 0) {
        state.messageFindings[savedMsg.id] = streamRes.findings;
      }
      if (streamRes.brain_sources && streamRes.brain_sources.length > 0) {
        state.messageBrainSources[savedMsg.id] = streamRes.brain_sources;
      }
      if (streamRes.email_cards && streamRes.email_cards.length > 0) {
        state.messageEmailCards[savedMsg.id] = streamRes.email_cards;
      }
      if (streamRes.result_shape) {
        state.messageResultShape[savedMsg.id] = streamRes.result_shape;
      }
      if (streamRes.cited_sources && streamRes.cited_sources.length > 0) {
        state.messageCitedSources[savedMsg.id] = streamRes.cited_sources;
      }
      if (keptArtifacts) {
        state.messageArtifacts[savedMsg.id] = keptArtifacts;
      }
      await refreshCompletedConversation(convId, savedMsg.id);
      return;
    }

    if (streamRes.routing_info?.effort_level) {
      state.lastEffortByConv[convId] = streamRes.routing_info.effort_level;
    }

    if (streamRes.client_tab_commands && streamRes.client_tab_commands.length > 0) {
      await executeClientTabCommands(convId, streamRes.client_tab_commands, executedClientCmdIdxs);
    }

    if (streamRes.tab_list_updated && state.activeDetail?.conversation.id === convId) {
      await refreshTabsAndActivateAdded(convId);
      workDetail = state.activeDetail ?? workDetail;
    }

    void refreshRoutingPolicy();

    if (streamRes.tasks && streamRes.tasks.length > 0) {
      const existingTasks = state.conversationTasks[convId] ?? [];
      const merged = [...existingTasks];
      for (const nt of streamRes.tasks) {
        const idx = merged.findIndex((x) => x.id === nt.id);
        if (idx >= 0) merged[idx] = nt;
        else merged.push(nt);
      }
      setConversationTasksAndNotify(convId, merged);
    }

    if (streamRes.source_stats) {
      for (const st of streamRes.source_stats) {
        state.sourceStats[st.id] = st;
      }
    }

    const streamedSoFar = stopStreamingProgress(convId);
    // v0.46 E2: an empty answer or a sidecar-detected stall shows a localized error with Retry.
    const turnErrText =
      streamRes.error_code === "empty_answer"
        ? t("err.empty_answer")
        : streamRes.error_code === "stalled"
          ? t("err.model_stalled")
          : streamRes.error;
    const finalContent = streamRes.stalled
      ? "gemma stopped responding after 30 s."
      : streamRes.annotated_text ||
        streamedSoFar ||
        (turnErrText ? `[err] ${turnErrText}` : "(no response)");

    const extrasPayload: Record<string, unknown> = {};
    if (streamRes.cited_sources && streamRes.cited_sources.length > 0) {
      extrasPayload.cited_sources = streamRes.cited_sources;
    }
    if (streamRes.findings && streamRes.findings.length > 0) {
      extrasPayload.findings = streamRes.findings;
    }
    if (streamRes.brain_sources && streamRes.brain_sources.length > 0) {
      extrasPayload.brain_sources = streamRes.brain_sources;
    }
    if (streamRes.email_cards && streamRes.email_cards.length > 0) {
      extrasPayload.email_cards = streamRes.email_cards;
    }
    if (streamRes.result_shape) {
      extrasPayload.result_shape = streamRes.result_shape;
    }
    if (streamRes.proposals && streamRes.proposals.length > 0) {
      extrasPayload.proposals = streamRes.proposals;
    }
    if (streamRes.tools_used && streamRes.tools_used.length > 0) {
      extrasPayload.tools_used = streamRes.tools_used;
    }
    if (streamRes.ui_cards && streamRes.ui_cards.length > 0) {
      extrasPayload.ui_cards = streamRes.ui_cards;
    }
    if (streamRes.chat_artifacts && streamRes.chat_artifacts.length > 0) {
      extrasPayload.chat_artifacts = streamRes.chat_artifacts;
    }
    if (streamRes.cloud_private_disclosure) {
      extrasPayload.cloud_private_disclosure = streamRes.cloud_private_disclosure;
    }
    if (streamRes.search_rewrites && streamRes.search_rewrites.length > 0) {
      extrasPayload.search_rewrites = streamRes.search_rewrites;
    }
    if (streamRes.search_backends && streamRes.search_backends.length > 0) {
      extrasPayload.search_backends = streamRes.search_backends;
    }
    const routingSugs = streamRes.routing_info?.suggestions;
    if (routingSugs && routingSugs.length > 0) {
      extrasPayload.routing_suggestions = routingSugs;
    }
    const extrasJson =
      Object.keys(extrasPayload).length > 0
        ? JSON.stringify(extrasPayload)
        : null;

    const savedMsg = await apiAddMessage(
      convId,
      "assistant",
      finalContent,
      streamRes.effective_model || chosenModel,
      JSON.stringify(streamRes.source_ids),
      typeof streamRes.citations_ok === "number" ? streamRes.citations_ok : null,
      typeof streamRes.citations_flagged === "number"
        ? streamRes.citations_flagged
        : null,
      streamRes.citation_check ? JSON.stringify(streamRes.citation_check) : null,
      extrasJson
    );
    if (streamRes.proposals && streamRes.proposals.length > 0) {
      state.messageProposals[savedMsg.id] = streamRes.proposals;
    }
    if (streamRes.findings && streamRes.findings.length > 0) {
      state.messageFindings[savedMsg.id] = streamRes.findings;
    }
    if (streamRes.brain_sources && streamRes.brain_sources.length > 0) {
      state.messageBrainSources[savedMsg.id] = streamRes.brain_sources;
    }
    if (streamRes.email_cards && streamRes.email_cards.length > 0) {
      state.messageEmailCards[savedMsg.id] = streamRes.email_cards;
    }
    if (streamRes.result_shape) {
      state.messageResultShape[savedMsg.id] = streamRes.result_shape;
    }
    if (streamRes.cited_sources && streamRes.cited_sources.length > 0) {
      state.messageCitedSources[savedMsg.id] = streamRes.cited_sources;
    }
    if (streamRes.ui_cards && streamRes.ui_cards.length > 0) {
      state.messageUiCards[savedMsg.id] = streamRes.ui_cards;
      applySettingsCardSideEffects(streamRes.ui_cards);
    }
    if (streamRes.chat_artifacts && streamRes.chat_artifacts.length > 0) {
      state.messageArtifacts[savedMsg.id] = streamRes.chat_artifacts;
    }
    if (streamRes.cloud_private_disclosure) {
      state.messageCloudDisclosures[savedMsg.id] = streamRes.cloud_private_disclosure;
    }
    if (streamRes.search_rewrites && streamRes.search_rewrites.length > 0) {
      state.messageSearchRewrites[savedMsg.id] = streamRes.search_rewrites;
    }
    if (streamRes.search_backends && streamRes.search_backends.length > 0) {
      state.messageSearchBackends[savedMsg.id] = streamRes.search_backends;
    }
    if (routingSugs && routingSugs.length > 0) {
      state.messageRoutingSuggestions[savedMsg.id] = routingSugs;
    }
    const roleMutated = Boolean(
      streamRes.tools_used?.some(
        (t) =>
          t === "settings_set_model_roles" ||
          t === "settings_stage_api_key_or_env"
      )
    );
    if (
      isCoreSettingsConv ||
      streamRes.tools_used?.some((t) => t.startsWith("settings_"))
    ) {
      if (roleMutated) {
        await loadSettingsPanelData(true);
        try {
          state.sidecar = await sidecarFetchHealth();
        } catch {
          // keep cached health snapshot on transient fetch failure
        }
        syncConfiguredChatModel(
          state.modelConfig ?? state.sidecar.model_config ?? null,
          true
        );
        renderTabStripRegion();
        renderRailRegion();
        renderTopBarRegion();
        if (
          state.showKnowledgeView ||
          state.activeTabId === "settings-manual" ||
          state.activeTabId === "passwords-lane" ||
          state.activeTabId === "news-settings-manual"
        ) {
          renderViewportRegion();
        }
        renderStatusLine();
      } else {
        void loadSettingsPanelData(false).then(() => {
          renderRailRegion();
          if (
            state.showKnowledgeView ||
            state.activeTabId === "settings-manual" ||
            state.activeTabId === "passwords-lane" ||
            state.activeTabId === "news-settings-manual"
          ) {
            renderViewportRegion();
          }
          renderStatusLine();
        });
      }
    }
    const hasNewsCard = Boolean(
      streamRes.ui_cards?.some((c) => String(c.kind ?? "").startsWith("news_"))
    );
    if (
      isNewsSettingsConv ||
      hasNewsCard ||
      streamRes.tools_used?.some((t) => t.startsWith("news_settings_"))
    ) {
      void refreshNewsState("settings").then(() => {
        renderTabStripRegion();
        renderRailRegion();
        renderViewportRegion();
      });
    }
    await refreshCompletedConversation(convId, savedMsg.id);
    recordClientTelemetry("chat", "turn_done", {
      ok: !streamRes.stalled && !streamRes.error,
      errorCode: streamRes.stalled ? "stalled" : streamRes.error_code || streamRes.error || "",
      metrics: {
        model: streamRes.effective_model || chosenModel,
        origin: convOrigin,
        web: useWebSearch,
        mail: useMailContext,
      },
      forwardToSidecar: Boolean(streamRes.stalled || streamRes.error),
    });

    // Section 3.2 (M9): After every 6th assistant turn, write a rolling summary (max 600 chars) in background
    const refreshedNow = await apiGetConversation(convId);
    const allMessages = refreshedNow?.messages ?? [];
    const assistantTurns = allMessages.filter((m) => m.role === "assistant").length;
    if (assistantTurns > 0 && assistantTurns % 6 === 0) {
      const msgsForSummary = allMessages.map((m) => ({
        role: m.role,
        content: m.content,
      }));
      void (async () => {
        const newSum = await sidecarSummarizeConversation(
          msgsForSummary,
          convSummary
        );
        if (newSum) {
          await apiSetConversationSummary(convId, newSum);
          if (state.activeDetail?.conversation.id === convId) {
            state.activeDetail.conversation.summary = newSum;
          }
        }
      })();
    }
  } catch (err) {
    const liveStreamArtifacts = state.streamsByConv[convId]?.artifacts;
    const partial = stopStreamingProgress(convId);
    if (
      turnHandle.userStopped ||
      streamAbortCtrl.signal.aborted ||
      (err instanceof Error && err.name === "AbortError")
    ) {
      const stopMarker = turnHandle.userStopped ? t("chat.stopped_by_user") : t("lock.stream_stopped");
      const stoppedText = partial.trim()
        ? `${partial.trimEnd()}\n\n${stopMarker}`
        : stopMarker;
      const abortExtrasJson =
        liveStreamArtifacts && liveStreamArtifacts.length > 0
          ? JSON.stringify({ chat_artifacts: liveStreamArtifacts })
          : null;
      const savedMsg = await apiAddMessage(
        convId,
        "assistant",
        stoppedText,
        chosenModel,
        JSON.stringify([]),
        null,
        null,
        null,
        abortExtrasJson
      );
      if (liveStreamArtifacts && liveStreamArtifacts.length > 0) {
        state.messageArtifacts[savedMsg.id] = liveStreamArtifacts;
      }
      await refreshCompletedConversation(convId, savedMsg.id);
      return;
    }
    pushClientUiError("chat_turn", String(err));
    await apiAddMessage(
      convId,
      "assistant",
      `[err] ${String(err)}`,
      chosenModel,
      JSON.stringify([])
    );
    await refreshCompletedConversation(convId);
  } finally {
    if (turnHandle.fallbackTimerId !== null) {
      window.clearTimeout(turnHandle.fallbackTimerId);
      turnHandle.fallbackTimerId = null;
    }
    if (activeChatTurns.get(convId) === turnHandle) {
      activeChatTurns.delete(convId);
    }
    unregisterStream();
  }
}

async function openEmailMessageTab(
  messageId: string,
  subject: string
): Promise<void> {
  const mailConv =
    state.activeDetail?.conversation.origin === "mail"
      ? state.activeDetail.conversation
      : state.conversations.find((c) => c.origin === "mail") ??
        (await apiEnsureMailConversation());
  if (!mailConv) return;

  const mailConvId = mailConv.id;
  if (
    state.watchBadgeConvIds.includes(mailConvId) ||
    state.sidecar.watch_badges?.includes(mailConvId)
  ) {
    state.watchBadgeConvIds = state.watchBadgeConvIds.filter(
      (id) => id !== mailConvId
    );
    if (state.sidecar.watch_badges) {
      state.sidecar.watch_badges = state.sidecar.watch_badges.filter(
        (id) => id !== mailConvId
      );
    }
    void sidecarAckWatchBadge(mailConvId);
  }

  void sidecarOpenMailMessage(messageId);
  const [baseDetail, msgDetail, msgHtml] = await Promise.all([
    state.activeDetail?.conversation.id === mailConvId
      ? Promise.resolve(state.activeDetail)
      : apiGetConversation(mailConvId),
    sidecarGetMailMessage(messageId),
    sidecarGetMailMessageHtml(messageId),
  ]);
  if (!baseDetail) return;

  for (const m of baseDetail.messages) {
    if (m.answer_meta && !state.messageAnswerMeta[m.id]) {
      state.messageAnswerMeta[m.id] = m.answer_meta;
    }
    if (m.cloud_private_disclosure && !state.messageCloudDisclosures[m.id]) {
      state.messageCloudDisclosures[m.id] = m.cloud_private_disclosure;
    }
    if (m.search_rewrites && m.search_rewrites.length > 0 && !state.messageSearchRewrites[m.id]) {
      state.messageSearchRewrites[m.id] = m.search_rewrites;
    }
    if (m.search_backends && m.search_backends.length > 0 && !state.messageSearchBackends[m.id]) {
      state.messageSearchBackends[m.id] = m.search_backends;
    }
    if (m.routing_suggestions && m.routing_suggestions.length > 0 && !state.messageRoutingSuggestions[m.id]) {
      state.messageRoutingSuggestions[m.id] = m.routing_suggestions;
    }
    if (m.ui_cards && !state.messageUiCards[m.id]) {
      state.messageUiCards[m.id] = m.ui_cards;
    }
  }

  if (msgDetail.ok) {
    state.mailMessageDetails[messageId] = msgDetail;
  }
  if (msgHtml.ok && msgHtml.html) {
    state.mailMessageHtml[messageId] = {
      html: msgHtml.html,
      csp:
        msgHtml.csp ||
        "default-src 'none'; img-src data: cid:; style-src 'unsafe-inline'; font-src data:",
      translated_html: msgHtml.translated_html || undefined,
      translation_source_lang: msgHtml.translation_source_lang || undefined,
      translation_target_lang: msgHtml.translation_target_lang || undefined,
    };
  }

  const fetchedMsg = msgDetail.ok
    ? ((msgDetail.message ?? msgDetail) as Record<string, unknown>)
    : null;
  const fetchedSubject = fetchedMsg?.subject
    ? String(fetchedMsg.subject).trim()
    : "";
  const resolvedSubject =
    fetchedSubject || (subject && subject !== "mail" ? subject : "mail");
  const targetUrl = `satzmail://message/${messageId}`;
  const existingTab = baseDetail.tabs.find(
    (t) => t.is_open && t.url === targetUrl
  );
  let nextDetail = baseDetail;
  const tab =
    existingTab ??
    (await apiOpenTab(mailConvId, targetUrl, resolvedSubject, "mail"));
  if (!existingTab) {
    markTabOpening(tab.id);
    nextDetail = (await apiGetConversation(mailConvId)) ?? baseDetail;
  }

  state.showKnowledgeView = false;
  state.showBrainView = false;
  state.highlightedBrainSlug = null;
  state.compareMode = false;
  state.compareTabIds = [];
  state.chatPinToBottom = true;
  state.mailActiveLane = "inbox";
  state.activeDetail = nextDetail;
  state.activeTabId = tab.id;
  syncDefaultAgentRailForActiveView();
  renderAllRegions();

  void Promise.all([
    refreshMailState(),
    refreshLists(),
    sidecarListTasks(mailConvId).then((tasks) => {
      setConversationTasksAndNotify(mailConvId, tasks);
    }),
    hydrateConversationPreviews(nextDetail),
  ]).then(() => {
    if (state.activeDetail?.conversation.id === mailConvId) {
      renderTabStripRegion();
      renderRailRegion();
    }
  });
}

async function openComposeTab(seed?: {
  to?: string;
  cc?: string;
  bcc?: string;
  subject?: string;
  body?: string;
  in_reply_to?: string;
  references?: string;
  reply_to_message_id?: string;
  account_id?: string;
  ai_prompt?: string;
  ai_model?: LocalModelId;
}): Promise<void> {
  state.mailComposeModalDraft = {
    account_id:
      seed?.account_id ??
      state.mailActiveAccountId ??
      state.mailAccounts[0]?.id ??
      "",
    to: seed?.to ?? "",
    cc: seed?.cc ?? "",
    bcc: seed?.bcc ?? "",
    subject: seed?.subject ?? "",
    body: seed?.body ?? "",
    in_reply_to: seed?.in_reply_to ?? "",
    references: seed?.references ?? "",
    reply_to_message_id: seed?.reply_to_message_id ?? "",
    ai_prompt: seed?.ai_prompt ?? "",
    ai_model: seed?.ai_model ?? getDefaultComposeModelId(),
  };
  state.mailComposeModalOpen = true;
  renderAllRegions();
  scheduleWebviewLayoutSync();
}

function bindEmailTabHeaderEvents(
  viewport: HTMLElement,
  messageId: string,
  detailObj: Record<string, unknown> | undefined,
  scopeEl?: HTMLElement
): void {
  const root = scopeEl ?? viewport;
  const msg = (detailObj?.message ?? detailObj ?? {}) as Record<string, unknown>;
  const buildReplySeed = (replyAll: boolean) => {
    const origSubj = String(msg.subject || "");
    const reSubj = origSubj.toLowerCase().startsWith("re:")
      ? origSubj
      : `Re: ${origSubj}`;
    const fromAddr = String(msg.from_addr || "");
    const fromName = String(msg.from_name || fromAddr);
    const parts = (msg.parts ?? {}) as Record<string, string>;
    const origBody = parts.new || String(msg.body_text || "");
    const quoted = origBody
      .split("\n")
      .map((ln) => `> ${ln}`)
      .join("\n");
    const dt = new Date(Number(msg.date || 0) * 1000).toISOString().slice(0, 16);
    const ccArr = replyAll
      ? ((msg.cc ?? []) as Array<Record<string, string>>)
          .map((c) => c.email)
          .filter(Boolean)
      : [];
    return {
      to: fromAddr,
      cc: ccArr.join(", "),
      subject: reSubj,
      body: `\n\nOn ${dt}, ${fromName} wrote:\n${quoted}`,
      in_reply_to: String(msg.message_id || ""),
      references: `${String(msg.references || "")} ${String(msg.message_id || "")}`.trim(),
      reply_to_message_id: messageId,
    };
  };

  root
    .querySelector(`[data-email-reply="${messageId}"]`)
    ?.addEventListener("click", () => {
      void openComposeTab(buildReplySeed(false));
    });

  root
    .querySelector(`[data-email-reply-all="${messageId}"]`)
    ?.addEventListener("click", () => {
      void openComposeTab(buildReplySeed(true));
    });

  root
    .querySelector(`[data-email-forward="${messageId}"]`)
    ?.addEventListener("click", () => {
      const origSubj = String(msg.subject || "");
      const fwdSubj = origSubj.toLowerCase().startsWith("fwd:")
        ? origSubj
        : `Fwd: ${origSubj}`;
      const parts = (msg.parts ?? {}) as Record<string, string>;
      const origBody = parts.new || String(msg.body_text || "");
      void openComposeTab({
        to: "",
        subject: fwdSubj,
        body: `\n\n-----Forwarded message-----\n${origBody}`,
      });
    });

  root.querySelectorAll("[data-email-save-contact]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const el = btn as HTMLElement;
      const email = (el.getAttribute("data-contact-email") || "").trim().toLowerCase();
      const name = (el.getAttribute("data-contact-name") || "").trim();
      if (!email) return;
      const existing = state.mailContactsByEmail[email];
      const res = await sidecarSaveContact({
        id: existing?.id,
        display_name: name || existing?.display_name || email,
        emails: [{ email, is_primary: true }],
        status: "active",
        source: existing ? existing.source : "manual",
      });
      if (res.ok && res.contact) {
        state.mailContactsByEmail[email] = res.contact;
        showAppToast(
          t("mail.contacts_status_saved", { name: res.contact.display_name || email }),
          "info"
        );
        renderAllRegions();
      } else {
        showAppToast(res.error ?? t("mail.err_failed"), "danger");
      }
    });
  });

  root.querySelectorAll("[data-email-view-contact]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const cid = (btn as HTMLElement).getAttribute("data-email-view-contact") || "";
      state.mailContactsOpen = true;
      state.mailContactsTab = "active";
      state.mailContactsAddingNew = false;
      state.mailContactsSelectedId = cid || null;
      const mailLaneId = `lane:${state.mailActiveLane || "inbox"}`;
      state.activeTabId = mailLaneId;
      await refreshMailState();
      renderAllRegions();
    });
  });

  root
    .querySelector(`[data-email-hide="${messageId}"]`)
    ?.addEventListener("click", async () => {
      await sidecarHideMailMessage(messageId);
      await refreshMailState();
      renderAllRegions();
    });

  root
    .querySelector(`[data-email-unsubscribe="${messageId}"]`)
    ?.addEventListener("click", () => {
      const sender =
        root
          .querySelector(`[data-email-unsubscribe="${messageId}"]`)
          ?.getAttribute("data-email-sender") || "";
      void handlePrepareUnsubscribeTask(messageId, sender);
    });

  root.querySelectorAll("[data-email-move]").forEach((el) => {
    el.addEventListener("change", async () => {
      const sel = el as HTMLSelectElement;
      const targetId = sel.getAttribute("data-email-move") || messageId;
      const targetLabel = sel.value as
        | "email"
        | "ping"
        | "information"
        | "promotion"
        | "";
      if (!targetLabel) return;
      await sidecarLabelMailMessage(targetId, targetLabel);
      const updated = await sidecarGetMailMessage(targetId);
      if (updated.ok) {
        state.mailMessageDetails[targetId] = updated;
      }
      await refreshMailState();
      renderAllRegions();
    });
  });

  root.querySelectorAll("[data-email-allow-remote]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const sender = (btn as HTMLElement).getAttribute(
        "data-email-allow-remote"
      );
      if (!sender) return;
      await sidecarUpdateMailSettings({ allow_remote_images_sender: sender });
      const [updated, updatedHtml] = await Promise.all([
        sidecarGetMailMessage(messageId),
        sidecarGetMailMessageHtml(messageId),
      ]);
      if (updated.ok) {
        state.mailMessageDetails[messageId] = updated;
      }
      if (updatedHtml.ok && updatedHtml.html) {
        state.mailMessageHtml[messageId] = {
          html: updatedHtml.html,
          csp:
            updatedHtml.csp ||
            "default-src 'none'; img-src https: data: cid:; style-src 'unsafe-inline'; font-src data:",
          translated_html: updatedHtml.translated_html || undefined,
          translation_source_lang: updatedHtml.translation_source_lang || undefined,
          translation_target_lang: updatedHtml.translation_target_lang || undefined,
        };
      }
      renderAllRegions();
    });
  });

  root.querySelectorAll("[data-email-toggle-orig]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const mid = (btn as HTMLElement).getAttribute("data-email-toggle-orig") || messageId;
      if (!mid) return;
      state.mailMessageShowOriginal[mid] = !state.mailMessageShowOriginal[mid];
      renderAllRegions();
    });
  });

  root.querySelectorAll("[data-email-translate]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const el = btn as HTMLButtonElement;
      const mid = el.getAttribute("data-email-translate") || messageId;
      if (!mid) return;
      el.disabled = true;
      el.textContent = t("mail.tr_translating");
      const targetLang = state.contentTranslationConfig?.primary_language || "";
      const trRes = await sidecarTranslateMailMessage(mid, targetLang, true);
      if (trRes.ok) {
        const [freshDetail, freshHtml] = await Promise.all([
          sidecarGetMailMessage(mid),
          sidecarGetMailMessageHtml(mid),
        ]);
        if (freshDetail.ok) {
          state.mailMessageDetails[mid] = freshDetail;
        }
        if (freshHtml.ok && freshHtml.html) {
          state.mailMessageHtml[mid] = {
            html: freshHtml.html,
            csp:
              freshHtml.csp ||
              "default-src 'none'; img-src data: cid:; style-src 'unsafe-inline'; font-src data:",
            translated_html: freshHtml.translated_html || undefined,
            translation_source_lang: freshHtml.translation_source_lang || undefined,
            translation_target_lang: freshHtml.translation_target_lang || undefined,
          };
        }
        state.mailMessageShowOriginal[mid] = false;
        await refreshMailState();
      }
      renderAllRegions();
    });
  });

  root.querySelectorAll("[data-email-preview-att]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const el = btn as HTMLElement;
      const targetMid = el.getAttribute("data-email-preview-att") || messageId;
      const partId = el.getAttribute("data-part-id") || "";
      await handleToggleAttachmentPreview(targetMid, partId);
    });
  });

  root.querySelectorAll("[data-email-save-att]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const el = btn as HTMLElement;
      const targetMid = el.getAttribute("data-email-save-att") || messageId;
      const partId = el.getAttribute("data-part-id") || "";
      const res = await sidecarSaveMailAttachment(targetMid, partId);
      if (res.ok) {
        el.textContent = t("main.mail_saved_downloads");
      }
    });
  });

  viewport.querySelectorAll("[data-email-rail-save-brain]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const el = btn as HTMLElement;
      const subj =
        el.getAttribute("data-email-rail-subj") ||
        String(msg.subject || t("common.mail"));
      const parts = (msg.parts ?? {}) as Record<string, string>;
      const bodyTxt = parts.new || String(msg.body_text || "");
      const res = await sidecarUpsertBrainEntity({
        type: "note",
        name: subj,
        summary: `Saved from email (${String(msg.from_addr || "")})`,
        content: bodyTxt.slice(0, 1200),
        source_url: `satzmail://message/${messageId}`,
      });
      el.textContent = res.ok ? t("main.mail_saved_brain") : t("main.mail_unlock_first");
    });
  });

  root.querySelectorAll("[data-email-rail-ask]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const prompt = (btn as HTMLElement).getAttribute("data-email-rail-ask");
      if (!prompt) return;
      state.activeTabId = "chat";
      renderWorkspaceRegions();
      void handleSendChatMessage(prompt);
    });
  });

  viewport.querySelectorAll("[data-open-site-url]").forEach((btn) => {
    if ((btn as HTMLElement).closest(".mail-acc-panel")) return;
    const openSite = (e: Event, activate: boolean) => {
      e.stopPropagation();
      const el = btn as HTMLElement;
      const url = el.getAttribute("data-open-site-url");
      const title = el.getAttribute("data-open-site-title") || "";
      if (url) {
        void openUrlInMailClientTab(url, title, activate);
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
  });
}

async function handleMailSingleKeyShortcuts(e: KeyboardEvent): Promise<void> {
  if (e.ctrlKey || e.metaKey || e.altKey) return;
  const activeEl = document.activeElement;
  if (
    activeEl &&
    (activeEl.tagName === "INPUT" ||
      activeEl.tagName === "TEXTAREA" ||
      activeEl.tagName === "SELECT" ||
      (activeEl as HTMLElement).isContentEditable)
  ) {
    return;
  }
  if (!state.activeDetail || state.activeDetail.conversation.origin !== "mail") {
    return;
  }

  const key = e.key;
  const rows = state.mailSearchRows ?? state.mailLaneRows;
  const isLaneView = state.activeTabId.startsWith("lane:");
  const activeTab = state.activeDetail.tabs.find(
    (t) => t.id === state.activeTabId && t.is_open
  );
  const currentMsgId =
    activeTab && activeTab.url.startsWith("satzmail://message/")
      ? activeTab.url.replace("satzmail://message/", "").split("/")[0].trim()
      : rows[state.mailSelectedRowIdx]
        ? String(
            rows[state.mailSelectedRowIdx].id ??
              rows[state.mailSelectedRowIdx].latest_message_id ??
              ""
          )
        : "";

  if (isLaneView && key === "j") {
    e.preventDefault();
    if (rows.length > 0) {
      state.mailSelectedRowIdx = Math.min(
        rows.length - 1,
        state.mailSelectedRowIdx + 1
      );
      renderViewportRegion();
    }
    return;
  }
  if (isLaneView && key === "k") {
    e.preventDefault();
    if (rows.length > 0) {
      state.mailSelectedRowIdx = Math.max(0, state.mailSelectedRowIdx - 1);
      renderViewportRegion();
    }
    return;
  }
  if (isLaneView && key === "Enter") {
    const row = rows[state.mailSelectedRowIdx];
    if (row) {
      e.preventDefault();
      const mid = String(row.id ?? row.latest_message_id ?? "");
      const subj = String(row.subject ?? row.merchant ?? "mail");
      if (mid) {
        await openEmailMessageTab(mid, subj);
      }
    }
    return;
  }
  if (key === "/") {
    e.preventDefault();
    const sInput = document.getElementById(
      "mail-search-input"
    ) as HTMLInputElement | null;
    sInput?.focus();
    sInput?.select();
    return;
  }
  if (key === "c") {
    e.preventDefault();
    await openComposeTab();
    return;
  }
  if (key === "r" && currentMsgId) {
    e.preventDefault();
    const detail =
      state.mailMessageDetails[currentMsgId] ??
      (await sidecarGetMailMessage(currentMsgId));
    const msg = (detail?.message ?? detail ?? {}) as Record<string, unknown>;
    const origSubj = String(msg.subject || "");
    await openComposeTab({
      to: String(msg.from_addr || ""),
      subject: origSubj.toLowerCase().startsWith("re:")
        ? origSubj
        : `Re: ${origSubj}`,
      in_reply_to: String(msg.message_id || ""),
      references: String(msg.references || ""),
      reply_to_message_id: currentMsgId,
    });
    return;
  }
  if (key === "e" && currentMsgId) {
    e.preventDefault();
    await sidecarHideMailMessage(currentMsgId);
    await refreshMailState();
    renderAllRegions();
    return;
  }
  if (
    (key === "1" || key === "2" || key === "3" || key === "4") &&
    currentMsgId
  ) {
    e.preventDefault();
    const map: Record<string, "email" | "ping" | "information" | "promotion"> = {
      "1": "email",
      "2": "ping",
      "3": "information",
      "4": "promotion",
    };
    await sidecarLabelMailMessage(currentMsgId, map[key]);
    await refreshMailState();
    renderAllRegions();
  }
}

async function handlePrepareUnsubscribeTask(
  messageId: string,
  senderName: string
): Promise<void> {
  if (!state.activeDetail) return;
  const cid = state.activeDetail.conversation.id;
  const res = await sidecarPrepareUnsubscribeTask({
    conversation_id: cid,
    message_id: messageId,
    sender: senderName,
  });
  if (res.ok && res.task) {
    const existing = state.conversationTasks[cid] ?? [];
    setConversationTasksAndNotify(cid, [
      ...existing.filter((t) => t.id !== res.task!.id),
      res.task,
    ]);
    state.activeTabId = "chat";
    renderAllRegions();
    scheduleWebviewLayoutSync();
  }
}

async function runBrowserUnsubscribeActorFlow(
  convId: string,
  taskId: string,
  targetUrl: string,
  senderLabel: string
): Promise<void> {
  await sidecarAppendTaskStep(
    taskId,
    `Opening unsubscribe page in live tab: ${targetUrl}`
  );
  setConversationTasksAndNotify(convId, await sidecarListTasks(convId));
  if (state.activeDetail?.conversation.id === convId) {
    renderViewportRegion();
  }

  let detail = await apiGetConversation(convId);
  if (!detail) return;
  const existingTab = detail.tabs.find(
    (t) => t.is_open && t.url === targetUrl
  );
  const tab =
    existingTab ??
    (await apiOpenTab(
      convId,
      targetUrl,
      `Unsubscribe · ${senderLabel || extractDomain(targetUrl)}`
    ));
  if (!existingTab) {
    markTabOpening(tab.id);
  }
  detail = await apiGetConversation(convId);
  if (state.activeDetail?.conversation.id === convId && detail) {
    state.activeDetail = detail;
    renderTabStripRegion();
  }

  const cachedRecipe = await sidecarLookupDomainRecipe(targetUrl, "unsubscribe");
  const actorRes = await apiExecuteTabUnsubscribeActor(
    tab.id,
    targetUrl,
    2600,
    cachedRecipe?.selector
  );
  const pageDom = extractDomain(actorRes.url || targetUrl) || targetUrl;

  if (actorRes.status === "already_unsubscribed") {
    const msgTxt = `Unsubscribed from **${senderLabel || pageDom}** (verified on [${pageDom}](${actorRes.url || targetUrl})).`;
    await sidecarCompleteTask(
      taskId,
      msgTxt,
      `Verified unsubscribe confirmation on ${pageDom}`
    );
    await apiAddMessage(convId, "assistant", msgTxt, "actor (agent)", JSON.stringify([]));
  } else if (actorRes.status === "clicked") {
    const clickedLbl = actorRes.clicked_label || "Confirm";
    if (actorRes.matched_selector) {
      void sidecarRecordDomainRecipe({
        domain: pageDom,
        control_key: "unsubscribe",
        selector: actorRes.matched_selector,
        label: clickedLbl,
        action_kind: "click",
        sample_url: actorRes.url || targetUrl,
      });
    }
    const verifiedNote =
      actorRes.final_status === "already_unsubscribed"
        ? "Unsubscribe confirmed on page."
        : actorRes.excerpt
          ? `Page response: "${actorRes.excerpt.slice(0, 140)}"`
          : "Action submitted.";
    const msgTxt = `Clicked **"${clickedLbl}"** to unsubscribe from **${senderLabel || pageDom}** ([${pageDom}](${actorRes.url || targetUrl})). ${verifiedNote}`;
    await sidecarCompleteTask(
      taskId,
      msgTxt,
      `Clicked '${clickedLbl}' on ${pageDom} -> ${verifiedNote}`
    );
    await apiAddMessage(convId, "assistant", msgTxt, "actor (agent)", JSON.stringify([]));
  } else if (actorRes.status === "needs_user") {
    const reasonLbl =
      actorRes.reason === "login_required"
        ? t("main.actor_login_required")
        : t("main.actor_captcha_required");
    const msgTxt = t("main.actor_opened_needs_user", {
      domain: pageDom,
      url: actorRes.url || targetUrl,
      reason: reasonLbl,
    });
    await sidecarCompleteTask(taskId, msgTxt, `${reasonLbl} on ${pageDom}`);
    if (state.activeDetail?.conversation.id === convId) {
      state.activeTabId = tab.id;
      syncDefaultAgentRailForActiveView();
    }
    await apiAddMessage(convId, "assistant", msgTxt, "actor (agent)", JSON.stringify([]));
  } else if (actorRes.status === "unavailable") {
    const msgTxt = `Opened unsubscribe link [${pageDom}](${targetUrl}) in a tab (live WebView actor unavailable in preview mode).`;
    await sidecarCompleteTask(taskId, msgTxt, `Opened ${pageDom}`);
  } else {
    const msgTxt = t("main.actor_opened_confirm", {
      domain: pageDom,
      url: actorRes.url || targetUrl,
    });
    await sidecarCompleteTask(
      taskId,
      msgTxt,
      `Manual confirmation needed on ${pageDom}`
    );
    if (state.activeDetail?.conversation.id === convId) {
      state.activeTabId = tab.id;
      syncDefaultAgentRailForActiveView();
    }
    await apiAddMessage(convId, "assistant", msgTxt, "actor (agent)", JSON.stringify([]));
  }

  setConversationTasksAndNotify(convId, await sidecarListTasks(convId));
  await refreshCompletedConversation(convId);
  scheduleWebviewLayoutSync();
}

async function handleConfirmActorTaskStep(
  taskId: string,
  stepId: string,
  confirmToken: string
): Promise<void> {
  if (!state.activeDetail) return;
  const cid = state.activeDetail.conversation.id;
  const preTask = (state.conversationTasks[cid] ?? []).find(
    (t) => t.id === taskId
  );
  const preStep = preTask?.steps.find((s) => s.id === stepId);

  const res = await sidecarConfirmTaskStep(taskId, stepId, confirmToken);
  if (!res.ok) {
    showAppToast(
      `${t("common.error_prefix")} ${res.error ?? t("main.sc_err_confirm")}`,
      "danger"
    );
    return;
  }

  const updatedTask = res.task;
  const confirmedStep =
    updatedTask?.steps.find((s) => s.id === stepId) ?? preStep;
  const ap = (confirmedStep?.action_payload ?? {}) as Record<string, unknown>;

  setConversationTasksAndNotify(cid, await sidecarListTasks(cid));
  renderViewportRegion();

  const actionType = String(ap.action_type || "");
  if (actionType === "archive_sender_fallback") {
    const sender = String(ap.sender || "");
    const hideRes = await sidecarHideMailSender(sender, taskId);
    setConversationTasksAndNotify(cid, await sidecarListTasks(cid));
    if (hideRes.ok) {
      await refreshMailState();
      const note = `Archived ${hideRes.hidden_count ?? 0} email(s) from **${sender}** locally.`;
      await apiAddMessage(cid, "assistant", note, "actor (agent)", JSON.stringify([]));
      showAppToast(t("chat.toast_sender_archived", { sender }), "info");
    } else {
      showAppToast(`${t("common.error_prefix")} ${hideRes.error ?? "failed"}`, "danger");
    }
    await refreshCompletedConversation(cid);
    return;
  }

  if (actionType === "browser_unsubscribe") {
    const url = String(ap.url || "");
    const senderName = String(ap.sender_name || "");
    if (url) {
      await runBrowserUnsubscribeActorFlow(cid, taskId, url, senderName);
      showAppToast(
        t("chat.toast_task_completed", { goal: preTask?.goal || senderName || actionType }),
        "info"
      );
    }
    return;
  }

  if (actionType === "mail_unsubscribe") {
    const mid = String(ap.message_id || "");
    const senderName = String(ap.sender_name || ap.sender || "sender");
    const methodType = String(ap.preferred_method || "");
    const targetUrl = String(ap.url || "");

    const execRes = await sidecarExecuteMailUnsubscribe({
      message_id: mid,
      url: targetUrl,
      method_type: methodType,
      task_id: taskId,
      step_id: stepId,
    });

    if (execRes.ok && execRes.executed) {
      setConversationTasksAndNotify(cid, await sidecarListTasks(cid));
      const via =
        execRes.method === "one_click_post"
          ? `RFC 8058 One-Click POST (HTTP ${execRes.http_status ?? 200})`
          : execRes.method === "mailto"
            ? `email sent to ${execRes.sent_to}`
            : execRes.method || "unsubscribe";
      const doneNote = `Unsubscribed from **${senderName}** (${execRes.from_addr || ""}) via ${via}.`;
      await apiAddMessage(
        cid,
        "assistant",
        doneNote,
        "actor (agent)",
        JSON.stringify(mid ? [`mail:${mid}`] : [])
      );
      showAppToast(
        t("chat.toast_task_completed", { goal: preTask?.goal || senderName }),
        "info"
      );
      await refreshCompletedConversation(cid);
      return;
    }

    if (execRes.ok && execRes.needs_browser_actor && execRes.url) {
      await runBrowserUnsubscribeActorFlow(
        cid,
        taskId,
        execRes.url,
        senderName
      );
      showAppToast(
        t("chat.toast_task_completed", { goal: preTask?.goal || senderName }),
        "info"
      );
      return;
    }

    setConversationTasksAndNotify(cid, await sidecarListTasks(cid));
    if (!execRes.ok) {
      showAppToast(`${t("common.error_prefix")} ${execRes.error ?? "failed"}`, "danger");
    }
    renderViewportRegion();
  }

  if (actionType === "run_comparer") {
    const goal = String(ap.goal || "compare these");
    const sourcesArg = Array.isArray(ap.sources)
      ? (ap.sources as Array<{
          id?: string;
          url: string;
          title?: string;
          domain?: string;
          text?: string;
        }>)
      : [];
    const compRes = await sidecarRunComparer(
      cid,
      sourcesArg,
      goal,
      taskId,
      stepId
    );
    setConversationTasksAndNotify(cid, await sidecarListTasks(cid));
    if (compRes.ok && compRes.table_md) {
      const extrasObj = {
        cited_sources: compRes.cited_sources ?? [],
      };
      const savedMsg = await apiAddMessage(
        cid,
        "assistant",
        compRes.table_md,
        "comparer (agent)",
        JSON.stringify(compRes.source_ids ?? []),
        null,
        null,
        null,
        JSON.stringify(extrasObj)
      );
      if (compRes.cited_sources && compRes.cited_sources.length > 0) {
        state.messageCitedSources[savedMsg.id] = compRes.cited_sources;
      }
      showAppToast(t("chat.toast_task_completed", { goal }), "info");
      await refreshCompletedConversation(cid, savedMsg.id);
      return;
    }
    if (!compRes.ok) {
      showAppToast(`${t("common.error_prefix")} ${compRes.error ?? "failed"}`, "danger");
    }
    renderViewportRegion();
    return;
  }

  if (actionType === "add_watch") {
    const watchRes = await sidecarAddWatch({
      conversation_id: cid,
      query_or_url: String(ap.url || ap.query_or_url || ""),
      cadence_seconds: Number(ap.cadence_seconds || 1800),
      condition: String(ap.condition || "any_change"),
      title: String(ap.title || ""),
      task_id: taskId,
      step_id: stepId,
    });
    setConversationTasksAndNotify(cid, await sidecarListTasks(cid));
    if (watchRes.ok && watchRes.watch) {
      const wList = await sidecarListWatches();
      state.watches = wList.watches;
      state.watchBadgeConvIds = wList.watch_badges;
      state.watchStatusNotice = t("main.watch_active", {
        title: watchRes.watch.title || watchRes.watch.query_or_url,
      });
      const doneNote = `Started recurring watch on **${watchRes.watch.title || watchRes.watch.query_or_url}** (${watchRes.watch.condition}, current: ${watchRes.watch.last_value || "monitoring"}).`;
      await apiAddMessage(cid, "assistant", doneNote, "watcher (agent)", JSON.stringify([]));
      await refreshCompletedConversation(cid);
      renderAllRegions();
      showAppToast(
        t("main.toast_watch_started", {
          title: watchRes.watch.title || watchRes.watch.query_or_url,
        }),
        "info"
      );
      return;
    }
    showAppToast(`${t("common.error_prefix")} ${watchRes.error ?? "failed"}`, "danger");
    renderViewportRegion();
    return;
  }

  if (actionType === "mail_draft") {
    const apBody = String(ap.body || "");
    const apInstructions = String(ap.instructions || "");
    const draftSeed: Partial<MailComposeDraft> = {
      account_id: ap.account_id ? String(ap.account_id) : undefined,
      to: String(ap.to || ""),
      cc: String(ap.cc || ""),
      subject: String(ap.subject || ""),
      body: apBody,
      reply_to_message_id: String(ap.reply_to_message_id || ""),
    };
    await createInlineComposeInChat(
      draftSeed,
      apBody && apBody !== apInstructions ? undefined : apInstructions || undefined
    );
    await sidecarCompleteTask(
      taskId,
      `Opened editable email draft to ${draftSeed.to || "(recipient)"} (${draftSeed.subject || "no subject"}) - not sent yet.`,
      "Opened inline email draft card"
    );
    setConversationTasksAndNotify(cid, await sidecarListTasks(cid));
    showAppToast(
      t("chat.toast_task_completed", { goal: preTask?.goal || draftSeed.subject || "Draft" }),
      "info"
    );
    renderViewportRegion();
    return;
  }

  if (actionType === "tab_action") {
    const tabId = String(ap.tab_id || state.activeTabId || "");
    const execRes = await apiExecuteTabAction(tabId, {
      expected_origin: String(ap.expected_origin || ""),
      eid: String(ap.eid || ""),
      action_kind: String(ap.action_kind || "click"),
      value: String(ap.value || ""),
      element_label: String(ap.element_label || ""),
      selector_hint: ap.selector_hint,
    });
    if (execRes.ok) {
      await apiCaptureOpenTabs(cid);
      const summary = `Executed ${execRes.action_kind || ap.action_kind || "action"} on ${execRes.label || ap.element_label || execRes.eid || "control"}${execRes.new_value ? ` (value: ${execRes.new_value})` : ""}.`;
      await sidecarCompleteTask(taskId, summary, summary);
      await apiAddMessage(cid, "assistant", summary, "actor (agent)", JSON.stringify([]));
      setConversationTasksAndNotify(cid, await sidecarListTasks(cid));
      showAppToast(summary, "info");
      await refreshCompletedConversation(cid);
      scheduleWebviewLayoutSync();
      return;
    }
    const failMsg = `Tab action failed: ${execRes.error || "control not found or origin mismatch"}`;
    await sidecarCompleteTask(taskId, failMsg, failMsg);
    setConversationTasksAndNotify(cid, await sidecarListTasks(cid));
    showAppToast(failMsg, "danger");
    renderViewportRegion();
    return;
  }

  if (actionType === "set_default_provider") {
    const execRes = await sidecarExecuteSetDefaultProvider(taskId, stepId);
    setConversationTasksAndNotify(cid, await sidecarListTasks(cid));
    const provReg = await sidecarGetProviders();
    if (provReg) state.providerRegistry = provReg;
    if (execRes.ok) {
      const doneNote =
        execRes.message ||
        `Updated default provider for **${String(ap.category_id || "")}** to **${String(ap.display_name || "")}**.`;
      await apiAddMessage(cid, "assistant", doneNote, "providers (agent)", JSON.stringify([]));
      showAppToast(doneNote.replace(/\*\*/g, ""), "info");
      await refreshCompletedConversation(cid);
      return;
    }
    showAppToast(`${t("common.error_prefix")} ${execRes.error ?? "failed"}`, "danger");
    renderViewportRegion();
    return;
  }

  if (actionType === "skill_continue") {
    const contRes = await sidecarContinueSkill(taskId, stepId);
    setConversationTasksAndNotify(cid, await sidecarListTasks(cid));
    if (contRes.ok && contRes.task?.result_md && contRes.status === "completed") {
      await apiAddMessage(
        cid,
        "assistant",
        contRes.task.result_md,
        String(contRes.task.agent || "skill"),
        JSON.stringify([])
      );
      await refreshMailState();
      showAppToast(
        t("chat.toast_task_completed", { goal: contRes.task.goal || preTask?.goal || "Skill" }),
        "info"
      );
      await refreshCompletedConversation(cid);
      return;
    }
    if (!contRes.ok) {
      showAppToast(`${t("common.error_prefix")} ${contRes.error ?? "failed"}`, "danger");
    }
    renderViewportRegion();
  }
}

if (document.readyState === "loading") {
  window.addEventListener("DOMContentLoaded", () => {
    void initApp();
  });
} else {
  void initApp();
}
