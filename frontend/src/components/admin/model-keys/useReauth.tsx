"use client";

import { useCallback, useRef, useState, type ReactNode } from "react";

import { ReauthPasswordDialog } from "@/components/admin/model-keys/ReauthPasswordDialog";
import { isApiClientError } from "@/lib/api/errors";

export class ReauthCancelledError extends Error {
  constructor() {
    super("Re-authentication was cancelled");
    this.name = "ReauthCancelledError";
  }
}

export function isReauthCancelledError(error: unknown): boolean {
  return error instanceof ReauthCancelledError;
}

export function isReauthRequiredError(error: unknown): boolean {
  return (
    isApiClientError(error) &&
    error.status === 403 &&
    error.code === "reauth_required"
  );
}

export type UseReauth = {
  /**
   * Run `action`; on 403 reauth_required ask for the password once and retry
   * once with the single-use token (X-Rudix-Reauth).
   */
  runWithReauth: <T>(
    action: (token: string | null) => Promise<T>,
  ) => Promise<T>;
  reauthDialog: ReactNode;
};

export function useReauth(description?: string): UseReauth {
  const [open, setOpen] = useState(false);
  const resolverRef = useRef<((token: string | null) => void) | null>(null);

  const prompt = useCallback(
    () =>
      new Promise<string | null>((resolve) => {
        resolverRef.current = resolve;
        setOpen(true);
      }),
    [],
  );
  const finish = useCallback((token: string | null) => {
    setOpen(false);
    const resolve = resolverRef.current;
    resolverRef.current = null;
    resolve?.(token);
  }, []);

  const runWithReauth = useCallback(
    async <T,>(action: (token: string | null) => Promise<T>): Promise<T> => {
      try {
        return await action(null);
      } catch (error) {
        if (!isReauthRequiredError(error)) throw error;
        const token = await prompt();
        if (!token) throw new ReauthCancelledError();
        return action(token);
      }
    },
    [prompt],
  );

  return {
    runWithReauth,
    reauthDialog: open ? (
      <ReauthPasswordDialog onDone={finish} description={description} />
    ) : null,
  };
}
