"use client";

import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/Button";
import { StatTile, type StatTileProps } from "@/components/ui/StatTile";

/** A figure that says so when it could not be loaded, instead of "No data". */
export function FigureTile({
  error,
  onRetry,
  ...tile
}: StatTileProps & { error: unknown; onRetry: () => void }) {
  const t = useTranslations("adminOverview");
  if (!error) return <StatTile {...tile} />;
  return (
    <div
      role="alert"
      className="border-app-border bg-app-surface min-h-[116px] rounded-lg border p-4"
    >
      <p className="text-app-ink-muted text-sm">{tile.label}</p>
      <p className="text-app-ink mt-2 text-sm">{t("notLoaded")}</p>
      <Button variant="ghost" size="sm" className="-ms-3" onClick={onRetry}>
        {t("attention.retry")}
      </Button>
    </div>
  );
}
