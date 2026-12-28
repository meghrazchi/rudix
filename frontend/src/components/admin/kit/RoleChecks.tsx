"use client";

import { useTranslations } from "next-intl";

import { roleKey } from "@/components/admin/team/teamShared";
import { Checkbox } from "@/components/ui/Checkbox";

const ROLES = [
  "owner",
  "admin",
  "member",
  "viewer",
  "reviewer",
  "developer",
  "security_admin",
  "billing_admin",
] as const;

/** Chooses roles. An unknown role of the server stays chosen when saving. */
export function RoleChecks({
  label,
  error,
  roles = ROLES,
  value,
  onChange,
}: {
  label: string;
  error?: string | null;
  roles?: readonly string[];
  value: readonly string[];
  onChange: (roles: string[]) => void;
}) {
  const t = useTranslations("adminTeam");
  return (
    <fieldset>
      <legend className="text-app-ink text-sm font-medium">{label}</legend>
      <div className="mt-2 grid gap-2 sm:grid-cols-2">
        {roles.map((role) => (
          <Checkbox
            key={role}
            label={t(roleKey(role))}
            checked={value.includes(role)}
            onChange={(event) =>
              onChange(
                event.target.checked
                  ? [...value, role]
                  : value.filter((item) => item !== role),
              )
            }
          />
        ))}
      </div>
      {error ? (
        <p role="alert" className="text-app-danger mt-2 text-sm">
          {error}
        </p>
      ) : null}
    </fieldset>
  );
}
