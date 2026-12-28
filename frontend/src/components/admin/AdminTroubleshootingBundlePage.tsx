"use client";

import { useState, type FormEvent } from "react";
import { useMutation } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { ItemPicker } from "@/components/admin/access/ItemPicker";
import type { PickerOption } from "@/components/admin/kit/SearchPicker";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { PageContainer } from "@/components/templates/PageContainer";
import { Button } from "@/components/ui/Button";
import { Checkbox } from "@/components/ui/Checkbox";
import { Field } from "@/components/ui/Field";
import { FormSection } from "@/components/ui/FormSection";
import { Select } from "@/components/ui/Input";
import { PageHeader } from "@/components/ui/PageHeader";
import { getApiErrorMessage, isApiClientError } from "@/lib/api/errors";
import {
  DEFAULT_REDACTION_CONFIG,
  exportTroubleshootingBundle,
  type BundleRedactionConfig,
  type BundleSourceType,
} from "@/lib/api/troubleshooting-bundle";
import { useEffectivePermissions } from "@/lib/use-permissions";

const KINDS: readonly BundleSourceType[] = [
  "chat_message",
  "document",
  "connector_sync",
  "evaluation_run",
  "failed_job",
];
const LEAVE_OUT = [
  "redact_prompts",
  "redact_snippets",
  "redact_source_content",
  "redact_pii",
] as const satisfies readonly (keyof BundleRedactionConfig)[];

function download(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  URL.revokeObjectURL(url);
}

const fileName = (kind: BundleSourceType, format: "json" | "md") => {
  const time = new Date().toISOString().replace(/[:.]/g, "-").slice(0, 19);
  return `bundle_${kind}_${time}.${format}`;
};

/** Collects the details of one item in a file for support. */
export function AdminTroubleshootingBundlePage() {
  const t = useTranslations("adminTroubleshooting");
  const tNav = useTranslations("nav.items.troubleshooting");
  const { hasPermission, isLoading } = useEffectivePermissions();
  const [kind, setKind] = useState<BundleSourceType>("chat_message");
  const [item, setItem] = useState<PickerOption | null>(null);
  const [isMissing, setIsMissing] = useState(false);
  const [format, setFormat] = useState<"json" | "md">("json");
  const [rules, setRules] = useState(DEFAULT_REDACTION_CONFIG);

  const collect = useMutation({
    mutationFn: async ({ id }: PickerOption) => {
      const blob = await exportTroubleshootingBundle({
        source_type: kind,
        source_id: id,
        include_markdown: format === "md",
        redaction: rules,
      });
      const name = fileName(kind, format);
      download(blob, name);
      return name;
    },
  });

  if (!isLoading && !hasPermission("security_center:view")) {
    return (
      <PageContainer>
        <ForbiddenState />
      </PageContainer>
    );
  }

  const submit = (event: FormEvent) => {
    event.preventDefault();
    setIsMissing(!item);
    if (item) collect.mutate(item);
  };
  const setRule = (key: keyof BundleRedactionConfig, value: boolean) =>
    setRules((current) => ({ ...current, [key]: value }));

  return (
    <PageContainer width="narrow">
      <PageHeader title={tNav("label")} description={tNav("description")} />
      <form noValidate onSubmit={submit}>
        <FormSection title={t("about")}>
          <Field label={t("kind")}>
            <Select
              value={kind}
              onChange={(event) => {
                setKind(event.target.value as BundleSourceType);
                setItem(null);
                collect.reset();
              }}
            >
              {KINDS.map((option) => (
                <option key={option} value={option}>
                  {t(`kinds.${option}`)}
                </option>
              ))}
            </Select>
          </Field>
          <ItemPicker
            kind={kind}
            label={t("item")}
            hint={t(kind === "chat_message" ? "itemHintChat" : "itemHint")}
            error={isMissing && !item ? t("itemMissing") : null}
            required
            value={item}
            onSelect={setItem}
          />
        </FormSection>
        <FormSection title={t("leaveOut")} description={t("leaveOutHint")}>
          <div className="space-y-3">
            {LEAVE_OUT.map((key) => (
              <Checkbox
                key={key}
                label={t(`redact.${key}`)}
                checked={rules[key]}
                onChange={(event) => setRule(key, event.target.checked)}
              />
            ))}
            <Checkbox
              label={t("logs")}
              checked={!rules.include_redacted_logs}
              onChange={(event) =>
                setRule("include_redacted_logs", !event.target.checked)
              }
            />
          </div>
        </FormSection>
        <FormSection title={t("file")} description={t("contents")}>
          <Field label={t("format")}>
            <Select
              value={format}
              onChange={(event) =>
                setFormat(event.target.value as "json" | "md")
              }
            >
              <option value="json">{t("formats.json")}</option>
              <option value="md">{t("formats.md")}</option>
            </Select>
          </Field>
          <div className="space-y-3">
            <Button type="submit" variant="primary" loading={collect.isPending}>
              {t("download")}
            </Button>
            {collect.error ? (
              <p role="alert" className="text-app-danger text-sm">
                {isApiClientError(collect.error) && collect.error.status === 404
                  ? t("notFound")
                  : getApiErrorMessage(collect.error)}
              </p>
            ) : collect.data ? (
              <p role="status" className="text-app-ink text-sm break-words">
                {t("done", { name: collect.data })}
              </p>
            ) : null}
            <p className="text-app-ink-subtle text-sm">{t("audited")}</p>
          </div>
        </FormSection>
      </form>
    </PageContainer>
  );
}
