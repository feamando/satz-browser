/**
 * v0.42 onboarding step registry (v1.md §2.5). The ids match the step table in dev/docs/ONBOARDING.md;
 * `scripts/onboarding_surface_check.py` (release gate) fails when a shipped id or a tour anchor drifts.
 *
 * How to add a step (future plans with Onboarding impact verdict `affects`):
 *   1. add an entry below with the next `introducedIn` value and bump ONBOARDING_SCHEMA_VERSION in state.ts;
 *   2. register its renderer in src/onboarding_v2.ts (`registerOnboardingStepRenderers`);
 *   3. add the row to dev/docs/ONBOARDING.md (status `shipped` when it ships).
 * Existing profiles see a newer step through `ob.whatsnew`; new profiles see the full flow.
 *
 * A new default-on data or cloud setting must be added to DEFAULT_ON_DATA_SETTINGS and get a
 * `data-ob-setting="<key>"` control in the `ob.privacy` renderer (checked by scripts/onboarding_privacy_check.mjs).
 */

export type OnboardingStepId = `ob.${string}`;
export type OnboardingScope = "install" | "profile";

export interface OnboardingStepContext {
  /** Re-render the current onboarding surface. */
  rerender: () => void;
  /** Continue to the next step (marks this one completed). */
  next: () => void;
  /** Skip this step (keeps its default). */
  skip: () => void;
  back: () => void;
  mode: "full" | "sheet" | "whatsnew";
}

export interface OnboardingAvailabilityContext {
  deviceAuthAvailable: boolean;
  hasCloudModel: boolean;
  historyEnabled: boolean;
  guest: boolean;
  unlocked: boolean;
}

export interface OnboardingStepDef {
  id: OnboardingStepId;
  scope: OnboardingScope;
  /** Onboarding schema version that added the step (v0.14 = 1, v0.42 = 2). */
  introducedIn: number;
  optional: boolean;
  /** Part of the per-profile setup sequence (unlock to interests) shown after a profile exists. */
  perProfileSetup: boolean;
  /** i18n key of the short label used by the second-profile sheet and the "New to set up" card. */
  labelKey: string;
  isAvailable(ctx: OnboardingAvailabilityContext): boolean;
  render(ctx: OnboardingStepContext): string;
  bind(root: HTMLElement, ctx: OnboardingStepContext): void;
}

type StepRenderer = {
  render: (ctx: OnboardingStepContext) => string;
  bind: (root: HTMLElement, ctx: OnboardingStepContext) => void;
};

const renderers = new Map<string, StepRenderer>();

/** Called once by src/onboarding_v2.ts; keeps this module free of UI imports (no import cycle). */
export function registerOnboardingStepRenderers(map: Record<string, StepRenderer>): void {
  for (const [id, r] of Object.entries(map)) renderers.set(id, r);
}

function renderVia(id: string) {
  return (ctx: OnboardingStepContext): string => renderers.get(id)?.render(ctx) ?? "";
}

function bindVia(id: string) {
  return (root: HTMLElement, ctx: OnboardingStepContext): void => {
    renderers.get(id)?.bind(root, ctx);
  };
}

const always = () => true;

