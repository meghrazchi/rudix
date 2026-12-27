"use client";

import { useId, useState, type KeyboardEvent, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { X } from "lucide-react";
import { useTranslations } from "next-intl";

import { When } from "@/components/admin/kit/When";
import { Field } from "@/components/ui/Field";
import { IconButton } from "@/components/ui/IconButton";
import { Input } from "@/components/ui/Input";
import { useDebouncedValue } from "@/lib/pagination/useDebouncedValue";

export type PickerOption = {
  id: string;
  name: string;
  detail?: string;
  /** Time that tells similar entries apart. */
  at?: string | null;
};

export type PickerSource = {
  /** Part of the query key. */
  key: string;
  load: (query: string) => Promise<PickerOption[]>;
  /** The server cannot search this list, so the picker filters what it got. */
  filterHere?: boolean;
};

const UUID = /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;

/**
 * Finds one thing by its name, so nobody has to type an ID. With `acceptId` a
 * pasted ID is offered too, for entries that are not in the list.
 */
export function SearchPicker({
  label,
  placeholder,
  hint,
  error,
  required,
  source,
  value,
  onSelect,
  acceptId = false,
}: {
  label: string;
  placeholder: string;
  hint?: ReactNode;
  error?: string | null;
  required?: boolean;
  source: PickerSource;
  value: PickerOption | null;
  onSelect: (option: PickerOption | null) => void;
  acceptId?: boolean;
}) {
  const t = useTranslations("adminKit.picker");
  const listId = useId();
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const text = query.trim();
  const asked = useDebouncedValue(source.filterHere ? "" : text);
  const list = useQuery({
    queryKey: ["picker", source.key, asked],
    queryFn: () => source.load(asked),
    enabled: open,
    placeholderData: (previous, last) =>
      last?.queryKey[1] === source.key ? previous : undefined,
  });
  const isBusy = list.isFetching;
  const words = text.toLowerCase();
  const found = (list.data ?? []).filter(
    ({ name, detail = "" }) =>
      !source.filterHere || `${name} ${detail}`.toLowerCase().includes(words),
  );
  const options =
    acceptId && UUID.test(text) && !found.some(({ id }) => id === text)
      ? [...found, { id: text, name: t("useId"), detail: text }]
      : found;
  const status = isBusy
    ? t("searching")
    : options.length > 0
      ? null
      : t(list.error ? "failed" : "empty");

  function select(option: PickerOption) {
    // An ID stands for itself; its row says only "Use this ID".
    onSelect(option.id === text ? { id: text, name: text } : option);
    setQuery("");
    setOpen(false);
  }
  function handleKey(event: KeyboardEvent) {
    const step = { ArrowDown: 1, ArrowUp: -1 }[event.key];
    if (step && options.length > 0) {
      event.preventDefault();
      setOpen(true);
      setActive((index) =>
        index < 0 && step < 0
          ? options.length - 1
          : (index + step + options.length) % options.length,
      );
    } else if (event.key === "Enter" && open && options[active]) {
      event.preventDefault();
      select(options[active]);
    } else if (event.key === "Escape" && open) {
      // Closes the list only, not the dialog around it.
      event.stopPropagation();
      setOpen(false);
    }
  }

  return (
    <div className="relative">
      <Field label={label} hint={hint} error={error} required={required}>
        <Input
          value={value ? value.name : query}
          onChange={(event) => {
            if (value) onSelect(null);
            setQuery(event.target.value);
            setActive(-1);
            setOpen(true);
          }}
          onFocus={() => setOpen(true)}
          onBlur={() => setOpen(false)}
          onKeyDown={handleKey}
          placeholder={placeholder}
          autoComplete="off"
          spellCheck={false}
          className="pe-10"
          role="combobox"
          aria-autocomplete="list"
          aria-controls={listId}
          aria-expanded={open}
          aria-activedescendant={
            open && options[active] ? `${listId}-${active}` : undefined
          }
        />
      </Field>
      {value ? (
        <div className="absolute end-1 top-[29px]">
          <IconButton
            size="sm"
            label={t("clear")}
            icon={<X aria-hidden="true" className="h-4 w-4" />}
            onClick={() => onSelect(null)}
          />
        </div>
      ) : null}
      {open ? (
        <div className="border-app-border bg-app-surface absolute top-[68px] z-20 max-h-72 w-full overflow-y-auto rounded-lg border py-1 shadow-lg">
          {status ? (
            <p role="status" className="text-app-ink-muted px-3 py-2 text-sm">
              {status}
            </p>
          ) : null}
          <ul id={listId} role="listbox" aria-label={label}>
            {isBusy
              ? null
              : options.map((option, index) => (
                  <li
                    key={option.id}
                    id={`${listId}-${index}`}
                    role="option"
                    aria-selected={index === active}
                    // Before the blur of the input, which closes the list.
                    onMouseDown={() => select(option)}
                    className={`hover:bg-app-subtle cursor-pointer px-3 py-2 text-sm ${
                      index === active ? "bg-app-subtle" : ""
                    }`}
                  >
                    <span dir="auto" className="text-app-ink block truncate">
                      {option.name}
                    </span>
                    {option.detail || option.at ? (
                      <span className="text-app-ink-subtle block truncate text-[13px]">
                        {option.detail}
                        {option.detail && option.at ? " · " : null}
                        {option.at ? <When value={option.at} /> : null}
                      </span>
                    ) : null}
                  </li>
                ))}
          </ul>
        </div>
      ) : null}
    </div>
  );
}
