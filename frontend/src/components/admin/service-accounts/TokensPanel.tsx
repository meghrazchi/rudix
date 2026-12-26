"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { useScopeName } from "@/components/admin/developers/scopes";
import { FormDrawer } from "@/components/admin/kit/FormDrawer";
import { RowMenu } from "@/components/admin/kit/RowMenu";
import { SecretDialog } from "@/components/admin/kit/SecretDialog";
import { Facts, Section } from "@/components/admin/kit/Section";
import { When } from "@/components/admin/kit/When";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { Field } from "@/components/ui/Field";
import { Input } from "@/components/ui/Input";
import { Drawer } from "@/components/ui/Overlay";
import { SectionState } from "@/components/ui/SectionState";
import { getApiErrorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query";
import {
  createToken,
  listTokens,
  revokeToken,
  rotateToken,
  type ServiceAccount,
  type ServiceAccountToken,
} from "@/lib/api/service-accounts";
import { isStepUpCancelledError } from "@/lib/auth/step-up";
import { useStepUp } from "@/lib/auth/use-step-up";

type Task =
  | { kind: "issue"; name: string }
  | { kind: "rotate" | "revoke"; token: ServiceAccountToken };

/** The account in detail: what it may do and its tokens. */
export function TokensPanel({
  account,
  canManage,
  onClose,
}: {
  account: ServiceAccount;
  canManage: boolean;
  onClose: () => void;
}) {
  const t = useTranslations("adminServiceAccounts");
  const scopeName = useScopeName();
  const queryClient = useQueryClient();
  const { runWithStepUp } = useStepUp();
  const [task, setTask] = useState<Task | null>(null);
  const [name, setName] = useState("");
  // Only while the dialog is open.
  const [secret, setSecret] = useState<string | null>(null);

  const queryKey = queryKeys.adminServiceAccounts.tokens(account.id);
  const tokensQuery = useQuery({
    queryKey,
    queryFn: () => listTokens(account.id),
  });
  const taskMutation = useMutation({
    mutationFn: async (next: Task) => {
      if (next.kind === "issue") {
        return runWithStepUp(() =>
          createToken(account.id, { name: next.name }),
        );
      }
      if (next.kind === "rotate") {
        return runWithStepUp(() => rotateToken(account.id, next.token.id));
      }
      await revokeToken(account.id, next.token.id);
      return null;
    },
    onSuccess: (created) => {
      void queryClient.invalidateQueries({ queryKey });
      setTask(null);
      if (created) setSecret(created.raw_token);
    },
    // The answer holds the secret, so it must not stay in the cache.
    gcTime: 0,
  });
  const error =
    taskMutation.isError && !isStepUpCancelledError(taskMutation.error)
      ? getApiErrorMessage(taskMutation.error)
      : null;
  const start = (next: Task) => {
    taskMutation.reset();
    setName("");
    setTask(next);
  };
  const stop = () => setTask(null);
  const canChange = canManage && account.is_active;

  // One layer at a time: a task takes the place of the panel until it is done.
  if (secret !== null) {
    return (
      <SecretDialog
        title={t("tokens.createdTitle")}
        label={t("tokens.token")}
        secret={secret}
        onDone={() => {
          setSecret(null);
          taskMutation.reset();
        }}
      />
    );
  }
  if (task?.kind === "issue") {
    return (
      <FormDrawer
        title={t("tokens.issueTitle", { name: account.name })}
        submitLabel={t("tokens.issue")}
        canSubmit={Boolean(name.trim())}
        pending={taskMutation.isPending}
        error={error}
        onSubmit={() =>
          taskMutation.mutate({ kind: "issue", name: name.trim() })
        }
        onClose={stop}
      >
        <Field label={t("name")} required>
          <Input
            data-overlay-autofocus="true"
            value={name}
            onChange={(event) => setName(event.target.value)}
            maxLength={256}
            placeholder={t("tokens.namePlaceholder")}
          />
        </Field>
      </FormDrawer>
    );
  }
  if (task) {
    return (
      <ConfirmDialog
        open
        title={t(`tokens.${task.kind}Title`, { name: task.token.name })}
        description={t(`tokens.${task.kind}Description`)}
        confirmLabel={t(`tokens.${task.kind}`)}
        pending={taskMutation.isPending}
        error={error}
        onConfirm={() => taskMutation.mutate(task)}
        onClose={stop}
      />
    );
  }

  const tokens = [...(tokensQuery.data?.items ?? [])].sort(
    (a, b) => Number(b.status === "active") - Number(a.status === "active"),
  );
  return (
    <Drawer
      open
      onClose={onClose}
      title={account.name}
      description={account.description}
    >
      <div className="space-y-8">
        <Facts
          items={[
            {
              label: t("environment"),
              value: t(`environments.${account.environment}`),
            },
            {
              label: t("status"),
              value: t(account.is_active ? "active" : "inactive"),
            },
            {
              label: t("scopes"),
              value: account.scopes.map(scopeName).join(", ") || t("noScopes"),
            },
          ]}
        />
        <Section
          title={t("tokens.title")}
          actions={
            canChange ? (
              <Button
                size="sm"
                variant="primary"
                onClick={() => start({ kind: "issue", name: "" })}
              >
                {t("tokens.issue")}
              </Button>
            ) : undefined
          }
        >
          <SectionState
            isLoading={tokensQuery.isLoading}
            error={tokensQuery.error}
            onRetry={() => void tokensQuery.refetch()}
            isEmpty={tokens.length === 0}
            emptyTitle={t("tokens.empty")}
          >
            <ul className="border-app-border border-t">
              {tokens.map((token) => (
                <li
                  key={token.id}
                  className="border-app-border flex items-start justify-between gap-4 border-b py-3"
                >
                  <div className="min-w-0">
                    <p className="text-app-ink font-medium break-words">
                      {token.name}
                    </p>
                    <p className="text-app-ink-subtle">
                      <span dir="ltr">{token.token_prefix}…</span> ·{" "}
                      {token.status === "active" ? (
                        <>
                          {t("lastUsed")}{" "}
                          <When
                            value={token.last_used_at}
                            empty={t("neverUsed")}
                          />
                        </>
                      ) : (
                        t("tokens.revoked")
                      )}
                    </p>
                  </div>
                  {canChange && token.status === "active" ? (
                    <RowMenu
                      name={token.name}
                      actions={[
                        {
                          label: t("tokens.rotate"),
                          onSelect: () => start({ kind: "rotate", token }),
                        },
                        {
                          label: t("tokens.revoke"),
                          danger: true,
                          onSelect: () => start({ kind: "revoke", token }),
                        },
                      ]}
                    />
                  ) : null}
                </li>
              ))}
            </ul>
          </SectionState>
        </Section>
      </div>
    </Drawer>
  );
}
