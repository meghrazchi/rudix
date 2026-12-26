"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";

import {
  problemsOf,
  toDraft,
  toServer,
  type ServerDraft,
  type ServerProblem,
} from "@/components/admin/governance/external-server";
import { FormDrawer } from "@/components/admin/kit/FormDrawer";
import { RoleChecks } from "@/components/admin/kit/RoleChecks";
import { Disclosure } from "@/components/admin/kit/Section";
import { Checkbox } from "@/components/ui/Checkbox";
import { Field } from "@/components/ui/Field";
import { Input, Select } from "@/components/ui/Input";
import type { ExternalMcpServerPolicy } from "@/lib/api/admin-governance";

const AUTH = ["none", "bearer", "header"] as const;
type TextName =
  | "id"
  | "url"
  | "header"
  | "secret"
  | "allow"
  | "readOnly"
  | "changing";

/** Adds or changes one outside tool server. */
export function ExternalServerForm({
  server,
  taken,
  pending,
  error,
  onSubmit,
  onClose,
}: {
  server: ExternalMcpServerPolicy | null;
  /** Names of the other servers. */
  taken: readonly string[];
  pending: boolean;
  error: string | null;
  onSubmit: (server: ExternalMcpServerPolicy) => void;
  onClose: () => void;
}) {
  const t = useTranslations("adminMcp.servers");
  const [draft, setDraft] = useState(() => toDraft(server));
  const problems = problemsOf(draft, taken);
  const set = (change: Partial<ServerDraft>) =>
    setDraft((current) => ({ ...current, ...change }));
  const text = (
    name: TextName,
    {
      required = false,
      placeholder,
    }: { required?: boolean; placeholder?: string } = {},
    ...checks: ServerProblem[]
  ) => {
    const problem = checks.find((check) => problems.includes(check));
    return (
      <Field
        label={t(`fields.${name}`)}
        hint={t(`hints.${name}`)}
        required={required}
        error={problem && draft[name] ? t(`problems.${problem}`) : null}
      >
        <Input
          dir="ltr"
          autoComplete="off"
          placeholder={placeholder}
          disabled={name === "id" && server !== null}
          value={draft[name]}
          onChange={(event) => set({ [name]: event.target.value })}
        />
      </Field>
    );
  };
  return (
    <FormDrawer
      title={server ? server.server_id : t("add")}
      submitLabel={t(server ? "save" : "add")}
      canSubmit={problems.length === 0 && draft.roles.length > 0}
      pending={pending}
      error={error}
      onSubmit={() => onSubmit(toServer(draft))}
      onClose={onClose}
    >
      {text("id", { required: true, placeholder: "team-tools" }, "id", "taken")}
      {text(
        "url",
        { required: true, placeholder: "https://server.example.com/mcp" },
        "url",
      )}
      <Field label={t("fields.auth")}>
        <Select
          value={draft.auth}
          onChange={(event) =>
            set({ auth: event.target.value as ServerDraft["auth"] })
          }
        >
          {AUTH.map((value) => (
            <option key={value} value={value}>
              {t(`auth.${value}`)}
            </option>
          ))}
        </Select>
      </Field>
      {draft.auth === "header"
        ? text("header", { required: true, placeholder: "X-Api-Key" })
        : null}
      {draft.auth === "none" ? null : text("secret", { required: true })}
      {text("allow")}
      <RoleChecks
        label={t("fields.roles")}
        error={draft.roles.length === 0 ? t("problems.roles") : null}
        value={draft.roles}
        onChange={(roles) => set({ roles })}
      />
      <Checkbox
        label={t("fields.approval")}
        description={t("hints.approval")}
        checked={draft.approval}
        onChange={(event) => set({ approval: event.target.checked })}
      />
      <Disclosure label={t("more")}>
        <div className="space-y-5">
          {text("readOnly", {}, "both")}
          {text("changing", {}, "both")}
          <Checkbox
            label={t("fields.enabled")}
            checked={draft.enabled}
            onChange={(event) => set({ enabled: event.target.checked })}
          />
          <Checkbox
            label={t("fields.expose")}
            description={t("hints.expose")}
            checked={draft.expose}
            onChange={(event) => set({ expose: event.target.checked })}
          />
        </div>
      </Disclosure>
    </FormDrawer>
  );
}
