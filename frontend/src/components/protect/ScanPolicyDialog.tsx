"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { useForm, useWatch } from "react-hook-form";

import { useCollectionSearchList } from "@/components/collections/useCollectionSearchList";
import { LoadMoreFooter } from "@/components/pagination/LoadMoreFooter";
import { PickerSearchInput } from "@/components/pagination/PickerSearchInput";
import {
  Field,
  FormActions,
  INPUT,
  Overlay,
  QueryView,
} from "@/components/protect/ui";
import {
  listContentDetectors,
  saveScanPolicy,
} from "@/lib/api/content-protection";
import { protectKeys } from "@/lib/api/protect-keys";
import {
  SCAN_ACTIONS,
  SCAN_SCOPES,
  type ScanPolicy,
} from "@/lib/schemas/content-protection";
import {
  scanPolicyBody,
  scanPolicyFormSchema,
  type ScanPolicyFormValues,
} from "@/lib/schemas/protect-forms";

function initialValues(policy: ScanPolicy | null): ScanPolicyFormValues {
  if (!policy) {
    return {
      name: "",
      enabled: true,
      detector_ids: [],
      scope: "all",
      collection_ids: [],
      source_ids: [],
      action: "warn",
      min_findings: "1",
      min_confidence: "medium",
    };
  }
  return {
    name: policy.name,
    enabled: policy.enabled,
    detector_ids: policy.detector_ids,
    scope: policy.scope,
    collection_ids: policy.collection_ids,
    source_ids: policy.source_ids,
    action: policy.action,
    min_findings: String(policy.min_findings),
    min_confidence: policy.min_confidence === "high" ? "high" : "medium",
  };
}

function CollectionChoice({
  selected,
  onChange,
}: {
  selected: string[];
  onChange: (ids: string[]) => void;
}) {
  const t = useTranslations("protect.scan");
  const list = useCollectionSearchList({ scope: "protect-scan-policy" });
  return (
    <div className="space-y-2">
      <PickerSearchInput
        value={list.search}
        onChange={list.setSearch}
        placeholder={t("searchCollections")}
        ariaLabel={t("searchCollections")}
      />
      {/* Chosen collections that are not on this page stay chosen. */}
      <p className="text-app-ink-muted text-xs">
        {t("chosen", { count: selected.length })}
      </p>
      <QueryView query={list.query}>
        {() => (
          <div className="max-h-48 overflow-y-auto" tabIndex={0}>
            {list.items.map((item) => (
              <label
                key={item.collection_id}
                className="flex items-center gap-2 text-sm"
              >
                <input
                  type="checkbox"
                  checked={selected.includes(item.collection_id)}
                  onChange={(event) =>
                    onChange(
                      event.target.checked
                        ? [...selected, item.collection_id]
                        : selected.filter((id) => id !== item.collection_id),
                    )
                  }
                />
                {item.name}
              </label>
            ))}
            <LoadMoreFooter
              shown={list.items.length}
              total={list.total}
              hasMore={list.hasMore}
              isLoadingMore={list.isLoadingMore}
              onLoadMore={list.loadMore}
            />
          </div>
        )}
      </QueryView>
    </div>
  );
}

