"use client";

import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type CSSProperties,
  type ReactNode,
} from "react";
import clsx from "clsx";

import { IconButton } from "@/components/ui/IconButton";

export type PopoverProps = {
  /** Accessible name of the button and the panel. */
  label: string;
  icon: ReactNode;
  size?: "sm" | "md";
  /**
   * Places the panel relative to the window, for buttons inside a scrolling
   * list that would cut it off.
   */
  floating?: boolean;
  /** Content, or a function that receives `close` (menus of actions). */
  children: ReactNode | ((close: () => void) => ReactNode);
};

const PANEL_SPACE = 160;

/** Under the button, or above it near the end of the window. */
function floatingPosition(button: HTMLElement): CSSProperties {
  const rect = button.getBoundingClientRect();
  const below = rect.bottom + PANEL_SPACE < window.innerHeight;
  const vertical = below
    ? { top: rect.bottom + 4 }
    : { bottom: window.innerHeight - rect.top + 4 };
  return getComputedStyle(button).direction === "rtl"
    ? { ...vertical, left: rect.left }
    : { ...vertical, right: window.innerWidth - rect.right };
}

/** Icon button with a small panel; closes on Escape and on an outside click. */
export function Popover({
  label,
  icon,
  size,
  floating = false,
  children,
}: PopoverProps) {
  const [open, setOpen] = useState(false);
  const [position, setPosition] = useState<CSSProperties>({});
  const containerRef = useRef<HTMLDivElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const close = useCallback(() => setOpen(false), []);

  useEffect(() => {
    if (!open) return;
    function onPointerDown(event: PointerEvent) {
      if (!containerRef.current?.contains(event.target as Node)) close();
    }
    function onKeyDown(event: KeyboardEvent) {
      if (event.key !== "Escape") return;
      close();
      buttonRef.current?.focus();
    }
    document.addEventListener("pointerdown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    // A floating panel does not follow its button, so scrolling closes it.
    if (floating) document.addEventListener("scroll", close, true);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
      document.removeEventListener("scroll", close, true);
    };
  }, [close, floating, open]);

  return (
    <div ref={containerRef} className="relative">
      <IconButton
        ref={buttonRef}
        label={label}
        icon={icon}
        size={size}
        aria-expanded={open}
        onClick={(event) => {
          if (floating) setPosition(floatingPosition(event.currentTarget));
          setOpen((previous) => !previous);
        }}
      />
      {open ? (
        <div
          role="group"
          aria-label={label}
          style={floating ? position : undefined}
          className={clsx(
            "border-app-border bg-app-surface z-50 rounded-lg border shadow-lg",
            floating
              ? "fixed min-w-40"
              : "absolute end-0 top-full mt-1 min-w-52",
          )}
        >
          {typeof children === "function" ? children(close) : children}
        </div>
      ) : null}
    </div>
  );
}
