"use client";

import { useId, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { X } from "lucide-react";
import { useTranslations } from "next-intl";

import { Field } from "@/components/ui/Field";
import { IconButton } from "@/components/ui/IconButton";
import { Input } from "@/components/ui/Input";
import {
  searchOrgUsers,
  type OrgMemberResult,
} from "@/lib/api/access-debugger";

const nameOf = (person: OrgMemberResult) => person.display_name ?? person.email;

/** Finds one person of the organization by name or email. */
export function PersonPicker({
  value,
  onSelect,
}: {
  value: OrgMemberResult | null;
  onSelect: (person: OrgMemberResult | null) => void;
}) {
  const t = useTranslations("adminAccessDebugger");
  const listId = useId();
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const { data, isFetching } = useQuery({
    queryKey: ["access-debugger", "users", query],
    queryFn: () => searchOrgUsers({ q: query, limit: 10 }),
    enabled: open,
    placeholderData: (previous) => previous,
  });
  const people = data?.items ?? [];

  function select(person: OrgMemberResult) {
    onSelect(person);
    setQuery(nameOf(person));
    setOpen(false);
  }
  function handleKey(event: React.KeyboardEvent) {
    const step = { ArrowDown: 1, ArrowUp: -1 }[event.key];
    if (step && people.length > 0) {
      event.preventDefault();
      setOpen(true);
      setActive((index) => (index + step + people.length) % people.length);
    } else if (event.key === "Enter" && open && people[active]) {
      event.preventDefault();
      select(people[active]);
    } else if (event.key === "Escape") {
      setOpen(false);
    }
  }

  return (
    <div className="relative">
      <Field label={t("form.subjectUser")} hint={value?.email} required>
        <Input
          value={value ? nameOf(value) : query}
          onChange={(event) => {
            onSelect(null);
            setQuery(event.target.value);
            setActive(-1);
            setOpen(true);
          }}
          onFocus={() => setOpen(true)}
          onBlur={() => setOpen(false)}
          onKeyDown={handleKey}
          placeholder={t("userSearch.placeholder")}
          autoComplete="off"
          role="combobox"
          aria-autocomplete="list"
          aria-controls={listId}
          aria-expanded={open}
          aria-activedescendant={
            open && people[active] ? `${listId}-${active}` : undefined
          }
        />
      </Field>
      {value ? (
        <div className="absolute end-1 top-[29px]">
          <IconButton
            size="sm"
            label={t("userSearch.clear")}
            icon={<X aria-hidden="true" className="h-4 w-4" />}
            onClick={() => {
              onSelect(null);
              setQuery("");
            }}
          />
        </div>
      ) : null}
      {open ? (
        <div className="border-app-border bg-app-surface absolute top-[68px] z-20 max-h-72 w-full overflow-y-auto rounded-lg border py-1 shadow-lg">
          {isFetching || people.length === 0 ? (
            <p role="status" className="text-app-ink-muted px-3 py-2 text-sm">
              {t(isFetching ? "userSearch.searching" : "userSearch.empty")}
            </p>
          ) : null}
          <ul id={listId} role="listbox" aria-label={t("form.subjectUser")}>
            {isFetching
              ? null
              : people.map((person, index) => (
                  <li
                    key={person.user_id}
                    id={`${listId}-${index}`}
                    role="option"
                    aria-selected={index === active}
                    // Before the blur of the input, which closes the list.
                    onMouseDown={() => select(person)}
                    className={`hover:bg-app-subtle cursor-pointer px-3 py-2 text-sm ${
                      index === active ? "bg-app-subtle" : ""
                    }`}
                  >
                    <span className="text-app-ink block truncate">
                      {nameOf(person)}
                    </span>
                    <span className="text-app-ink-subtle block truncate text-[13px]">
                      {person.email} · {person.role}
                    </span>
                  </li>
                ))}
          </ul>
        </div>
      ) : null}
    </div>
  );
}
