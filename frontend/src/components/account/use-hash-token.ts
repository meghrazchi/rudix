"use client";

import { useEffect, useRef, useState } from "react";

import { readTokenFromHash } from "@/lib/api/auth-account";

export type HashTokenState =
  | { status: "reading" }
  | { status: "missing" }
  | { status: "found"; token: string };

/**
 * Read `#token=...` once after hydration, then drop the fragment from the
 * address bar and history (history.replaceState), so the token is not left in
 * the URL. Fragments are never sent to a server or in a Referer header.
 */
export function useHashToken(): HashTokenState {
  const [state, setState] = useState<HashTokenState>({ status: "reading" });
  // Development StrictMode runs the effect twice; the second run must not
  // read the fragment the first run already removed.
  const captured = useRef<string | null | undefined>(undefined);

  useEffect(() => {
    if (captured.current === undefined) {
      captured.current = readTokenFromHash(window.location.hash);
    }
    const token = captured.current;
    if (token && window.location.hash) {
      const { pathname, search } = window.location;
      window.history.replaceState(window.history.state, "", pathname + search);
    }
    setState(token ? { status: "found", token } : { status: "missing" });
  }, []);

  return state;
}
