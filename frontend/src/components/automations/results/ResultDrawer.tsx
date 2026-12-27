"use client";

import { useEffect } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useTranslations } from "next-intl";

import { Notice } from "@/components/admin/kit/Notice";
import { When } from "@/components/admin/kit/When";
import { ResultBody } from "@/components/automations/results/ResultBody";
import {
  hasCode,
  useErrorText,
} from "@/components/automations/shared/use-error-text";
import { EmptyState } from "@/components/states/EmptyState";
import { Button } from "@/components/ui/Button";
import { Drawer } from "@/components/ui/Overlay";
import { SectionState } from "@/components/ui/SectionState";
import {
  followUpAutomationResult,
  getAutomationResult,
  markAutomationResultRead,
  rateAutomationResult,
  type AutomationRating,
  type AutomationResult,
} from "@/lib/api/automations";
import { queryKeys } from "@/lib/api/query";

/** The chat that starts with the result, looking at the same single place. */
function chatHref(sessionId: string, scope: Record<string, unknown>): string {
  const query = new URLSearchParams({ session_id: sessionId });
  for (const kind of ["collection", "connection", "document"]) {
    const ids = scope[`${kind}_ids`];
    if (Array.isArray(ids) && ids.length === 1) {
      query.set(`${kind}_id`, String(ids[0]));
    }
  }
  return `/chat?${query.toString()}`;
}

/** One result: what is new, where it is from, and what to do with it. */
export function ResultDrawer({
  resultId,
  onClose,
  onOpenAutomation,
}: {
  resultId: string;
  onClose: () => void;
  onOpenAutomation: (automationId: string) => void;
}) {
  const t = useTranslations("automations.result");
  const page = useTranslations("automations");
  const router = useRouter();
  const client = useQueryClient();
  const errorText = useErrorText();
  const key = queryKeys.automations.result(resultId);
  const query = useQuery({
    queryKey: key,
    queryFn: () => getAutomationResult(resultId),
  });
  const result = query.data;
  const patch = (values: Partial<AutomationResult>) =>
    client.setQueryData<AutomationResult>(
      queryKeys.automations.result(resultId),
      (old) => old && { ...old, ...values },
    );

  const { mutate: markRead } = useMutation({
    mutationFn: () => markAutomationResultRead(resultId),
    onSuccess: () => {
      patch({ read: true });
      void client.invalidateQueries({
        queryKey: queryKeys.automations.results(),
      });
    },
  });
  const isNew = result?.read === false;
  useEffect(() => {
    if (isNew) markRead();
  }, [isNew, markRead]);

  const rate = useMutation({
    mutationFn: (rating: AutomationRating) =>
      rateAutomationResult(resultId, rating),
    onSuccess: (_, rating) => patch({ rating }),
  });
  const followUp = useMutation({
    mutationFn: () => followUpAutomationResult(resultId),
    onSuccess: ({ chat_session_id: chat, scope }) =>
      router.push(chatHref(chat, scope)),
  });

  return (
    <Drawer
      open
      size="lg"
      onClose={onClose}
      title={result?.automation.name ?? page("results.result")}
      description={result ? <When value={result.created_at} /> : undefined}
      footer={
        result?.can.follow_up ? (
          <Button
            variant="primary"
            loading={followUp.isPending}
            onClick={() => followUp.mutate()}
          >
            {t("followUp")}
          </Button>
        ) : undefined
      }
    >
      {hasCode(query.error, "result_not_found") ? (
        <EmptyState title={t("goneTitle")} description={t("goneHint")} />
      ) : (
        <SectionState
          isLoading={query.isLoading}
          error={query.error}
          onRetry={() => void query.refetch()}
        >
          {result ? (
            <div className="space-y-6">
              {result.late ? <Notice tone="info">{t("late")}</Notice> : null}
              <ResultBody result={result} />
              {followUp.error || rate.error ? (
                <Notice tone="danger">
                  {errorText(followUp.error ?? rate.error)}
                </Notice>
              ) : null}
              <div className="border-app-border space-y-3 border-t pt-4">
                {result.can.rate ? (
                  <div className="flex flex-wrap items-center gap-2">
                    <span>{t("useful")}</span>
                    {(["useful", "not_useful"] as const).map((rating) => (
                      <Button
                        key={rating}
                        size="sm"
                        aria-pressed={result.rating === rating}
                        className={
                          result.rating === rating
                            ? "border-app-accent! text-app-accent!"
                            : undefined
                        }
                        disabled={rate.isPending}
                        onClick={() => rate.mutate(rating)}
                      >
                        {t(rating === "useful" ? "yes" : "no")}
                      </Button>
                    ))}
                  </div>
                ) : null}
                <p className="text-app-ink-muted">
                  {t("because", { name: result.automation.name })}{" "}
                  <button
                    type="button"
                    onClick={() => onOpenAutomation(result.automation.id)}
                    className="app-focus text-app-accent rounded hover:underline"
                  >
                    {t("toAutomation")}
                  </button>
                </p>
              </div>
            </div>
          ) : null}
        </SectionState>
      )}
    </Drawer>
  );
}
