"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { useForm, useWatch } from "react-hook-form";

import { useCollectionSearchList } from "@/components/collections/useCollectionSearchList";
import { LoadMoreFooter } from "@/components/pagination/LoadMoreFooter";
import { PickerSearchInput } from "@/components/pagination/PickerSearchInput";
import { FormDrawer } from "@/components/admin/kit/FormDrawer";
import { Disclosure } from "@/components/admin/kit/Section";
import {
  QueryView,
  useChangeError,
  useFieldError,
} from "@/components/protect/parts";
import { Checkbox } from "@/components/ui/Checkbox";
import { Field } from "@/components/ui/Field";
import { Input, Select } from "@/components/ui/Input";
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
      <p className="text-app-ink-subtle text-sm">
        {t("chosen", { count: selected.length })}
      </p>
      <QueryView query={list.query}>
        {() => (
          <div className="max-h-48 space-y-2 overflow-y-auto" tabIndex={0}>
            {list.items.map((item) => (
              <Checkbox
                key={item.collection_id}
                label={item.name}
                checked={selected.includes(item.collection_id)}
                onChange={(event) =>
                  onChange(
                    event.target.checked
                      ? [...selected, item.collection_id]
                      : selected.filter((id) => id !== item.collection_id),
                  )
                }
              />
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
  const common = useTranslations("common");
  const changeError = useChangeError();
  const fieldError = useFieldError();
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
  const choiceError = (message: string | undefined) =>
    message ? (
      <p role="alert" className="text-app-danger text-sm">
        {fieldError(message)}
      </p>
    ) : null;

  return (
    <FormDrawer
      title={policy ? t("policies.edit") : t("policies.create")}
      submitLabel={common("save")}
      canSubmit
      pending={save.isPending}
      error={changeError(save.error)}
      onSubmit={() => void form.handleSubmit((values) => save.mutate(values))()}
      onClose={onClose}
    >
      <Field label={t("common.name")} error={fieldError(errors.name?.message)}>
        <Input {...form.register("name")} />
      </Field>
      <fieldset className="space-y-2">
        <legend className="text-app-ink text-sm font-medium">
          {t("scan.detectors")}
        </legend>
        <QueryView query={detectors}>
          {(items) =>
            items.map((item) => (
              <Checkbox
                key={item.id}
                label={item.name}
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
            ))
          }
        </QueryView>
        {choiceError(errors.detector_ids?.message)}
      </fieldset>
      <Field label={t("scan.scope")}>
        <Select {...form.register("scope")}>
          {scopes.map((key) => (
            <option key={key} value={key}>
              {t(`scanScope.${key}`)}
            </option>
          ))}
        </Select>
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
      {choiceError(errors.collection_ids?.message)}
      <Field label={t("policies.action")} hint={t(`scanActionHelp.${action}`)}>
        <Select {...form.register("action")}>
          {SCAN_ACTIONS.map((key) => (
            <option key={key} value={key}>
              {t(`scanAction.${key}`)}
            </option>
          ))}
        </Select>
      </Field>
      <p className="text-app-ink-subtle text-sm">{t("scan.rescanHint")}</p>
      <Disclosure
        label={t("common.more")}
        defaultOpen={policy !== null || Boolean(errors.min_findings)}
      >
        <div className="space-y-5">
          <div className="grid gap-4 sm:grid-cols-2">
            <Field
              label={t("scan.minFindings")}
              error={fieldError(errors.min_findings?.message)}
            >
              <Input {...form.register("min_findings")} inputMode="numeric" />
            </Field>
            <Field label={t("threshold.min_confidence")}>
              <Select {...form.register("min_confidence")}>
                {(["medium", "high"] as const).map((key) => (
                  <option key={key} value={key}>
                    {t(`confidence.${key}`)}
                  </option>
                ))}
              </Select>
            </Field>
          </div>
          <Checkbox
            label={t("policies.enabled")}
            {...form.register("enabled")}
          />
        </div>
      </Disclosure>
    </FormDrawer>
  );
}
