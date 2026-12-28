"use client";

import { useState } from "react";
import { Download } from "lucide-react";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/Button";
import { Popover } from "@/components/ui/Popover";

export type ExportFormat = "csv" | "json";

/** Downloads what the page shows; the file is made by the backend. */
export function ExportMenu({
  formats = ["csv", "json"],
  fileName,
  load,
}: {
  formats?: readonly ExportFormat[];
  /** Without the extension. */
  fileName: string;
  load: (format: ExportFormat) => Promise<Blob>;
}) {
  const t = useTranslations("adminOverview.export");
  const [pending, setPending] = useState<ExportFormat | null>(null);
  const [failed, setFailed] = useState(false);

  async function run(format: ExportFormat, close: () => void) {
    setPending(format);
    setFailed(false);
    try {
      const url = URL.createObjectURL(await load(format));
      const link = document.createElement("a");
      link.href = url;
      link.download = `${fileName}.${format}`;
      link.click();
      URL.revokeObjectURL(url);
      close();
    } catch {
      setFailed(true);
    } finally {
      setPending(null);
    }
  }

  return (
    <Popover
      label={t("label")}
      icon={<Download aria-hidden="true" className="h-4 w-4" />}
    >
      {(close) => (
        <div className="p-1.5">
          {formats.map((format) => (
            <Button
              key={format}
              variant="ghost"
              className="w-full justify-start"
              loading={pending === format}
              disabled={pending !== null}
              onClick={() => void run(format, close)}
            >
              {t(format)}
            </Button>
          ))}
          {failed ? (
            <p role="alert" className="text-app-danger max-w-56 p-2 text-sm">
              {t("failed")}
            </p>
          ) : null}
        </div>
      )}
    </Popover>
  );
}
