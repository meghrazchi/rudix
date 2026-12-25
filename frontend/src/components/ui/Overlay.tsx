"use client";

import { useId, useRef, type ReactNode } from "react";
import { X } from "lucide-react";
import clsx from "clsx";
import { useTranslations } from "next-intl";

import { IconButton } from "@/components/ui/IconButton";
import { useOverlayFocus } from "@/lib/use-overlay-focus";

type OverlayProps = {
  open: boolean;
  onClose: () => void;
  title: string;
  description?: ReactNode;
  children?: ReactNode;
  /** Buttons at the end; the primary one last. */
  footer?: ReactNode;
};

/** Focus trap, Escape, backdrop click and scroll lock shared by both overlays. */
function OverlayPanel({
  onClose,
  title,
  description,
  children,
  footer,
  wrapperClass,
  panelClass,
}: Omit<OverlayProps, "open"> & { wrapperClass: string; panelClass: string }) {
  const t = useTranslations("ui");
  const id = useId();
  const panelRef = useRef<HTMLDivElement>(null);
  useOverlayFocus({ isOpen: true, containerRef: panelRef, onClose });
  return (
    <div
      className={clsx("bg-app-overlay fixed inset-0 z-50 flex", wrapperClass)}
    >
      <div
        aria-hidden="true"
        data-testid="overlay-backdrop"
        className="absolute inset-0"
        onClick={onClose}
      />
      <div
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={`${id}-title`}
        aria-describedby={description ? `${id}-description` : undefined}
        className={clsx(
          "bg-app-surface text-app-ink relative flex flex-col shadow-xl outline-none",
          panelClass,
        )}
      >
        <div className="flex items-start justify-between gap-4 px-6 pt-5 pb-4">
          <div className="min-w-0">
            <h2 id={`${id}-title`} className="text-lg font-semibold">
              {title}
            </h2>
            {description ? (
              <div
                id={`${id}-description`}
                className="text-app-ink-muted mt-1 text-sm"
              >
                {description}
              </div>
            ) : null}
          </div>
          <IconButton
            label={t("close")}
            icon={<X aria-hidden="true" className="h-4 w-4" />}
            size="sm"
            onClick={onClose}
          />
        </div>
        {children ? (
          <div className="min-h-0 flex-1 overflow-y-auto px-6 pb-6 text-sm">
            {children}
          </div>
        ) : null}
        {footer ? (
          <div className="border-app-border flex flex-wrap justify-end gap-2 border-t px-6 py-4">
            {footer}
          </div>
        ) : null}
      </div>
    </div>
  );
}

export type DialogProps = OverlayProps;

/** Short, focused task in the middle of the screen. */
export function Dialog({ open, ...props }: DialogProps) {
  if (!open) return null;
  return (
    <OverlayPanel
      {...props}
      wrapperClass="items-center justify-center p-4"
      panelClass="max-h-[85vh] w-full max-w-lg rounded-xl"
    />
  );
}

export type DrawerProps = OverlayProps & {
  /** "md" 480 px (default), "lg" 720 px; full width on small screens. */
  size?: "md" | "lg";
};

/** Details of one row, or a longer form, at the end side of the screen. */
export function Drawer({ open, size = "md", ...props }: DrawerProps) {
  if (!open) return null;
  return (
    <OverlayPanel
      {...props}
      wrapperClass="justify-end"
      panelClass={clsx(
        "app-drawer-in h-full w-full",
        size === "lg" ? "sm:max-w-[720px]" : "sm:max-w-[480px]",
      )}
    />
  );
}
