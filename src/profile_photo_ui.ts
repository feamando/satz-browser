// v0.43 Profile pictures: picker, square crop dialog, Settings > Profiles photo card and the optional photo field in
// profile creation (`ob.profile.create` and the Settings create row that opens the second-profile sheet).
//
// Rules (CONTRACT.md §3-4):
//   - `<input type="file" accept="image/png,image/jpeg,image/webp">` in the main UI webview, read with FileReader;
//     10 MB checked on the client before posting (same copy as the sidecar `too_large`).
//   - The crop dialog only chooses a square (`crop: {x, y, size}` fractions); the sidecar does the real decode,
//     crop, resize and metadata strip. When the browser cannot preview a file (HEIC, SVG, damaged), it is posted
//     without a crop so the sidecar answers with its `reason`.
//   - A photo picked before a profile exists stays in module memory, is posted once right after `/profile/create`
//     succeeds, and a refusal never undoes the created profile. Pending photos are dropped on lock.
//   - Nothing here is written to localStorage, sessionStorage or IndexedDB, and nothing is sent to telemetry.
import {
  sidecarRemoveProfileAvatar,
  sidecarSetProfileAvatar,
  sidecarSetProfileAvatarLockScreen,
  type ProfileAvatarCrop,
  type ProfileAvatarWriteResult,
} from "./api";
import { t } from "./i18n";
import type { UiKey } from "./i18n/catalog";
import { primeProfileAvatar, renderProfileAvatar } from "./profile_avatar";
import { escapeHtml, state } from "./state";
import type { ProfileStatusSummary, UserProfileItem } from "./types";

export const PROFILE_PHOTO_MAX_BYTES = 10 * 1024 * 1024;
export const PROFILE_PHOTO_ACCEPT = "image/png,image/jpeg,image/webp";

const KNOWN_REASONS = new Set([
  "empty",
  "too_large",
  "unsupported_format",
  "heic_unsupported",
  "svg_unsupported",
  "animated_unsupported",
  "too_many_pixels",
  "too_small",
  "decode_failed",
  "invalid_crop",
  "locked",
  "guest",
]);

/** Friendly, localized text for a sidecar `reason` (unknown reasons read as the generic error). */
export function profilePhotoErrorText(reason: string | null | undefined): string {
  const r = String(reason || "").trim();
  if (KNOWN_REASONS.has(r)) return t(`profile.avatar.error_${r}` as UiKey);
  return t("profile.avatar.error_generic");
}

// ---------- Host hooks (registered by main) ----------

export interface ProfilePhotoHost {
  /** The profile list changed (photo set, removed or option toggled): re-render rail, Settings and switchers. */
  onProfilesChanged: () => void;
  /** A short notice for the person (used when a photo picked during creation is refused). */
  onNotice?: (text: string, tone?: "danger") => void;
}

let host: ProfilePhotoHost | null = null;

export function registerProfilePhotoHost(next: ProfilePhotoHost): void {
  host = next;
}

function applyProfiles(summary: ProfileStatusSummary | undefined): void {
  if (!summary) return;
  const prev = state.knowledge.profile;
  state.knowledge = {
    ...state.knowledge,
    profile: {
      ...(prev ?? {}),
      ...summary,
      // Keep lock metadata the POST response does not carry.
      lock_reason: prev?.lock_reason ?? summary.lock_reason ?? null,
      locked_at: prev?.locked_at ?? summary.locked_at ?? null,
    },
  };
}

function applyWriteResult(res: ProfileAvatarWriteResult): void {
  if (res.ok && res.profile_id && res.avatar_version && res.data_url) {
    primeProfileAvatar(res.profile_id, res.avatar_version, res.data_url, 256);
  }
  applyProfiles(res.profile);
}

// ---------- Reading and cropping a picked file ----------

export type PickedPhoto =
  | { ok: true; dataUrl: string; crop: ProfileAvatarCrop | null; previewUrl: string }
  | { ok: false; reason: string }
  | null;

function readFileAsDataUrl(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(typeof reader.result === "string" ? reader.result : "");
    reader.onerror = () => reject(reader.error ?? new Error("read failed"));
    reader.readAsDataURL(file);
  });
}

