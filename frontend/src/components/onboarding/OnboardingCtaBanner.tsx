"use client";

import Link from "next/link";

type OnboardingCtaBannerProps = {
  title: string;
  description: string;
  actionLabel: string;
  actionHref?: string;
  onAction?: () => void;
  secondaryLabel?: string;
  secondaryHref?: string;
};

/**
 * Lightweight contextual nudge shown in empty states to guide new users.
 * Links to the relevant onboarding step or opens the Getting Started checklist.
 */
export function OnboardingCtaBanner({
  title,
  description,
  actionLabel,
  actionHref,
  onAction,
  secondaryLabel,
  secondaryHref,
}: OnboardingCtaBannerProps) {
  return (
    <div className="border-app-border bg-app-subtle flex items-start gap-3 rounded-lg border px-4 py-3">
      <span className="bg-app-subtle mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-full">
        <svg
          className="text-app-accent h-3.5 w-3.5"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth={2.2}
          strokeLinecap="round"
          strokeLinejoin="round"
          aria-hidden
        >
          <path d="M9 11l3 3L22 4" />
          <path d="M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11" />
        </svg>
      </span>
      <div className="min-w-0 flex-1">
        <p className="text-app-ink text-sm font-semibold">{title}</p>
        <p className="text-app-ink-subtle mt-0.5 text-xs">{description}</p>
        <div className="mt-2 flex flex-wrap gap-3">
          {actionHref ? (
            <Link
              href={actionHref}
              className="text-app-accent text-xs font-semibold hover:underline"
            >
              {actionLabel} →
            </Link>
          ) : onAction ? (
            <button
              type="button"
              onClick={onAction}
              className="text-app-accent text-xs font-semibold hover:underline"
            >
              {actionLabel} →
            </button>
          ) : null}
          {secondaryLabel && secondaryHref ? (
            <Link
              href={secondaryHref}
              className="text-app-ink-subtle text-xs hover:underline"
            >
              {secondaryLabel}
            </Link>
          ) : null}
        </div>
      </div>
    </div>
  );
}
