"use client";

import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { ScopeFields } from "@/components/admin/developers/scopes";
import { FormDrawer } from "@/components/admin/kit/FormDrawer";
import { Field } from "@/components/ui/Field";
import { Input, Textarea } from "@/components/ui/Input";
import {
  createApiKey,
  updateApiKey,
  VALID_SCOPES,
  type ApiKey,
  type ApiKeyCreated,
} from "@/lib/api/api-keys";
import { getApiErrorMessage } from "@/lib/api/errors";
import { isStepUpCancelledError } from "@/lib/auth/step-up";
import { useStepUp } from "@/lib/auth/use-step-up";

/** Creates a key, or changes the name and description of the given one. */
export function ApiKeyForm({
  apiKey,
  onClose,
  onSaved,
}: {
  apiKey: ApiKey | null;
  onClose: () => void;
  /** `created` holds the new secret; the parent shows it once. */
  onSaved: (created: ApiKeyCreated | null) => void;
}) {
  const t = useTranslations("adminApiKeys");
  const { runWithStepUp } = useStepUp();
  const [name, setName] = useState(apiKey?.name ?? "");
  const [description, setDescription] = useState(apiKey?.description ?? "");
  const [scopes, setScopes] = useState<ReadonlySet<string>>(new Set());

  const saveMutation = useMutation({
    mutationFn: async () => {
      const details = {
        name: name.trim(),
        description: description.trim() || null,
      };
      if (!apiKey) {
        return runWithStepUp(() =>
          createApiKey({ ...details, scopes: Array.from(scopes) }),
        );
      }
      await updateApiKey(apiKey.id, details);
      return null;
    },
    onSuccess: onSaved,
    // The answer holds the secret, so it must not stay in the cache.
    gcTime: 0,
  });

  return (
    <FormDrawer
      title={apiKey ? t("form.editTitle") : t("form.createTitle")}
      submitLabel={apiKey ? t("saveChanges") : t("createKey")}
      canSubmit={Boolean(name.trim())}
      pending={saveMutation.isPending}
      error={
        saveMutation.isError && !isStepUpCancelledError(saveMutation.error)
          ? getApiErrorMessage(saveMutation.error)
          : null
      }
      onSubmit={() => saveMutation.mutate()}
      onClose={onClose}
    >
      <Field label={t("form.name")} required>
        <Input
          data-overlay-autofocus="true"
          value={name}
          onChange={(event) => setName(event.target.value)}
          maxLength={256}
          placeholder={t("form.namePlaceholder")}
        />
      </Field>
      <Field label={t("form.description")}>
        <Textarea
          value={description}
          onChange={(event) => setDescription(event.target.value)}
          rows={2}
          maxLength={1024}
        />
      </Field>
      {apiKey ? null : (
        <ScopeFields
          legend={t("scopes")}
          hint={t("form.scopesHint")}
          scopes={VALID_SCOPES}
          selected={scopes}
          onChange={setScopes}
        />
      )}
    </FormDrawer>
  );
}
