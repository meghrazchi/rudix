import type { ButtonHTMLAttributes, ReactNode, Ref } from "react";
import clsx from "clsx";

export type IconButtonProps = Omit<
  ButtonHTMLAttributes<HTMLButtonElement>,
  "aria-label" | "children"
> & {
  /** Accessible name; also the tooltip. */
  label: string;
  icon: ReactNode;
  size?: "sm" | "md";
  ref?: Ref<HTMLButtonElement>;
};

/** Icon-only button. 24 px is the minimum target size (WCAG 2.2, 2.5.8). */
export function IconButton({
  label,
  icon,
  size = "md",
  className,
  type = "button",
  ...rest
}: IconButtonProps) {
  return (
    <button
      title={label}
      {...rest}
      type={type}
      aria-label={label}
      className={clsx(
        "app-focus text-app-ink-muted hover:bg-app-muted hover:text-app-ink inline-flex shrink-0 items-center justify-center rounded-lg transition-colors disabled:cursor-not-allowed disabled:opacity-50",
        size === "sm" ? "h-7 w-7" : "h-9 w-9",
        className,
      )}
    >
      {icon}
    </button>
  );
}
