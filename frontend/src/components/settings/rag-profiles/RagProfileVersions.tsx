"use client";

import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { Notice } from "@/components/admin/kit/Notice";
import { When } from "@/components/admin/kit/When";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { Drawer } from "@/components/ui/Overlay";
import { SectionState } from "@/components/ui/SectionState";
import { getApiErrorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query";
import {
  listRagProfileVersions,
  rollbackRagProfile,
  type RagProfileResponse,
} from "@/lib/api/rag-profiles";

/** Earlier versions of a search setup; any of them can come back. */
export function RagProfileVersions({
  profile,
  onClose,
  onRestored,
}: {
  profile: RagProfileResponse;
  onClose: () => void;
  onRestored: () => void;
}) {
  const t = useTranslations("adminSearchSetups");
  const [restoring, setRestoring] = useState<number | null>(null);
  const query = useQuery({
    queryKey: queryKeys.ragProfiles.versions(profile.profile_id),
    queryFn: () => listRagProfileVersions(profile.profile_id),
  });
  const mutation = useMutation({
    mutationFn: (version: number) =>
      rollbackRagProfile(profile.profile_id, {
        version_number: version,
        change_note: t("versions.restoredNote", { version }),
      }),
    onSuccess: onRestored,
  });
  const versions = query.data?.items ?? [];
  return (
    <>
      <Drawer
        open
        onClose={onClose}
        title={t("versions.title")}
        description={profile.name}
      >
        <SectionState
          isLoading={query.isLoading}
          error={query.error}
          onRetry={() => void query.refetch()}
          isEmpty={versions.length === 0}
          emptyTitle={t("versions.empty")}
        >
          {profile.is_archived ? (
            <Notice tone="info">{t("versions.archived")}</Notice>
          ) : null}
          <ul className="divide-app-border divide-y">
            {versions.map((version) => (
              <li
                key={version.version_id}
                className="flex items-start justify-between gap-4 py-3"
              >
                <div className="min-w-0">
                  <p className="text-app-ink">
                    {t("versions.version", { version: version.version_number })}
                    {version.version_number === profile.version
                      ? ` (${t("versions.current")})`
                      : null}
                  </p>
                  <p className="text-app-ink-muted break-words">
                    <When value={version.created_at} />
                    {version.change_note ? `, ${version.change_note}` : null}
                  </p>
                </div>
                {version.version_number === profile.version ? null : (
                  <Button
                    size="sm"
                    disabled={profile.is_archived}
                    onClick={() => {
                      mutation.reset();
                      setRestoring(version.version_number);
                    }}
                  >
                    {t("versions.restore")}
                  </Button>
                )}
              </li>
            ))}
          </ul>
        </SectionState>
      </Drawer>
      {restoring === null ? null : (
        <ConfirmDialog
          open
          destructive={false}
          title={t("versions.confirmTitle", { version: restoring })}
          description={t("versions.confirmDescription")}
          confirmLabel={t("versions.restore")}
          pending={mutation.isPending}
          error={mutation.isError ? getApiErrorMessage(mutation.error) : null}
          onConfirm={() => mutation.mutate(restoring)}
          onClose={() => setRestoring(null)}
        />
      )}
    </>
  );
}
