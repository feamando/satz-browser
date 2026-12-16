import { escapeHtml, renderArtifactTextFallbackHtml } from "./helpers";
import { isNewTabModClick, shouldActivateOnClick } from "../keys";
import { renderAnswerSourcesArtifactHtml } from "./answer_sources";
import { renderClarifyCardArtifactHtml } from "./clarify_card";
import { renderComparisonTableArtifactHtml } from "./comparison_table";
import { renderPlaceListArtifactHtml } from "./place_list";
import { renderProductGridArtifactHtml } from "./product_grid";
import type {
  AnswerSourcesArtifactData,
  ArtifactRenderContext,
  ChatArtifact,
  ChatArtifactActions,
  ClarifyCardArtifactData,
  ComparisonTableArtifactData,
  PlaceListArtifactData,
  ProductGridArtifactData,
  ProductRefineFilterState,
} from "./types";

export type ArtifactRendererFn = (
  art: ChatArtifact<any>,
  ctx: ArtifactRenderContext
) => string;

const RENDERER_REGISTRY = new Map<string, ArtifactRendererFn>([
  ["clarify_card", (a, c) => renderClarifyCardArtifactHtml(a as ChatArtifact<ClarifyCardArtifactData>, c)],
  ["answer_sources", (a, c) => renderAnswerSourcesArtifactHtml(a as ChatArtifact<AnswerSourcesArtifactData>, c)],
  ["comparison_table", (a, c) => renderComparisonTableArtifactHtml(a as ChatArtifact<ComparisonTableArtifactData>, c)],
  ["product_grid", (a, c) => renderProductGridArtifactHtml(a as ChatArtifact<ProductGridArtifactData>, c)],
  ["place_list", (a, c) => renderPlaceListArtifactHtml(a as ChatArtifact<PlaceListArtifactData>, c)],
]);

const refineStateByArtifactKey = new Map<string, ProductRefineFilterState>();
const lastArtifactByKey = new Map<string, ChatArtifact<any>>();

export function getArtifactRenderer(type: string): ArtifactRendererFn | undefined {
  return RENDERER_REGISTRY.get(type);
}

export function renderSingleChatArtifact(
  art: ChatArtifact<any> | unknown,
  msgId: string
): string {
  if (!art || typeof art !== "object") {
    return renderArtifactTextFallbackHtml(art);
  }
  const typed = art as ChatArtifact<any>;
  const fn = RENDERER_REGISTRY.get(String(typed.type || ""));
  if (!fn || !typed.data || typeof typed.data !== "object") {
    return renderArtifactTextFallbackHtml(art);
  }
  const key = `${msgId}:${typed.id}`;
  lastArtifactByKey.set(key, typed);
  try {
    return fn(typed, {
      msgId,
      filterState: refineStateByArtifactKey.get(key),
    });
  } catch {
    return renderArtifactTextFallbackHtml(art);
  }
}

export function renderChatArtifactsHtml(
  msgId: string,
  artifacts?: ChatArtifact<any>[]
): string {
  if (!Array.isArray(artifacts) || artifacts.length === 0) return "";
  return `<div class="chat-section-block ca-stack" data-artifacts-msg="${escapeHtml(msgId)}">${artifacts
    .map((a) => renderSingleChatArtifact(a, msgId))
    .join("")}</div>`;
}

