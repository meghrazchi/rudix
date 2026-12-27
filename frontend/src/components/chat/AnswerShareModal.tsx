"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";

import { usePeople } from "@/components/admin/insights/use-people";
import { ShareLinksDialog } from "@/components/chat/ShareLinksDialog";
import { Checkbox } from "@/components/ui/Checkbox";
import { Field } from "@/components/ui/Field";
import { Input, Select, Textarea } from "@/components/ui/Input";
import {
  createAnswerShare,
  listAnswerShares,
  revokeAnswerShare,
  type AnswerShareAccessMode,
} from "@/lib/api/answer-shares";

type Props = {
  messageId: string;
  onClose: () => void;
};

const MODES: AnswerShareAccessMode[] = ["org_only", "specific_users"];
/** The server refuses anything shorter. */
const MIN_PASSWORD = 4;

/** Members by name; their IDs only where the list of members is not open. */
function AllowedPeople({
  ids,
  onChange,
}: {
  ids: string[];
  onChange: (ids: string[]) => void;
}) {
  const t = useTranslations("chat.share.answerModal");
  const { people } = usePeople();
  const [typed, setTyped] = useState("");
  if (people.length === 0) {
    return (
      <Field label={t("userIds")}>
        <Textarea
          dir="ltr"
          rows={2}
          value={typed}
          placeholder={t("userIdsPlaceholder")}
          onChange={(event) => {
            setTyped(event.target.value);
            onChange(event.target.value.split(/[\s,]+/).filter(Boolean));
          }}
        />
      </Field>
    );
  }
  return (
    <fieldset>
      <legend className="mb-1.5 font-medium">{t("people")}</legend>
      <div className="border-app-border max-h-48 space-y-2 overflow-y-auto rounded-lg border p-3">
        {people.map(({ id, name }) => (
          <Checkbox
            key={id}
            label={name}
            checked={ids.includes(id)}
            onChange={(event) =>
              onChange(
                event.target.checked
                  ? [...ids, id]
                  : ids.filter((other) => other !== id),
              )
            }
          />
        ))}
      </div>
    </fieldset>
  );
}

export function AnswerShareModal({ messageId, onClose }: Props) {
  const t = useTranslations("chat.share");
  const modeLabel = (mode: AnswerShareAccessMode) =>
    mode === "specific_users" ? t("accessSpecific") : t("accessOrg");
  const [mode, setMode] = useState<AnswerShareAccessMode>("org_only");
  const [ids, setIds] = useState<string[]>([]);
  const [protect, setProtect] = useState(false);
  const [password, setPassword] = useState("");

  async function create(expires_in_hours: number | undefined) {
    await createAnswerShare(messageId, {
      access_mode: mode,
      allowed_user_ids: mode === "specific_users" ? ids : [],
      password: protect ? password : null,
      expires_in_hours,
    });
    setPassword("");
  }

  return (
    <ShareLinksDialog
      title={t("answerModal.title")}
      description={t("answerModal.description")}
      notice={t("answerModal.notice")}
      emptyText={t("answerModal.noActive")}
      path="/chat/answer-shared"
      queryKey={["chat", "answer-shares", messageId]}
      list={() => listAnswerShares(messageId)}
      create={create}
      revoke={(shareId) => revokeAnswerShare(messageId, shareId)}
      incomplete={
        (protect && password.length < MIN_PASSWORD) ||
        (mode === "specific_users" && ids.length === 0)
      }
      details={(link) => [
        modeLabel(link.access_mode),
        ...(link.has_password ? [t("passwordProtected")] : []),
      ]}
      onClose={onClose}
      options={
        <>
          <Field label={t("answerModal.access")}>
            <Select
              value={mode}
              onChange={(event) =>
                setMode(event.target.value as AnswerShareAccessMode)
              }
            >
              {MODES.map((value) => (
                <option key={value} value={value}>
                  {modeLabel(value)}
                </option>
              ))}
            </Select>
          </Field>
          {mode === "specific_users" ? (
            <AllowedPeople ids={ids} onChange={setIds} />
          ) : null}
          <Checkbox
            label={t("answerModal.requirePassword")}
            checked={protect}
            onChange={(event) => setProtect(event.target.checked)}
          />
          {protect ? (
            <Field label={t("answerModal.passwordPlaceholder")}>
              <Input
                type="password"
                autoComplete="new-password"
                value={password}
                onChange={(event) => setPassword(event.target.value)}
                minLength={MIN_PASSWORD}
                maxLength={128}
              />
            </Field>
          ) : null}
        </>
      }
    />
  );
}
