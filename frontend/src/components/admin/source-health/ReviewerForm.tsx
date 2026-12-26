"use client";

import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { PersonPicker } from "@/components/admin/access/PersonPicker";
import { FormDrawer } from "@/components/admin/kit/FormDrawer";
import { Field } from "@/components/ui/Field";
import { Input } from "@/components/ui/Input";
import type { OrgMemberResult } from "@/lib/api/access-debugger";
import { updateCollection } from "@/lib/api/collections";
import { updateDocumentTrustStatus } from "@/lib/api/documents";
import { getApiErrorMessage } from "@/lib/api/errors";
import type { SourceHealthRow } from "@/lib/schemas/source-health";

/** Who looks after a source, and until when the next look is due. */
export function ReviewerForm({
  row,
  onClose,
  onSaved,
}: {
  row: SourceHealthRow;
  onClose: () => void;
  onSaved: () => void;
}) {
  const t = useTranslations("adminSourceHealth");
  const [person, setPerson] = useState<OrgMemberResult | null>(
    row.owner_id
      ? {
          user_id: row.owner_id,
          email: "",
          display_name: row.owner_name ?? row.owner_id,
          role: "",
        }
      : null,
  );
  const [dueDate, setDueDate] = useState("");
  const mutation = useMutation({
    mutationFn: async () => {
      const review = {
        review_owner_id: person?.user_id ?? null,
        review_due_date: dueDate || null,
      };
      if (row.source_type === "collection") {
        await updateCollection(row.source_id, review);
      } else {
        await updateDocumentTrustStatus(row.source_id, {
          trust_status: row.trust_status ?? "current",
          ...review,
        });
      }
    },
    onSuccess: onSaved,
  });
  return (
    <FormDrawer
      title={t("dialog.assignReviewerTitle")}
      submitLabel={t("actions.save")}
      canSubmit
      pending={mutation.isPending}
      error={mutation.isError ? getApiErrorMessage(mutation.error) : null}
      onSubmit={() => mutation.mutate()}
      onClose={onClose}
    >
      <p className="text-app-ink-muted text-sm break-words">
        {row.source_name}
      </p>
      <PersonPicker value={person} onSelect={setPerson} />
      <Field label={t("dialog.dueDate")} hint={t("dialog.dueDateHint")}>
        <Input
          type="date"
          value={dueDate}
          onChange={(event) => setDueDate(event.target.value)}
        />
      </Field>
    </FormDrawer>
  );
}