function loadImage(src: string): Promise<HTMLImageElement | null> {
  return new Promise((resolve) => {
    const img = new Image();
    img.decoding = "async";
    img.onload = () => resolve(img.naturalWidth > 0 && img.naturalHeight > 0 ? img : null);
    img.onerror = () => resolve(null);
    img.src = src;
  });
}

/** Fractions for the sidecar; floored so `x + size * short / w` never exceeds 1 by rounding. */
export function computeCropFractions(
  natural: { w: number; h: number },
  viewport: number,
  zoom: number,
  offset: { x: number; y: number }
): ProfileAvatarCrop {
  const short = Math.min(natural.w, natural.h);
  const scale = (viewport / short) * zoom;
  const floor4 = (v: number) => Math.max(0, Math.floor(v * 10000) / 10000);
  const size = Math.min(1, floor4(1 / zoom));
  const sidePx = size * short;
  const x = Math.min(floor4(-offset.x / scale / natural.w), floor4((natural.w - sidePx) / natural.w));
  const y = Math.min(floor4(-offset.y / scale / natural.h), floor4((natural.h - sidePx) / natural.h));
  return { x, y, size };
}

/** Client preview of the chosen square (the sidecar still re-crops and re-encodes the original). */
function previewFromCrop(img: HTMLImageElement, crop: ProfileAvatarCrop): string {
  try {
    const short = Math.min(img.naturalWidth, img.naturalHeight);
    const side = crop.size * short;
    const canvas = document.createElement("canvas");
    canvas.width = 128;
    canvas.height = 128;
    const ctx = canvas.getContext("2d");
    if (!ctx) return "";
    ctx.drawImage(img, crop.x * img.naturalWidth, crop.y * img.naturalHeight, side, side, 0, 0, 128, 128);
    return canvas.toDataURL("image/png");
  } catch {
    return "";
  }
}

const CROP_LAYER_ID = "profile-photo-crop-layer";
let activeCropClose: (() => void) | null = null;

/** Escape from the global shortcut handler: cancels an open crop dialog. Returns true when one was open. */
export function cancelProfilePhotoCropDialog(): boolean {
  if (!activeCropClose) return false;
  activeCropClose();
  return true;
}
const CROP_VIEWPORT = 240;

