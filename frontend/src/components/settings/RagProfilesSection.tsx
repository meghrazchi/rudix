"use client";

import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { TabPage } from "@/components/admin/kit/AdminPage";
import { AdminTable } from "@/components/admin/kit/AdminTable";
import { Notice } from "@/components/admin/kit/Notice";
import type { MenuAction } from "@/components/admin/kit/RowMenu";
import { When } from "@/components/admin/kit/When";
import { RagProfileForm } from "@/components/settings/rag-profiles/RagProfileForm";
import { RagProfileVersions } from "@/components/settings/rag-profiles/RagProfileVersions";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import type { TableColumn } from "@/components/ui/table/types";
import { useUrlFilter } from "@/components/ui/use-url-state";
import { getApiErrorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query";
import {
  archiveRagProfile,
  listRagProfiles,
  setDefaultRagProfile,
  unarchiveRagProfile,
  type RagProfileResponse,
} from "@/lib/api/rag-profiles";
import { useAuthSession } from "@/lib/use-auth-session";

const profileId = (profile: RagProfileResponse) => profile.profile_id;
const profileName = (profile: RagProfileResponse) => profile.name;

type Open =
  | { kind: "form"; profile: RagProfileResponse | null }
  | { kind: "versions" | "default"; profile: RagProfileResponse };

/** Search setups: how many passages are read, how strict answers are. */
export function RagProfilesSection() {
  const { state } = useAuthSession();
  const role = state.session?.role;
  if (role !== "owner" && role !== "admin") return <ForbiddenState />;
  return <SearchSetups />;
}

function SearchSetups() {
  const t = useTranslations("adminSearchSetups");
  const queryClient = useQueryClient();
  const [status, setStatus] = useUrlFilter<string>("status", [
    "all",
    "archived",
  ]);
  const [open, setOpen] = useState<Open | null>(null);

  const params = { include_archived: status !== null };
  const query = useQuery({
    queryKey: queryKeys.ragProfiles.list(params),
    queryFn: () => listRagProfiles(params),
  });
  const done = () => {
    setOpen(null);
    void queryClient.invalidateQueries({ queryKey: queryKeys.ragProfiles.all });
  };
  const archiveMutation = useMutation({
    mutationFn: (profile: RagProfileResponse) =>
      profile.is_archived
        ? unarchiveRagProfile(profile.profile_id)
        : archiveRagProfile(profile.profile_id),
    onSuccess: done,
  });
  const defaultMutation = useMutation({
    mutationFn: setDefaultRagProfile,
    onSuccess: done,
  });

  const columns = useMemo<TableColumn<RagProfileResponse>[]>(
    () => [
      {
        id: "name",
        header: t("fields.name"),
        cell: (profile) => (
          <>
            <span className="block break-words">{profile.name}</span>
            {profile.description ? (
              <span className="text-app-ink-subtle line-clamp-2 text-[13px] font-normal">
                {profile.description}
              </span>
            ) : null}
          </>
        ),
      },
      {
        id: "use",
        header: t("columns.use"),
        cell: (profile) =>
          t(
            profile.is_default
              ? "use.default"
              : profile.is_archived
                ? "use.archived"
                : "use.available",
          ),
      },
      {
        id: "top_k",
        header: t("columns.passages"),
        cell: (profile) => profile.config.top_k ?? 10,
        align: "end",
      },
      {
        id: "citations",
        header: t("columns.citations"),
        cell: (profile) =>
          t(`citation.${profile.config.citation_strictness ?? "moderate"}`),
      },
      {
        id: "updated",
        header: t("columns.updated"),
        cell: (profile) => <When value={profile.updated_at} />,
      },
      {
        id: "safety",
        header: t("columns.safety"),
        cell: (profile) =>
          t(`safety.${profile.config.safety_mode ?? "standard"}`),
        defaultHidden: true,
      },
      {
        id: "rerank",
        header: t("columns.rerank"),
        cell: (profile) => t(profile.config.rerank_enabled ? "yes" : "no"),
        defaultHidden: true,
      },
      {
        id: "version",
        header: t("columns.version"),
        cell: (profile) => profile.version,
        align: "end",
        defaultHidden: true,
      },
    ],
    [t],
  );

  const items = query.data?.items ?? [];
  const rows =
    status === "archived"
      ? items.filter((profile) => profile.is_archived)
      : items;

  function rowActions(profile: RagProfileResponse): MenuAction[] {
    const show = (kind: "form" | "versions" | "default") => () => {
      defaultMutation.reset();
      setOpen({ kind, profile });
    };
    const versions = { label: t("versions.title"), onSelect: show("versions") };
    const archive = {
      label: t(profile.is_archived ? "actions.unarchive" : "actions.archive"),
      onSelect: () => archiveMutation.mutate(profile),
    };
    if (profile.is_archived) return [archive, versions];
    const edit = { label: t("actions.edit"), onSelect: show("form") };
    if (profile.is_default) return [edit, versions];
    return [
      edit,
      { label: t("actions.makeDefault"), onSelect: show("default") },
      versions,
      archive,
    ];
  }

  return (
    <TabPage
      description={t("explain")}
      actions={
        <Button
          variant="primary"
          onClick={() => setOpen({ kind: "form", profile: null })}
        >
          {t("add")}
        </Button>
      }
    >
      {archiveMutation.isError ? (
        <Notice tone="danger" onDismiss={() => archiveMutation.reset()}>
          {getApiErrorMessage(archiveMutation.error)}
        </Notice>
      ) : null}
      <AdminTable
        label={t("label")}
        columns={columns}
        rows={rows}
        rowId={profileId}
        rowLabel={profileName}
        rowActions={rowActions}
        filters={[
          {
            id: "status",
            label: t("columns.use"),
            options: [
              { value: "all", label: t("use.withArchived") },
              { value: "archived", label: t("use.archived") },
            ],
            value: status,
            onChange: setStatus,
          },
        ]}
        isLoading={query.isLoading}
        error={query.error}
        onRetry={() => void query.refetch()}
        emptyTitle={t("empty.title")}
        emptyDescription={t("empty.description")}
      />
      {open?.kind === "form" ? (
        <RagProfileForm
          profile={open.profile}
          onClose={() => setOpen(null)}
          onSaved={done}
        />
      ) : null}
      {open?.kind === "versions" ? (
        <RagProfileVersions
          profile={open.profile}
          onClose={() => setOpen(null)}
          onRestored={done}
        />
      ) : null}
      {open?.kind === "default" ? (
        <ConfirmDialog
          open
          destructive={false}
          title={t("makeDefault.title", { name: open.profile.name })}
          description={t("makeDefault.description")}
          confirmLabel={t("actions.makeDefault")}
          pending={defaultMutation.isPending}
          error={
            defaultMutation.isError
              ? getApiErrorMessage(defaultMutation.error)
              : null
          }
          onConfirm={() => defaultMutation.mutate(open.profile.profile_id)}
          onClose={() => setOpen(null)}
        />
      ) : null}
    </TabPage>
  );
}
