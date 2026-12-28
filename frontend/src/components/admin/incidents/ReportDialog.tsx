"use client";

import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import {
  INCIDENT_SEVERITIES,
  toServices,
  useRefreshIncidents,
} from "@/components/admin/incidents/incident-values";
import { Button } from "@/components/ui/Button";
import { Checkbox } from "@/components/ui/Checkbox";
import { Field } from "@/components/ui/Field";
import { Input, Select, Textarea } from "@/components/ui/Input";
import { Dialog } from "@/components/ui/Overlay";
import { getApiErrorMessage } from "@/lib/api/errors";
import { createIncident, type IncidentSeverity } from "@/lib/api/incidents";

/** Reports a new disruption, for admins only or for everyone. */
export function ReportDialog({ onClose }: { onClose: () => void }) {
  const t = useTranslations("adminStatus");
  const refresh = useRefreshIncidents();
  const [title, setTitle] = useState("");
  const [severity, setSeverity] = useState<string>("medium");
  const [services, setServices] = useState("");
  const [message, setMessage] = useState("");
  const [isPublic, setIsPublic] = useState(false);
  const create = useMutation({
    mutationFn: () =>
      createIncident({
        title: title.trim(),
        severity: severity as IncidentSeverity,
        affected_services: toServices(services),
        message: message.trim() || null,
        is_public: isPublic,
      }),
    onSuccess: () => {
      refresh();
      onClose();
    },
  });
  return (
    <Dialog
      open
      onClose={onClose}
      title={t("create.title")}
      footer={
        <>
          <Button onClick={onClose}>{t("actions.cancel")}</Button>
          <Button
            variant="primary"
            disabled={!title.trim()}
            loading={create.isPending}
            onClick={() => create.mutate()}
          >
            {t("actions.report")}
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <Field label={t("fields.title")} required>
          <Input
            value={title}
            onChange={(event) => setTitle(event.target.value)}
          />
        </Field>
        <Field label={t("fields.severity")}>
          <Select
            value={severity}
            onChange={(event) => setSeverity(event.target.value)}
          >
            {INCIDENT_SEVERITIES.map((value) => (
              <option key={value} value={value}>
                {t(`severities.${value}`)}
              </option>
            ))}
          </Select>
        </Field>
        <Field
          label={t("fields.affectedServices")}
          hint={t("create.servicesHint")}
        >
          <Input
            value={services}
            onChange={(event) => setServices(event.target.value)}
          />
        </Field>
        <Field label={t("fields.message")} hint={t("create.messageHint")}>
          <Textarea
            rows={3}
            value={message}
            onChange={(event) => setMessage(event.target.value)}
          />
        </Field>
        <Checkbox
          label={t("fields.showToEveryone")}
          checked={isPublic}
          onChange={(event) => setIsPublic(event.target.checked)}
        />
        {create.error ? (
          <p role="alert" className="text-app-danger text-sm">
            {getApiErrorMessage(create.error)}
          </p>
        ) : null}
      </div>
    </Dialog>
  );
}
