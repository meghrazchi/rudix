"use client";

import {
  Suspense,
  lazy,
  useCallback,
  useEffect,
  useRef,
  useState,
} from "react";

import { withStepUpRetry, type StepUpPrompt } from "@/lib/auth/step-up";

// The dialog (and its strings) loads only when a guarded action asks for it.
const StepUpDialog = lazy(() => import("@/components/auth/StepUpDialog"));

// ProtectedAppLayout mounts one StepUpHost; pages then only call
// runWithStepUp. Without a host (tests, standalone renders) the hook's own
// dialog element is used.
let hostPrompt: StepUpPrompt | null = null;

function useDialogPrompt(): {
  prompt: StepUpPrompt;
  dialog: React.ReactNode;
} {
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

  const dialog = open ? (
    <Suspense fallback={null}>
      <StepUpDialog onDone={finish} />
    </Suspense>
  ) : null;
  return { prompt, dialog };
}

/** The app-wide step-up dialog; mounted once by ProtectedAppLayout. */
export function StepUpHost() {
  const { prompt, dialog } = useDialogPrompt();
  useEffect(() => {
    hostPrompt = prompt;
    return () => {
      if (hostPrompt === prompt) hostPrompt = null;
    };
  }, [prompt]);
  return <>{dialog}</>;
}

export type UseStepUp = {
  /** Run an API call; on 403 step_up_required prompt, then retry once. */
  runWithStepUp: <T>(action: () => Promise<T>) => Promise<T>;
  /** The local dialog, used only when no StepUpHost is mounted. */
  stepUpDialog: React.ReactNode;
};

export function useStepUp(): UseStepUp {
  const local = useDialogPrompt();
  const localPrompt = local.prompt;
  const runWithStepUp = useCallback(
    <T,>(action: () => Promise<T>) =>
      withStepUpRetry(action, () => (hostPrompt ?? localPrompt)()),
    [localPrompt],
  );
  return { runWithStepUp, stepUpDialog: local.dialog };
}
