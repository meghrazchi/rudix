"use client";

import { useState } from "react";
import { BadgeCheck } from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { StatusText } from "@/components/documents/StatusText";
import { Button } from "@/components/ui/Button";
import {
  searchVerifiedAnswers,
  type VerifiedAnswerResponse,
} from "@/lib/api/verified-answers";

import { parseTags } from "./verified-answers-format";

type Props = {
  query: string;
  collectionId?: string | null;
};

/** Verified answers that fit the question, above the generated one. */
export function SuggestedKnowledgeCard({ query, collectionId }: Props) {
  const t = useTranslations("verifiedAnswers.suggested");
  const { data } = useQuery({
    queryKey: ["verified-answers", "suggested", query, collectionId],
    queryFn: () =>
      searchVerifiedAnswers(query, {
        collection_id: collectionId ?? undefined,
        limit: 3,
      }),
    enabled: query.trim().length > 0,
    staleTime: 30_000,
  });

  const cards = data?.items ?? [];
  if (cards.length === 0) return null;

  return (
    <section className="border-app-border mb-5 rounded-lg border px-4 py-3">
      <h3 className="text-app-ink flex items-center gap-1.5 text-sm font-medium">
        <BadgeCheck
          aria-hidden="true"
          className="text-app-success h-4 w-4 shrink-0"
        />
        {t("heading")}
      </h3>
      <ul className="divide-app-border divide-y">
        {cards.map((card) => (
          <SuggestedCard key={card.answer_id} card={card} />
        ))}
      </ul>
    </section>
  );
}

function SuggestedCard({ card }: { card: VerifiedAnswerResponse }) {
  const t = useTranslations("verifiedAnswers");
  const [expanded, setExpanded] = useState(false);
  const notes = [
    ...parseTags(card.tags),
    ...(card.citations.length > 0
      ? [t("suggested.sources", { n: card.citations.length })]
      : []),
  ];

  return (
    <li className="py-2.5 text-sm">
      <div className="flex items-start justify-between gap-3">
        <p className="text-app-ink min-w-0 font-medium">
          <bdi>{card.title}</bdi>
        </p>
        <div className="flex shrink-0 items-center gap-2">
          {card.is_stale ? (
            <StatusText label={t("stale")} tone="warning" />
          ) : null}
          <Button
            size="sm"
            variant="ghost"
            aria-expanded={expanded}
            onClick={() => setExpanded((value) => !value)}
          >
            {expanded ? t("suggested.collapse") : t("suggested.expand")}
          </Button>
        </div>
      </div>
      {expanded ? (
        <>
          <p className="text-app-ink-muted">
            <bdi>{card.question}</bdi>
          </p>
          <div className="text-app-ink mt-2 space-y-1">
            {card.answer_text.split("\n").map((line, index) => (
              <p key={index}>
                <bdi>{line}</bdi>
              </p>
            ))}
          </div>
          {notes.length > 0 ? (
            <p className="text-app-ink-muted mt-2 flex flex-wrap gap-x-3 text-xs">
              {notes.map((note) => (
                <bdi key={note}>{note}</bdi>
              ))}
            </p>
          ) : null}
        </>
      ) : (
        <p className="text-app-ink-muted line-clamp-2">
          <bdi>{card.answer_text}</bdi>
        </p>
      )}
    </li>
  );
}
