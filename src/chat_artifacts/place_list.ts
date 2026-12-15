import { t } from "../i18n";
import { escapeHtml, renderArtifactStateHeaderHtml, safeHttpUrl } from "./helpers";
import type { ArtifactRenderContext, ChatArtifact, PlaceListArtifactData } from "./types";

export function renderPlaceListArtifactHtml(
  art: ChatArtifact<PlaceListArtifactData>,
  _ctx: ArtifactRenderContext
): string {
  const d = art.data ?? ({ query: "", items: [] } as PlaceListArtifactData);
  const items = Array.isArray(d.items) ? d.items : [];
  const hasLoc = Boolean(d.has_given_location);

  const listHtml =
    items.length > 0
      ? `<div class="ca-place-list">${items
          .slice(0, 20)
          .map((it) => {
            const name = escapeHtml(it.name);
            const addrHtml = it.address ? `<div class="ca-place-addr">${escapeHtml(it.address)}</div>` : "";
            const distHtml =
              hasLoc && it.distance_text
                ? `<span class="badge soft">${escapeHtml(it.distance_text)}</span>`
                : "";
            const openHtml = it.open_now ? `<span class="badge good">${escapeHtml(it.open_now)}</span>` : "";
            const ratingHtml =
              typeof it.rating === "number"
                ? `<span class="badge soft">${escapeHtml(
                    t("places.rating_fmt", {
                      rating: it.rating.toFixed(1),
                      source: it.rating_source || t("places.source_default"),
                    })
                  )}</span>`
                : "";
            const mapsUrl = safeHttpUrl(it.maps_url);
            const srcUrl = safeHttpUrl(it.source_url);
            const mapsBtn = mapsUrl
              ? `<button type="button" class="btn btn--primary" data-ca-open-url="${escapeHtml(mapsUrl)}" data-ca-open-title="${name}">${escapeHtml(t("places.open_in_maps"))}</button>`
              : "";
            const siteBtn =
              srcUrl && srcUrl !== mapsUrl
                ? `<button type="button" class="btn btn--ghost btn--s" data-ca-open-url="${escapeHtml(srcUrl)}" data-ca-open-title="${name}">${escapeHtml(t("mail.open_tab"))}</button>`
                : "";

            return `
              <div class="card ca-place-item">
                <div class="ca-place-head">
                  <b class="ca-place-name">${name}</b>
                  <div class="ca-place-badges">${distHtml}${openHtml}${ratingHtml}</div>
                </div>
                ${addrHtml}
                <div class="ca-place-actions">${mapsBtn}${siteBtn}</div>
              </div>
            `;
          })
          .join("")}</div>`
      : `<div class="settings-card-note">${escapeHtml(t("places.empty_state"))}</div>`;

  return `
    <div class="card inset ca-card ca-places artifact" data-artifact-id="${escapeHtml(art.id)}" data-artifact-type="place_list">
      ${renderArtifactStateHeaderHtml(art)}
      ${listHtml}
    </div>
  `;
}
