"use client";

import dynamic from "next/dynamic";
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import {
  Badge,
  Card,
  PRIMARY_BUTTON,
  QueryView,
  SECONDARY_BUTTON,
} from "@/components/protect/ui";
import { EmptyState } from "@/components/states/EmptyState";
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
  const common = useTranslations("common");
  const { hasPermission } = useEffectivePermissions();
  const canManage = hasPermission("ai_security:manage");
  const [editing, setEditing] = useState<ContentDetector | "new" | null>(null);
  const [testing, setTesting] = useState<ContentDetector | null>(null);
  const query = useQuery({
    queryKey: protectKeys.detectors,
    queryFn: listContentDetectors,
  });
  return (
    <Card
      title={t("nav.detectors")}
      description={t("detectors.description")}
      action={
        canManage ? (
          <button
            type="button"
            className={PRIMARY_BUTTON}
            onClick={() => setEditing("new")}
          >
            {t("detectors.create")}
          </button>
        ) : null
      }
    >
      <QueryView query={query}>
        {(items) =>
          items.length === 0 ? (
            <EmptyState title={t("detectors.empty")} />
          ) : (
            <ul className="divide-app-border divide-y">
              {items.map((detector) => (
                <li
                  key={detector.id}
                  className="flex flex-wrap items-center justify-between gap-3 py-3"
                >
                  <div className="min-w-0">
                    <p className="font-semibold break-words">{detector.name}</p>
                    <p className="text-app-ink-muted text-sm">
                      {t(`kind.${detector.kind}`)}
                    </p>
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    {detector.blocks_answers ? (
                      <Badge tone="high">{t("detectors.blocksAnswers")}</Badge>
                    ) : null}
                    <Badge>
                      {detector.enabled ? t("common.on") : t("common.off")}
                    </Badge>
                    {canManage ? (
                      <>
                        <button
                          type="button"
                          className={SECONDARY_BUTTON}
                          aria-label={t("detectors.testNamed", {
                            name: detector.name,
                          })}
                          onClick={() => setTesting(detector)}
                        >
                          {t("detectors.test")}
                        </button>
                        <button
                          type="button"
                          className={SECONDARY_BUTTON}
                          aria-label={t("common.editNamed", {
                            name: detector.name,
                          })}
                          onClick={() => setEditing(detector)}
                        >
                          {common("edit")}
                        </button>
                      </>
                    ) : null}
                  </div>
                </li>
              ))}
            </ul>
          )
        }
      </QueryView>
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
    </Card>
  );
}