/** Square crop dialog: drag (or arrow keys) to position, slider to zoom. Resolves null on cancel. */
export function openProfilePhotoCropDialog(img: HTMLImageElement): Promise<ProfileAvatarCrop | null> {
  document.getElementById(CROP_LAYER_ID)?.remove();
  const returnFocus = document.activeElement as HTMLElement | null;
  const natural = { w: img.naturalWidth, h: img.naturalHeight };
  const short = Math.min(natural.w, natural.h);
  const V = CROP_VIEWPORT;
  let zoom = 1;
  let off = { x: 0, y: 0 };
  const dims = () => {
    const s = (V / short) * zoom;
    return { W: natural.w * s, H: natural.h * s };
  };
  const clamp = () => {
    const { W, H } = dims();
    off = { x: Math.min(0, Math.max(V - W, off.x)), y: Math.min(0, Math.max(V - H, off.y)) };
  };
  // Start centred.
  {
    const { W, H } = dims();
    off = { x: (V - W) / 2, y: (V - H) / 2 };
  }

  const layer = document.createElement("div");
  layer.id = CROP_LAYER_ID;
  layer.className = "modal-backdrop avatar-crop-layer";
  layer.innerHTML = `
    <div class="card avatar-crop-dialog" role="dialog" aria-modal="true" aria-labelledby="avatar-crop-title" aria-describedby="avatar-crop-hint">
      <div class="card-h"><b id="avatar-crop-title">${escapeHtml(t("profile.avatar.crop_title"))}</b></div>
      <div class="avatar-crop-stage" id="avatar-crop-stage" tabindex="0" role="group" aria-label="${escapeHtml(t("profile.avatar.crop_area"))}" aria-describedby="avatar-crop-hint" dir="ltr">
        <img class="avatar-crop-img" id="avatar-crop-img" src="${escapeHtml(img.src)}" alt="" draggable="false">
        <span class="avatar-crop-mask" aria-hidden="true"></span>
      </div>
      <p class="muted avatar-crop-hint" id="avatar-crop-hint">${escapeHtml(t("profile.avatar.crop_hint"))}</p>
      <div class="avatar-crop-zoom">
        <label for="avatar-crop-zoom-input">${escapeHtml(t("profile.avatar.crop_zoom"))}</label>
        <input id="avatar-crop-zoom-input" class="avatar-crop-range" type="range" min="1" max="4" step="0.01" value="1" />
      </div>
      <div class="form-row avatar-crop-acts">
        <button id="avatar-crop-cancel-btn" type="button" class="btn btn--ghost">${escapeHtml(t("common.cancel"))}</button>
        <button id="avatar-crop-apply-btn" type="button" class="btn btn--primary">${escapeHtml(t("profile.avatar.crop_apply"))}</button>
      </div>
    </div>`;
  document.body.appendChild(layer);
  const stage = layer.querySelector("#avatar-crop-stage") as HTMLElement;
  const pic = layer.querySelector("#avatar-crop-img") as HTMLImageElement;
  const range = layer.querySelector("#avatar-crop-zoom-input") as HTMLInputElement;
  const paint = () => {
    const { W, H } = dims();
    pic.style.width = `${W}px`;
    pic.style.height = `${H}px`;
    pic.style.transform = `translate(${off.x}px, ${off.y}px)`;
    range.setAttribute("aria-valuetext", `${Math.round(zoom * 100)}%`);
  };
  paint();

  return new Promise((resolve) => {
    let done = false;
    const close = (result: ProfileAvatarCrop | null) => {
      if (done) return;
      done = true;
      activeCropClose = null;
      document.removeEventListener("keydown", onKey, true);
      layer.remove();
      if (returnFocus && document.contains(returnFocus)) returnFocus.focus();
      resolve(result);
    };
    const focusables = () =>
      Array.from(layer.querySelectorAll<HTMLElement>("#avatar-crop-stage, input, button")).filter((el) => !(el as HTMLButtonElement).disabled);
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        close(null);
        return;
      }
      if (e.key === "Tab") {
        const els = focusables();
        if (els.length === 0) return;
        const first = els[0]!;
        const last = els[els.length - 1]!;
        if (e.shiftKey && document.activeElement === first) {
          e.preventDefault();
          last.focus();
        } else if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault();
          first.focus();
        } else if (!layer.contains(document.activeElement)) {
          e.preventDefault();
          first.focus();
        }
      }
    };
    document.addEventListener("keydown", onKey, true);
    activeCropClose = () => close(null);
    layer.addEventListener("click", (e) => {
      if (e.target === layer) close(null);
    });
    layer.querySelector("#avatar-crop-cancel-btn")?.addEventListener("click", () => close(null));
    layer.querySelector("#avatar-crop-apply-btn")?.addEventListener("click", () =>
      close(computeCropFractions(natural, V, zoom, off))
    );
    range.addEventListener("input", () => {
      const next = Math.max(1, Math.min(4, Number(range.value) || 1));
      // Zoom around the centre of the viewport.
      const cx = (V / 2 - off.x) / zoom;
      const cy = (V / 2 - off.y) / zoom;
      zoom = next;
      off = { x: V / 2 - cx * zoom, y: V / 2 - cy * zoom };
      clamp();
      paint();
    });
    let drag: { id: number; x: number; y: number; ox: number; oy: number } | null = null;
    stage.addEventListener("pointerdown", (e) => {
      drag = { id: e.pointerId, x: e.clientX, y: e.clientY, ox: off.x, oy: off.y };
      stage.setPointerCapture?.(e.pointerId);
      stage.classList.add("is-dragging");
    });
    stage.addEventListener("pointermove", (e) => {
      if (!drag || drag.id !== e.pointerId) return;
      off = { x: drag.ox + (e.clientX - drag.x), y: drag.oy + (e.clientY - drag.y) };
      clamp();
      paint();
    });
    const endDrag = () => {
      drag = null;
      stage.classList.remove("is-dragging");
    };
    stage.addEventListener("pointerup", endDrag);
    stage.addEventListener("pointercancel", endDrag);
    stage.addEventListener("keydown", (e) => {
      const step = e.shiftKey ? 24 : 6;
      const moves: Record<string, [number, number]> = {
        ArrowLeft: [step, 0],
        ArrowRight: [-step, 0],
        ArrowUp: [0, step],
        ArrowDown: [0, -step],
      };
      const mv = moves[e.key];
      if (!mv) return;
      e.preventDefault();
      off = { x: off.x + mv[0], y: off.y + mv[1] };
      clamp();
      paint();
    });
    (layer.querySelector("#avatar-crop-apply-btn") as HTMLElement | null)?.focus();
  });
}

