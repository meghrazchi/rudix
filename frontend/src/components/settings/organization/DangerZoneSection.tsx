"use client";

import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Input";
import { AlertTriangle } from "lucide-react";
import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import {
  SaveFeedback,
  UnavailableRow,
  type SaveState,
} from "@/components/settings/organization/orgSettingsShared";
import { getApiErrorMessage } from "@/lib/api/errors";
import {
  archiveOrganization,
  deleteOrganization,
  exportOrganizationData,
  transferOwnership,
  type getOrganizationCapabilities,
} from "@/lib/api/organization";

export function DangerZoneSection({
  capabilities,
  session,
}: {
  capabilities: ReturnType<typeof getOrganizationCapabilities>;
  session: { organizationName?: string | null } | null;
}) {
  const t = useTranslations("settings.organization");

  const [dangerState, setDangerState] = useState<SaveState>(null);
  const [transferTarget, setTransferTarget] = useState("");

  const transferMutation = useMutation({
    mutationFn: (toUserId: string) => transferOwnership(toUserId),
    onSuccess: () => {
      setTransferTarget("");
      setDangerState({
        tone: "success",
        message: t("danger.transferInitiated"),
      });
    },
    onError: (error) => {
      setDangerState({ tone: "error", message: getApiErrorMessage(error) });
    },
  });

  const archiveMutation = useMutation({
    mutationFn: archiveOrganization,
    onSuccess: () => {
      setDangerState({
        tone: "success",
        message: t("danger.archiveSuccess"),
      });
    },
    onError: (error) => {
      setDangerState({ tone: "error", message: getApiErrorMessage(error) });
    },
  });

  const exportMutation = useMutation({
    mutationFn: exportOrganizationData,
    onSuccess: (result) => {
      const msg = result.download_url
        ? `Export ready. Download URL: ${result.download_url}`
        : t("danger.exportSubmitted");
      setDangerState({ tone: "success", message: msg });
    },
    onError: (error) => {
      setDangerState({ tone: "error", message: getApiErrorMessage(error) });
    },
  });

  const deleteMutation = useMutation({
    mutationFn: deleteOrganization,
    onSuccess: () => {
      setDangerState({
        tone: "success",
        message: t("danger.deletionInitiated"),
      });
    },
    onError: (error) => {
      setDangerState({ tone: "error", message: getApiErrorMessage(error) });
    },
  });

  const isDangerBusy =
    transferMutation.isPending ||
    archiveMutation.isPending ||
    exportMutation.isPending ||
    deleteMutation.isPending;

  return (
    <section
      className="border-app-danger bg-app-surface rounded-lg border p-6"
      aria-label="Danger zone section"
    >
      <div className="mb-2 flex items-center gap-3">
        <AlertTriangle
          size={20}
          className="text-app-danger"
          aria-hidden="true"
        />
        <h2 className="text-app-danger text-lg font-semibold">
          {t("danger.title")}
        </h2>
      </div>
      <p className="text-app-ink mb-6 text-sm">{t("danger.desc")}</p>

      <div className="space-y-4">
        {/* Transfer ownership */}
        {capabilities.transferOwnershipEnabled ? (
          <div className="border-app-danger bg-app-danger-soft rounded-lg border p-4">
            <p className="text-app-danger mb-2 text-sm font-semibold">
              {t("danger.transferTitle")}
            </p>
            <p className="text-app-ink mb-3 text-[13px]">
              {t("danger.transferDesc")}
            </p>
            <div className="flex flex-col gap-2 sm:flex-row">
              <Input
                type="text"
                value={transferTarget}
                onChange={(e) => setTransferTarget(e.target.value)}
                placeholder={t("danger.transferTarget")}
                disabled={isDangerBusy}
                aria-label={t("danger.transferTarget")}
                className="flex-1"
              />
              <Button
                disabled={!transferTarget.trim() || isDangerBusy}
                onClick={() => {
                  const target = transferTarget.trim();
                  const confirmed = window.confirm(
                    `Transfer ownership to user "${target}"? You will be downgraded to admin.`,
                  );
                  if (!confirmed) return;
                  setDangerState(null);
                  transferMutation.mutate(target);
                }}
                className="text-app-danger"
              >
                {transferMutation.isPending
                  ? t("danger.transferring")
                  : t("danger.transferBtn")}
              </Button>
            </div>
          </div>
        ) : (
          <UnavailableRow
            label={t("danger.transferTitle")}
            description={t("danger.transferUnavailableDesc")}
            notAvailableMsg={t("notAvailableMsg")}
            unavailableLabel={t("unavailable")}
          />
        )}

        {/* Archive workspace */}
        {capabilities.archiveEnabled ? (
          <div className="border-app-danger bg-app-danger-soft flex items-start justify-between gap-4 rounded-lg border px-4 py-3">
            <div>
              <p className="text-app-danger text-sm font-semibold">
                {t("danger.archiveTitle")}
              </p>
              <p className="text-app-ink text-[13px]">
                {t("danger.archiveDesc")}
              </p>
            </div>
            <Button
              disabled={isDangerBusy}
              onClick={() => {
                const confirmed = window.confirm(
                  "Archive this workspace? It will become read-only for all members.",
                );
                if (!confirmed) return;
                setDangerState(null);
                archiveMutation.mutate();
              }}
              size="sm"
              className="text-app-danger"
            >
              {archiveMutation.isPending
                ? t("danger.archiving")
                : t("danger.archiveBtn")}
            </Button>
          </div>
        ) : (
          <UnavailableRow
            label={t("danger.archiveTitle")}
            description={t("danger.archiveUnavailableDesc")}
            notAvailableMsg={t("notAvailableMsg")}
            unavailableLabel={t("unavailable")}
          />
        )}

        {/* Export workspace data */}
        {capabilities.exportEnabled ? (
          <div className="border-app-danger bg-app-danger-soft flex items-start justify-between gap-4 rounded-lg border px-4 py-3">
            <div>
              <p className="text-app-danger text-sm font-semibold">
                {t("danger.exportTitle")}
              </p>
              <p className="text-app-ink text-[13px]">
                {t("danger.exportDesc")}
              </p>
            </div>
            <Button
              disabled={isDangerBusy}
              onClick={() => {
                const confirmed = window.confirm(
                  "Request an export of all workspace data?",
                );
                if (!confirmed) return;
                setDangerState(null);
                exportMutation.mutate();
              }}
              size="sm"
              className="text-app-danger"
            >
              {exportMutation.isPending
                ? t("danger.requesting")
                : t("danger.exportBtn")}
            </Button>
          </div>
        ) : (
          <UnavailableRow
            label={t("danger.exportTitle")}
            description={t("danger.exportUnavailableDesc")}
            notAvailableMsg={t("notAvailableMsg")}
            unavailableLabel={t("unavailable")}
          />
        )}

        {/* Delete organization */}
        {capabilities.deleteEnabled ? (
          <div className="border-app-danger bg-app-danger-soft flex items-start justify-between gap-4 rounded-lg border px-4 py-3">
            <div>
              <p className="text-app-danger text-sm font-semibold">
                {t("danger.deleteTitle")}
              </p>
              <p className="text-app-ink text-[13px]">
                {t("danger.deleteDesc")}
              </p>
            </div>
            <Button
              disabled={isDangerBusy}
              onClick={() => {
                const orgName =
                  session?.organizationName ?? "this organization";
                const confirmed = window.confirm(
                  `Permanently delete "${orgName}"? All documents, chunks, vectors, chats, evaluations, and audit logs will be permanently removed. This cannot be undone.`,
                );
                if (!confirmed) return;
                setDangerState(null);
                deleteMutation.mutate();
              }}
              variant="danger"
              size="sm"
            >
              {deleteMutation.isPending
                ? t("danger.deleting")
                : t("danger.deleteBtn")}
            </Button>
          </div>
        ) : (
          <UnavailableRow
            label={t("danger.deleteTitle")}
            description={t("danger.deleteUnavailableDesc")}
            notAvailableMsg={t("notAvailableMsg")}
            unavailableLabel={t("unavailable")}
          />
        )}
      </div>

      {dangerState ? (
        <div className="mt-4">
          <SaveFeedback state={dangerState} />
        </div>
      ) : null}
    </section>
  );
}