export const ONBOARDING_STEPS: OnboardingStepDef[] = [
  {
    id: "ob.gate",
    scope: "install",
    introducedIn: 1,
    optional: false,
    perProfileSetup: false,
    labelKey: "onboard.step_label_gate",
    isAvailable: always,
    render: renderVia("ob.gate"),
    bind: bindVia("ob.gate"),
  },
  {
    id: "ob.language",
    scope: "install",
    introducedIn: 2,
    optional: true,
    perProfileSetup: false,
    labelKey: "onboard.step_label_language",
    isAvailable: always,
    render: renderVia("ob.language"),
    bind: bindVia("ob.language"),
  },
  {
    id: "ob.welcome",
    scope: "install",
    introducedIn: 1,
    optional: false,
    perProfileSetup: false,
    labelKey: "onboard.step_label_welcome",
    isAvailable: always,
    render: renderVia("ob.welcome"),
    bind: bindVia("ob.welcome"),
  },
  {
    id: "ob.profile.create",
    scope: "profile",
    introducedIn: 1,
    optional: false,
    perProfileSetup: false,
    labelKey: "onboard.step_label_profile",
    isAvailable: always,
    render: renderVia("ob.profile.create"),
    bind: bindVia("ob.profile.create"),
  },
  {
    id: "ob.profile.import",
    scope: "profile",
    introducedIn: 1,
    optional: false,
    perProfileSetup: false,
    labelKey: "onboard.step_label_import_profile",
    isAvailable: always,
    render: renderVia("ob.profile.import"),
    bind: bindVia("ob.profile.import"),
  },
  {
    id: "ob.demo",
    scope: "install",
    introducedIn: 1,
    optional: true,
    perProfileSetup: false,
    labelKey: "onboard.step_label_demo",
    isAvailable: always,
    render: renderVia("ob.demo"),
    bind: bindVia("ob.demo"),
  },
  {
    id: "ob.unlock",
    scope: "profile",
    introducedIn: 2,
    optional: true,
    perProfileSetup: true,
    labelKey: "onboard.step_label_unlock",
    isAvailable: (ctx) => ctx.deviceAuthAvailable,
    render: renderVia("ob.unlock"),
    bind: bindVia("ob.unlock"),
  },
  {
    id: "ob.models",
    scope: "profile",
    introducedIn: 1,
    optional: true,
    perProfileSetup: true,
    labelKey: "onboard.step_label_models",
    isAvailable: always,
    render: renderVia("ob.models"),
    bind: bindVia("ob.models"),
  },
  {
    id: "ob.privacy",
    scope: "profile",
    introducedIn: 2,
    optional: true,
    perProfileSetup: true,
    labelKey: "onboard.step_label_privacy",
    isAvailable: always,
    render: renderVia("ob.privacy"),
    bind: bindVia("ob.privacy"),
  },
  {
    id: "ob.import",
    scope: "profile",
    introducedIn: 2,
    optional: true,
    perProfileSetup: true,
    labelKey: "onboard.step_label_import",
    isAvailable: always,
    render: renderVia("ob.import"),
    bind: bindVia("ob.import"),
  },
  {
    id: "ob.interests",
    scope: "profile",
    introducedIn: 2,
    optional: true,
    perProfileSetup: true,
    labelKey: "onboard.step_label_interests",
    isAvailable: always,
    render: renderVia("ob.interests"),
    bind: bindVia("ob.interests"),
  },
  {
    id: "ob.checklist",
    scope: "profile",
    introducedIn: 2,
    optional: true,
    perProfileSetup: false,
    labelKey: "onboard.step_label_checklist",
    isAvailable: (ctx) => ctx.unlocked && !ctx.guest,
    render: renderVia("ob.checklist"),
    bind: bindVia("ob.checklist"),
  },
  {
    id: "ob.whatsnew",
    scope: "profile",
    introducedIn: 2,
    optional: true,
    perProfileSetup: false,
    labelKey: "onboard.step_label_whatsnew",
    isAvailable: (ctx) => ctx.unlocked && !ctx.guest,
    render: renderVia("ob.whatsnew"),
    bind: bindVia("ob.whatsnew"),
  },
  {
    id: "ob.tour",
    scope: "profile",
    introducedIn: 1,
    optional: true,
    perProfileSetup: false,
    labelKey: "onboard.step_label_tour",
    isAvailable: always,
    render: renderVia("ob.tour"),
    bind: bindVia("ob.tour"),
  },
  {
    id: "ob.replay",
    scope: "profile",
    introducedIn: 1,
    optional: true,
    perProfileSetup: false,
    labelKey: "onboard.step_label_replay",
    isAvailable: (ctx) => ctx.unlocked && !ctx.guest,
    render: renderVia("ob.replay"),
    bind: bindVia("ob.replay"),
  },
];

export function getOnboardingStep(id: string): OnboardingStepDef | undefined {
  return ONBOARDING_STEPS.find((s) => s.id === id);
}

/** Per-profile setup sequence (D1 order): unlock, models, privacy, import, interests. */
export function perProfileSetupSteps(ctx: OnboardingAvailabilityContext): OnboardingStepDef[] {
  return ONBOARDING_STEPS.filter((s) => s.perProfileSetup && s.isAvailable(ctx));
}

