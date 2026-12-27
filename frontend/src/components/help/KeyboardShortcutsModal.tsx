"use client";

import { useTranslations } from "next-intl";

import { Dialog } from "@/components/ui/Overlay";

function isMacPlatform(): boolean {
  if (typeof navigator === "undefined") return false;
  return /Mac|iPhone|iPad/i.test(navigator.platform);
}

function KeyCombo({ keys }: { keys: string[] }) {
  return (
    <span className="flex items-center gap-1">
      {keys.map((key, i) => (
        <span key={i} className="flex items-center gap-1">
          {i > 0 && (
            <span className="text-app-ink-subtle text-xs" aria-hidden="true">
              +
            </span>
          )}
          <kbd className="border-app-border bg-app-subtle text-app-ink rounded border px-1.5 py-0.5 text-xs font-semibold">
            {key}
          </kbd>
        </span>
      ))}
    </span>
  );
}

type ShortcutRow = {
  id: string;
  labelKey: string;
  keys: string[];
};

type ShortcutGroup = {
  id: string;
  groupKey: string;
  rows: ShortcutRow[];
};

type KeyboardShortcutsModalProps = {
  isOpen: boolean;
  onClose: () => void;
};

export function KeyboardShortcutsModal({
  isOpen,
  onClose,
}: KeyboardShortcutsModalProps) {
  const t = useTranslations("help");

  if (!isOpen) return null;

  const cmdKey = isMacPlatform() ? "⌘" : "Ctrl";

  const groups: ShortcutGroup[] = [
    {
      id: "navigation",
      groupKey: "shortcuts.groups.navigation",
      rows: [
        { id: "search", labelKey: "shortcuts.search", keys: [cmdKey, "K"] },
        {
          id: "shortcuts",
          labelKey: "shortcuts.openShortcuts",
          keys: ["?"],
        },
      ],
    },
    {
      id: "chat",
      groupKey: "shortcuts.groups.chat",
      rows: [
        {
          id: "submit",
          labelKey: "shortcuts.submitMessage",
          keys: [cmdKey, "↵"],
        },
      ],
    },
    {
      id: "overlays",
      groupKey: "shortcuts.groups.overlays",
      rows: [
        { id: "close", labelKey: "shortcuts.closeOverlay", keys: ["Esc"] },
        {
          id: "tab-forward",
          labelKey: "shortcuts.focusNext",
          keys: ["Tab"],
        },
        {
          id: "tab-back",
          labelKey: "shortcuts.focusPrevious",
          keys: ["⇧", "Tab"],
        },
      ],
    },
  ];

  return (
    <Dialog open onClose={onClose} title={t("keyboardShortcutsTitle")}>
      <div className="space-y-6">
        {groups.map((group) => (
          <section key={group.id}>
            <h3 className="text-app-ink-muted mb-3 font-medium">
              {t(group.groupKey as Parameters<typeof t>[0])}
            </h3>
            <ul className="space-y-2.5">
              {group.rows.map((row) => (
                <li
                  key={row.id}
                  className="flex items-center justify-between gap-4"
                >
                  <span>{t(row.labelKey as Parameters<typeof t>[0])}</span>
                  <KeyCombo keys={row.keys} />
                </li>
              ))}
            </ul>
          </section>
        ))}
      </div>
    </Dialog>
  );
}
