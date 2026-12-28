"use client";

import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import {
  buildConfigFieldState,
  buildProviderConfig,
  fieldLabel,
  validateConfigField,
} from "@/components/connectors/setup/configHelpers";
import { Disclosure } from "@/components/connectors/setup/Disclosure";
import {
  SettingField,
  type SettingValue,
} from "@/components/connectors/setup/SettingField";
import { SourcePicker } from "@/components/connectors/setup/SourcePicker";
import { StatusText } from "@/components/documents/StatusText";
import { Button } from "@/components/ui/Button";
import {
  saveConnectorSettings,
  type ConnectorSetup,
} from "@/lib/api/connector-setup";
import { getApiErrorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query";

// Advanced settings that are a choice too, typed in instead of picked. Without any choice these
// connectors sync nothing.
const TYPED_CHOICES: Partial<Record<string, string[]>> = {
  "microsoft-sharepoint-onedrive": ["drive_ids", "folder_ids"],
};

/** Pick what to sync and start; everything else has a default. */
export function ConnectionSetup({
  connectionId,
  providerKey,
  providerName,
  setup,
}: {
  connectionId: string;
  providerKey: string;
  providerName: string;
  setup: ConnectorSetup;
}) {
  const t = useTranslations("connectors.detail.setup");
  const tFields = useTranslations("connectors.setup.fields");
  const queryClient = useQueryClient();
  const choice = setup.fields.find((field) => field.step === "choose");
  const advanced = setup.fields.filter((field) => field.step === "advanced");
  const schema = {
    type: "object" as const,
    properties: Object.fromEntries(
      advanced.map((field) => [field.name, field.definition]),
    ),
  };
  const stored = buildConfigFieldState(schema, setup.values);
  const chosen = choice ? setup.values[choice.name] : undefined;
  const [selected, setSelected] = useState<string[]>(
    Array.isArray(chosen) ? chosen.map(String) : [],
  );
  const [values, setValues] = useState<Record<string, SettingValue>>(stored);
  const choiceKey = `${providerKey}.${choice?.name}.label`;
  const typedChoices = TYPED_CHOICES[providerKey];
  const isTyped = typedChoices?.some((name) =>
    String(values[name] ?? "").trim(),
  );
  const isFirst = !setup.confirmed || !setup.complete;
  const noteKey = `notes.${providerKey}`;
  const warnings = [...(t.has(noteKey) ? [t(noteKey)] : []), ...setup.warnings];
  // A connection from before there was a list syncs everything and may go on so.
  const syncsAll =
    choice !== undefined &&
    !typedChoices &&
    !isFirst &&
    !(Array.isArray(chosen) && chosen.length > 0);
  const isValid =
    (!choice || syncsAll || isTyped || selected.length > 0) &&
    advanced.every(
      ({ name, definition, required }) =>
        !validateConfigField(name, definition, values[name], required),
    );

  const save = useMutation({
    mutationFn: () => {
      // Only what was changed: untouched settings keep following the default.
      const changed = Object.fromEntries(
        Object.entries(values).filter(
          ([name, value]) => value !== stored[name],
        ),
      );
      return saveConnectorSettings(connectionId, {
        ...buildProviderConfig(schema, changed),
        ...(choice && !(syncsAll && selected.length === 0)
          ? { [choice.name]: selected }
          : {}),
      });
    },
    onSuccess: () =>
      Promise.all(
        [
          queryKeys.connectorSetup(connectionId),
          queryKeys.connectorPermissionReview(connectionId),
          queryKeys.connectorSyncJobs(connectionId),
          queryKeys.connectorSyncRuns(connectionId),
          queryKeys.connectorConnection(connectionId),
        ].map((queryKey) => queryClient.invalidateQueries({ queryKey })),
      ),
  });

  return (
    <section
      aria-labelledby="connection-setup-title"
      className="max-w-2xl space-y-6 text-sm"
    >
      <div>
        <h2
          id="connection-setup-title"
          className="text-app-ink text-base font-semibold"
        >
          {t(choice ? "chooseTitle" : "readyTitle")}
        </h2>
        <p className="text-app-ink-muted mt-1">
          {t(
            syncsAll
              ? "everythingDescription"
              : choice
                ? "chooseDescription"
                : "readyDescription",
            { provider: providerName },
          )}
        </p>
      </div>
      {choice ? (
        <SourcePicker
          connectionId={connectionId}
          label={
            tFields.has(choiceKey)
              ? tFields(choiceKey)
              : fieldLabel(choice.name, choice.definition)
          }
          selected={selected}
          onChange={setSelected}
        />
      ) : null}
      {advanced.length > 0 ? (
        <Disclosure title={t("advanced")} subtitle={t("advancedDescription")}>
          {advanced.map(({ name, definition, required }) => (
            <SettingField
              key={name}
              providerKey={providerKey}
              name={name}
              definition={definition}
              required={required}
              value={values[name]}
              onChange={(value) =>
                setValues((current) => ({ ...current, [name]: value }))
              }
            />
          ))}
        </Disclosure>
      ) : null}
      {isFirst && warnings.length > 0 ? (
        <div className="space-y-1">
          <StatusText tone="warning" label={t("warningsTitle")} />
          <ul className="text-app-ink-muted list-disc space-y-1 ps-5">
            {warnings.map((warning) => (
              <li key={warning}>{warning}</li>
            ))}
          </ul>
        </div>
      ) : null}
      {save.error ? (
        <p role="alert" className="text-app-danger">
          {getApiErrorMessage(save.error)}
        </p>
      ) : null}
      <div className="space-y-2">
        <Button
          variant="primary"
          disabled={!isValid}
          loading={save.isPending}
          onClick={() => save.mutate()}
        >
          {t(isFirst ? "start" : "save")}
        </Button>
        <p role="status" className="text-app-ink-muted">
          {t(save.isSuccess ? "saved" : isFirst ? "startHint" : "saveHint")}
        </p>
      </div>
    </section>
  );
}
