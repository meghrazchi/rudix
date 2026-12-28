"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";

import { INVITE_ROLES, roleKey } from "@/components/admin/team/teamShared";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { Select } from "@/components/ui/Input";
import { Dialog } from "@/components/ui/Overlay";
import type { TeamInviteRole, TeamMember } from "@/lib/api/team";

export function ChangeRoleDialog({
  member,
  isPending,
  error,
  onSave,
  onClose,
}: {
  member: TeamMember;
  isPending: boolean;
  error: string | null;
  onSave: (role: TeamInviteRole) => void;
  onClose: () => void;
}) {
  const t = useTranslations("adminTeam");
  const [role, setRole] = useState(member.role as TeamInviteRole);
  return (
    <Dialog
      open
      onClose={onClose}
      title={t("changeRole.title", { name: member.name || member.email })}
      description={t("changeRole.description")}
      footer={
        <>
          <Button onClick={onClose}>{t("actions.cancel")}</Button>
          <Button
            variant="primary"
            loading={isPending}
            disabled={role === member.role}
            onClick={() => onSave(role)}
          >
            {t("actions.changeRole")}
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        <Field label={t("roleFor", { email: member.email })}>
          <Select
            value={role}
            onChange={(event) => setRole(event.target.value as TeamInviteRole)}
          >
            {INVITE_ROLES.map((option) => (
              <option key={option} value={option}>
                {t(roleKey(option))}
              </option>
            ))}
          </Select>
        </Field>
        {role === "admin" && member.role !== "admin" ? (
          <p className="text-app-warning">{t("changeRole.adminWarning")}</p>
        ) : null}
        {error ? (
          <p role="alert" className="text-app-danger">
            {error}
          </p>
        ) : null}
      </div>
    </Dialog>
  );
}
