"use client";

import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { FormDrawer } from "@/components/admin/kit/FormDrawer";
import { Disclosure } from "@/components/admin/kit/Section";
import { useEventName } from "@/components/admin/webhooks/events";
import { Checkbox } from "@/components/ui/Checkbox";
import { Field } from "@/components/ui/Field";
import { Input, Textarea } from "@/components/ui/Input";
import { getApiErrorMessage } from "@/lib/api/errors";
import {
  createWebhook,
  updateWebhook,
  WEBHOOK_EVENT_TYPES,
  type Webhook,
  type WebhookCreated,
} from "@/lib/api/webhooks";

/** Creates a webhook, or changes the given one. */
export function WebhookForm({
  webhook,
  onClose,
  onSaved,
}: {
  webhook: Webhook | null;
  onClose: () => void;
  /** `created` holds the new secret; the parent shows it once. */
  onSaved: (created: WebhookCreated | null) => void;
}) {
  const t = useTranslations("adminWebhooks");
  const eventName = useEventName();
  const [name, setName] = useState(webhook?.name ?? "");
  const [description, setDescription] = useState(webhook?.description ?? "");
  const [url, setUrl] = useState(webhook?.url ?? "");
  const [events, setEvents] = useState<ReadonlySet<string>>(
    new Set(webhook?.event_types ?? []),
  );
  const [isActive, setIsActive] = useState(webhook?.status !== "disabled");
  const [attempts, setAttempts] = useState(
    webhook?.retry_policy.max_attempts ?? 5,
  );
  const [wait, setWait] = useState(webhook?.retry_policy.backoff_seconds ?? 60);

  const saveMutation = useMutation({
    mutationFn: async () => {
      const details = {
        name: name.trim(),
        description: description.trim() || null,
        url: url.trim(),
        event_types: Array.from(events),
        retry_policy: { max_attempts: attempts, backoff_seconds: wait },
      };
      if (!webhook) return createWebhook(details);
      await updateWebhook(webhook.id, {
        ...details,
        status: isActive ? "active" : "disabled",
      });
      return null;
    },
    onSuccess: onSaved,
    // The answer holds the secret, so it must not stay in the cache.
    gcTime: 0,
  });

  return (
    <FormDrawer
      title={webhook ? t("form.editTitle") : t("form.createTitle")}
      submitLabel={webhook ? t("form.save") : t("add")}
      canSubmit={Boolean(name.trim() && url.trim())}
      pending={saveMutation.isPending}
      error={
        saveMutation.isError ? getApiErrorMessage(saveMutation.error) : null
      }
      onSubmit={() => saveMutation.mutate()}
      onClose={onClose}
    >
      {webhook ? (
        <Checkbox
          label={t("form.active")}
          checked={isActive}
          onChange={(event) => setIsActive(event.target.checked)}
        />
      ) : null}
      <Field label={t("name")} required>
        <Input
          data-overlay-autofocus="true"
          value={name}
          onChange={(event) => setName(event.target.value)}
          maxLength={256}
        />
      </Field>
      <Field label={t("form.url")} required>
        <Input
          type="url"
          dir="ltr"
          value={url}
          onChange={(event) => setUrl(event.target.value)}
          maxLength={2048}
          placeholder="https://example.com/webhook"
        />
      </Field>
      <fieldset>
        <legend className="text-app-ink mb-3 text-sm font-medium">
          {t("form.events")}
        </legend>
        <div className="space-y-2.5">
          {WEBHOOK_EVENT_TYPES.map((type) => (
            <Checkbox
              key={type}
              label={eventName(type)}
              checked={events.has(type)}
              onChange={(event) => {
                const next = new Set(events);
                if (event.target.checked) next.add(type);
                else next.delete(type);
                setEvents(next);
              }}
            />
          ))}
        </div>
      </fieldset>
      <Field label={t("form.description")}>
        <Textarea
          value={description}
          onChange={(event) => setDescription(event.target.value)}
          rows={2}
          maxLength={1024}
        />
      </Field>
      <Disclosure label={t("form.retries")}>
        <div className="grid grid-cols-2 gap-4">
          <Field label={t("form.maxAttempts")}>
            <Input
              type="number"
              min={1}
              max={10}
              value={attempts}
              onChange={(event) => setAttempts(Number(event.target.value))}
            />
          </Field>
          <Field label={t("form.backoff")}>
            <Input
              type="number"
              min={1}
              max={3600}
              value={wait}
              onChange={(event) => setWait(Number(event.target.value))}
            />
          </Field>
        </div>
      </Disclosure>
    </FormDrawer>
  );
}
