"use client";

import { useId, useRef, type ReactNode } from "react";
import { useOverlayFocus } from "@/lib/use-overlay-focus";

/** Modal frame shared by the billing dialogs: focus trap, Escape, backdrop click. */
export function BillingDialogFrame({
  title,
  onClose,
  children,
  testId,
}: {
  title: string;
  onClose: () => void;
  children: ReactNode;
  testId?: string;
}) {
  const overlayRef = useRef<HTMLDivElement>(null);
  const dialogRef = useRef<HTMLDivElement>(null);
  const titleId = useId();
  useOverlayFocus({ isOpen: true, containerRef: dialogRef, onClose });

  return (
    <div
      ref={overlayRef}
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4"
      onClick={(event) => {
        if (event.target === overlayRef.current) onClose();
      }}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        data-testid={testId}
        className="w-full max-w-md rounded-2xl border border-[#d7d4e8] bg-white p-6 shadow-xl"
      >
        <h2 id={titleId} className="mb-4 text-lg font-semibold text-[#1b1b24]">
          {title}
        </h2>
        {children}
      </div>
    </div>
  );
}
