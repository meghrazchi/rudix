"use client";

import dynamic from "next/dynamic";
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { ProtectPage } from "@/components/protect/ProtectShell";
import { Badge, Button, DataTable, type TableColumn } from "@/components/ui";
import { listContentDetectors } from "@/lib/api/content-protection";
import { protectKeys } from "@/lib/api/protect-keys";
import type { ContentDetector } from "@/lib/schemas/content-protection";
import { useEffectivePermissions } from "@/lib/use-permissions";

const DetectorDialog = dynamic(() =>
  import("@/components/protect/DetectorDialog").then((m) => m.DetectorDialog),
);
const DetectorTestPanel = dynamic(() =>
  import("@/components/protect/DetectorTestPanel").then(
    (m) => m.DetectorTestPanel,
  ),
);

export function DetectorsPage() {
  const t = useTranslations("protect");
  const { hasPermission } = useEffectivePermissions();
  const canManage = hasPermission("ai_security:manage");
  const [editing, setEditing] = useState<ContentDetector | "new" | null>(null);
  const [testing, setTesting] = useState<ContentDetector | null>(null);
  const query = useQuery({
    queryKey: protectKeys.detectors,
    queryFn: listContentDetectors,
  });
  const columns: TableColumn<ContentDetector>[] = [
    {
      id: "name",
      header: t("common.name"),
      cell: (detector) => <span className="break-words">{detector.name}</span>,
    },
    {
      id: "kind",
      hideOnPhone: true,
      header: t("detectors.kind"),
      cell: (detector) => t(`kind.${detector.kind}`),
    },
    {
      id: "enabled",
      header: t("issues.status"),
      cell: (detector) => (
        <span className="flex flex-wrap items-center gap-2">
          {t(detector.enabled ? "common.on" : "common.off")}
          {detector.blocks_answers ? (
            <Badge tone="warning">{t("detectors.blocksAnswers")}</Badge>
          ) : null}
        </span>
      ),
    },
    ...(canManage
      ? [
          {
            id: "test",
            header: t("detectors.test"),
            cell: (detector: ContentDetector) => (
              <Button
                size="sm"
                aria-label={t("detectors.testNamed", { name: detector.name })}
                onClick={(event) => {
                  event.stopPropagation();
                  setTesting(detector);
                }}
              >
                {t("detectors.test")}
              </Button>
            ),
          },
        ]
      : []),
  ];
  return (
    <ProtectPage
      page="detectors"
      description={t("detectors.description")}
      actions={
        canManage ? (
          <Button variant="primary" onClick={() => setEditing("new")}>
            {t("detectors.create")}
          </Button>
        ) : null
      }
    >
      <DataTable
        label={t("nav.detectors")}
        columns={columns}
        columnChoice={false}
        rows={query.data ?? []}
        rowId={(detector) => detector.id}
        onRowOpen={canManage ? setEditing : undefined}
        isLoading={query.isPending}
        error={query.error}
        onRetry={() => void query.refetch()}
        emptyTitle={t("detectors.empty")}
      />
      {editing ? (
        <DetectorDialog
          detector={editing === "new" ? null : editing}
          onClose={() => setEditing(null)}
        />
      ) : null}
      {testing ? (
        <DetectorTestPanel
          detector={testing}
          onClose={() => setTesting(null)}
        />
      ) : null}
    </ProtectPage>
  );
}
