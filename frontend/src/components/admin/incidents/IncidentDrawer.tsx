"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import {
  INCIDENT_SEVERITIES,
  INCIDENT_STATUSES,
  toServices,
  useRefreshIncidents,
} from "@/components/admin/incidents/incident-values";
import { RelativeDate } from "@/components/admin/insights/RelativeDate";
import { Button } from "@/components/ui/Button";
import { Checkbox } from "@/components/ui/Checkbox";
import { Field } from "@/components/ui/Field";
import { Input, Select, Textarea } from "@/components/ui/Input";
import { Drawer } from "@/components/ui/Overlay";
import { SectionState } from "@/components/ui/SectionState";
import { getApiErrorMessage } from "@/lib/api/errors";
import {
  addIncidentNote,
  getIncident,
  updateIncident,
  type IncidentDetail,
  type IncidentSeverity,
  type IncidentStatus,
  type IncidentSummary,
  type UpdateIncidentRequest,
} from "@/lib/api/incidents";
import { queryKeys } from "@/lib/api/query";

const FORM_ID = "incident-form";

/** One disruption: what happened so far, and the next update. */
export function IncidentDrawer({
  incident,
  onClose,
}: {
  incident: IncidentSummary;
  onClose: () => void;
}) {
  const t = useTranslations("adminStatus");
  const [saving, setSaving] = useState(false);
  const detail = useQuery({
    queryKey: queryKeys.admin.incidentDetail(incident.id),
    queryFn: () => getIncident(incident.id),
  });
  return (
    <Drawer
      open
      onClose={onClose}
      title={incident.title}
      footer={
        <>
          <Button onClick={onClose}>{t("actions.close")}</Button>
          <Button
            type="submit"
            form={FORM_ID}
            variant="primary"
            disabled={!detail.data}
            loading={saving}
          >
            {t("actions.save")}
          </Button>
        </>
      }
    >
      <SectionState
        isLoading={detail.isPending}
        error={detail.error}
        onRetry={() => void detail.refetch()}
      >
        {detail.data ? (
          <div className="space-y-6">
            <UpdateForm
              key={detail.data.updated_at}
              incident={detail.data}
              onSaving={setSaving}
            />
            <History incident={detail.data} />
          </div>
        ) : null}
      </SectionState>
    </Drawer>
  );
}

function UpdateForm({
  incident,
  onSaving,
}: {
  incident: IncidentDetail;
  onSaving: (saving: boolean) => void;
}) {
  const t = useTranslations("adminStatus");
  const queryClient = useQueryClient();
  const refresh = useRefreshIncidents();
  const [status, setStatus] = useState(incident.status);
  const [severity, setSeverity] = useState(incident.severity);
  const [note, setNote] = useState("");
  const [services, setServices] = useState(
    incident.affected_services.join(", "),
  );
  const [message, setMessage] = useState(incident.message ?? "");
  const [isPublic, setIsPublic] = useState(incident.is_public);

  const save = useMutation({
    mutationFn: async () => {
      const changes: UpdateIncidentRequest = {};
      if (severity !== incident.severity) {
        changes.severity = severity as IncidentSeverity;
      }
      if (isPublic !== incident.is_public) changes.is_public = isPublic;
      if (message.trim() !== (incident.message ?? "")) {
        changes.message = message.trim();
      }
      const named = toServices(services);
      if (named.join() !== incident.affected_services.join()) {
        changes.affected_services = named;
      }
      const moved =
        status === incident.status ? undefined : (status as IncidentStatus);
      const text = note.trim();
      // With a note, the new status belongs to that note in the history.
      if (moved && !text) changes.status = moved;
      if (Object.keys(changes).length > 0) {
        await updateIncident(incident.id, changes);
      }
      if (text) {
        await addIncidentNote(incident.id, {
          note: text,
          ...(moved ? { status_change: moved } : {}),
        });
      }
    },
    onMutate: () => onSaving(true),
    onSuccess: () => {
      setNote("");
      refresh();
      return queryClient.invalidateQueries({
        queryKey: queryKeys.admin.incidentDetail(incident.id),
      });
    },
    onSettled: () => onSaving(false),
  });

  return (
    <form
      id={FORM_ID}
      className="space-y-4"
      onSubmit={(event) => {
        event.preventDefault();
        save.mutate();
      }}
    >
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label={t("fields.status")}>
          <Select
            value={status}
            onChange={(event) => setStatus(event.target.value)}
          >
            {INCIDENT_STATUSES.map((value) => (
              <option key={value} value={value}>
                {t(`statuses.${value}`)}
              </option>
            ))}
          </Select>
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
      </div>
      <Field label={t("fields.note")} hint={t("drawer.noteHint")}>
        <Textarea
          rows={3}
          value={note}
          onChange={(event) => setNote(event.target.value)}
        />
      </Field>
      <Field label={t("fields.message")} hint={t("create.messageHint")}>
        <Textarea
          rows={2}
          value={message}
          onChange={(event) => setMessage(event.target.value)}
        />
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
      <Checkbox
        label={t("fields.showToEveryone")}
        checked={isPublic}
        onChange={(event) => setIsPublic(event.target.checked)}
      />
      {save.error ? (
        <p role="alert" className="text-app-danger text-sm">
          {getApiErrorMessage(save.error)}
        </p>
      ) : null}
    </form>
  );
}

function History({ incident }: { incident: IncidentDetail }) {
  const t = useTranslations("adminStatus");
  return (
    <section>
      <h3 className="text-app-ink text-sm font-semibold">
        {t("drawer.history")}
      </h3>
      <ol className="divide-app-border mt-2 divide-y">
        {incident.resolved_at ? (
          <Entry text={t("statuses.resolved")} when={incident.resolved_at} />
        ) : null}
        {(incident.notes ?? []).map((note) => (
          <Entry
            key={note.id}
            text={note.note}
            status={
              note.status_change ? t(`statuses.${note.status_change}`) : null
            }
            when={note.created_at}
          />
        ))}
        <Entry text={t("drawer.started")} when={incident.started_at} />
      </ol>
    </section>
  );
}

function Entry({
  text,
  status,
  when,
}: {
  text: string;
  status?: string | null;
  when: string;
}) {
  return (
    <li className="py-3">
      <p dir="auto" className="text-app-ink text-base whitespace-pre-wrap">
        {text}
      </p>
      <p className="text-app-ink-muted mt-0.5 text-sm">
        {status ? `${status}, ` : null}
        <RelativeDate value={when} />
      </p>
    </li>
  );
}
