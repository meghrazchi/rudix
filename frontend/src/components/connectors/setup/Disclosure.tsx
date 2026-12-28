"use client";

import { useId, useState, type ReactNode } from "react";
import { ChevronDown } from "lucide-react";
import clsx from "clsx";

/** A closed section most people never need to open. */
export function Disclosure({
  title,
  subtitle,
  defaultOpen = false,
  children,
}: {
  title: string;
  subtitle: string;
  defaultOpen?: boolean;
  children: ReactNode;
}) {
  const [isOpen, setIsOpen] = useState(defaultOpen);
  const panelId = useId();
  return (
    <section className="border-app-border border-y text-sm">
      <button
        type="button"
        aria-expanded={isOpen}
        aria-controls={isOpen ? panelId : undefined}
        onClick={() => setIsOpen((open) => !open)}
        className="app-focus flex w-full items-start justify-between gap-3 rounded py-3 text-start"
      >
        <span>
          <span className="text-app-ink block font-medium">{title}</span>
          <span className="text-app-ink-muted block">{subtitle}</span>
        </span>
        <ChevronDown
          aria-hidden="true"
          className={clsx(
            "text-app-ink-subtle mt-0.5 h-4 w-4 shrink-0 transition-transform",
            isOpen && "rotate-180",
          )}
        />
      </button>
      {isOpen ? (
        <div id={panelId} className="text-app-ink space-y-5 pb-5">
          {children}
        </div>
      ) : null}
    </section>
  );
}