export function ScanPolicyDialog({
  policy,
  onClose,
}: {
  policy: ScanPolicy | null;
  onClose: () => void;
}) {
  const t = useTranslations("protect");
  const queryClient = useQueryClient();
  const detectors = useQuery({
    queryKey: protectKeys.detectors,
    queryFn: listContentDetectors,
  });
  const form = useForm<ScanPolicyFormValues>({
    resolver: zodResolver(scanPolicyFormSchema),
    defaultValues: initialValues(policy),
  });
  const [scope, action, chosenDetectors, chosenCollections] = useWatch({
    control: form.control,
    name: ["scope", "action", "detector_ids", "collection_ids"],
  });
  const { errors } = form.formState;
  const save = useMutation({
    mutationFn: (values: ScanPolicyFormValues) =>
      saveScanPolicy(policy, scanPolicyBody(values)),
    onSuccess: async () => {
      await Promise.all(
        [protectKeys.scanPolicies, protectKeys.scanInsights].map((queryKey) =>
          queryClient.invalidateQueries({ queryKey }),
        ),
      );
      onClose();
    },
  });
  // Connector sources have no names in the API; such a policy keeps its sources.
  const scopes = SCAN_SCOPES.filter(
    (key) => key !== "connector_sources" || policy?.scope === key,
  );
  const fieldError = (message: string | undefined) =>
    message ? (
      <p className="text-app-danger text-xs">{t(`validation.${message}`)}</p>
    ) : null;

  return (
    <Overlay
      title={policy ? t("policies.edit") : t("policies.create")}
      onClose={onClose}
    >
      <form
        className="space-y-4"
        noValidate
        onSubmit={form.handleSubmit((values) => save.mutate(values))}
      >
        <Field label={t("common.name")} error={errors.name?.message}>
          {(control) => (
            <input {...control} {...form.register("name")} className={INPUT} />
          )}
        </Field>
        <fieldset className="space-y-1">
          <legend className="text-sm font-semibold">
            {t("scan.detectors")}
          </legend>
          <QueryView query={detectors}>
            {(items) =>
              items.map((item) => (
                <label
                  key={item.id}
                  className="flex items-center gap-2 text-sm"
                >
                  <input
                    type="checkbox"
                    checked={chosenDetectors.includes(item.id)}
                    onChange={(event) =>
                      form.setValue(
                        "detector_ids",
                        event.target.checked
                          ? [...chosenDetectors, item.id]
                          : chosenDetectors.filter((id) => id !== item.id),
                        { shouldValidate: form.formState.isSubmitted },
                      )
                    }
                  />
                  {item.name}
                </label>
              ))
            }
          </QueryView>
          {fieldError(errors.detector_ids?.message)}
        </fieldset>
        <Field label={t("scan.scope")}>
          {(control) => (
            <select {...control} {...form.register("scope")} className={INPUT}>
              {scopes.map((key) => (
                <option key={key} value={key}>
                  {t(`scanScope.${key}`)}
                </option>
              ))}
            </select>
          )}
        </Field>
        {scope === "collections" ? (
          <CollectionChoice
            selected={chosenCollections}
            onChange={(ids) =>
              form.setValue("collection_ids", ids, {
                shouldValidate: form.formState.isSubmitted,
              })
            }
          />
        ) : null}
        {fieldError(errors.collection_ids?.message)}
        <Field
          label={t("policies.action")}
          hint={t(`scanActionHelp.${action}`)}
        >
          {(control) => (
            <select {...control} {...form.register("action")} className={INPUT}>
              {SCAN_ACTIONS.map((key) => (
                <option key={key} value={key}>
                  {t(`scanAction.${key}`)}
                </option>
              ))}
            </select>
          )}
        </Field>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field
            label={t("scan.minFindings")}
            error={errors.min_findings?.message}
          >
            {(control) => (
              <input
                {...control}
                {...form.register("min_findings")}
                inputMode="numeric"
                className={INPUT}
              />
            )}
          </Field>
          <Field label={t("threshold.min_confidence")}>
            {(control) => (
              <select
                {...control}
                {...form.register("min_confidence")}
                className={INPUT}
              >
                {(["medium", "high"] as const).map((key) => (
                  <option key={key} value={key}>
                    {t(`confidence.${key}`)}
                  </option>
                ))}
              </select>
            )}
          </Field>
        </div>
        <label className="flex items-center gap-2 text-sm font-semibold">
          <input type="checkbox" {...form.register("enabled")} />
          {t("policies.enabled")}
        </label>
        <p className="text-app-ink-muted text-xs">{t("scan.rescanHint")}</p>
        <FormActions
          pending={save.isPending}
          error={save.error}
          onCancel={onClose}
        />
      </form>
    </Overlay>
  );
}
