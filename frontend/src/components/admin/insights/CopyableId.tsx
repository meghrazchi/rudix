"use client";

import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/Button";

/** An identifier people pass on to support, with a copy button. */
export function CopyableId({ value }: { value: string }) {
  const t = useTranslations("settings.profile");
  const [copied, setCopied] = useState(false);
  useEffect(() => {
    if (!copied) return;
    const timer = setTimeout(() => setCopied(false), 2000);
    return () => clearTimeout(timer);
  }, [copied]);
  return (
    <span className="flex flex-wrap items-center gap-x-3 gap-y-1">
      <span dir="ltr" className="font-mono text-[13px] break-all">
        {value}
      </span>
      <Button
        size="sm"
        variant="ghost"
        onClick={() =>
          void navigator.clipboard.writeText(value).then(() => setCopied(true))
        }
      >
        {copied ? t("copied") : t("copyId")}
      </Button>
    </span>
  );
}
