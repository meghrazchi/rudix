"use client";

import { useCallback, useEffect, useState } from "react";

export type TopBarMenuKey = "notifications" | "help" | "profile";

/** One open menu at a time; closes on Escape and on an outside click. */
export function useTopBarMenus() {
  const [openMenu, setOpenMenu] = useState<TopBarMenuKey | null>(null);
  const close = useCallback(() => setOpenMenu(null), []);
  const toggle = useCallback(
    (menu: TopBarMenuKey) =>
      setOpenMenu((previous) => (previous === menu ? null : menu)),
    [],
  );

  useEffect(() => {
    if (!openMenu) return;
    const container = document.querySelector<HTMLElement>(
      `[data-menu="${openMenu}"]`,
    );
    container
      ?.querySelector<HTMLElement>("[data-menu-autofocus='true']")
      ?.focus();
    function onPointerDown(event: PointerEvent) {
      if (!container?.contains(event.target as Node)) close();
    }
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") close();
    }
    document.addEventListener("pointerdown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [close, openMenu]);

  return { openMenu, close, toggle };
}
