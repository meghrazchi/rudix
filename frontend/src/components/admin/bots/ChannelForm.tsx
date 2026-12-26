"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";

import { CollectionPicker } from "@/components/admin/bots/CollectionPicker";
import { FormDrawer } from "@/components/admin/kit/FormDrawer";
import { Disclosure } from "@/components/admin/kit/Section";
import { Field } from "@/components/ui/Field";
import { Input, Textarea } from "@/components/ui/Input";
import type { BotChannelScope } from "@/lib/api/bots";

const UUID_RE =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** Document IDs from free text, or null when one of them is not an ID. */
export function parseDocumentIds(raw: string): string[] | null {
  const parts = raw.split(/[\s,]+/).filter(Boolean);
  return parts.every((part) => UUID_RE.test(part))
    ? Array.from(new Set(parts))
    : null;
}

/** What people in one channel can search. */
export function ChannelForm({
  channel,
  taken,
  pending,
  error,
  onSubmit,
  onClose,
}: {
  channel: BotChannelScope | null;
  /** IDs of the other channels. */
  taken: readonly string[];
  pending: boolean;
  error: string | null;
  onSubmit: (channel: BotChannelScope) => void;
  onClose: () => void;
}) {
  const t = useTranslations("adminBots.channels");
  const [id, setId] = useState(channel?.channel_id ?? "");
  const [label, setLabel] = useState(channel?.label ?? "");
  const [collections, setCollections] = useState(channel?.collection_ids ?? []);
  const [documentText, setDocumentText] = useState(
    channel?.document_ids.join("\n") ?? "",
  );
  const documents = parseDocumentIds(documentText);
  const isTaken = taken.includes(id.trim());
  const isEmpty = collections.length === 0 && documents?.length === 0;
  return (
    <FormDrawer
      title={channel ? channel.label || channel.channel_id : t("add")}
      submitLabel={t(channel ? "save" : "add")}
      canSubmit={id.trim() !== "" && !isTaken && documents !== null && !isEmpty}
      pending={pending}
      error={error}
      onSubmit={() =>
        onSubmit({
          channel_id: id.trim(),
          label: label.trim() || null,
          // Kept: a new name must not take the scope label off the channel.
          scope_label_id: channel?.scope_label_id ?? null,
          collection_ids: collections,
          // The button is off while this is not a list of IDs.
          document_ids: documents as string[],
        })
      }
      onClose={onClose}
    >
      <Field
        label={t("id")}
        hint={t("idHint")}
        required
        error={isTaken ? t("taken") : null}
      >
        <Input
          dir="ltr"
          maxLength={255}
          disabled={channel !== null}
          value={id}
          onChange={(event) => setId(event.target.value)}
        />
      </Field>
      <Field label={t("name")} hint={t("nameHint")}>
        <Input
          maxLength={255}
          value={label}
          onChange={(event) => setLabel(event.target.value)}
        />
      </Field>
      <fieldset className="space-y-3">
        <legend className="text-app-ink text-sm font-medium">
          {t("collections")}
        </legend>
        <p className="text-app-ink-subtle text-sm">
          {t("chosen", { count: collections.length })}
        </p>
        <CollectionPicker selectedIds={collections} onChange={setCollections} />
      </fieldset>
      <Disclosure label={t("single")} defaultOpen={documentText.trim() !== ""}>
        <Field
          label={t("documents")}
          hint={t("documentsHint")}
          error={documents === null ? t("badDocuments") : null}
        >
          <Textarea
            rows={3}
            dir="ltr"
            value={documentText}
            onChange={(event) => setDocumentText(event.target.value)}
          />
        </Field>
      </Disclosure>
      {isEmpty ? (
        <p className="text-app-ink-muted text-sm">{t("chooseOne")}</p>
      ) : null}
    </FormDrawer>
  );
}