/** Reads a picked file, offers the crop dialog when the browser can preview it, and returns what to post. */
export async function preparePickedPhoto(file: File | null | undefined, opts: { crop?: boolean } = {}): Promise<PickedPhoto> {
  if (!file) return null;
  if (file.size <= 0) return { ok: false, reason: "empty" };
  if (file.size > PROFILE_PHOTO_MAX_BYTES) return { ok: false, reason: "too_large" };
  let dataUrl = "";
  try {
    dataUrl = await readFileAsDataUrl(file);
  } catch {
    return { ok: false, reason: "decode_failed" };
  }
  if (!dataUrl.startsWith("data:")) return { ok: false, reason: "decode_failed" };
  const img = await loadImage(dataUrl);
  if (!img) {
    // Cannot preview here (HEIC, SVG, damaged): let the sidecar decide and explain.
    return { ok: true, dataUrl, crop: null, previewUrl: "" };
  }
  let crop: ProfileAvatarCrop | null = null;
  if (opts.crop !== false && Math.min(img.naturalWidth, img.naturalHeight) >= 32) {
    crop = await openProfilePhotoCropDialog(img);
    if (!crop) return null; // cancelled
  }
  const previewUrl = crop ? previewFromCrop(img, crop) : "";
  return { ok: true, dataUrl, crop, previewUrl };
}

// ---------- Settings > Profiles photo card ----------

const photoUi = {
  busy: false,
  error: "",
  status: "",
  confirmRemove: false,
  focusRequested: false,
};

/** Rail menu entry: the next Settings render scrolls to and focuses the photo control. */
export function requestProfilePhotoFocus(): void {
  photoUi.focusRequested = true;
  state.settingsScrollTarget = "kb-profile-photo";
}

function activeProfileItem(): UserProfileItem | null {
  const prof = state.knowledge.profile;
  if (!prof?.unlocked || !prof.active_profile) return null;
  return prof.profiles.find((p) => p.id === prof.active_profile?.id) ?? prof.active_profile;
}

export function canEditProfilePhoto(): boolean {
  return Boolean(activeProfileItem()) && !state.lock.locked && !state.lock.guestSession;
}

