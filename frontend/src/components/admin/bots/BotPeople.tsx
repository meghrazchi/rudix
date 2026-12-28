"use client";

import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { PersonPicker } from "@/components/admin/access/PersonPicker";
import type { PickerOption } from "@/components/admin/kit/SearchPicker";
import { AdminTable } from "@/components/admin/kit/AdminTable";
import { FormDrawer } from "@/components/admin/kit/FormDrawer";
import { Notice } from "@/components/admin/kit/Notice";
import { Section } from "@/components/admin/kit/Section";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { Input } from "@/components/ui/Input";
import type { TableColumn } from "@/components/ui/table/types";
import {
  listBotUserMappings,
  upsertBotUserMapping,
  type BotUserMapping,
  type BotUserMappingUpsert,
} from "@/lib/api/bots";
import { getApiErrorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query";
import { getTeamCapabilities, listTeamMembers } from "@/lib/api/team";

const mappingId = (mapping: BotUserMapping) => mapping.id;
const externalId = (mapping: BotUserMapping) => mapping.external_user_id;

/** Which account of this workspace a Slack or Teams person uses. */
export function BotPeople({ installationId }: { installationId: string }) {
  const t = useTranslations("adminBots.people");
  const queryClient = useQueryClient();
  const [adding, setAdding] = useState(false);
  const mappingsKey = queryKeys.adminBots.mappings(installationId);
  const query = useQuery({
    queryKey: mappingsKey,
    queryFn: () => listBotUserMappings(installationId),
  });
  const membersQuery = useQuery({
    queryKey: queryKeys.teamMemberPicker("bot-mappings", ""),
    queryFn: () => listTeamMembers({ limit: 100 }),
    enabled: getTeamCapabilities().listMembersEnabled,
  });
  const members = membersQuery.data?.items;
  const mutation = useMutation({
    mutationFn: (person: BotUserMappingUpsert) =>
      upsertBotUserMapping(installationId, person),
    onSuccess: () => {
      setAdding(false);
      void queryClient.invalidateQueries({ queryKey: mappingsKey });
    },
  });
  const error = mutation.isError ? getApiErrorMessage(mutation.error) : null;

  const columns = useMemo<TableColumn<BotUserMapping>[]>(
    () => [
      {
        id: "external",
        header: t("external"),
        cell: (mapping) => (
          <>
            <span dir="ltr" className="block break-words">
              {mapping.external_user_id}
            </span>
            {mapping.external_email ? (
              <span className="text-app-ink-subtle block text-[13px] font-normal">
                {mapping.external_email}
              </span>
            ) : null}
          </>
        ),
      },
      {
        id: "account",
        header: t("account"),
        cell: (mapping) =>
          members?.find((member) => member.user_id === mapping.rudix_user_id)
            ?.name ?? mapping.rudix_user_id,
      },
      {
        id: "status",
        header: t("status"),
        cell: (mapping) => t(mapping.status === "active" ? "on" : "off"),
      },
    ],
    [t, members],
  );
  return (
    <Section
      title={t("title")}
      description={t("explain")}
      actions={
        <Button
          onClick={() => {
            mutation.reset();
            setAdding(true);
          }}
        >
          {t("add")}
        </Button>
      }
    >
      <div className="space-y-4">
        {error && !adding ? <Notice tone="danger">{error}</Notice> : null}
        <AdminTable
          label={t("title")}
          columns={columns}
          rows={query.data?.items ?? []}
          rowId={mappingId}
          rowLabel={externalId}
          rowActions={(mapping) => [
            {
              label: t(mapping.status === "active" ? "turnOff" : "turnOn"),
              disabled: mutation.isPending,
              onSelect: () =>
                mutation.mutate({
                  external_user_id: mapping.external_user_id,
                  rudix_user_id: mapping.rudix_user_id,
                  external_email: mapping.external_email,
                  status: mapping.status === "active" ? "disabled" : "active",
                }),
            },
          ]}
          isLoading={query.isLoading}
          error={query.error}
          onRetry={() => void query.refetch()}
          emptyTitle={t("empty")}
        />
      </div>
      {adding ? (
        <PersonForm
          pending={mutation.isPending}
          error={error}
          onSubmit={(person) => mutation.mutate(person)}
          onClose={() => setAdding(false)}
        />
      ) : null}
    </Section>
  );
}

function PersonForm({
  pending,
  error,
  onSubmit,
  onClose,
}: {
  pending: boolean;
  error: string | null;
  onSubmit: (person: BotUserMappingUpsert) => void;
  onClose: () => void;
}) {
  const t = useTranslations("adminBots.people");
  const [id, setId] = useState("");
  const [person, setPerson] = useState<PickerOption | null>(null);
  const [email, setEmail] = useState("");
  const badEmail = email.trim() !== "" && !/^\S+@\S+\.\S+$/.test(email.trim());
  return (
    <FormDrawer
      title={t("add")}
      submitLabel={t("add")}
      canSubmit={id.trim() !== "" && person !== null && !badEmail}
      pending={pending}
      error={error}
      onSubmit={() =>
        onSubmit({
          external_user_id: id.trim(),
          // The button is off until a person is chosen.
          rudix_user_id: (person as PickerOption).id,
          external_email: email.trim() || null,
          status: "active",
        })
      }
      onClose={onClose}
    >
      <Field label={t("external")} hint={t("externalHint")} required>
        <Input
          dir="ltr"
          maxLength={255}
          value={id}
          onChange={(event) => setId(event.target.value)}
        />
      </Field>
      <PersonPicker required value={person} onSelect={setPerson} />
      <Field label={t("email")} error={badEmail ? t("badEmail") : null}>
        <Input
          type="email"
          dir="ltr"
          maxLength={255}
          value={email}
          onChange={(event) => setEmail(event.target.value)}
        />
      </Field>
    </FormDrawer>
  );
}
