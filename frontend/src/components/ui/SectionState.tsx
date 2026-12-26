"use client";

import type { ReactNode } from "react";

import { EmptyState } from "@/components/states/EmptyState";
import { ErrorState } from "@/components/states/ErrorState";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { SkeletonBlock } from "@/components/states/SkeletonBlock";
import { extractRequestIdFromError, isForbiddenError } from "@/lib/forbidden";

export type SectionStateProps = {
  isLoading: boolean;
  error?: unknown;
  /** Usually `() => void query.refetch()`. */
  onRetry?: () => void;
  isEmpty?: boolean;
  emptyTitle?: string;
  emptyDescription?: string;
  /** First action of an empty section. */
  emptyAction?: ReactNode;
  /** Replaces the default skeleton; keep it as tall as the content. */
  skeleton?: ReactNode;
  children: ReactNode;
};

/**
 * Chooses between the five states and the content. Network, rate limit and
 * server errors keep their own look (ErrorState decides by status); a 403
 * shows the forbidden state. Give each section of a page its own SectionState,
 * so one failing request never hides the rest.
 */
export function SectionState({
  isLoading,
  error,
  onRetry,
  isEmpty = false,
  emptyTitle,
  emptyDescription,
  emptyAction,
  skeleton,
  children,
}: SectionStateProps) {
  if (isLoading) return <>{skeleton ?? <SkeletonBlock rows={5} />}</>;
  if (error) {
    return isForbiddenError(error) ? (
      <ForbiddenState compact requestId={extractRequestIdFromError(error)} />
    ) : (
      <ErrorState error={error} onRetry={onRetry} />
    );
  }
  if (isEmpty) {
    return (
      <EmptyState
        title={emptyTitle}
        description={emptyDescription}
        action={emptyAction}
      />
    );
  }
  return <>{children}</>;
}
