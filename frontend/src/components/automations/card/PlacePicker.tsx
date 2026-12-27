"use client";

import { useQueryClient } from "@tanstack/react-query";
import { X } from "lucide-react";
import { useTranslations } from "next-intl";
import { useFormContext, useWatch } from "react-hook-form";

import { SearchPicker } from "@/components/admin/kit/SearchPicker";
import {
  PLACES,
  type CardForm,
} from "@/components/automations/card/card-schema";
import {
  rememberPlace,
  usePlaceName,
  usePlaceSource,
  type NamedMode,
} from "@/components/automations/card/places";
import { Field } from "@/components/ui/Field";
import { IconButton } from "@/components/ui/IconButton";
import { Select } from "@/components/ui/Input";

const MAX = 50;

function ChosenPlace({
  mode,
  id,
  everyState,
  onRemove,
}: {
  mode: NamedMode;
  id: string;
  everyState: boolean;
  onRemove: () => void;
}) {
  const t = useTranslations("automations.card");
  const { name, isLoading } = usePlaceName(mode, id, everyState);
  const text = name ?? (isLoading ? "..." : t("gone"));
  return (
    <li className="flex items-center justify-between gap-2">
      <bdi
        className={`min-w-0 break-words ${name ? "" : "text-app-ink-subtle"}`}
      >
        {text}
      </bdi>
      <IconButton
        size="sm"
        label={t("remove", { name: text })}
        icon={<X aria-hidden="true" className="h-4 w-4" />}
        onClick={onRemove}
      />
    </li>
  );
}

/** Places of one kind, found by name. */
function ChosenPlaces({ mode }: { mode: NamedMode }) {
  const t = useTranslations("automations.card");
  const client = useQueryClient();
  const { control, setValue, formState } = useFormContext<CardForm>();
  const [ids, recipe] = useWatch({ control, name: ["ids", "recipe"] });
  const everyState = recipe === "source_problems";
  const source = usePlaceSource(mode, everyState);
  const change = (next: string[]) =>
    setValue("ids", next, { shouldValidate: formState.isSubmitted });
  return (
    <div className="space-y-2">
      {ids.length < MAX ? (
        <SearchPicker
          label={t("add")}
          placeholder={t(`places.${mode}`)}
          source={source}
          value={null}
          error={formState.errors.ids ? t("invalid.place") : null}
          onSelect={(option) => {
            if (!option || ids.includes(option.id)) return;
            rememberPlace(client, mode, option);
            change([...ids, option.id]);
          }}
        />
      ) : null}
      {ids.length > 0 ? (
        <ul aria-label={t("chosen")} className="space-y-1">
          {ids.map((id) => (
            <ChosenPlace
              key={id}
              mode={mode}
              id={id}
              everyState={everyState}
              onRemove={() => change(ids.filter((other) => other !== id))}
            />
          ))}
        </ul>
      ) : null}
    </div>
  );
}

/** Where to look: everything the person may open, or a few chosen places. */
export function PlacePicker() {
  const t = useTranslations("automations.card");
  const { control, register, setValue } = useFormContext<CardForm>();
  const [mode, recipe] = useWatch({ control, name: ["mode", "recipe"] });
  const modes = PLACES.filter(
    (value) =>
      recipe !== "source_problems" ||
      value === "all" ||
      value === "connections",
  );
  return (
    <div className="space-y-3">
      <Field label={t("where")}>
        <Select {...register("mode", { onChange: () => setValue("ids", []) })}>
          {modes.map((value) => (
            <option key={value} value={value}>
              {t(`places.${value}`)}
            </option>
          ))}
        </Select>
      </Field>
      {mode === "all" ? null : <ChosenPlaces key={mode} mode={mode} />}
    </div>
  );
}