export function renderProfilePhotoSettingsHtml(): string {
  const active = activeProfileItem();
  if (!active || !canEditProfilePhoto()) return "";
  const has = Boolean(active.has_avatar);
  const busy = photoUi.busy || Boolean(state.profileUnlocking);
  const dis = busy ? "disabled" : "";
  const showOnLock = active.avatar_on_lock_screen !== false;
  return `
    <div id="kb-profile-photo" class="card inset profile-photo-card" aria-busy="${photoUi.busy ? "true" : "false"}">
      <div class="card-h"><b id="kb-photo-head">${escapeHtml(t("profile.avatar.photo_head"))}</b></div>
      <div class="profile-photo-row">
        <span class="profile-photo-preview ${photoUi.busy ? "is-busy" : ""}">
          ${renderProfileAvatar(active, "l")}
          ${photoUi.busy ? `<span class="profile-photo-spinner"><span class="satz-spinner" aria-hidden="true"></span></span>` : ""}
        </span>
        <div class="profile-photo-body">
          <div class="profile-photo-acts">
            <button id="kb-photo-change-btn" type="button" class="btn" aria-describedby="kb-photo-formats" ${dis}>${escapeHtml(has ? t("profile.avatar.change_photo") : t("profile.avatar.add_photo"))}</button>
            ${has ? `<button id="kb-photo-remove-btn" type="button" class="btn btn--ghost" aria-expanded="${photoUi.confirmRemove ? "true" : "false"}" ${dis}>${escapeHtml(t("profile.avatar.remove_photo"))}</button>` : ""}
          </div>
          <div class="muted" id="kb-photo-formats">${escapeHtml(t("profile.avatar.formats_hint"))}</div>
          ${
            photoUi.confirmRemove && has
              ? `<div class="profile-photo-confirm" role="group" aria-labelledby="kb-photo-confirm-text">
                  <span id="kb-photo-confirm-text">${escapeHtml(t("profile.avatar.remove_confirm"))}</span>
                  <button id="kb-photo-remove-cancel-btn" type="button" class="btn btn--ghost btn--s" ${dis}>${escapeHtml(t("common.cancel"))}</button>
                  <button id="kb-photo-remove-confirm-btn" type="button" class="btn btn--danger btn--s" ${dis}>${escapeHtml(t("profile.avatar.remove_photo"))}</button>
                </div>`
              : ""
          }
          <div class="profile-photo-status" id="kb-photo-status" role="status" aria-live="polite">${escapeHtml(photoUi.busy ? t("profile.avatar.saving") : photoUi.status)}</div>
          ${photoUi.error ? `<div class="banner danger profile-photo-error" id="kb-photo-error" role="alert">${escapeHtml(photoUi.error)}</div>` : ""}
        </div>
      </div>
      <label class="profile-photo-switch">
        <input id="kb-photo-lock-toggle" class="switch" type="checkbox" role="switch" aria-describedby="kb-photo-lock-hint" ${showOnLock ? "checked" : ""} ${dis} />
        <span class="profile-photo-switch-text">
          <span>${escapeHtml(t("profile.avatar.show_on_lock"))}</span>
          <span class="muted" id="kb-photo-lock-hint">${escapeHtml(t("profile.avatar.show_on_lock_hint"))}</span>
        </span>
      </label>
      <input id="kb-photo-file" type="file" accept="${PROFILE_PHOTO_ACCEPT}" hidden />
    </div>`;
}

function remountPhotoCard(container: ParentNode, focusId?: string): void {
  const el = container.querySelector("#kb-profile-photo") as HTMLElement | null;
  if (!el) return;
  el.outerHTML = renderProfilePhotoSettingsHtml();
  bindProfilePhotoSettings(container);
  if (focusId) (container.querySelector(`#${focusId}`) as HTMLElement | null)?.focus();
}

async function runPhotoWrite(
  container: ParentNode,
  job: () => Promise<ProfileAvatarWriteResult>,
  okStatus: string,
  focusId: string
): Promise<void> {
  photoUi.busy = true;
  photoUi.error = "";
  photoUi.status = "";
  remountPhotoCard(container);
  const res = await job();
  photoUi.busy = false;
  photoUi.confirmRemove = false;
  if (res.ok) {
    applyWriteResult(res);
    photoUi.status = okStatus;
    host?.onProfilesChanged();
  } else {
    photoUi.error = profilePhotoErrorText(res.reason);
  }
  // `onProfilesChanged` usually re-renders Settings; remount covers the case where it did not.
  remountPhotoCard(document, focusId);
}

export function bindProfilePhotoSettings(container: ParentNode): void {
  const card = container.querySelector("#kb-profile-photo") as HTMLElement | null;
  if (!card) return;
  const fileInput = card.querySelector("#kb-photo-file") as HTMLInputElement | null;
  card.querySelector("#kb-photo-change-btn")?.addEventListener("click", () => {
    if (photoUi.busy) return;
    photoUi.error = "";
    fileInput?.click();
  });
  fileInput?.addEventListener("change", async () => {
    const file = fileInput.files?.[0];
    fileInput.value = "";
    const picked = await preparePickedPhoto(file);
    if (!picked) return;
    if (!picked.ok) {
      photoUi.error = profilePhotoErrorText(picked.reason);
      photoUi.status = "";
      remountPhotoCard(document, "kb-photo-change-btn");
      return;
    }
    await runPhotoWrite(
      document,
      () => sidecarSetProfileAvatar(picked.dataUrl, { crop: picked.crop }),
      t("profile.avatar.saved"),
      "kb-photo-change-btn"
    );
  });
  card.querySelector("#kb-photo-remove-btn")?.addEventListener("click", () => {
    photoUi.confirmRemove = !photoUi.confirmRemove;
    photoUi.error = "";
    remountPhotoCard(document, photoUi.confirmRemove ? "kb-photo-remove-cancel-btn" : "kb-photo-remove-btn");
  });
  card.querySelector("#kb-photo-remove-cancel-btn")?.addEventListener("click", () => {
    photoUi.confirmRemove = false;
    remountPhotoCard(document, "kb-photo-remove-btn");
  });
  card.querySelector("#kb-photo-remove-confirm-btn")?.addEventListener("click", () => {
    void runPhotoWrite(document, () => sidecarRemoveProfileAvatar(), t("profile.avatar.removed"), "kb-photo-change-btn");
  });
  const toggle = card.querySelector("#kb-photo-lock-toggle") as HTMLInputElement | null;
  toggle?.addEventListener("change", () => {
    const show = toggle.checked;
    void runPhotoWrite(document, () => sidecarSetProfileAvatarLockScreen(show), "", "kb-photo-lock-toggle");
  });
  if (photoUi.focusRequested) {
    photoUi.focusRequested = false;
    (card.querySelector("#kb-photo-change-btn") as HTMLElement | null)?.focus({ preventScroll: true });
  }
}

