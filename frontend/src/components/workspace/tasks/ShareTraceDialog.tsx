"use client";

import { useEffect, useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { Check, Copy } from "lucide-react";
import { useLocale, useTranslations } from "next-intl";

import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { IconButton } from "@/components/ui/IconButton";
import { Input, Select } from "@/components/ui/Input";
import { Dialog } from "@/components/ui/Overlay";
import type { SupportedLocale } from "@/i18n/routing";
import {
  shareAgentRunTrace,
  type AgentTraceShareResponse,
} from "@/lib/api/agent";
import { getApiErrorMessage } from "@/lib/api/errors";
import { formatDateTime } from "@/lib/i18n-format";

const EXPIRY_HOURS = [24, 48, 168, 720] as const;
const COPIED_MS = 2_000;

function LinkCreated({
  link,
  onClose,
}: {
  link: AgentTraceShareResponse;
  onClose: () => void;
}) {
  const t = useTranslations("agentWorkspace.trace.share");
  const locale = useLocale() as SupportedLocale;
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    if (!copied) return;
    const id = window.setTimeout(() => setCopied(false), COPIED_MS);
    return () => window.clearTimeout(id);
  }, [copied]);

  return (
    <Dialog
      open
      onClose={onClose}
      title={t("createdTitle")}
      description={t("createdDescription", {
        date: formatDateTime(link.expires_at, locale),
      })}
      footer={
        <Button variant="primary" onClick={onClose}>
          {t("done")}
        </Button>
      }
    >
      <div className="border-app-border flex items-center gap-2 rounded-lg border px-3 py-1.5">
        <bdi className="min-w-0 flex-1 font-mono text-xs break-all">
          {link.share_url}
        </bdi>
        <IconButton
          size="sm"
          label={t(copied ? "copied" : "copy")}
          icon={
            copied ? (
              <Check aria-hidden="true" className="h-4 w-4" />
            ) : (
              <Copy aria-hidden="true" className="h-4 w-4" />
            )
          }
          onClick={() =>
            void navigator.clipboard
              .writeText(link.share_url)
              .then(() => setCopied(true))
          }
        />
      </div>
    </Dialog>
  );
}

/** Makes a link that ends by itself, then shows it for copying. */
export function ShareTraceDialog({
  runId,
  onClose,
}: {
  runId: string;
  onClose: () => void;
}) {
  const t = useTranslations("agentWorkspace.trace.share");
  const [label, setLabel] = useState("");
  const [hours, setHours] = useState(48);
  const share = useMutation({
    mutationFn: () =>
      shareAgentRunTrace(runId, {
        label: label.trim() || null,
        expires_in_hours: hours,
      }),
  });

  if (share.data) return <LinkCreated link={share.data} onClose={onClose} />;
  return (
    <Dialog
      open
      onClose={onClose}
      title={t("title")}
      description={t("description")}
      footer={
        <>
          <Button onClick={onClose}>{t("cancel")}</Button>
          <Button
            variant="primary"
            loading={share.isPending}
            onClick={() => share.mutate()}
          >
            {t(share.isPending ? "creating" : "create")}
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <Field label={t("label")}>
          <Input
            data-overlay-autofocus="true"
            value={label}
            maxLength={200}
            placeholder={t("labelPlaceholder")}
            onChange={(event) => setLabel(event.target.value)}
          />
        </Field>
        <Field label={t("expiresIn")}>
          <Select
            value={hours}
            onChange={(event) => setHours(Number(event.target.value))}
          >
            {EXPIRY_HOURS.map((value) => (
              <option key={value} value={value}>
                {value > 48
                  ? t("days", { count: value / 24 })
                  : t("hours", { count: value })}
              </option>
            ))}
          </Select>
        </Field>
        {share.isError ? (
          <p role="alert" className="text-app-danger text-sm">
            {getApiErrorMessage(share.error)}
          </p>
        ) : null}
      </div>
    </Dialog>
  );
}
