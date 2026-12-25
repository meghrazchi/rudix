import { useTranslations } from "next-intl";

import { buttonClass } from "@/components/ui/Button";

type RetryActionProps = {
  onRetry?: (() => void) | null;
  label?: string;
  disabled?: boolean;
  className?: string;
};

export function RetryAction({
  onRetry,
  label,
  disabled = false,
  className,
}: RetryActionProps) {
  const t = useTranslations("states");
  if (!onRetry) {
    return null;
  }

  return (
    <button
      type="button"
      onClick={onRetry}
      disabled={disabled}
      className={className ?? buttonClass("secondary", "sm")}
    >
      {label ?? t("retry")}
    </button>
  );
}
