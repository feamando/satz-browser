import { IS_MAC, isAppLocked } from "./state";

export interface ShortcutHandlers {
  onOpenHome?: () => void;
  onNewConversation: () => void;
  onFilterConversations: () => void;
  onNewTab: () => void;
  /** v0.41: Mod+Shift+T reopens the most recently closed tab (falls back to a new tab when history is off). */
  onReopenClosedTab?: () => void;
  /** v0.41: Cmd+Y (macOS) / Ctrl+H (Windows) opens the History view. */
  onOpenHistory?: () => boolean;
  onCloseTab: () => void;
  onArchiveConversation?: () => void;
  onSelectTabByNumber: (num: number) => void;
  onFocusAddressBar: () => void;
  onFillLogin?: () => void;
  onToggleBrain?: () => void;
  onToggleAgentRail: () => void;
  onToggleCompare: () => void;
  onBookmarkCurrentPage: () => void;
  onFindInPage?: () => boolean;
  onFindStep?: (direction: "next" | "prev") => void;
  onToggleVoicePrompt?: () => void;
  onLockApp?: () => void;
  /** 0.7.11: Cmd+Option+N (macOS) / Ctrl+Alt+N (Windows) creates a new manual note. */
  onNewNote?: () => void;
  onEscape: () => void;
}

export function isModKey(e: KeyboardEvent | MouseEvent): boolean {
  return IS_MAC ? e.metaKey : e.ctrlKey;
}

/** True when left-click carries Cmd (macOS) or Ctrl without Alt (new-tab modifier). */
export function isNewTabModClick(e: MouseEvent): boolean {
  return (e.metaKey || e.ctrlKey) && !e.altKey;
}

/** Foreground activation on link click: false for background Cmd/Ctrl+Click, true on normal click or Shift+Cmd/Ctrl+Click. */
export function shouldActivateOnClick(e: MouseEvent): boolean {
  return !isNewTabModClick(e) || e.shiftKey;
}

export function bindKeyboardShortcuts(handlers: ShortcutHandlers): void {
  window.addEventListener("keydown", (e: KeyboardEvent) => {
    if (isAppLocked()) return;
    const mod = isModKey(e);
    const key = e.key.toLowerCase();

    if (e.key === "Escape") {
      handlers.onEscape();
      return;
    }

    // F3 / Shift+F3 step through find-in-page matches (Windows convention; harmless on macOS).
    if (e.key === "F3" && !mod && !e.altKey && handlers.onFindStep) {
      e.preventDefault();
      handlers.onFindStep(e.shiftKey ? "prev" : "next");
      return;
    }

    if (mod && e.altKey && !e.shiftKey && (key === "l" || e.code === "KeyL")) {
      e.preventDefault();
      e.stopPropagation();
      handlers.onLockApp?.();
      return;
    }

    // Option+N is a dead key on macOS (e.key is "Dead"), so match the physical key.
    if (mod && e.altKey && !e.shiftKey && e.code === "KeyN") {
      e.preventDefault();
      e.stopPropagation();
      handlers.onNewNote?.();
      return;
    }

    if (!mod || e.altKey) return;

    if (e.shiftKey && (e.code === "Space" || key === " ")) {
      e.preventDefault();
      e.stopPropagation();
      handlers.onToggleVoicePrompt?.();
      return;
    }

    if (e.shiftKey && key === "l") {
      e.preventDefault();
      handlers.onFillLogin?.();
      return;
    }

    // v0.41: Ctrl+H (Windows) / Cmd+Y (macOS) open History; Mod+Shift+H stays Home below.
    if (!e.shiftKey && ((IS_MAC && key === "y") || (!IS_MAC && key === "h")) && handlers.onOpenHistory) {
      if (handlers.onOpenHistory()) {
        e.preventDefault();
        e.stopPropagation();
      }
      return;
    }

    if (e.shiftKey && key === "h") {
      e.preventDefault();
      handlers.onOpenHome?.();
      return;
    }

    if (e.shiftKey && (key === "w" || e.code === "KeyW")) {
      e.preventDefault();
      e.stopPropagation();
      handlers.onArchiveConversation?.();
      return;
    }

    if (e.shiftKey && (key === "b" || e.code === "KeyB")) {
      e.preventDefault();
      e.stopPropagation();
      handlers.onToggleBrain?.();
      return;
    }

    // v0.24: Mod+F opens the Satz find bar on site tabs (embedded webviews have no find UI of their own).
    // Elsewhere (chat, mail, settings) the key is left to the OS / shell DOM.
    if (key === "f" && !e.shiftKey) {
      if (handlers.onFindInPage?.()) {
        e.preventDefault();
        e.stopPropagation();
      }
      return;
    }

    if (key === "g" && handlers.onFindStep) {
      e.preventDefault();
      handlers.onFindStep(e.shiftKey ? "prev" : "next");
      return;
    }

    if (key === "n") {
      e.preventDefault();
      handlers.onNewConversation();
      return;
    }

    if (key === "k" && !e.shiftKey) {
      const active = document.activeElement as HTMLElement | null;
      if (active?.closest(".nv2-editor")) {
        return;
      }
      e.preventDefault();
      handlers.onFilterConversations();
      return;
    }

    if (key === "t" && e.shiftKey && handlers.onReopenClosedTab) {
      e.preventDefault();
      e.stopPropagation();
      handlers.onReopenClosedTab();
      return;
    }

    if (key === "t") {
      e.preventDefault();
      handlers.onNewTab();
      return;
    }

    if (key === "w" || e.code === "KeyW") {
      e.preventDefault();
      e.stopPropagation();
      handlers.onCloseTab();
      return;
    }

    if (key === "l") {
      e.preventDefault();
      handlers.onFocusAddressBar();
      return;
    }

    if (key === "j") {
      e.preventDefault();
      handlers.onToggleAgentRail();
      return;
    }

    if (key === "m") {
      e.preventDefault();
      handlers.onToggleCompare();
      return;
    }

    if (key === "d") {
      e.preventDefault();
      handlers.onBookmarkCurrentPage();
      return;
    }

    if (!e.shiftKey && /^[1-9]$/.test(key)) {
      e.preventDefault();
      handlers.onSelectTabByNumber(Number(key));
    }
  }, true);
}