/** Test hook. */
export function resetProfilePhotoUiForTest(): void {
  photoUi.busy = false;
  photoUi.error = "";
  photoUi.status = "";
  photoUi.confirmRemove = false;
  photoUi.focusRequested = false;
  createPhotos.clear();
  armedCreatePrefix = "";
}

// ---------- Optional photo while creating a profile ----------

interface PendingCreatePhoto {
  dataUrl: string;
  crop: ProfileAvatarCrop | null;
  previewUrl: string;
  showOnLock: boolean;
}

const createPhotos = new Map<string, PendingCreatePhoto>();
const createPhotoErrors = new Map<string, string>();
let armedCreatePrefix = "";

/** Lock: drop every picked-but-unsent photo and the Settings card's transient status. */
export function clearPendingCreatePhotos(): void {
  createPhotos.clear();
  createPhotoErrors.clear();
  armedCreatePrefix = "";
  photoUi.error = "";
  photoUi.status = "";
  photoUi.confirmRemove = false;
}

export function hasPendingCreatePhoto(prefix: string): boolean {
  return createPhotos.has(prefix);
}

/** "Photo (optional)" field under the profile name. `prefix` is `onboard-create` or `kb-create`. */
export function renderCreatePhotoFieldHtml(prefix: string, opts: { nameDraft?: string; disabled?: boolean } = {}): string {
  const p = escapeHtml(prefix);
  const pending = createPhotos.get(prefix) ?? null;
  const err = createPhotoErrors.get(prefix) ?? "";
  const dis = opts.disabled ? "disabled" : "";
  const preview = renderProfileAvatar(null, "m", {
    fallbackName: opts.nameDraft || "",
    previewDataUrl: pending?.previewUrl || "",
  });
  return `
    <div class="ob-field profile-photo-field" id="${p}-photo-field" data-create-photo="${p}">
      <span class="ob-field-label" id="${p}-photo-label">${escapeHtml(t("onboard.profile.photo_label"))}</span>
      <div class="profile-photo-pick">
        <span class="profile-photo-preview">${preview}</span>
        <button id="${p}-photo-add-btn" type="button" class="btn btn--secondary btn--s" aria-describedby="${p}-photo-label ${p}-photo-hint" ${dis}>${escapeHtml(pending ? t("onboard.profile.photo_change") : t("onboard.profile.photo_add"))}</button>
        ${pending ? `<button id="${p}-photo-remove-btn" type="button" class="btn btn--ghost btn--s" ${dis}>${escapeHtml(t("onboard.profile.photo_remove"))}</button>` : ""}
        <input id="${p}-photo-file" type="file" accept="${PROFILE_PHOTO_ACCEPT}" hidden />
      </div>
      ${err ? `<div class="banner danger profile-photo-error" id="${p}-photo-error" role="alert">${escapeHtml(err)}</div>` : ""}
      ${
        pending
          ? `<label class="profile-photo-switch">
              <input id="${p}-photo-lock-toggle" class="switch" type="checkbox" role="switch" aria-describedby="${p}-photo-hint" ${pending.showOnLock ? "checked" : ""} ${dis} />
              <span class="profile-photo-switch-text">
                <span>${escapeHtml(t("profile.avatar.show_on_lock"))}</span>
                <span class="muted" id="${p}-photo-hint">${escapeHtml(t("profile.avatar.show_on_lock_hint"))}</span>
              </span>
            </label>`
          : `<p class="ob-hint" id="${p}-photo-hint">${escapeHtml(t("profile.avatar.formats_hint"))}</p>`
      }
    </div>`;
}

