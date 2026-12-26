"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { listChatSessions } from "@/lib/api/chat";
import { listDocuments } from "@/lib/api/documents";
import { getOnboardingConfig, loadSampleDataset } from "@/lib/api/onboarding";
import { queryKeys } from "@/lib/api/query";
import type { AuthenticatedSession } from "@/lib/auth-session";
import {
  type AutoDetectedCompletions,
  type OnboardingState,
  type OnboardingStepId,
  ONBOARDING_QUERY_KEY,
  applyServerReset,
  isStepComplete,
  resolveVisibleSteps,
  writeOnboardingState,
} from "@/lib/onboarding";
import { trackOnboardingEvent } from "@/lib/analytics";

const ONBOARDING_DOCUMENTS_KEY = queryKeys.documents.list({
  scope: "onboarding",
  counts: true,
});

type OnboardingChecklistProps = {
  session: AuthenticatedSession;
  state: OnboardingState;
  onStateChange: (next: OnboardingState) => void;
  /** Closes the panel; the sidebar keeps offering it. */
  onCollapse: () => void;
  onDismiss: () => void;
};

export function OnboardingChecklist({
  session,
  state,
  onStateChange,
  onCollapse,
  onDismiss,
}: OnboardingChecklistProps) {
  const t = useTranslations("onboardingChecklist");
  const [tourRunning, setTourRunning] = useState(false);

  const queryClient = useQueryClient();

  const configQuery = useQuery({
    queryKey: ONBOARDING_QUERY_KEY,
    queryFn: getOnboardingConfig,
    staleTime: 5 * 60_000,
    enabled: session.role === "owner" || session.role === "admin",
  });

  // Apply server reset when admin has triggered one after client last saw it.
  useEffect(() => {
    if (!configQuery.data) return;
    const resetAt = configQuery.data.reset_at;
    const next = applyServerReset(state, resetAt);
    if (next === state) return;
    onStateChange(next);
    writeOnboardingState(session.userId, next);
  }, [configQuery.data, state, onStateChange, session.userId]);

  const sampleDocsEnabled =
    (session.role === "owner" || session.role === "admin") &&
    (configQuery.data?.sample_docs_enabled ?? false);

  // Counts from `total` of one-row pages (R07-06) instead of scanning 200 rows.
  const documentsQuery = useQuery({
    queryKey: ONBOARDING_DOCUMENTS_KEY,
    queryFn: async () => {
      const [all, indexed] = await Promise.all([
        listDocuments({ limit: 1, include_total: true }),
        listDocuments({ limit: 1, status: "indexed", include_total: true }),
      ]);
      return { total: all.total ?? 0, indexed: indexed.total ?? 0 };
    },
    staleTime: 60_000,
  });

  const chatQuery = useQuery({
    queryKey: ["onboarding", "chat-sessions", { limit: 1 }],
    queryFn: () => listChatSessions({ limit: 1, offset: 0 }),
    staleTime: 60_000,
  });

  const autoDetected: AutoDetectedCompletions = useMemo(
    () => ({
      hasOrganization: Boolean(session.organizationId),
      hasDocuments: (documentsQuery.data?.total ?? 0) > 0,
      hasIndexedDocuments: (documentsQuery.data?.indexed ?? 0) > 0,
      hasChatSessions: (chatQuery.data?.total ?? 0) > 0,
    }),
    [session.organizationId, documentsQuery.data, chatQuery.data],
  );

  const visibleSteps = useMemo(
    () => resolveVisibleSteps(session.role),
    [session.role],
  );

  const completedCount = useMemo(
    () =>
      visibleSteps.filter((step) =>
        isStepComplete(step.id, autoDetected, state.manuallyCompleted),
      ).length,
    [visibleSteps, autoDetected, state.manuallyCompleted],
  );

  const allComplete = completedCount === visibleSteps.length;

  const progress = Math.round((completedCount / visibleSteps.length) * 100);

  const sampleMutation = useMutation({
    mutationFn: loadSampleDataset,
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: ONBOARDING_DOCUMENTS_KEY,
      });
      trackOnboardingEvent("onboarding_sample_docs_loaded", {
        organization_id: session.organizationId ?? "",
      });
    },
  });

  function markManualDone(stepId: OnboardingStepId) {
    const next: OnboardingState = {
      ...state,
      manuallyCompleted: [
        ...state.manuallyCompleted.filter((id) => id !== stepId),
        stepId,
      ],
    };
    onStateChange(next);
    writeOnboardingState(session.userId, next);
    trackOnboardingEvent("onboarding_step_complete", {
      step_id: stepId,
      method: "manual",
    });
  }

  function handleDismiss() {
    const next: OnboardingState = { ...state, dismissed: true };
    onStateChange(next);
    writeOnboardingState(session.userId, next);
    onDismiss();
    trackOnboardingEvent("onboarding_dismissed", {
      progress_pct: progress,
      completed_steps: completedCount,
      total_steps: visibleSteps.length,
    });
  }

  const launchTour = useCallback(async () => {
    if (typeof window === "undefined" || tourRunning) return;

    try {
      setTourRunning(true);
      trackOnboardingEvent("onboarding_tour_started");
      const { default: introJs } = await import("intro.js");

      const tour = introJs.tour();

      tour.setOptions({
        steps: [
          {
            title: t("tour.welcomeTitle"),
            intro: t("tour.welcomeDescription"),
          },
          {
            element:
              document.querySelector<HTMLElement>(
                '[data-onboarding="nav-documents"]',
              ) ?? undefined,
            title: t("tour.knowledgeBaseTitle"),
            intro: t("tour.knowledgeBaseDescription"),
          },
          {
            element:
              document.querySelector<HTMLElement>(
                '[data-onboarding="nav-chat"]',
              ) ?? undefined,
            title: t("tour.chatTitle"),
            intro: t("tour.chatDescription"),
          },
          {
            element:
              document.querySelector<HTMLElement>(
                '[data-onboarding="nav-settings"]',
              ) ?? undefined,
            title: t("tour.settingsTitle"),
            intro: t("tour.settingsDescription"),
          },
          {
            element:
              document.querySelector<HTMLElement>(
                '[data-onboarding="checklist-trigger"]',
              ) ?? undefined,
            title: t("tour.progressTitle"),
            intro: t("tour.progressDescription"),
          },
        ],
        nextLabel: t("tour.next"),
        prevLabel: t("tour.back"),
        doneLabel: t("tour.done"),
        skipLabel: t("tour.skip"),
        showProgress: true,
        showBullets: false,
        exitOnOverlayClick: true,
        disableInteraction: false,
        overlayOpacity: 0.5,
      });

      tour.onComplete(() => {
        const next: OnboardingState = { ...state, tourSeen: true };
        onStateChange(next);
        writeOnboardingState(session.userId, next);
        setTourRunning(false);
        trackOnboardingEvent("onboarding_tour_completed");
      });

      tour.onExit(() => {
        setTourRunning(false);
      });

      await tour.start();
    } catch {
      setTourRunning(false);
    }
  }, [tourRunning, state, onStateChange, session.userId, t]);

  const hasNoDocuments = (documentsQuery.data?.total ?? 0) === 0;

  return (
    <div
      role="region"
      aria-label={t("checklistAriaLabel")}
      className="border-app-border bg-app-surface overflow-hidden rounded-lg border shadow-xl"
    >
      <div className="flex items-center justify-between gap-2 px-4 py-3">
        <div>
          <p className="text-app-ink text-sm font-semibold">{t("title")}</p>
          <p className="text-app-ink-subtle text-xs">
            {allComplete
              ? t("allComplete")
              : t("stepsDone", {
                  completed: completedCount,
                  total: visibleSteps.length,
                })}
          </p>
        </div>
        <div className="flex items-center gap-1">
          <button
            type="button"
            onClick={onCollapse}
            className="app-focus text-app-ink-muted hover:bg-app-muted hover:text-app-ink rounded p-1 transition"
            aria-label={t("collapseChecklist")}
          >
            <ChevronDownSvg className="h-4 w-4" />
          </button>
          <button
            type="button"
            onClick={handleDismiss}
            className="app-focus text-app-ink-muted hover:bg-app-muted hover:text-app-ink rounded p-1 transition"
            aria-label={t("dismissChecklist")}
            title={t("dismissTitle")}
          >
            <CloseSvg className="h-4 w-4" />
          </button>
        </div>
      </div>

      <div
        className="bg-app-muted h-1.5 w-full"
        role="progressbar"
        aria-valuenow={progress}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-label={t("setupProgress", { progress })}
      >
        <div
          className="bg-app-accent h-full transition-all duration-500"
          style={{ width: `${progress}%` }}
        />
      </div>

      <ol
        className="max-h-[360px] overflow-auto px-3 py-2"
        aria-label={t("setupSteps")}
      >
        {visibleSteps.map((step) => {
          const done = isStepComplete(
            step.id,
            autoDetected,
            state.manuallyCompleted,
          );

          const showSampleDocs =
            step.id === "upload_document" &&
            !done &&
            sampleDocsEnabled &&
            hasNoDocuments;

          return (
            <li
              key={step.id}
              className={`my-1 flex items-start gap-3 rounded-lg px-3 py-2.5 ${done ? "" : "hover:bg-app-subtle"}`}
            >
              <span
                aria-hidden="true"
                className={`mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full border-2 transition-colors ${
                  done
                    ? "border-app-accent bg-app-accent"
                    : "border-app-border bg-app-surface"
                }`}
              >
                {done ? (
                  <CheckSvg className="text-app-on-accent h-3 w-3" />
                ) : null}
              </span>

              <div className="min-w-0 flex-1">
                <p
                  className={`text-sm font-semibold ${done ? "text-app-ink-subtle line-through" : "text-app-ink"}`}
                >
                  {t(`steps.${step.id}.title`)}
                  {done ? (
                    <span className="sr-only"> {t("complete")}</span>
                  ) : null}
                </p>
                <p className="text-app-ink-subtle mt-0.5 text-xs">
                  {t(`steps.${step.id}.description`)}
                </p>
                {!done ? (
                  <div className="mt-1.5 flex flex-wrap items-center gap-3">
                    {step.href ? (
                      <Link
                        href={step.href}
                        className="text-app-accent text-xs font-semibold hover:underline"
                      >
                        {t(`steps.${step.id}.action`)} →
                      </Link>
                    ) : null}
                    {showSampleDocs ? (
                      <button
                        type="button"
                        onClick={() => sampleMutation.mutate()}
                        disabled={sampleMutation.isPending}
                        className="text-app-accent text-xs font-semibold hover:underline disabled:opacity-50"
                      >
                        {sampleMutation.isPending
                          ? t("loading")
                          : t("loadSampleDataset")}
                      </button>
                    ) : null}
                    {!step.autoDetectable ? (
                      <button
                        type="button"
                        onClick={() => markManualDone(step.id)}
                        className="text-app-ink-subtle hover:text-app-accent text-xs hover:underline"
                      >
                        {t("markDone")}
                      </button>
                    ) : null}
                  </div>
                ) : null}
              </div>
            </li>
          );
        })}
      </ol>

      <div className="border-app-border border-t px-3 py-2.5">
        <button
          type="button"
          onClick={() => void launchTour()}
          disabled={tourRunning}
          className="border-app-border text-app-accent hover:bg-app-subtle w-full rounded-lg border px-3 py-2 text-xs font-semibold transition disabled:cursor-not-allowed disabled:opacity-50"
        >
          {state.tourSeen ? t("replayTour") : t("startTour")}
        </button>
      </div>
    </div>
  );
}

function CheckSvg({ className }: { className?: string }) {
  return (
    <svg
      className={className}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={3}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden
    >
      <path d="M20 6L9 17l-5-5" />
    </svg>
  );
}

function ChevronDownSvg({ className }: { className?: string }) {
  return (
    <svg
      className={className}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={2}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden
    >
      <path d="M6 9l6 6 6-6" />
    </svg>
  );
}

function CloseSvg({ className }: { className?: string }) {
  return (
    <svg
      className={className}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={2}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden
    >
      <path d="M18 6L6 18M6 6l12 12" />
    </svg>
  );
}
