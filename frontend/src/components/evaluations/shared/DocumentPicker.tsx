"use client";

import { useState } from "react";
import { X } from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { useTranslations } from "next-intl";

import { Checkbox } from "@/components/ui/Checkbox";
import { Field } from "@/components/ui/Field";
import { IconButton } from "@/components/ui/IconButton";
import { Input } from "@/components/ui/Input";
import { SectionState } from "@/components/ui/SectionState";
import { listDocuments } from "@/lib/api/documents";
import { useDebouncedValue } from "@/lib/pagination/useDebouncedValue";

export type PickedDocument = { id: string; name: string };

/** Finds documents by name. The search runs only after the first letters. */
export function DocumentPicker({
  label,
  hint,
  value,
  max,
  onChange,
}: {
  label: string;
  hint?: string;
  value: readonly PickedDocument[];
  max: number;
  onChange: (next: PickedDocument[]) => void;
}) {
  const t = useTranslations("evaluations.documents");
  const [typed, setTyped] = useState("");
  const search = useDebouncedValue(typed.trim(), 300);
  const found = useQuery({
    queryKey: ["documents", "evaluation-picker", search],
    queryFn: () => listDocuments({ search, limit: 8, offset: 0 }),
    enabled: search !== "",
  });
  const remove = (id: string) =>
    onChange(value.filter((picked) => picked.id !== id));
  return (
    <div className="space-y-2">
      <Field label={label} hint={hint}>
        <Input
          type="search"
          value={typed}
          placeholder={t("search")}
          onChange={(event) => setTyped(event.target.value)}
        />
      </Field>
      {value.length > 0 ? (
        <ul aria-label={t("chosen")} className="space-y-1">
          {value.map((picked) => (
            <li
              key={picked.id}
              className="flex items-center justify-between gap-2"
            >
              <bdi className="min-w-0 break-words">{picked.name}</bdi>
              <IconButton
                size="sm"
                label={t("remove", { name: picked.name })}
                icon={<X aria-hidden="true" className="h-4 w-4" />}
                onClick={() => remove(picked.id)}
              />
            </li>
          ))}
        </ul>
      ) : null}
      {search ? (
        <SectionState
          isLoading={found.isLoading}
          error={found.error}
          onRetry={() => void found.refetch()}
          isEmpty={found.data?.items.length === 0}
          emptyTitle={t("none")}
        >
          <div className="space-y-2">
            {found.data?.items.map((document) => {
              const picked = value.some(
                (item) => item.id === document.document_id,
              );
              return (
                <Checkbox
                  key={document.document_id}
                  label={document.filename}
                  checked={picked}
                  disabled={!picked && max > 1 && value.length >= max}
                  onChange={() => {
                    if (picked) return remove(document.document_id);
                    const next = {
                      id: document.document_id,
                      name: document.filename,
                    };
                    onChange(max === 1 ? [next] : [...value, next]);
                  }}
                />
              );
            })}
          </div>
        </SectionState>
      ) : null}
    </div>
  );
}
