"use client";

import { Button } from "@/components/ui/Button";
import { Input, Select } from "@/components/ui/Input";
import { zodResolver } from "@hookform/resolvers/zod";
import { FileStack } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useForm } from "react-hook-form";
import { useTranslations } from "next-intl";

import { ErrorState } from "@/components/states/ErrorState";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { LoadingState } from "@/components/states/LoadingState";
import {
  DeploymentControlledBadge,
  FieldLabel,
  SaveFeedback,
  ToggleSwitch,
  ingestionDefaultsSchema,
  ingestionToForm,
  toList,
  toNullableNumber,
  type IngestionDefaultsFormValues,
  type SaveState,
} from "@/components/settings/organization/orgSettingsShared";
import { getApiErrorMessage } from "@/lib/api/errors";
import {
  getIngestionDefaults,
  isOrganizationEndpointUnavailableError,
  updateIngestionDefaults,
  type getOrganizationCapabilities,
} from "@/lib/api/organization";
import { queryKeys } from "@/lib/api/query";

export function IngestionDefaultsSection({
  capabilities,
  isAdmin,
}: {
  capabilities: ReturnType<typeof getOrganizationCapabilities>;
  isAdmin: boolean;
}) {
  const t = useTranslations("settings.organization");

  const [ingestionSaveState, setIngestionSaveState] = useState<SaveState>(null);
  const ingestionLastSavedRef = useRef<IngestionDefaultsFormValues | null>(
    null,
  );

  const defaultIngestionValues: IngestionDefaultsFormValues = {
    allowedFileTypes: "",
    maxUploadSizeMb: "",
    maxPageCount: "",
    duplicateHandling: "skip",
    autoIndex: true,
    reindexPolicy: "on_update",
    retryPolicy: "once",
    defaultMetadataTags: "",
  };

  const ingestionForm = useForm<IngestionDefaultsFormValues>({
    resolver: zodResolver(ingestionDefaultsSchema),
    defaultValues: defaultIngestionValues,
    mode: "onSubmit",
  });

  const ingestionQuery = useQuery({
    queryKey: queryKeys.organization.ingestion,
    queryFn: getIngestionDefaults,
    enabled: capabilities.ingestionEnabled && isAdmin,
    retry: false,
  });

  useEffect(() => {
    if (!ingestionQuery.data) return;
    const values = ingestionToForm(ingestionQuery.data);
    ingestionLastSavedRef.current = values;
    ingestionForm.reset(values);
  }, [ingestionForm, ingestionQuery.data]);

  const ingestionSaveMutation = useMutation({
    mutationFn: (values: IngestionDefaultsFormValues) =>
      updateIngestionDefaults({
        allowed_file_types: toList(values.allowedFileTypes),
        max_upload_size_mb: toNullableNumber(values.maxUploadSizeMb),
        max_page_count: toNullableNumber(values.maxPageCount),
        duplicate_handling: values.duplicateHandling,
        auto_index: values.autoIndex,
        reindex_policy: values.reindexPolicy,
        retry_policy: values.retryPolicy,
        default_metadata_tags: toList(values.defaultMetadataTags),
      }),
    onSuccess: (updated) => {
      const values = ingestionToForm(updated);
      ingestionLastSavedRef.current = values;
      ingestionForm.reset(values);
      setIngestionSaveState({
        tone: "success",
        message: t("ingestion.saved"),
      });
    },
    onError: (error) => {
      setIngestionSaveState({
        tone: "error",
        message: getApiErrorMessage(error),
      });
    },
  });

  async function handleSaveIngestion(): Promise<void> {
    setIngestionSaveState(null);
    const valid = await ingestionForm.trigger();
    if (!valid) return;
    ingestionSaveMutation.mutate(ingestionForm.getValues());
  }

  function handleDiscardIngestion(): void {
    const last = ingestionLastSavedRef.current ?? defaultIngestionValues;
    ingestionForm.reset(last);
    setIngestionSaveState(null);
  }

  const watchedAutoIndex = ingestionForm.watch("autoIndex");

  return (
    <section
      className="border-app-border bg-app-surface rounded-lg border p-6"
      aria-label="Document and ingestion defaults section"
    >
      <div className="mb-6 flex items-center justify-between">
        <div className="flex items-center gap-3">
          <FileStack size={20} className="text-app-accent" aria-hidden="true" />
          <h2 className="text-app-ink text-lg font-semibold">
            {t("ingestion.title")}
          </h2>
        </div>
        {!capabilities.ingestionEnabled && (
          <DeploymentControlledBadge label={t("deploymentControlled")} />
        )}
      </div>

      {!capabilities.ingestionEnabled ||
      isOrganizationEndpointUnavailableError(ingestionQuery.error) ? (
        <p className="text-app-ink-muted text-sm">
          {t("ingestion.unavailable")}
        </p>
      ) : !isAdmin ? (
        <ForbiddenState
          compact
          title={t("ingestion.restrictedTitle")}
          description={t("ingestion.restrictedDesc")}
          backHref="/dashboard"
          backLabel={t("backToDashboard")}
        />
      ) : ingestionQuery.isLoading ? (
        <LoadingState compact title={t("ingestion.loading")} />
      ) : ingestionQuery.isError ? (
        <ErrorState
          compact
          error={ingestionQuery.error}
          description={getApiErrorMessage(ingestionQuery.error)}
          onRetry={() => {
            void ingestionQuery.refetch();
          }}
        />
      ) : (
        <div className="space-y-4">
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <div className="space-y-1">
              <FieldLabel htmlFor="ing-file-types">
                {t("ingestion.allowedFileTypes")}
              </FieldLabel>
              <Input
                id="ing-file-types"
                {...ingestionForm.register("allowedFileTypes")}
                placeholder="pdf, docx, txt"
              />
              <p className="text-app-ink-muted text-[13px]">
                {t("commaSeparated")}
              </p>
            </div>

            <div className="space-y-1">
              <FieldLabel htmlFor="ing-max-size">
                {t("ingestion.maxUploadSizeMb")}
              </FieldLabel>
              <Input
                id="ing-max-size"
                type="number"
                min={1}
                {...ingestionForm.register("maxUploadSizeMb")}
                placeholder="50"
              />
            </div>

            <div className="space-y-1">
              <FieldLabel htmlFor="ing-max-pages">
                {t("ingestion.maxPageCount")}
              </FieldLabel>
              <Input
                id="ing-max-pages"
                type="number"
                min={1}
                {...ingestionForm.register("maxPageCount")}
                placeholder="500"
              />
            </div>

            <div className="space-y-1">
              <FieldLabel htmlFor="ing-duplicate">
                {t("ingestion.duplicateHandling")}
              </FieldLabel>
              <Select
                id="ing-duplicate"
                {...ingestionForm.register("duplicateHandling")}
              >
                <option value="skip">{t("ingestion.dupSkip")}</option>
                <option value="replace">{t("ingestion.dupReplace")}</option>
                <option value="allow">{t("ingestion.dupAllow")}</option>
              </Select>
            </div>

            <div className="space-y-1">
              <FieldLabel htmlFor="ing-reindex">
                {t("ingestion.reindexPolicy")}
              </FieldLabel>
              <Select
                id="ing-reindex"
                {...ingestionForm.register("reindexPolicy")}
              >
                <option value="on_update">
                  {t("ingestion.reindexOnUpdate")}
                </option>
                <option value="manual">{t("ingestion.reindexManual")}</option>
              </Select>
            </div>

            <div className="space-y-1">
              <FieldLabel htmlFor="ing-retry">
                {t("ingestion.retryPolicy")}
              </FieldLabel>
              <Select id="ing-retry" {...ingestionForm.register("retryPolicy")}>
                <option value="never">{t("ingestion.retryNever")}</option>
                <option value="once">{t("ingestion.retryOnce")}</option>
                <option value="three_times">{t("ingestion.retryThree")}</option>
              </Select>
            </div>
          </div>

          <div className="space-y-1">
            <FieldLabel htmlFor="ing-metadata-tags">
              {t("ingestion.defaultMetadataTags")}
            </FieldLabel>
            <Input
              id="ing-metadata-tags"
              {...ingestionForm.register("defaultMetadataTags")}
              placeholder="internal, knowledge-base"
            />
            <p className="text-app-ink-muted text-[13px]">
              {t("commaSeparated")}
            </p>
          </div>

          <div className="border-app-border bg-app-surface flex items-center justify-between rounded-lg border p-4">
            <div>
              <label
                htmlFor="ing-auto-index"
                className="text-app-ink text-sm font-semibold"
              >
                {t("ingestion.autoIndex")}
              </label>
              <p className="text-app-ink text-[13px]">
                {t("ingestion.autoIndexDesc")}
              </p>
            </div>
            <ToggleSwitch
              id="ing-auto-index"
              checked={watchedAutoIndex}
              onChange={(v) =>
                ingestionForm.setValue("autoIndex", v, {
                  shouldDirty: true,
                })
              }
            />
          </div>

          <div className="flex items-center justify-end gap-3">
            <SaveFeedback state={ingestionSaveState} />
            <Button
              onClick={handleDiscardIngestion}
              disabled={ingestionSaveMutation.isPending}
            >
              {t("discard")}
            </Button>
            <Button
              onClick={() => {
                void handleSaveIngestion();
              }}
              disabled={ingestionSaveMutation.isPending}
              aria-label={t("ingestion.saveAriaLabel")}
              variant="primary"
            >
              {ingestionSaveMutation.isPending
                ? t("saving")
                : t("ingestion.save")}
            </Button>
          </div>
        </div>
      )}
    </section>
  );
}
