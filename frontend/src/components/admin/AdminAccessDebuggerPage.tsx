"use client";

import { useEffect, useState, type FormEvent } from "react";
import { useMutation } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import { useSearchParams } from "next/navigation";

import { AccessResult } from "@/components/admin/access/AccessResult";
import { ItemPicker, canPick } from "@/components/admin/access/ItemPicker";
import {
  PersonPicker,
  personOption,
} from "@/components/admin/access/PersonPicker";
import { TabPage } from "@/components/admin/kit/AdminPage";
import { Notice } from "@/components/admin/kit/Notice";
import type { PickerOption } from "@/components/admin/kit/SearchPicker";
import {
  CHECK_ACTIONS,
  RESOURCE_TYPES,
  useAccessWords,
} from "@/components/admin/permissions/permissionsShared";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { Input, Select } from "@/components/ui/Input";
import { searchOrgUsers, simulateAccess } from "@/lib/api/access-debugger";
import { getApiErrorMessage } from "@/lib/api/errors";
import { usePermissions } from "@/lib/use-permissions";

/** Asks the policy engine: may this person do this with that? */
export function AdminAccessDebuggerPage() {
  const t = useTranslations("adminAccessDebugger");
  const { resourceName, actionName } = useAccessWords();
  const { hasPermission } = usePermissions();
  const searchParams = useSearchParams();

  const [person, setPerson] = useState<PickerOption | null>(null);
  const [resourceType, setResourceType] = useState(
    () => searchParams.get("resource_type") ?? "document",
  );
  const [action, setAction] = useState(
    () => searchParams.get("action") ?? "view",
  );
  const [item, setItem] = useState<PickerOption | null>(() => {
    const id = searchParams.get("resource");
    return id ? { id, name: id } : null;
  });

  // F354: report rows link here with ?user=<id>. Only the id travels in the
  // address, so the person is looked up through the same search the picker uses.
  useEffect(() => {
    const userId = searchParams.get("user");
    if (!userId) return;
    let cancelled = false;
    searchOrgUsers({ q: userId, limit: 1 }).then(
      ({ items }) => {
        if (cancelled) return;
        const match = items.find((item) => item.user_id === userId) ?? items[0];
        if (match) setPerson(personOption(match));
      },
      // The picker stays empty and usable.
      () => undefined,
    );
    return () => {
      cancelled = true;
    };
    // Only run once on mount from the URL's initial value.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const checkMutation = useMutation({
    mutationFn: (subject: PickerOption) =>
      simulateAccess({
        subject_user_id: subject.id,
        resource_type: resourceType,
        action,
        resource_id: item?.id.trim() || null,
      }),
  });

  if (!hasPermission("security_center:view")) {
    return (
      <ForbiddenState
        title={t("title")}
        description={t("errors.permissionRequired")}
        backHref="/admin"
      />
    );
  }

  function handleSubmit(event: FormEvent) {
    event.preventDefault();
    if (person) checkMutation.mutate(person);
  }

  return (
    <TabPage narrow description={t("description")}>
      <form onSubmit={handleSubmit} className="space-y-4">
        <div className="grid gap-4 sm:grid-cols-2">
          <PersonPicker required value={person} onSelect={setPerson} />
          <Field label={t("form.action")}>
            <Select
              value={action}
              onChange={(event) => setAction(event.target.value)}
            >
              {CHECK_ACTIONS.map((value) => (
                <option key={value} value={value}>
                  {actionName(value)}
                </option>
              ))}
            </Select>
          </Field>
          <Field label={t("form.resourceType")}>
            <Select
              value={resourceType}
              onChange={(event) => {
                setResourceType(event.target.value);
                setItem(null);
              }}
            >
              {RESOURCE_TYPES.map((value) => (
                <option key={value} value={value}>
                  {resourceName(value)}
                </option>
              ))}
            </Select>
          </Field>
          {canPick(resourceType) ? (
            <ItemPicker
              kind={resourceType}
              label={t("form.item")}
              hint={t("form.itemHelp")}
              value={item}
              onSelect={setItem}
            />
          ) : (
            // Kinds without a list to pick from.
            <Field label={t("form.resourceId")} hint={t("form.itemHelp")}>
              <Input
                dir="ltr"
                value={item?.id ?? ""}
                onChange={({ target: { value } }) =>
                  setItem(value ? { id: value, name: value } : null)
                }
              />
            </Field>
          )}
        </div>
        <Button
          type="submit"
          variant="primary"
          loading={checkMutation.isPending}
          disabled={!person}
        >
          {t("form.simulate")}
        </Button>
      </form>
      {checkMutation.isError ? (
        <Notice tone="danger">{getApiErrorMessage(checkMutation.error)}</Notice>
      ) : null}
      {checkMutation.data ? (
        <AccessResult result={checkMutation.data} />
      ) : checkMutation.isIdle ? (
        <p className="text-app-ink-subtle text-sm" data-testid="empty-state">
          {t("empty.description")}
        </p>
      ) : null}
    </TabPage>
  );
}
