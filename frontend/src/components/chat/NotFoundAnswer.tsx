import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/Button";

/** Says plainly that the files hold no answer, and what to try next. */
export function NotFoundAnswer({
  onEditQuestion,
}: {
  onEditQuestion: () => void;
}) {
  const tc = useTranslations("chat.page");
  return (
    <div>
      <p className="text-app-ink text-base leading-relaxed font-medium">
        {tc("notFoundAnswer")}
      </p>
      <p className="text-app-ink-muted mt-1 text-sm">{tc("notFoundHint")}</p>
      <ul className="text-app-ink-muted mt-1 list-disc space-y-0.5 ps-5 text-sm">
        <li>{tc("notFoundTipWords")}</li>
        <li>{tc("notFoundTipFiles")}</li>
        <li>{tc("notFoundTipAccess")}</li>
      </ul>
      <div className="mt-3 flex flex-wrap gap-2">
        <Button size="sm" onClick={onEditQuestion}>
          {tc("notFoundEdit")}
        </Button>
        <Button size="sm" variant="ghost" href="/documents">
          {tc("notFoundLibrary")}
        </Button>
      </div>
    </div>
  );
}
