// v0.7.10: one avatar renderer for profile surfaces (unlock panel, lock screen switch list).
// v0.43: profile photos plug in here (CONTRACT.md §4). Every caller goes through `renderProfileAvatar`, so the
// visibility rule, the cache and the initial fallback live in this file only.
//
//   - A photo renders as `<img class="profile-avatar__img" alt="">` inside the same `span.profile-avatar`; the initial
//     stays in the span as the fallback (hidden with `.has-photo`, shown again when the image fails to load).
//   - Size `s` uses the 64 px file, `m` and `l` the 256 px file.
//   - Cache: in-memory `Map` keyed by profile id + pixel size, holding the `avatar_version` it was fetched for. Never
//     localStorage, sessionStorage or IndexedDB. A changed `avatar_version` fetches again.
//   - Visibility (v1.md §2.3), enforced here on top of the sidecar: while locked or in a guest session only photos
//     whose "Show my photo on the lock screen" option is on render; the unlocked active profile always sees its own.
import { sidecarGetProfileAvatar, sidecarGetProfileAvatars, type ProfileAvatarFetchSize } from "./api";
import { escapeHtml, state } from "./state";

export type ProfileAvatarSize = "s" | "m" | "l";

export interface ProfileAvatarSource {
  id?: string | null;
  name?: string | null;
  /** v0.43: the sidecar says a photo exists and may be shown now. */
  has_avatar?: boolean;
  /** v0.43: cache key; changes with every new photo. */
  avatar_version?: string | null;
  /** v0.43: "Show my photo on the lock screen" (default on). */
  avatar_on_lock_screen?: boolean;
}

/** First visible character of the display name, upper-cased; "S" (Satz) when the name is empty. */
export function profileInitial(name: string | null | undefined): string {
  const trimmed = String(name ?? "").trim();
  if (!trimmed) return "S";
  const first = Array.from(trimmed)[0] ?? "S";
  return first.toUpperCase();
}

// ---------- Cache ----------

interface AvatarCacheEntry {
  version: string;
  dataUrl: string;
}

const avatarCache = new Map<string, AvatarCacheEntry>();
/** `${pid}|${px}|${version}` that failed to fetch or decode: never retried for that version. */
const avatarFailed = new Set<string>();
const avatarInflight = new Set<string>();
const pending = new Map<ProfileAvatarFetchSize, Map<string, string>>([
  [64, new Map()],
  [256, new Map()],
]);
let flushTimer: ReturnType<typeof setTimeout> | null = null;
let errorListenerBound = false;

const cacheKey = (pid: string, px: ProfileAvatarFetchSize) => `${pid}|${px}`;

export function avatarPixelsFor(size: ProfileAvatarSize): ProfileAvatarFetchSize {
  return size === "s" ? 64 : 256;
}

function isLockedOrGuestView(): boolean {
  const prof = state.knowledge?.profile;
  return Boolean(state.lock?.locked || state.lock?.guestSession || !prof?.unlocked || !prof?.active_profile);
}

function activeProfileId(): string {
  const prof = state.knowledge?.profile;
  return String(prof?.active_profile?.id ?? prof?.active_profile_id ?? "");
}

/** v1.md §2.3: may this profile's photo be drawn right now? */
export function profileAvatarVisible(profile: ProfileAvatarSource | null | undefined): boolean {
  if (!profile?.id || profile.has_avatar !== true) return false;
  if (!profile.avatar_version) return false;
  if (profile.avatar_on_lock_screen !== false) return true;
  // Option off: only the unlocked, non-guest owner sees it.
  return !isLockedOrGuestView() && activeProfileId() === profile.id;
}

/** Drops every cached size of a profile's photo. */
export function forgetProfileAvatar(profileId: string): void {
  for (const px of [64, 256] as const) avatarCache.delete(cacheKey(profileId, px));
}

/**
 * Called when the app locks: drop the photo of every profile whose lock-screen option is off, plus any profile the
 * current list reports without a visible photo. The next unlock fetches them again.
 */
