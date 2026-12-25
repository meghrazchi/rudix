"use client";

import { useEffect } from "react";
import { Check } from "lucide-react";

/** Short confirmation at the bottom; goes away on its own. */
export function SavedNotice({
  message,
  onGone,
}: {
  message: string | null;
  onGone: () => void;
}) {
  useEffect(() => {
    if (!message) return;
    const timer = setTimeout(onGone, 5000);
    return () => clearTimeout(timer);
  }, [message, onGone]);
  return (
    <div
      role="status"
      className="pointer-events-none fixed inset-x-4 bottom-6 z-40 flex justify-center"
    >
      {message ? (
        <p className="bg-app-ink text-app-surface flex items-center gap-2 rounded-lg px-4 py-2.5 text-sm">
          <Check aria-hidden="true" className="h-4 w-4 shrink-0" />
          {message}
        </p>
      ) : null}
    </div>
  );
}