/**
 * Binds the field. Changes repaint only this field (the PIN inputs around it keep their values); `nameInputId`
 * gives the preview initial.
 */
export function bindCreatePhotoField(root: ParentNode, prefix: string, opts: { nameInputId?: string } = {}): void {
  const field = root.querySelector(`#${prefix}-photo-field`) as HTMLElement | null;
  if (!field) return;
  const fileInput = field.querySelector(`#${prefix}-photo-file`) as HTMLInputElement | null;
  const refocus = (id: string) => {
    const live = document.getElementById(`${prefix}-photo-field`);
    if (live) {
      const nameDraft = opts.nameInputId
        ? ((document.getElementById(opts.nameInputId) as HTMLInputElement | null)?.value ?? "")
        : "";
      live.outerHTML = renderCreatePhotoFieldHtml(prefix, { nameDraft });
      bindCreatePhotoField(document, prefix, opts);
    }
    (document.getElementById(id) as HTMLElement | null)?.focus();
  };
  field.querySelector(`#${prefix}-photo-add-btn`)?.addEventListener("click", () => fileInput?.click());
  fileInput?.addEventListener("change", async () => {
    const file = fileInput.files?.[0];
    fileInput.value = "";
    const picked = await preparePickedPhoto(file);
    if (!picked) return;
    if (!picked.ok) {
      createPhotoErrors.set(prefix, profilePhotoErrorText(picked.reason));
      refocus(`${prefix}-photo-add-btn`);
      return;
    }
    createPhotoErrors.delete(prefix);
    const prev = createPhotos.get(prefix);
    createPhotos.set(prefix, {
      dataUrl: picked.dataUrl,
      crop: picked.crop,
      previewUrl: picked.previewUrl,
      showOnLock: prev?.showOnLock ?? true,
    });
    refocus(`${prefix}-photo-add-btn`);
  });
  field.querySelector(`#${prefix}-photo-remove-btn`)?.addEventListener("click", () => {
    createPhotos.delete(prefix);
    createPhotoErrors.delete(prefix);
    refocus(`${prefix}-photo-add-btn`);
  });
  const toggle = field.querySelector(`#${prefix}-photo-lock-toggle`) as HTMLInputElement | null;
  toggle?.addEventListener("change", () => {
    const cur = createPhotos.get(prefix);
    if (cur) cur.showOnLock = toggle.checked;
  });
}

/** The create form with this prefix is submitting: its photo (if any) is the one posted after `/profile/create`. */
export function armCreatePhoto(prefix: string): void {
  armedCreatePrefix = prefix;
}

/** A create attempt failed: keep the picked photo for the next try, but do not post it for another surface. */
export function disarmCreatePhoto(): void {
  armedCreatePrefix = "";
}

export function hasArmedCreatePhoto(): boolean {
  return Boolean(armedCreatePrefix && createPhotos.has(armedCreatePrefix));
}

/**
 * After `/profile/create` succeeded (the new profile is unlocked): post the armed photo once. A refusal keeps the
 * profile, shows the reason in Settings > Profiles and as a notice, and lets the person continue.
 */
export async function postPendingCreatePhoto(): Promise<ProfileAvatarWriteResult | null> {
  const prefix = armedCreatePrefix;
  armedCreatePrefix = "";
  const pending = prefix ? createPhotos.get(prefix) : undefined;
  createPhotos.clear();
  createPhotoErrors.clear();
  if (!pending) return null;
  const res = await sidecarSetProfileAvatar(pending.dataUrl, { crop: pending.crop, showOnLockScreen: pending.showOnLock });
  if (res.ok) {
    applyWriteResult(res);
    photoUi.error = "";
    photoUi.status = "";
  } else {
    const msg = profilePhotoErrorText(res.reason);
    photoUi.error = msg;
    host?.onNotice?.(t("profile.avatar.error_after_create", { reason: msg }), "danger");
  }
  return res;
}
