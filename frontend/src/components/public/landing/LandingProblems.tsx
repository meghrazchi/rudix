import { useTranslations } from "next-intl";

import {
  PatternCard,
  type PatternVariant,
} from "@/components/public/site/PatternCard";
import {
  SectionHeading,
  SiteSection,
} from "@/components/public/site/primitives";

const PROBLEMS: readonly {
  key:
    | "manualSearching"
    | "repeatedQuestions"
    | "untrustedAI"
    | "knowledgeSilos";
  icon: string;
  pattern: PatternVariant;
}[] = [
  { icon: "find_in_page", key: "manualSearching", pattern: "dots" },
  { icon: "forum", key: "repeatedQuestions", pattern: "hatch" },
  { icon: "gpp_maybe", key: "untrustedAI", pattern: "grid" },
  { icon: "account_tree", key: "knowledgeSilos", pattern: "concentric" },
];

export function LandingProblems() {
  const t = useTranslations("public.landing.problems");

  return (
    <SiteSection labelledBy="landing-problems-title">
      <SectionHeading
        id="landing-problems-title"
        eyebrow={t("eyebrow")}
        title={t("heading")}
        description={t("description")}
      />
      <ul className="mt-12 grid grid-cols-1 gap-6 sm:grid-cols-2 lg:grid-cols-4">
        {PROBLEMS.map((item) => (
          <PatternCard
            key={item.key}
            icon={item.icon}
            pattern={item.pattern}
            title={t(`${item.key}Title`)}
            description={t(`${item.key}Desc`)}
          />
        ))}
      </ul>
    </SiteSection>
  );
}
