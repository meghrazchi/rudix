import { useTranslations } from "next-intl";

import {
  PatternCard,
  type PatternVariant,
} from "@/components/public/site/PatternCard";
import {
  SectionHeading,
  SiteSection,
} from "@/components/public/site/primitives";

const NOTES: readonly {
  key: "documents" | "questions" | "storage";
  icon: string;
  pattern: PatternVariant;
}[] = [
  { key: "documents", icon: "folder_managed", pattern: "dots" },
  { key: "questions", icon: "forum", pattern: "grid" },
  { key: "storage", icon: "database", pattern: "concentric" },
];

export function PricingUsage() {
  const t = useTranslations("public.pricing.usageLimits");

  return (
    <SiteSection
      labelledBy="usage-limits-title"
      className="bg-site-surface border-site-border border-y"
    >
      <SectionHeading
        id="usage-limits-title"
        eyebrow={t("eyebrow")}
        title={t("heading")}
        description={t("description")}
      />
      <ul className="mt-12 grid grid-cols-1 gap-6 md:grid-cols-3">
        {NOTES.map((note) => (
          <PatternCard
            key={note.key}
            icon={note.icon}
            pattern={note.pattern}
            title={t(`${note.key}Title`)}
            description={t(`${note.key}Detail`)}
          />
        ))}
      </ul>
    </SiteSection>
  );
}
