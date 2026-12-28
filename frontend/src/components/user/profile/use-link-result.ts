"use client";

import { useEffect, useRef } from "react";

import type { LinkResult } from "@/lib/api/account-links";

function readResult(hash: string): LinkResult | null {
  const values = new URLSearchParams(hash.replace(/^#/, ""));
  const state = values.get("link_state");
  return state ? { state, code: values.get("link_code") } : null;
}

/**
 * Hands over, once, what a provider sent back after a sign-in, and drops it
 * from the address bar and the history. It arrives in the fragment, which
 * browsers send to no server.
 */
export function useLinkResult(onResult: (result: LinkResult) => void): void {
  // Development StrictMode runs the effect twice; the first run has already
  // removed the fragment, so the second finds nothing.
  const latest = useRef(onResult);
  useEffect(() => {
    const result = readResult(window.location.hash);
    if (!result) return;
    const { pathname, search } = window.location;
    window.history.replaceState(window.history.state, "", pathname + search);
    latest.current(result);
  }, []);
}