export function bindChatArtifactsEvents(
  container: HTMLElement,
  actions: ChatArtifactActions
): void {
  container.querySelectorAll("[data-ca-open-url]").forEach((btn) => {
    const readOpenTarget = () => {
      const el = btn as HTMLElement;
      return {
        url: el.getAttribute("data-ca-open-url") ?? "",
        title: el.getAttribute("data-ca-open-title") ?? "",
      };
    };
    btn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      const { url, title } = readOpenTarget();
      if (url && actions.onOpenUrlAsTab) {
        actions.onOpenUrlAsTab(url, title || url, shouldActivateOnClick(ev as MouseEvent));
      }
    });
    btn.addEventListener("mousedown", (ev) => {
      if ((ev as MouseEvent).button === 1) ev.preventDefault();
    });
    btn.addEventListener("auxclick", (ev) => {
      const me = ev as MouseEvent;
      if (me.button !== 1) return;
      me.preventDefault();
      me.stopPropagation();
      const { url, title } = readOpenTarget();
      if (url && actions.onOpenUrlAsTab) {
        actions.onOpenUrlAsTab(url, title || url, false);
      }
    });
  });

  container.querySelectorAll("[data-ca-select-tab]").forEach((btn) => {
    btn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      const tid = (btn as HTMLElement).getAttribute("data-ca-select-tab") ?? "";
      if (tid) actions.onSelectTab?.(tid);
    });
  });

  container.querySelectorAll("[data-ca-read-cite]").forEach((btn) => {
    btn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      const el = btn as HTMLElement;
      const me = ev as MouseEvent;
      // Avoid opening twice when the same element also carries [data-ca-open-url].
      if (isNewTabModClick(me) && el.hasAttribute("data-ca-open-url")) {
        return;
      }
      const idx = Number(el.getAttribute("data-ca-read-cite") ?? "0");
      const sid = el.getAttribute("data-ca-source-id") || null;
      if (!isNewTabModClick(me) && actions.onClickCitation && idx > 0) {
        actions.onClickCitation(idx, sid);
      } else {
        const url = el.getAttribute("data-ca-open-url") ?? "";
        const title = el.getAttribute("data-ca-open-title") ?? url;
        if (url && actions.onOpenUrlAsTab) {
          actions.onOpenUrlAsTab(url, title, shouldActivateOnClick(me));
        }
      }
    });
  });

  container.querySelectorAll("[data-ca-search-again]").forEach((btn) => {
    btn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      const q = (btn as HTMLElement).getAttribute("data-ca-search-again") ?? "";
      if (q) actions.onSearchAgainShopping?.(q);
    });
  });

  container.querySelectorAll("[data-ca-save-note]").forEach((btn) => {
    btn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      const el = btn as HTMLElement;
      const url = el.getAttribute("data-ca-open-url") ?? "";
      const title = el.getAttribute("data-ca-open-title") ?? "";
      const quote = el.getAttribute("data-ca-note-quote") ?? title;
      if (actions.onSaveSourceToNote) {
        actions.onSaveSourceToNote({ url, title, quote });
      }
    });
  });

  container.querySelectorAll("[data-ca-dismiss-domain]").forEach((btn) => {
    btn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      const el = btn as HTMLElement;
      const dom = el.getAttribute("data-ca-dismiss-domain") ?? "";
      const aid = el.getAttribute("data-ca-art-id") ?? "";
      const mid = el.getAttribute("data-ca-msg-id") ?? "";
      if (dom) actions.onDismissShopSource?.(mid, aid, dom);
    });
  });

  container.querySelectorAll("[data-ca-refine-art]").forEach((btn) => {
    btn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      const el = btn as HTMLElement;
      const aid = el.getAttribute("data-ca-refine-art") ?? "";
      const mid = el.getAttribute("data-ca-refine-msg") ?? "";
      const kind = el.getAttribute("data-ca-refine-kind") ?? "";
      const val = el.getAttribute("data-ca-refine-val") ?? "";
      const key = `${mid}:${aid}`;
      const art = lastArtifactByKey.get(key);
      if (!art) return;
      const prev = { ...(refineStateByArtifactKey.get(key) ?? {}) };
      if (kind === "color") {
        prev.color = prev.color === val ? undefined : val;
      } else if (kind === "size") {
        prev.size = prev.size === val ? undefined : val;
      } else if (kind === "maxPrice") {
        const n = Number(val);
        prev.maxPrice = prev.maxPrice === n ? null : Number.isFinite(n) ? n : null;
      }
      refineStateByArtifactKey.set(key, prev);
      const cardEl = el.closest(`[data-artifact-id="${aid}"]`);
      if (cardEl && cardEl.parentElement) {
        const wrapper = document.createElement("div");
        wrapper.innerHTML = renderSingleChatArtifact(art, mid);
        const nextCard = wrapper.firstElementChild;
        if (nextCard && nextCard instanceof HTMLElement) {
          cardEl.replaceWith(nextCard);
          bindChatArtifactsEvents(nextCard, actions);
        }
      }
    });
  });
}
