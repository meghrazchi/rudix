"use client";

import { useState, type FormEvent } from "react";
import { SlidersHorizontal, X } from "lucide-react";
import { useTranslations } from "next-intl";

import { usePeople } from "@/components/admin/insights/use-people";
import {
  NO_FILTERS,
  type UsageFilters,
} from "@/components/admin/usage/use-usage-data";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { Input, Select } from "@/components/ui/Input";
import { Popover } from "@/components/ui/Popover";
import type { FeatureArea } from "@/lib/api/admin-usage";

const AREAS: readonly FeatureArea[] = [
  "all",
  "chat",
  "agent",
  "evaluation",
  "pipeline",
  "api",
];

/** Area in view, person and model behind "Filters", active ones removable. */
export function UsageFilterBar({
  filters,
  onChange,
}: {
  filters: UsageFilters;
  onChange: (next: UsageFilters) => void;
}) {
  const t = useTranslations("adminUsage");
  const { people, nameOf } = usePeople();
  const [draft, setDraft] = useState(NO_FILTERS);
  const active = (["person", "model"] as const).flatMap((key) => {
    const value = filters[key];
    if (value === null) return [];
    return [{ key, text: key === "person" ? nameOf(value) : value }];
  });

  function apply(event: FormEvent, close: () => void) {
    event.preventDefault();
    onChange({
      ...filters,
      person: draft.person?.trim() || null,
      model: draft.model?.trim() || null,
    });
    close();
  }

  return (
    <div className="flex flex-wrap items-center gap-2">
      <div className="w-52">
        <Select
          aria-label={t("feature")}
          value={filters.area}
          onChange={(event) =>
            onChange({ ...filters, area: event.target.value as FeatureArea })
          }
        >
          {AREAS.map((area) => (
            <option key={area} value={area}>
              {t(`areas.${area}`)}
            </option>
          ))}
        </Select>
      </div>
      <Popover
        label={t("filters")}
        icon={<SlidersHorizontal aria-hidden="true" className="h-4 w-4" />}
      >
        {(close) => (
          <form
            className="w-72 space-y-4 p-4"
            onSubmit={(event) => apply(event, close)}
          >
            {people.length > 0 ? (
              <Field label={t("person")}>
                <Select
                  value={draft.person ?? ""}
                  onChange={(event) =>
                    setDraft({ ...draft, person: event.target.value })
                  }
                >
                  <option value="">{t("everyone")}</option>
                  {people.map(({ id, name }) => (
                    <option key={id} value={id}>
                      {name}
                    </option>
                  ))}
                </Select>
              </Field>
            ) : (
              <Field label={t("person")} hint={t("personHint")}>
                <Input
                  value={draft.person ?? ""}
                  onChange={(event) =>
                    setDraft({ ...draft, person: event.target.value })
                  }
                />
              </Field>
            )}
            <Field label={t("model")} hint={t("modelHint")}>
              <Input
                value={draft.model ?? ""}
                onChange={(event) =>
                  setDraft({ ...draft, model: event.target.value })
                }
              />
            </Field>
            <Button type="submit" variant="secondary" size="sm">
              {t("apply")}
            </Button>
          </form>
        )}
      </Popover>
      {active.map(({ key, text }) => (
        <Button
          key={key}
          size="sm"
          icon={<X aria-hidden="true" className="h-3.5 w-3.5" />}
          aria-label={t("removeFilter", { filter: text })}
          onClick={() => onChange({ ...filters, [key]: null })}
        >
          <span dir="auto">{text}</span>
        </Button>
      ))}
    </div>
  );
}