export function pruneProfileAvatarCacheOnLock(
  profiles: ReadonlyArray<ProfileAvatarSource> | null | undefined
): void {
  const known = new Map<string, ProfileAvatarSource>();
  for (const p of profiles ?? []) if (p?.id) known.set(p.id, p);
  for (const key of Array.from(avatarCache.keys())) {
    const pid = key.split("|")[0] ?? "";
    const p = known.get(pid);
    if (!p || p.avatar_on_lock_screen === false || p.has_avatar === false) avatarCache.delete(key);
  }
}

/** Seeds the cache (for example from a `POST /profile/avatar` response, which carries the 256 px data URL). */
export function primeProfileAvatar(
  profileId: string,
  version: string,
  dataUrl: string,
  px: ProfileAvatarFetchSize = 256
): void {
  if (!profileId || !version || !dataUrl.startsWith("data:image/")) return;
  avatarCache.set(cacheKey(profileId, px), { version, dataUrl });
  avatarFailed.delete(`${profileId}|${px}|${version}`);
}

/** Test hook for probes and unit checks. */
export function profileAvatarCacheSnapshotForTest(): Array<{ key: string; version: string }> {
  return Array.from(avatarCache.entries()).map(([key, v]) => ({ key, version: v.version }));
}

export function resetProfileAvatarCacheForTest(): void {
  avatarCache.clear();
  avatarFailed.clear();
  avatarInflight.clear();
  for (const m of pending.values()) m.clear();
}

function cachedDataUrl(pid: string, px: ProfileAvatarFetchSize, version: string): string {
  const hit = avatarCache.get(cacheKey(pid, px));
  if (hit && hit.version === version) return hit.dataUrl;
  // A 256 px copy is a fine stand-in for the small size while the 64 px file loads (never the other way round).
  if (px === 64) {
    const big = avatarCache.get(cacheKey(pid, 256));
    if (big && big.version === version) return big.dataUrl;
  }
  return "";
}

function queueFetch(pid: string, px: ProfileAvatarFetchSize, version: string): void {
  const fk = `${pid}|${px}|${version}`;
  if (avatarFailed.has(fk) || avatarInflight.has(fk)) return;
  pending.get(px)?.set(pid, version);
  if (flushTimer !== null || typeof setTimeout !== "function") return;
  flushTimer = setTimeout(() => {
    flushTimer = null;
    void flushAvatarFetches();
  }, 0);
}

async function flushAvatarFetches(): Promise<void> {
  const jobs: Promise<void>[] = [];
  for (const px of [64, 256] as const) {
    const want = new Map(pending.get(px));
    pending.get(px)?.clear();
    if (want.size === 0) continue;
    for (const [pid, ver] of want) avatarInflight.add(`${pid}|${px}|${ver}`);
    const done = (pid: string, ver: string, got: { version: string; dataUrl: string } | null) => {
      avatarInflight.delete(`${pid}|${px}|${ver}`);
      if (got && got.version === ver) {
        avatarCache.set(cacheKey(pid, px), got);
        hydrateProfileAvatars(pid);
      } else {
        avatarFailed.add(`${pid}|${px}|${ver}`);
      }
    };
    if (px === 64 && want.size > 1) {
      // Lists (lock screen, switcher): every visible photo in one call.
      jobs.push(
        sidecarGetProfileAvatars(64).then((all) => {
          for (const [pid, ver] of want) {
            const hit = all?.[pid];
            done(pid, ver, hit ? { version: hit.avatar_version, dataUrl: hit.data_url } : null);
          }
        })
      );
    } else {
      for (const [pid, ver] of want) {
        jobs.push(
          sidecarGetProfileAvatar(pid, px).then((r) => {
            done(pid, ver, r?.has_avatar && r.data_url && r.avatar_version ? { version: r.avatar_version, dataUrl: r.data_url } : null);
          })
        );
      }
    }
  }
  await Promise.all(jobs);
}

/** Resolves once queued photo fetches have settled (probes and tests). */
export async function settleProfileAvatarFetchesForTest(): Promise<void> {
  if (flushTimer !== null) {
    clearTimeout(flushTimer);
    flushTimer = null;
  }
  await flushAvatarFetches();
}

function imgHtml(dataUrl: string): string {
  return `<img class="profile-avatar__img" src="${escapeHtml(dataUrl)}" alt="" draggable="false" decoding="async">`;
}

