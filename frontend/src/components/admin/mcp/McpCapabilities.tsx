"use client";

import { useTranslations } from "next-intl";

import {
  CAPABILITIES,
  CAPABILITY_ROLES,
  type CapabilityRole,
  type McpAccess,
} from "@/components/admin/mcp/mcp-access";
import { roleKey } from "@/components/admin/team/teamShared";
import { Checkbox } from "@/components/ui/Checkbox";
import { Field } from "@/components/ui/Field";
import { Input } from "@/components/ui/Input";

type Value = McpAccess["capabilities"];
const isKnown = (name: string) =>
  (CAPABILITIES as readonly string[]).includes(name);

/** What each role may do through an outside app. */
export function McpCapabilities({
  value,
  onChange,
}: {
  value: Value;
  onChange: (value: Value) => void;
}) {
  const t = useTranslations("adminMcp.capabilities");
  const tTeam = useTranslations("adminTeam");
  const row = (role: CapabilityRole) => {
    const own = value[role];
    const set = (names: string[] | null) =>
      onChange({ ...value, [role]: names });
    const others = own?.filter((name) => !isKnown(name)) ?? [];
    return (
      <fieldset key={role} className="space-y-3">
        <legend className="text-app-ink mb-2 text-sm font-medium">
          {tTeam(roleKey(role))}
        </legend>
        <Checkbox
          label={t("default")}
          checked={own === null}
          onChange={(event) =>
            set(event.target.checked ? null : CAPABILITIES.slice(0, 5))
          }
        />
        {own ? (
          <div className="space-y-3 ps-6">
            <div className="grid gap-2 sm:grid-cols-2">
              {CAPABILITIES.map((name) => (
                <Checkbox
                  key={name}
                  label={t(`names.${name.replaceAll(".", "_")}`)}
                  checked={own.includes(name)}
                  onChange={(event) =>
                    set(
                      event.target.checked
                        ? [...own, name]
                        : own.filter((item) => item !== name),
                    )
                  }
                />
              ))}
            </div>
            <Field label={t("others")} hint={t("othersHint")}>
              <Input
                dir="ltr"
                key={others.join()}
                defaultValue={others.join(", ")}
                onBlur={(event) =>
                  set([
                    ...own.filter(isKnown),
                    ...event.target.value
                      .split(",")
                      .map((name) => name.trim().toLowerCase())
                      .filter((name) => name && !isKnown(name)),
                  ])
                }
              />
            </Field>
            {own.length === 0 ? (
              <p className="text-app-warning text-sm">{t("nothing")}</p>
            ) : null}
          </div>
        ) : null}
      </fieldset>
    );
  };
  return (
    <div className="space-y-6">
      <p className="text-app-ink-muted text-sm">{t("explain")}</p>
      {CAPABILITY_ROLES.map(row)}
    </div>
  );
}
