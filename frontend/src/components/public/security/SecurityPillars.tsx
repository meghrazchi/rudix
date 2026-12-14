import { useTranslations } from "next-intl";

import {
  PatternCard,
  type PatternVariant,
} from "@/components/public/site/PatternCard";
import {
  SectionHeading,
  SiteSection,
} from "@/components/public/site/primitives";

const PILLARS: readonly {
  key: "documentPrivacy" | "orgIsolation" | "accessControl" | "encryption";
  icon: string;
  pattern: PatternVariant;
}[] = [
  { key: "documentPrivacy", icon: "description", pattern: "dots" },
  { key: "orgIsolation", icon: "domain", pattern: "hatch" },
  { key: "accessControl", icon: "group", pattern: "grid" },
  { key: "encryption", icon: "lock", pattern: "concentric" },
];

export function SecurityPillars() {
  const t = useTranslations("public.security.pillars");

  return (
    <SiteSection
      id="security-pillars"
      labelledBy="security-pillars-title"
      className="bg-site-surface border-site-border border-t"
    >
      <SectionHeading
        id="security-pillars-title"
        title={t("heading")}
        description={t("description")}
      />

      <ul className="mt-12 grid grid-cols-1 gap-6 sm:grid-cols-2 lg:grid-cols-4">
        {PILLARS.map((pillar) => (
          <PatternCard
            key={pillar.key}
            icon={pillar.icon}
            pattern={pillar.pattern}
            eyebrow={t(`${pillar.key}Tag`)}
            title={t(`${pillar.key}Title`)}
            description={t(`${pillar.key}Desc`)}
            footer={
              <p className="text-site-ink-muted text-xs leading-5">
                <span className="text-site-ink font-medium">
                  {t("resultPrefix")}
                </span>{" "}
                {t(`${pillar.key}Callout`)}
              </p>
            }
          />
        ))}
      </ul>
    </SiteSection>
  );
}
