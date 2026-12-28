"use client";

import { useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { RelativeDate } from "@/components/documents/RelativeDate";
import { SkeletonBlock } from "@/components/states/SkeletonBlock";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { SectionState } from "@/components/ui/SectionState";
import { useLinkResult } from "@/components/user/profile/use-link-result";
import {
  completeAccountLink,
  listAccountLinks,
  removeAccountLink,
  startAccountLink,
  type LinkableSource,
} from "@/lib/api/account-links";
import { getApiErrorMessage, isApiClientError } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query";

type SourceRowProps = {
  source: LinkableSource;
  /** Another sign-in is about to open. */
  busy: boolean;
  opening: boolean;
  onLink: () => void;
  onUnlink: () => void;
};

function SourceRow({
  source,
  busy,
  opening,
  onLink,
  onUnlink,
}: SourceRowProps) {
  const t = useTranslations("settings.profile.linkedAccounts");
  const { linked_at: linkedAt, display_name: name } = source;
  const isKnown = !linkedAt && source.matched_by_email;
  return (
    <li className="flex flex-wrap items-center justify-between gap-x-6 gap-y-3 py-4">
      <div className="min-w-0 flex-1 basis-60">
        <h3 className="text-app-ink text-sm font-medium break-words">
          <bdi>{name}</bdi>
        </h3>
        <p className="text-app-ink-muted mt-0.5 text-sm">
          {name === source.provider_name ? null : (
            <span className="block">
              <bdi>{source.provider_name}</bdi>
            </span>
          )}
          {linkedAt
            ? t.rich("linked", {
                when: () => <RelativeDate value={linkedAt} />,
              })
            : t(isKnown ? "known" : "notLinked")}
        </p>
      </div>
      {linkedAt ? (
        <Button aria-label={t("unlinkOf", { name })} onClick={onUnlink}>
          {t("unlink")}
        </Button>
      ) : isKnown ? null : (
        <Button
          aria-label={t("linkOf", { name })}
          loading={opening}
          disabled={busy}
          onClick={onLink}
        >
          {t("link")}
        </Button>
      )}
    </li>
  );
}

/**
 * Sources that do not say who their people are: the member signs in there
 * once, and Rudix knows which account is theirs.
 */
export function LinkedAccountsSection({
  onDone,
}: {
  onDone: (message: string) => void;
}) {
  const t = useTranslations("settings.profile.linkedAccounts");
  const queryClient = useQueryClient();
  const heading = useRef<HTMLHeadingElement>(null);
  const [leaving, setLeaving] = useState<LinkableSource | null>(null);
  const sources = useQuery({
    queryKey: queryKeys.accountLinks,
    queryFn: listAccountLinks,
  });

  const finish = useMutation({
    mutationFn: completeAccountLink,
    onSuccess: () => {
      onDone(t("done"));
      // Documents, collections and counts: everything can look different now.
      return queryClient.invalidateQueries();
    },
  });
  const start = useMutation({
    mutationFn: startAccountLink,
    onSuccess: ({ authorization_url: url }) => window.location.assign(url),
  });
  const remove = useMutation({
    mutationFn: removeAccountLink,
    onSuccess: () => {
      setLeaving(null);
      onDone(t("removed"));
      return queryClient.invalidateQueries();
    },
  });
  useLinkResult((result) => {
    heading.current?.focus();
    finish.mutate(result);
  });

  const failure = finish.error ?? start.error;
  const messageOf = (error: unknown) =>
    isApiClientError(error) && t.has(`errors.${error.code}`)
      ? t(`errors.${error.code}`)
      : getApiErrorMessage(error);
  // Connected sources are switched off in this installation.
  const isOff = isApiClientError(sources.error) && sources.error.status === 503;
  if (isOff && !failure && !finish.isPending) return null;

  const seesAll = sources.data?.sees_everything ?? false;
  // Who sees everything has nothing to gain, but can still remove a link.
  const items = (sources.data?.items ?? []).filter(
    (source) => !seesAll || source.linked_at,
  );
  return (
    <section aria-labelledby="profile-linked-accounts">
      <h2
        id="profile-linked-accounts"
        ref={heading}
        tabIndex={-1}
        className="text-app-ink text-base font-semibold outline-none"
      >
        {t("title")}
      </h2>
      <p className="text-app-ink-muted mt-0.5 text-sm">{t("description")}</p>
      {finish.isPending ? (
        <p role="status" className="text-app-ink mt-3 text-sm">
          {t("finishing")}
        </p>
      ) : null}
      {failure ? (
        <p role="alert" className="text-app-danger mt-3 text-sm">
          {messageOf(failure)}
        </p>
      ) : null}
      <div className="mt-2">
        <SectionState
          isLoading={sources.isLoading}
          skeleton={<SkeletonBlock rows={2} />}
          error={sources.error}
          onRetry={() => void sources.refetch()}
        >
          {seesAll || items.length === 0 ? (
            <p className="text-app-ink-muted text-sm">
              {t(seesAll ? "seesEverything" : "empty")}
            </p>
          ) : null}
          {items.length > 0 ? (
            <ul className="divide-app-border border-app-border divide-y border-b">
              {items.map((source) => (
                <SourceRow
                  key={source.connection_id}
                  source={source}
                  busy={start.isPending || finish.isPending}
                  opening={
                    start.isPending && start.variables === source.connection_id
                  }
                  onLink={() => {
                    finish.reset();
                    start.mutate(source.connection_id);
                  }}
                  onUnlink={() => setLeaving(source)}
                />
              ))}
            </ul>
          ) : null}
        </SectionState>
      </div>
      <ConfirmDialog
        open={leaving !== null}
        title={t("confirmTitle")}
        description={t("confirmBody", { name: leaving?.display_name ?? "" })}
        confirmLabel={t("unlink")}
        destructive={false}
        pending={remove.isPending}
        error={remove.error ? messageOf(remove.error) : null}
        onConfirm={() => remove.mutate(leaving!.connection_id)}
        onClose={() => {
          setLeaving(null);
          remove.reset();
        }}
      />
    </section>
  );
}
