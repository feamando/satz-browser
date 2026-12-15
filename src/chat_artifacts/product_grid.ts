import { t, tCount } from "../i18n";
import {
  escapeHtml,
  renderArtifactStateHeaderHtml,
  renderNoReferrerImageHtml,
  safeHttpUrl,
} from "./helpers";
import type {
  ArtifactRenderContext,
  ChatArtifact,
  ProductGridArtifactData,
  ProductGridItem,
  ProductGridSourceStatus,
  ProductRefineFilterState,
} from "./types";

export function filterProductsInMemory(
  products: ProductGridItem[],
  filter?: ProductRefineFilterState
): ProductGridItem[] {
  if (!filter) return products;
  return products.filter((p) => {
    if (filter.color) {
      const col = String(p.color ?? "").toLowerCase();
      const tit = String(p.title ?? "").toLowerCase();
      if (!col.includes(filter.color.toLowerCase()) && !tit.includes(filter.color.toLowerCase())) {
        return false;
      }
    }
    if (filter.size) {
      const sz = String(p.size ?? "").toLowerCase();
      const tit = String(p.title ?? "").toLowerCase();
      if (!sz.includes(filter.size.toLowerCase()) && !tit.includes(filter.size.toLowerCase())) {
        return false;
      }
    }
    if (typeof filter.maxPrice === "number" && filter.maxPrice > 0) {
      // Invariant: missing price never excludes unless user filtered via interactive refine chip with price known
      if (typeof p.price_amount === "number" && p.price_amount > filter.maxPrice) {
        return false;
      }
    }
    return true;
  });
}

function renderSourceRowHtml(
  s: ProductGridSourceStatus,
  artId: string,
  msgId: string
): string {
  const status = String(s.status || "error");
  let pillCls = "badge soft";
  if (status === "captured") pillCls = "badge good";
  else if (status === "needs_user") pillCls = "badge warn";
  else if (status === "timeout" || status === "error") pillCls = "badge danger";

  const timeNote = s.captured_at ? ` · ${escapeHtml(s.captured_at)}` : "";
  const countNote = status === "captured" ? ` (${Number(s.product_count || 0)})` : "";
  const reasonNote =
    status !== "captured" && (s.reason || s.action_hint)
      ? `<span class="ca-shop-src-reason">${escapeHtml(s.reason || s.action_hint || "")}</span>`
      : "";

  let actionBtn = "";
  const safeUrl = safeHttpUrl(s.url);
  if (status === "needs_user") {
    if (s.tab_id) {
      actionBtn = `<button type="button" class="btn btn--ghost btn--s" data-ca-select-tab="${escapeHtml(s.tab_id)}">${escapeHtml(t("shop.open_tab_continue"))}</button>`;
    } else if (safeUrl) {
      actionBtn = `<button type="button" class="btn btn--ghost btn--s" data-ca-open-url="${escapeHtml(safeUrl)}" data-ca-open-title="${escapeHtml(s.domain)}">${escapeHtml(t("shop.open_tab_continue"))}</button>`;
    }
  } else if (safeUrl) {
    actionBtn = `<button type="button" class="btn btn--ghost btn--s" data-ca-open-url="${escapeHtml(safeUrl)}" data-ca-open-title="${escapeHtml(s.domain)}">${escapeHtml(t("mail.open_tab"))}</button>`;
  }

  const dismissBtn = `<button type="button" class="btn btn--ghost btn--s" data-ca-dismiss-domain="${escapeHtml(s.domain)}" data-ca-art-id="${escapeHtml(artId)}" data-ca-msg-id="${escapeHtml(msgId)}" title="${escapeHtml(t("shop.hide_source"))}">${escapeHtml(t("shop.hide_source"))}</button>`;

  return `
    <div class="ca-shop-src-row src-row">
      <span class="ca-shop-src-dom">${escapeHtml(s.domain)}</span>
      <span class="${pillCls}">${escapeHtml(status)}${escapeHtml(countNote)}</span>
      <span class="ca-shop-src-meta">${timeNote}</span>
      ${reasonNote}
      <div class="ca-shop-src-acts end">${actionBtn}${dismissBtn}</div>
    </div>
  `;
}

