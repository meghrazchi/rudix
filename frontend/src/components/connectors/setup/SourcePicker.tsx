"use client";

import { useEffect, useState } from "react";
import { keepPreviousData, useInfiniteQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/Button";
import { Checkbox } from "@/components/ui/Checkbox";
import { Field } from "@/components/ui/Field";
import { Input } from "@/components/ui/Input";
import { SectionState } from "@/components/ui/SectionState";
import { listSelectableSources } from "@/lib/api/connector-setup";
import { queryKeys } from "@/lib/api/query";

const SEARCH_DELAY_MS = 300;

/** The list to choose from: search, tick, load more. */
export function SourcePicker({
  connectionId,
  label,
  selected,
  onChange,
}: {
  connectionId: string;
  label: string;
  selected: string[];
  onChange: (selected: string[]) => void;
}) {
  const t = useTranslations("connectors.detail.setup.picker");
  const [text, setText] = useState("");
  const [query, setQuery] = useState("");

  useEffect(() => {
    const timer = setTimeout(() => setQuery(text.trim()), SEARCH_DELAY_MS);
    return () => clearTimeout(timer);
  }, [text]);

  const sources = useInfiniteQuery({
    queryKey: queryKeys.connectorSources(connectionId, query),
    queryFn: ({ pageParam }) =>
      listSelectableSources(connectionId, { query, cursor: pageParam }),
    initialPageParam: null as string | null,
    getNextPageParam: (page) => page.next_cursor,
    placeholderData: keepPreviousData,
  });
  const items = sources.data?.pages.flatMap((page) => page.items) ?? [];

  return (
    <div className="space-y-3">
      <Field label={t("search", { list: label })} hideLabel>
        <Input
          type="search"
          value={text}
          placeholder={t("searchPlaceholder")}
          onChange={(event) => setText(event.target.value)}
        />
      </Field>
      <SectionState
        isLoading={sources.isLoading}
        error={sources.data ? null : sources.error}
        onRetry={() => void sources.refetch()}
        isEmpty={items.length === 0}
        emptyTitle={t(query ? "noMatch" : "empty")}
        // Some sources answer a search page by page: an empty page can be
        // followed by one with matches.
        emptyAction={
          sources.hasNextPage ? (
            <Button
              loading={sources.isFetchingNextPage}
              onClick={() => void sources.fetchNextPage()}
            >
              {t("more")}
            </Button>
          ) : undefined
        }
      >
        <fieldset>
          <legend className="sr-only">{label}</legend>
          <ul className="divide-app-border border-app-border max-h-80 divide-y overflow-y-auto rounded-lg border">
            {items.map((source) => (
              <li key={source.id} className="px-4 py-2.5">
                {source.selectable ? (
                  <Checkbox
                    label={source.name}
                    checked={selected.includes(source.id)}
                    onChange={(event) =>
                      onChange(
                        event.target.checked
                          ? [...selected, source.id]
                          : selected.filter((id) => id !== source.id),
                      )
                    }
                  />
                ) : (
                  <span className="text-app-ink-subtle text-sm">
                    <bdi>{source.name}</bdi>
                  </span>
                )}
              </li>
            ))}
          </ul>
        </fieldset>
        {sources.hasNextPage ? (
          <Button
            size="sm"
            loading={sources.isFetchingNextPage}
            onClick={() => void sources.fetchNextPage()}
          >
            {t("more")}
          </Button>
        ) : null}
      </SectionState>
      <p aria-live="polite" className="text-app-ink-muted text-sm">
        {t("selected", { count: selected.length })}
      </p>
    </div>
  );
}
