"use client";

import { useEffect } from "react";

/** Cmd/Ctrl+K opens the search, "?" the list of shortcuts (not while typing). */
export function useShellShortcuts({
  onSearch,
  onShortcuts,
}: {
  onSearch: () => void;
  onShortcuts: () => void;
}): void {
  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if (event.defaultPrevented) return;
      const withModifier = event.metaKey || event.ctrlKey;
      if (withModifier && event.key.toLowerCase() === "k") {
        event.preventDefault();
        onSearch();
        return;
      }
      const target = event.target as HTMLElement;
      const isTyping =
        ["INPUT", "TEXTAREA"].includes(target.tagName) ||
        target.isContentEditable;
      if (withModifier || event.key !== "?" || isTyping) return;
      event.preventDefault();
      onShortcuts();
    }
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [onSearch, onShortcuts]);
}