export function renderProductGridArtifactHtml(
  art: ChatArtifact<ProductGridArtifactData>,
  ctx: ArtifactRenderContext
): string {
  const d = art.data ?? ({ query: "", products: [], sources: [] } as ProductGridArtifactData);
  const allProducts = Array.isArray(d.products) ? d.products : [];
  const filtered = filterProductsInMemory(allProducts, ctx.filterState);
  const sources = Array.isArray(d.sources) ? d.sources : [];
  const facets = d.refine_facets ?? {};
  const colors = Array.isArray(facets.colors) ? facets.colors : [];
  const sizes = Array.isArray(facets.sizes) ? facets.sizes : [];

  const priceCaps: number[] = [];
  if (typeof facets.max_price === "number" && facets.max_price > 20) {
    const half = Math.round((facets.max_price * 0.5) / 5) * 5;
    const eighty = Math.round((facets.max_price * 0.8) / 5) * 5;
    if (half > 0) priceCaps.push(half);
    if (eighty > half) priceCaps.push(eighty);
  }
  const curBadge = Array.isArray(facets.currencies) && facets.currencies[0] ? facets.currencies[0] : "";

  const refineChipBase = "chip ";
  const refineActiveCls = " is-on";
  const refineChips: string[] = [];
  for (const col of colors.slice(0, 6)) {
    const active = ctx.filterState?.color === col;
    refineChips.push(
      `<button type="button" class="${refineChipBase}${active ? refineActiveCls :""}" data-ca-refine-art="${escapeHtml(art.id)}" data-ca-refine-msg="${escapeHtml(ctx.msgId)}" data-ca-refine-kind="color" data-ca-refine-val="${escapeHtml(col)}" aria-pressed="${active}">${escapeHtml(col)}</button>`
    );
  }
  for (const sz of sizes.slice(0, 5)) {
    const active = ctx.filterState?.size === sz;
    refineChips.push(
      `<button type="button" class="${refineChipBase}${active ? refineActiveCls :""}" data-ca-refine-art="${escapeHtml(art.id)}" data-ca-refine-msg="${escapeHtml(ctx.msgId)}" data-ca-refine-kind="size" data-ca-refine-val="${escapeHtml(sz)}" aria-pressed="${active}">${escapeHtml(t("shop.size_label", { size: sz }))}</button>`
    );
  }
  for (const cap of priceCaps.slice(0, 2)) {
    const active = ctx.filterState?.maxPrice === cap;
    const lbl = curBadge ? `<=${cap} ${curBadge}` : `<=${cap}`;
    refineChips.push(
      `<button type="button" class="${refineChipBase}${active ? refineActiveCls :""}" data-ca-refine-art="${escapeHtml(art.id)}" data-ca-refine-msg="${escapeHtml(ctx.msgId)}" data-ca-refine-kind="maxPrice" data-ca-refine-val="${cap}" aria-pressed="${active}">${escapeHtml(lbl)}</button>`
    );
  }

  const controlsHtml = `
    <div class="ca-shop-toolbar">
      ${refineChips.length > 0 ? `<div class="chips clarify-chips">${refineChips.join("")}</div>` : ""}
      <div class="ca-shop-bar-right end">
        ${d.cache_hit ? `<span class="badge soft">${escapeHtml(t("shop.cached_badge"))}</span>` : ""}
        <button type="button" class="btn btn--secondary btn--s" data-ca-search-again="${escapeHtml(d.query || art.title || "")}">${escapeHtml(t("shop.search_again"))}</button>
      </div>
    </div>
  `;

  const gridHtml =
    filtered.length > 0
      ? `<div class="ca-shop-grid grid-products">${filtered
          .slice(0, 36)
          .map((p) => {
            const pUrl = safeHttpUrl(p.product_url);
            const title = escapeHtml(p.title);
            const priceTxt = escapeHtml(p.price_text || t("shop.price_on_store"));
            const origHtml = p.original_price_text
              ? `<span class="ca-shop-orig">${escapeHtml(p.original_price_text)}</span>`
              : "";
            const alsoHtml =
              p.also_at_count && p.also_at_count > 0
                ? `<span class="badge soft">${escapeHtml(tCount("shop.also_at_n", p.also_at_count))}</span>`
                : "";
            const availHtml = p.availability
              ? `<span class="ca-shop-avail">${escapeHtml(p.availability)}</span>`
              : "";
            const domTxt = escapeHtml(p.domain || "");
            const tileTag = pUrl ? "button" : "div";
            const tileAttrs = pUrl
              ? `type="button" class="tile ca-shop-tile" data-ca-open-url="${escapeHtml(pUrl)}" data-ca-open-title="${title}"`
              : `class="tile ca-shop-tile"`;
            return `
              <${tileTag} ${tileAttrs}>
                <div class="tile-img">${renderNoReferrerImageHtml(p.image_url, p.title, "ca-shop-img")}</div>
                <div class="tile-body">
                  <div class="ca-shop-title" title="${title}">${title}</div>
                  <div class="ca-shop-price-row">
                    <span class="price">${priceTxt}</span>
                    ${origHtml}
                  </div>
                  <div class="ca-shop-meta-row">
                    ${domTxt ? `<span class="ca-shop-dom">${domTxt}</span>` : ""}
                    ${availHtml}
                    ${alsoHtml}
                  </div>
                </div>
              </${tileTag}>
            `;
          })
          .join("")}</div>`
      : art.state === "loading"
        ? `<div class="settings-card-note">${escapeHtml(t("chat.art_state_loading"))}</div>`
        : `<div class="ca-shop-empty">
            <div class="settings-card-note">${escapeHtml(t("shop.empty_state"))}</div>
            ${
              Array.isArray(d.empty_suggestions) && d.empty_suggestions.length > 0
                ? `<div class="chips clarify-chips">${d.empty_suggestions
                    .map((sug) => `<button type="button" class="chip" data-ca-search-again="${escapeHtml(sug)}">${escapeHtml(sug)}</button>`)
                    .join("")}</div>`
                : ""
            }
          </div>`;

  const sourcesHtml =
    sources.length > 0
      ? `<div class="ca-shop-sources">
          <div class="label">${escapeHtml(t("shop.sources_heading"))} <span class="ct">${sources.length}</span></div>
          ${sources.map((s) => renderSourceRowHtml(s, art.id, ctx.msgId)).join("")}
        </div>`
      : "";

  return `
    <div class="card inset ca-card ca-shop artifact" data-artifact-id="${escapeHtml(art.id)}" data-artifact-msg="${escapeHtml(ctx.msgId)}" data-artifact-type="product_grid">
      ${renderArtifactStateHeaderHtml(art)}
      ${controlsHtml}
      ${gridHtml}
      ${sourcesHtml}
    </div>
  `;
}
