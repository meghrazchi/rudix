"use client";

import { MoreHorizontal } from "lucide-react";
import clsx from "clsx";
import { useTranslations } from "next-intl";

import { Popover } from "@/components/ui/Popover";

export type MenuAction = {
  label: string;
  onSelect: () => void;
  /** Red text: deletion, revocation, loss of access. */
  danger?: boolean;
  disabled?: boolean;
};

/**
 * Actions of one row. A single action stays visible as a text button; two or
 * more sit behind one menu button named after the row.
 */
export function RowMenu({
  name,
  actions,
}: {
  /** Name of the row in words, for the accessible name of the button. */
  name: string;
  actions: readonly MenuAction[];
}) {
  const t = useTranslations("adminKit");
  if (actions.length === 0) return null;
  if (actions.length === 1) {
    const [action] = actions;
    return (
      <button
        type="button"
        disabled={action.disabled}
        onClick={action.onSelect}
        className={clsx(
          "app-focus rounded text-sm font-medium whitespace-nowrap hover:underline disabled:cursor-not-allowed disabled:opacity-50",
          action.danger ? "text-app-danger" : "text-app-accent",
        )}
      >
        {action.label}
      </button>
    );
  }
  return (
    <Popover
      floating
      size="sm"
      label={t("actionsFor", { name })}
      icon={<MoreHorizontal aria-hidden="true" className="h-4 w-4" />}
    >
      {(close) => (
        <ul className="p-1 text-start">
          {actions.map((action) => (
            <li key={action.label}>
              <button
                type="button"
                disabled={action.disabled}
                onClick={() => {
                  close();
                  action.onSelect();
                }}
                className={clsx(
                  "app-focus hover:bg-app-subtle block w-full rounded px-3 py-2 text-start text-sm whitespace-nowrap disabled:cursor-not-allowed disabled:opacity-50",
                  action.danger ? "text-app-danger" : "text-app-ink",
                )}
              >
                {action.label}
              </button>
            </li>
          ))}
        </ul>
      )}
    </Popover>
  );
}
