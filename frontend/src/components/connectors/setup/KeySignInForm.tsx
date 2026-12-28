"use client";

import { useState, type FormEvent } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Copy } from "lucide-react";
import { useRouter } from "next/navigation";
import { useTranslations } from "next-intl";

import { Disclosure } from "@/components/connectors/setup/Disclosure";
import { KeySignInError } from "@/components/connectors/setup/KeySignInError";
import { SettingField } from "@/components/connectors/setup/SettingField";
import { CodeLines } from "@/components/connectors/setup/SetupGuide";
import { useIsConnected } from "@/components/connectors/setup/use-is-connected";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { Input } from "@/components/ui/Input";
import type {
  ProviderKeySignIn,
  ProviderSummary,
  SignInField,
} from "@/lib/api/connector-providers";
import { connectWithKey, reconnectWithKey } from "@/lib/api/connectors";

function problemOf(
  field: SignInField,
  value: string,
): "required" | "format" | null {
  const text = value.trim();
  if (!text) return "required";
  const isWhole =
    !field.pattern || new RegExp(`^(?:${field.pattern})$`).test(text);
  return isWhole && text.length <= field.max_length ? null : "format";
}

function KeyField({
  providerKey,
  field,
  value,
  onChange,
}: {
  providerKey: string;
  field: SignInField;
  value: string;
  onChange: (value: string) => void;
}) {
  const t = useTranslations("connectors.setup");
  const [isTouched, setIsTouched] = useState(false);
  const text = <T,>(part: string, own: T): string | T => {
    const key = `fields.${providerKey}.${field.name}.${part}`;
    return t.has(key) ? t(key) : own;
  };
  const problem = problemOf(field, value);
  return (
    <Field
      required
      label={text("label", field.title)}
      hint={text("description", field.help)}
      error={problem && isTouched ? t(`validation.${problem}`) : null}
    >
      <Input
        type={field.secret ? "password" : "text"}
        dir="ltr"
        autoComplete="off"
        autoCapitalize="none"
        spellCheck={false}
        value={value}
        onBlur={() => setIsTouched(true)}
        onChange={(event) => onChange(event.target.value)}
      />
    </Field>
  );
}

/** Where to make the key, and the rights to give it. */
function KeyInstruction({
  provider,
  signIn,
}: {
  provider: ProviderSummary;
  signIn: ProviderKeySignIn;
}) {
  const t = useTranslations("connectors.setup");
  const ownKey = `providers.${provider.key}.instruction`;
  const { app_console_url: consoleUrl } = provider;
  const { policy } = signIn;
  return (
    <div className="space-y-4 text-sm">
      <p className="text-app-ink">
        {t.has(ownKey) ? t(ownKey) : signIn.instruction}{" "}
        {consoleUrl ? (
          <a
            href={consoleUrl}
            target="_blank"
            rel="noopener noreferrer"
            className="app-focus text-app-accent rounded underline underline-offset-2"
          >
            {t("key.consoleLink", { provider: provider.display_name })}
          </a>
        ) : null}
      </p>
      {policy ? (
        <Disclosure
          title={t("key.policyTitle")}
          subtitle={t("key.policySubtitle")}
        >
          <CodeLines lines={policy.split("\n")} />
          <Button
            size="sm"
            icon={<Copy aria-hidden="true" className="h-4 w-4" />}
            onClick={() => void navigator.clipboard.writeText(policy)}
          >
            {t("key.policyCopy")}
          </Button>
        </Disclosure>
      ) : null}
    </div>
  );
}

/** Connect with a key; with ``connectionId`` only the key is replaced. */
export function KeySignInForm({
  provider,
  signIn,
  connectionId,
  cancelHref,
}: {
  provider: ProviderSummary;
  signIn: ProviderKeySignIn;
  connectionId?: string;
  cancelHref: string;
}) {
  const t = useTranslations("connectors.setup");
  const router = useRouter();
  const queryClient = useQueryClient();
  const [name, setName] = useState(provider.display_name);
  const [values, setValues] = useState<Record<string, string>>({});
  const [settings, setSettings] = useState<Record<string, string>>({});
  const isAnother = useIsConnected(provider.key) && !connectionId;
  const valueOf = (field: SignInField) => values[field.name] ?? "";
  const isValid =
    name.trim().length > 0 &&
    signIn.fields.every((field) => !problemOf(field, valueOf(field)));

  const save = useMutation({
    // The values stay out of the mutation's variables and are dropped with it.
    gcTime: 0,
    mutationFn: () => {
      const credentials = Object.fromEntries(
        signIn.fields.map((field) => [field.name, valueOf(field).trim()]),
      );
      if (connectionId) return reconnectWithKey(connectionId, { credentials });
      const chosen = Object.entries(settings)
        .map(([key, value]) => [key, value.trim()])
        .filter(([, value]) => value);
      return connectWithKey({
        provider_key: provider.key,
        display_name: name.trim(),
        credentials,
        config: Object.fromEntries(chosen),
      });
    },
    onSuccess: (connection) => {
      void queryClient.invalidateQueries({ queryKey: ["connectors"] });
      router.push(`/connectors/${connection.id}`);
    },
  });

  function submit(event: FormEvent) {
    event.preventDefault();
    save.mutate();
  }

  return (
    <form onSubmit={submit} autoComplete="off" className="space-y-5">
      <KeyInstruction provider={provider} signIn={signIn} />
      {isAnother ? (
        <Field
          required
          label={t("basics.connectionName")}
          hint={t("connect.nameHint")}
        >
          <Input
            value={name}
            onChange={(event) => setName(event.target.value)}
          />
        </Field>
      ) : null}
      {signIn.fields.map((field) => (
        <KeyField
          key={field.name}
          providerKey={provider.key}
          field={field}
          value={valueOf(field)}
          onChange={(value) =>
            setValues((current) => ({ ...current, [field.name]: value }))
          }
        />
      ))}
      {connectionId
        ? null
        : signIn.settings.map((setting) => (
            <SettingField
              key={setting}
              providerKey={provider.key}
              name={setting}
              definition={provider.config_schema.properties[setting]}
              value={settings[setting] ?? ""}
              onChange={(value) =>
                setSettings((current) => ({
                  ...current,
                  [setting]: String(value),
                }))
              }
            />
          ))}
      {save.error ? <KeySignInError error={save.error} /> : null}
      <div className="flex flex-wrap gap-2">
        <Button
          type="submit"
          variant="primary"
          disabled={!isValid}
          // Stays busy after success: the next page is opening.
          loading={save.isPending || save.isSuccess}
        >
          {t(connectionId ? "key.resubmit" : "key.submit")}
        </Button>
        <Button href={cancelHref}>{t("wizard.cancel")}</Button>
      </div>
      <p className="text-app-ink-muted text-sm">
        {t(signIn.needs_secret ? "key.next" : "key.nextNoSecret")}
      </p>
    </form>
  );
}