/** Puts freshly fetched photos into avatars already on screen (no re-render, no layout shift). */
export function hydrateProfileAvatars(profileId?: string): void {
  if (typeof document === "undefined") return;
  bindAvatarErrorFallback();
  document.querySelectorAll<HTMLElement>(".profile-avatar[data-avatar-version]").forEach((el) => {
    const pid = el.dataset.profileAvatar || "";
    if (!pid || (profileId && pid !== profileId)) return;
    if (el.querySelector(".profile-avatar__img")) return;
    const ver = el.dataset.avatarVersion || "";
    const px = (Number(el.dataset.avatarPx) === 64 ? 64 : 256) as ProfileAvatarFetchSize;
    const url = cachedDataUrl(pid, px, ver);
    if (!url) return;
    el.insertAdjacentHTML("beforeend", imgHtml(url));
    el.classList.add("has-photo");
  });
}

/** A photo that fails to decode falls back to the initial and is not fetched again for that version. */
function bindAvatarErrorFallback(): void {
  if (errorListenerBound || typeof document === "undefined") return;
  errorListenerBound = true;
  document.addEventListener(
    "error",
    (e) => {
      const img = e.target as HTMLElement | null;
      if (!img || img.tagName !== "IMG" || !img.classList.contains("profile-avatar__img")) return;
      const host = img.closest<HTMLElement>(".profile-avatar");
      const pid = host?.dataset.profileAvatar || "";
      const ver = host?.dataset.avatarVersion || "";
      const px = (Number(host?.dataset.avatarPx) === 64 ? 64 : 256) as ProfileAvatarFetchSize;
      if (pid && ver) {
        avatarFailed.add(`${pid}|${px}|${ver}`);
        const hit = avatarCache.get(cacheKey(pid, px));
        if (hit?.version === ver) avatarCache.delete(cacheKey(pid, px));
      }
      host?.classList.remove("has-photo");
      host?.classList.add("photo-failed");
      img.remove();
    },
    true
  );
}

/**
 * Avatar markup for a profile: the photo when one may be shown and is cached, else the initial on the accent-soft
 * disc (a missing photo is fetched in the background and swapped in place). Decorative (`aria-hidden`), because the
 * profile name is always rendered next to it.
 */
export function renderProfileAvatar(
  profile: ProfileAvatarSource | null,
  size: ProfileAvatarSize,
  opts: { fallbackName?: string; extraClass?: string; previewDataUrl?: string } = {}
): string {
  const name = profile?.name || opts.fallbackName || "";
  const pidRaw = profile?.id ? String(profile.id) : "";
  const pid = pidRaw ? ` data-profile-avatar="${escapeHtml(pidRaw)}"` : "";
  const extra = opts.extraClass ? ` ${opts.extraClass}` : "";
  const initial = escapeHtml(profileInitial(name));
  if (pidRaw && profile?.has_avatar === false) forgetProfileAvatar(pidRaw);
  // A photo picked for a profile that does not exist yet (creation form): local preview only, never cached.
  if (opts.previewDataUrl && opts.previewDataUrl.startsWith("data:image/")) {
    bindAvatarErrorFallback();
    return `<span class="profile-avatar profile-avatar--${size} has-photo${extra}" aria-hidden="true"${pid}>${initial}${imgHtml(opts.previewDataUrl)}</span>`;
  }
  if (!profileAvatarVisible(profile)) {
    return `<span class="profile-avatar profile-avatar--${size}${extra}" aria-hidden="true"${pid}>${initial}</span>`;
  }
  const version = String(profile?.avatar_version ?? "");
  const px = avatarPixelsFor(size);
  const meta = ` data-avatar-version="${escapeHtml(version)}" data-avatar-px="${px}"`;
  const url = cachedDataUrl(pidRaw, px, version);
  if (!avatarCache.has(cacheKey(pidRaw, px)) || avatarCache.get(cacheKey(pidRaw, px))?.version !== version) {
    queueFetch(pidRaw, px, version);
  }
  if (!url) {
    return `<span class="profile-avatar profile-avatar--${size}${extra}" aria-hidden="true"${pid}${meta}>${initial}</span>`;
  }
  bindAvatarErrorFallback();
  return `<span class="profile-avatar profile-avatar--${size} has-photo${extra}" aria-hidden="true"${pid}${meta}>${initial}${imgHtml(url)}</span>`;
}
