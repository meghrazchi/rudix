"use client";

import { createContext, useContext, useEffect } from "react";

/** Lets a mounted PageHeader tell the shell that the page owns the <h1>. */
export const PageHeadingContext = createContext<
  ((owned: boolean) => void) | null
>(null);

export function usePageHeading(): void {
  const setOwned = useContext(PageHeadingContext);
  useEffect(() => {
    if (!setOwned) return;
    setOwned(true);
    return () => setOwned(false);
  }, [setOwned]);
}
