"use client";

type PickerSearchInputProps = {
  value: string;
  onChange: (value: string) => void;
  placeholder: string;
  ariaLabel: string;
  disabled?: boolean;
  className?: string;
};

/** Compact search box for server-searched pickers. */
export function PickerSearchInput({
  value,
  onChange,
  placeholder,
  ariaLabel,
  disabled = false,
  className,
}: PickerSearchInputProps) {
  return (
    <div className={`relative ${className ?? ""}`}>
      <span
        aria-hidden="true"
        className="material-symbols-outlined text-app-ink-subtle pointer-events-none absolute top-1/2 left-2 -translate-y-1/2 text-base"
      >
        search
      </span>
      <input
        type="search"
        value={value}
        disabled={disabled}
        aria-label={ariaLabel}
        placeholder={placeholder}
        onChange={(event) => onChange(event.target.value)}
        className="border-app-border text-app-ink placeholder:text-app-ink-subtle focus:ring-app-accent/20 bg-app-surface h-9 w-full rounded-lg border pr-3 pl-8 text-sm outline-none focus:ring-2 disabled:opacity-60"
      />
    </div>
  );
}
