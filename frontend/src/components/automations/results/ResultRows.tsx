"use client";

import type { ReactNode } from "react";
import Link from "next/link";
import { useLocale, useTranslations } from "next-intl";

import { StateText } from "@/components/admin/kit/StateText";
import { When } from "@/components/admin/kit/When";
import {
  documentHref,
  type DateRow,
  type DocumentRow,
  type ProblemRow,
} from "@/components/automations/results/part-content";
import type { SupportedLocale } from "@/i18n/routing";
import { formatDate } from "@/lib/i18n-format";

const GROUPS = [
  "new",
  "changed",
  "gained",
  "match",
  "maybe",
  "dates",
  "source_problems",
] as const;
const PROBLEMS = [
  "sign_in_needed",
  "connection_error",
  "too_many_requests",
  "sync_failed",
] as const;

const LINK = "app-focus text-app-ink rounded font-medium hover:underline";

/** What belongs to one entry, in one quiet line. */
function Details({ items }: { items: ReactNode[] }) {
  const shown = items.filter(Boolean);
  return (
    <p className="text-app-ink-muted mt-0.5 flex flex-wrap gap-x-3">
      {shown.map((item, index) => (
        <span key={index}>{item}</span>
      ))}
    </p>
  );
}

function DocumentEntry({ row }: { row: DocumentRow }) {
  const t = useTranslations("automations.parts");
  return (
    <>
      <Link href={documentHref(row.document_id, row.chunk_id)} className={LINK}>
        <bdi>{row.title}</bdi>
      </Link>
      {row.quote ? (
        <blockquote
          dir="auto"
          className="border-app-border text-app-ink-muted my-1 border-s-2 ps-3"
        >
          {row.quote}
        </blockquote>
      ) : null}
      <Details
        items={[
          // Only change lists say where a document comes from.
          row.source === undefined ? null : (
            <bdi>{row.source ?? t("uploaded")}</bdi>
          ),
          row.page ? t("page", { page: row.page }) : null,
          <When key="at" value={row.at} />,
        ]}
      />
    </>
  );
}

function DateEntry({ row }: { row: DateRow }) {
  const t = useTranslations("automations.parts");
  const locale = useLocale();
  const day = new Intl.DateTimeFormat(locale, {
    dateStyle: "medium",
    timeZone: "UTC",
  }).format(new Date(`${row.date}T00:00:00Z`));
  const days =
    row.days_left === 0
      ? t("today")
      : row.days_left > 0
        ? t("daysLeft", { count: row.days_left })
        : t("passed", { count: -row.days_left });
  return (
    <>
      <Link href={documentHref(row.document_id)} className={LINK}>
        <bdi>{row.title}</bdi>
      </Link>
      <Details
        items={[
          <span key="date" className="text-app-ink">
            <bdi>
              {row.label ??
                t(row.kind === "expiry" ? "date.expiry" : "date.review")}
            </bdi>{" "}
            {day}
          </span>,
          days,
          row.owner ? <bdi>{t("owner", { name: row.owner })}</bdi> : null,
          row.is_new ? t("isNew") : null,
        ]}
      />
    </>
  );
}

function ProblemEntry({ row }: { row: ProblemRow }) {
  const t = useTranslations("automations.parts");
  const locale = useLocale() as SupportedLocale;
  const problem = PROBLEMS.find((known) => known === row.problem);
  const href = `/connectors/${encodeURIComponent(row.connection_id)}`;
  return (
    <>
      <span className="text-app-ink font-medium">
        <bdi>{row.name}</bdi>
      </span>
      <Details
        items={[
          <StateText
            key="problem"
            tone="warning"
            label={t(`problem.${problem ?? "connection_error"}`)}
          />,
          t("since", { when: formatDate(row.since, locale) }),
          <Link
            key="fix"
            href={href}
            className="app-focus text-app-accent rounded hover:underline"
          >
            {t("fix")}
          </Link>,
        ]}
      />
    </>
  );
}

/** One group of a result: documents, dates or sources, under its heading. */
export function ResultRows({
  group,
  rows,
}: {
  group: string;
  rows: readonly (DocumentRow | DateRow | ProblemRow)[];
}) {
  const t = useTranslations("automations.parts.group");
  const known = GROUPS.find((key) => key === group);
  // A kind of row of a newer server has no words here.
  if (!known) return null;
  return (
    <section aria-label={t(known)}>
      <h3 className="text-app-ink-subtle mb-1">{t(known)}</h3>
      <ul className="divide-app-border border-app-border divide-y border-y">
        {rows.map((row, index) => (
          <li key={index} className="py-2.5 break-words">
            {row.group === "dates" ? (
              <DateEntry row={row as DateRow} />
            ) : row.group === "source_problems" ? (
              <ProblemEntry row={row as ProblemRow} />
            ) : (
              <DocumentEntry row={row as DocumentRow} />
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}
