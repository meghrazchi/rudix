"use client";

import { createContext, useContext, useLayoutEffect } from "react";

/** Lets a mounted PageHeader tell the shell that the page owns the <h1>. */
export const PageHeadingContext = createContext<
  ((owned: boolean) => void) | null
>(null);

export function usePageHeading(): void {
  const setOwned = useContext(PageHeadingContext);
  // Before the paint, so the page never shows two <h1> elements for a moment.
  useLayoutEffect(() => {
    if (!setOwned) return;
    setOwned(true);
    return () => setOwned(false);
  }, [setOwned]);
}
