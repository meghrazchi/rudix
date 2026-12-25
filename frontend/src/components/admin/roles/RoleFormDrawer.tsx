"use client";

import { useId, useState, type FormEvent } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import {
  PermissionChecklist,
  togglePermission,
} from "@/components/admin/roles/PermissionChecklist";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { Input, Select, Textarea } from "@/components/ui/Input";
import { Drawer } from "@/components/ui/Overlay";
import { getApiErrorMessage } from "@/lib/api/errors";
import {
  createCustomRole,
  updateCustomRole,
  type BuiltinRole,
  type CustomRole,
  type PermissionEntry,
} from "@/lib/api/roles";
import { isStepUpCancelledError } from "@/lib/auth/step-up";
import { useStepUp } from "@/lib/auth/use-step-up";

export const QUERY_ROLES = ["admin", "roles", "list"] as const;

/** Creates a custom role, or edits the given one. */
export function RoleFormDrawer({
  role,
  builtinRoles,
  allPermissions,
  onClose,
}: {
  role: CustomRole | null;
  builtinRoles: readonly BuiltinRole[];
  allPermissions: readonly PermissionEntry[];
  onClose: () => void;
}) {
  const t = useTranslations("adminRoles");
  const formId = useId();
  const [name, setName] = useState(role?.name ?? "");
  const [description, setDescription] = useState(role?.description ?? "");
  const [baseRole, setBaseRole] = useState(role?.base_role ?? "");
  const [selected, setSelected] = useState<ReadonlySet<string>>(
    new Set(role?.permissions ?? []),
  );
  const [error, setError] = useState<string | null>(null);

  const queryClient = useQueryClient();
  // 0.9.0 (R09-02): role changes may need a step-up.
  const { runWithStepUp } = useStepUp();
  const saveMutation = useMutation({
    mutationFn: () => {
      const payload = {
        name: name.trim(),
        description: description.trim() || null,
        base_role: baseRole || null,
        permissions: Array.from(selected),
      };
      return runWithStepUp(() =>
        role ? updateCustomRole(role.id, payload) : createCustomRole(payload),
      );
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: QUERY_ROLES });
      onClose();
    },
    onError: (err) => {
      if (!isStepUpCancelledError(err)) setError(getApiErrorMessage(err));
    },
  });

  function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    saveMutation.mutate();
  }

  return (
    <Drawer
      open
      onClose={onClose}
      title={role ? t("form.editTitle") : t("form.createTitle")}
      footer={
        <>
          <Button onClick={onClose} disabled={saveMutation.isPending}>
            {t("cancel")}
          </Button>
          <Button
            type="submit"
            form={formId}
            variant="primary"
            loading={saveMutation.isPending}
            disabled={!name.trim()}
          >
            {saveMutation.isPending
              ? t("form.saving")
              : role
                ? t("form.saveChanges")
                : t("createRole")}
          </Button>
        </>
      }
    >
      <form id={formId} onSubmit={handleSubmit} className="space-y-5">
        {error ? (
          <p role="alert" className="text-app-danger">
            {error}
          </p>
        ) : null}
        <Field label={t("form.name")} required>
          <Input
            data-overlay-autofocus="true"
            value={name}
            onChange={(event) => setName(event.target.value)}
            maxLength={64}
            placeholder={t("form.namePlaceholder")}
          />
        </Field>
        <Field label={t("form.description")}>
          <Textarea
            value={description}
            onChange={(event) => setDescription(event.target.value)}
            rows={2}
            maxLength={512}
            placeholder={t("form.descriptionPlaceholder")}
          />
        </Field>
        <Field label={t("form.baseRole")} hint={t("form.inheritanceHelp")}>
          <Select
            value={baseRole}
            onChange={(event) => setBaseRole(event.target.value)}
          >
            <option value="">{t("form.none")}</option>
            {builtinRoles.map((builtin) => (
              <option key={builtin.role} value={builtin.role}>
                {builtin.label}
              </option>
            ))}
          </Select>
        </Field>
        <PermissionChecklist
          permissions={allPermissions}
          selected={selected}
          onToggle={(permission) =>
            setSelected((current) => togglePermission(current, permission))
          }
        />
      </form>
    </Drawer>
  );
}
