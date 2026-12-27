"use client";

import type { ReactNode } from "react";
import { useTranslations } from "next-intl";

import { usePeople } from "@/components/admin/insights/use-people";
import { qualityTone } from "@/components/documents/detail/detail-format";
import type { DetailSectionProps } from "@/components/documents/detail/useDocumentDetail";
import { StatusText } from "@/components/documents/StatusText";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { Input, Select, Textarea } from "@/components/ui/Input";
import type { DocumentQualityState } from "@/lib/api/documents";

const QUALITY_STATES: DocumentQualityState[] = [
  "draft",
  "verified",
  "reviewed",
  "unreviewed",
  "stale",
  "expired",
  "deprecated",
  "archived",
];

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div>
      <dt className="text-app-ink-subtle">{label}</dt>
      <dd className="text-app-ink mt-0.5 break-words">{children}</dd>
    </div>
  );
}

/** Review state of the document, and the form for people who may change it. */
export function DocumentQualityTab({
  ctl,
  detail,
}: Omit<DetailSectionProps, "currentStatus">) {
  const { td, qualityMutation } = ctl;
  const { nameOf } = usePeople();
  const state = detail.quality_state ?? "unreviewed";
  const day = (value: string | null | undefined) =>
    value ? new Date(value).toLocaleDateString() : "-";
  return (
    <div className="space-y-8">
      <div className="space-y-4">
        <dl className="flex flex-wrap gap-x-10 gap-y-4 text-sm">
          <Fact label={td("quality")}>
            <span className="inline-block first-letter:uppercase">
              <StatusText
                label={td(`qualityStates.${state}`)}
                tone={qualityTone(state)}
              />
            </span>
          </Fact>
          <Fact label={td("qualityOwner")}>
            {detail.review_owner_id ? nameOf(detail.review_owner_id) : "-"}
          </Fact>
          <Fact label={td("reviewer")}>
            {detail.trusted_by_id ? nameOf(detail.trusted_by_id) : "-"}
          </Fact>
          <Fact label={td("reviewDue")}>{day(detail.review_due_date)}</Fact>
          <Fact label={td("expiryDate")}>{day(detail.expiry_date)}</Fact>
          <Fact label={td("trustLevel")}>{detail.trust_level ?? "-"}</Fact>
        </dl>
        {detail.quality_state && !["verified", "reviewed"].includes(state) ? (
          <p className="text-app-ink-muted max-w-3xl text-sm">
            {td("qualityWarning", { status: td(`qualityStates.${state}`) })}
          </p>
        ) : null}
        {detail.quality_notes ? (
          <div className="text-sm">
            <p className="text-app-ink-subtle">{td("qualityNotes")}</p>
            <p dir="auto" className="text-app-ink mt-0.5 whitespace-pre-wrap">
              {detail.quality_notes}
            </p>
          </div>
        ) : null}
      </div>

      {ctl.capabilities.canEditQuality ? (
        <form
          className="border-app-border max-w-3xl border-t pt-6"
          onSubmit={(event) => {
            event.preventDefault();
            void ctl.saveQualityMetadata();
          }}
        >
          <h3 className="text-app-ink text-base font-semibold">
            {td("qualityWorkflow")}
          </h3>
          <p className="text-app-ink-muted mt-1 text-sm">
            {td("qualityWorkflowDescription")}
          </p>
          <div className="mt-4 grid gap-4 sm:grid-cols-2">
            <Field label={td("qualityState")}>
              <Select
                value={ctl.qualityStateDraft}
                onChange={(event) =>
                  ctl.setQualityStateDraft(
                    event.target.value as DocumentQualityState,
                  )
                }
              >
                {QUALITY_STATES.map((option) => (
                  <option key={option} value={option}>
                    {td(`qualityStates.${option}`)}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label={td("trustLevel")}>
              <Input
                value={ctl.qualityTrustLevelDraft}
                onChange={(event) =>
                  ctl.setQualityTrustLevelDraft(event.target.value)
                }
              />
            </Field>
            <PersonField
              label={td("qualityOwner")}
              value={ctl.qualityOwnerDraft}
              onChange={ctl.setQualityOwnerDraft}
            />
            <PersonField
              label={td("reviewer")}
              value={ctl.qualityReviewerDraft}
              onChange={ctl.setQualityReviewerDraft}
            />
            <Field label={td("reviewDate")}>
              <Input
                type="date"
                value={ctl.qualityReviewDateDraft}
                onChange={(event) =>
                  ctl.setQualityReviewDateDraft(event.target.value)
                }
              />
            </Field>
            <Field label={td("reviewDue")}>
              <Input
                type="date"
                value={ctl.qualityDueDateDraft}
                onChange={(event) =>
                  ctl.setQualityDueDateDraft(event.target.value)
                }
              />
            </Field>
            <Field label={td("expiryDate")}>
              <Input
                type="date"
                value={ctl.qualityExpiryDateDraft}
                onChange={(event) =>
                  ctl.setQualityExpiryDateDraft(event.target.value)
                }
              />
            </Field>
            <div className="sm:col-span-2">
              <Field label={td("qualityNotes")}>
                <Textarea
                  value={ctl.qualityNotesDraft}
                  onChange={(event) =>
                    ctl.setQualityNotesDraft(event.target.value)
                  }
                />
              </Field>
            </div>
          </div>
          <Button
            type="submit"
            className="mt-4"
            loading={qualityMutation.isPending}
          >
            {qualityMutation.isPending ? td("saving") : td("saveQuality")}
          </Button>
        </form>
      ) : null}
    </div>
  );
}

/** A member by name; an ID only where the list of members is not open to you. */
function PersonField({
  label,
  value,
  onChange,
}: {
  label: string;
  value: string;
  onChange: (id: string) => void;
}) {
  const td = useTranslations("documents.detail");
  const { people, nameOf } = usePeople();
  if (people.length === 0) {
    return (
      <Field label={label} hint={td("personIdHint")}>
        <Input
          dir="ltr"
          value={value}
          onChange={(event) => onChange(event.target.value)}
        />
      </Field>
    );
  }
  const known = !value || people.some(({ id }) => id === value);
  return (
    <Field label={label}>
      <Select value={value} onChange={(event) => onChange(event.target.value)}>
        <option value="">-</option>
        {known ? null : <option value={value}>{nameOf(value)}</option>}
        {people.map(({ id, name }) => (
          <option key={id} value={id}>
            {name}
          </option>
        ))}
      </Select>
    </Field>
  );
}
