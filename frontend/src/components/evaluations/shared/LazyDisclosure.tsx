"use client";

import { useState, type ReactNode } from "react";

/** Closed part of a page or form; its content loads when it is first opened. */
export function LazyDisclosure({
  label,
  children,
}: {
  label: string;
  children: ReactNode;
}) {
  const [opened, setOpened] = useState(false);
  return (
    <details
      className="border-app-border border-t py-3"
      onToggle={() => setOpened(true)}
    >
      <summary className="app-focus text-app-ink cursor-pointer rounded text-sm font-medium">
        {label}
      </summary>
      {opened ? <div className="pt-4">{children}</div> : null}
    </details>
  );
}