/** Registered per-profile steps newer than a profile's onboarding version and not yet done (`ob.whatsnew`). */
export function whatsNewSteps(
  profileVersion: number,
  done: string[],
  ctx: OnboardingAvailabilityContext
): OnboardingStepDef[] {
  return ONBOARDING_STEPS.filter(
    (s) => s.perProfileSetup && s.introducedIn > profileVersion && !done.includes(s.id) && s.isAvailable(ctx)
  );
}

/**
 * Re-anchored tour (D5, A1): Home feed, Mail, News, Notes, Saved, command bar, Settings. A stop whose anchor is not
 * rendered is skipped. Each anchor is a static `data-onboard-anchor` in rail.ts or start.ts (surface check).
 */
export interface OnboardingTourStop {
  id: string;
  tourAnchor: string;
  accKey: "pinned" | "conversations" | "sources" | "archived" | null;
  titleKey: string;
  bodyKey: string;
}

export const ONBOARDING_TOUR_STOPS: OnboardingTourStop[] = [
  { id: "feed", tourAnchor: "feed", accKey: null, titleKey: "onboard.tour_feed_title", bodyKey: "onboard.tour_feed_body" },
  { id: "mail", tourAnchor: "mail", accKey: null, titleKey: "onboard.tour_mail_title", bodyKey: "onboard.tour_mail_body" },
  { id: "news", tourAnchor: "news", accKey: null, titleKey: "onboard.tour_news_title", bodyKey: "onboard.tour_news_body" },
  { id: "notes", tourAnchor: "notes", accKey: null, titleKey: "onboard.tour_notes_title", bodyKey: "onboard.tour_notes_body" },
  { id: "saved", tourAnchor: "saved", accKey: "sources", titleKey: "onboard.tour_saved_title", bodyKey: "onboard.tour_saved_body" },
  { id: "command_bar", tourAnchor: "command_bar", accKey: null, titleKey: "onboard.tour_cmd_title", bodyKey: "onboard.tour_cmd_body" },
  { id: "settings", tourAnchor: "settings", accKey: null, titleKey: "onboard.tour_settings_title", bodyKey: "onboard.tour_settings_body" },
];

/**
 * Every default-on setting that collects data or uses the cloud (v0.40, v0.41, updater, notifications, telemetry).
 * Each key must have a `data-ob-setting="<key>"` control (or stated row) in the `ob.privacy` renderer, writing the
 * same setting Settings writes. `cloudOnly` rows show only when a cloud model is set. Future plans extend this list.
 */
export interface DefaultOnDataSetting {
  key: string;
  cloudOnly: boolean;
  /** "control" = toggle/select writing the setting; "stated" = shown as stated (not asked), e.g. an off default. */
  kind: "control" | "stated";
  settingsLabelKey: string;
}

export const DEFAULT_ON_DATA_SETTINGS: DefaultOnDataSetting[] = [
  { key: "personalization.learn_from_activity", cloudOnly: false, kind: "control", settingsLabelKey: "settings.pers_learn_label" },
  { key: "personalization.share_interest_summary_cloud", cloudOnly: true, kind: "control", settingsLabelKey: "settings.pers_cloud_label" },
  { key: "personalization.mail_notes_summary_mode", cloudOnly: true, kind: "control", settingsLabelKey: "settings.pers_summary_mode_label" },
  { key: "personalization.search_personalization", cloudOnly: true, kind: "control", settingsLabelKey: "settings.pers_search_label" },
  { key: "history.enabled", cloudOnly: false, kind: "control", settingsLabelKey: "history.onboard_privacy_row" },
  { key: "history.retention_days", cloudOnly: false, kind: "control", settingsLabelKey: "settings.history.retention" },
  { key: "search.remote_suggest", cloudOnly: false, kind: "stated", settingsLabelKey: "history.onboard_privacy_remote_off" },
  { key: "search.agent_browser_capture", cloudOnly: false, kind: "stated", settingsLabelKey: "settings.history.agent_search_label" },
  { key: "notifications.enabled", cloudOnly: false, kind: "control", settingsLabelKey: "notif.settings_master" },
  { key: "updates.auto_check", cloudOnly: false, kind: "control", settingsLabelKey: "settings.app_auto_check_label" },
  { key: "updates.auto_download", cloudOnly: false, kind: "control", settingsLabelKey: "settings.app_auto_download_label" },
  { key: "telemetry.local", cloudOnly: false, kind: "stated", settingsLabelKey: "settings.telemetry_title" },
];
