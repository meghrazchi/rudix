"use client";

import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { TabPage } from "@/components/admin/kit/AdminPage";
import { AdminTable } from "@/components/admin/kit/AdminTable";
import { Notice } from "@/components/admin/kit/Notice";
import { Disclosure } from "@/components/admin/kit/Section";
import { SplittingForm } from "@/components/admin/processing/SplittingForm";
import { isAdminLikeRole } from "@/components/settings/organization/orgSettingsShared";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { Button } from "@/components/ui/Button";
import { SectionState } from "@/components/ui/SectionState";
import type { TableColumn } from "@/components/ui/table/types";
import {
  getChunkingStrategyCatalog,
  listChunkingProfiles,
  setDefaultChunkingProfile,
} from "@/lib/api/chunking-profiles";
import { getApiErrorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query";
import type { ChunkingProfile } from "@/lib/schemas/chunking-profiles";
import { useAuthSession } from "@/lib/use-auth-session";

const profileId = (profile: ChunkingProfile) => profile.profile_id;
const profileName = (profile: ChunkingProfile) => profile.name;

/** How documents are split into parts before the search uses them. */
export function ChunkingProfilesSection() {
  const t = useTranslations("adminProcessing.splitting");
  const { state } = useAuthSession();
  const isAdmin = isAdminLikeRole(state.session?.role);
  const queryClient = useQueryClient();
  const [editing, setEditing] = useState<ChunkingProfile | "new" | null>(null);

  const catalogQuery = useQuery({
    queryKey: queryKeys.admin.chunkingStrategies,
    queryFn: getChunkingStrategyCatalog,
    enabled: isAdmin,
    retry: false,
  });
  const catalog = catalogQuery.data;
  const isOn = Boolean(catalog?.feature_chunking_profiles_enabled);
  const profilesQuery = useQuery({
    queryKey: queryKeys.admin.chunkingProfiles,
    queryFn: listChunkingProfiles,
    enabled: isAdmin && isOn,
    retry: false,
  });
  const profiles = profilesQuery.data?.profiles ?? [];
  const reload = () =>
    void queryClient.invalidateQueries({
      queryKey: queryKeys.admin.chunkingProfiles,
    });
  const defaultMutation = useMutation({
    mutationFn: setDefaultChunkingProfile,
    onSuccess: reload,
  });

  const columns = useMemo<TableColumn<ChunkingProfile>[]>(
    () => [
      { id: "name", header: t("fields.name"), cell: profileName },
      {
        id: "strategy",
        header: t("fields.strategy"),
        cell: ({ config }) =>
          catalog?.strategies.find((item) => item.name === config.strategy)
            ?.display_name ?? config.strategy,
      },
      {
        id: "size",
        header: t("fields.size"),
        cell: ({ config }) => config.chunk_size_tokens,
        align: "end",
      },
      {
        id: "overlap",
        header: t("fields.overlap"),
        cell: ({ config }) => config.chunk_overlap_tokens,
        align: "end",
      },
      {
        id: "default",
        header: t("use"),
        cell: (profile) => (profile.is_default ? t("default") : "-"),
      },
    ],
    [catalog, t],
  );

  if (!isAdmin) {
    return (
      <ForbiddenState title={t("restricted")} description={t("adminsOnly")} />
    );
  }
  const system = catalog?.default_config;
  return (
    <TabPage
      description={t("description")}
      actions={
        isOn && profilesQuery.isSuccess ? (
          <Button variant="primary" onClick={() => setEditing("new")}>
            {t("add")}
          </Button>
        ) : undefined
      }
    >
      <SectionState
        isLoading={catalogQuery.isLoading}
        error={catalogQuery.error}
        onRetry={() => void catalogQuery.refetch()}
      >
        {catalog && system ? (
          <div className="space-y-6">
            {isOn ? null : <Notice tone="info">{t("off")}</Notice>}
            {defaultMutation.isError ? (
              <Notice tone="danger" onDismiss={() => defaultMutation.reset()}>
                {getApiErrorMessage(defaultMutation.error)}
              </Notice>
            ) : null}
            {isOn ? (
              <AdminTable
                label={t("label")}
                columns={columns}
                rows={profiles}
                rowId={profileId}
                rowLabel={profileName}
                onRowOpen={setEditing}
                rowActions={(profile) => [
                  { label: t("edit"), onSelect: () => setEditing(profile) },
                  ...(profile.is_default
                    ? []
                    : [
                        {
                          label: t("makeDefault"),
                          onSelect: () =>
                            defaultMutation.mutate(profile.profile_id),
                        },
                      ]),
                ]}
                isLoading={profilesQuery.isLoading}
                error={profilesQuery.error}
                onRetry={() => void profilesQuery.refetch()}
                emptyTitle={t("empty")}
                emptyDescription={t("emptyHint")}
              />
            ) : null}
            <p className="text-app-ink-muted text-sm">
              {t("systemDefault", {
                strategy:
                  catalog.strategies.find(
                    (item) => item.name === system.strategy,
                  )?.display_name ?? system.strategy,
                size: system.chunk_size_tokens,
                overlap: system.chunk_overlap_tokens,
              })}
            </p>
            <Disclosure label={t("compare")}>
              <dl className="space-y-4 text-sm">
                {catalog.strategies.map((item) => (
                  <div key={item.name}>
                    <dt className="text-app-ink font-medium">
                      {item.display_name}
                    </dt>
                    <dd className="text-app-ink-muted max-w-3xl">
                      {item.description}{" "}
                      {t("bestFor", { list: item.suitable_for.join(", ") })}
                    </dd>
                  </div>
                ))}
              </dl>
            </Disclosure>
          </div>
        ) : null}
      </SectionState>
      {editing && catalog ? (
        <SplittingForm
          profile={editing === "new" ? null : editing}
          catalog={catalog}
          isFirst={profiles.length === 0}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null);
            reload();
          }}
        />
      ) : null}
    </TabPage>
  );
}
