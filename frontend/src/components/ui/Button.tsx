import type { ButtonHTMLAttributes, ReactNode, Ref } from "react";
import Link from "next/link";
import clsx from "clsx";

export type ButtonVariant = "primary" | "secondary" | "ghost" | "danger";
export type ButtonSize = "sm" | "md";

const VARIANT_CLASS: Record<ButtonVariant, string> = {
  primary:
    "bg-app-accent text-app-on-accent hover:bg-app-accent-hover border border-transparent",
  secondary:
    "bg-app-surface text-app-ink border border-app-border-control hover:bg-app-subtle",
  ghost:
    "bg-transparent text-app-ink-muted border border-transparent hover:bg-app-muted hover:text-app-ink",
  danger:
    "bg-app-danger text-app-on-accent border border-transparent hover:bg-app-danger-hover",
};

const SIZE_CLASS: Record<ButtonSize, string> = {
  sm: "h-8 px-3 text-sm",
  md: "h-9 px-4 text-sm",
};

/** Class names of a button, for the rare element that cannot be a `Button`. */
export function buttonClass(
  variant: ButtonVariant = "secondary",
  size: ButtonSize = "md",
): string {
  return clsx(
    "app-focus inline-flex shrink-0 items-center justify-center gap-2 rounded-lg font-medium whitespace-nowrap transition-colors disabled:cursor-not-allowed disabled:opacity-50 aria-disabled:cursor-not-allowed",
    VARIANT_CLASS[variant],
    SIZE_CLASS[size],
  );
}

export type ButtonProps = Omit<
  ButtonHTMLAttributes<HTMLButtonElement>,
  "className"
> & {
  variant?: ButtonVariant;
  size?: ButtonSize;
  /** Decorative icon before the label. */
  icon?: ReactNode;
  /** Shows a spinner and blocks a second click; the label stays readable. */
  loading?: boolean;
  /** Renders a link with the same look. Use it for navigation. */
  href?: string;
  className?: string;
  ref?: Ref<HTMLButtonElement>;
};

export function Button({
  variant = "secondary",
  size = "md",
  icon,
  loading = false,
  href,
  className,
  disabled,
  children,
  type = "button",
  ...rest
}: ButtonProps) {
  const classes = clsx(buttonClass(variant, size), className);
  if (href) {
    return (
      <Link href={href} className={classes}>
        {icon}
        {children}
      </Link>
    );
  }
  return (
    <button
      {...rest}
      type={type}
      disabled={disabled || loading}
      aria-busy={loading || undefined}
      className={classes}
    >
      {loading ? (
        <span
          aria-hidden="true"
          className="h-3.5 w-3.5 animate-spin rounded-full border-2 border-current border-e-transparent"
        />
      ) : (
        icon
      )}
      {children}
    </button>
  );
}
