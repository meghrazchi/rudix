import { useTranslations } from "next-intl";

import {
  PatternCard,
  type PatternVariant,
} from "@/components/public/site/PatternCard";
import {
  SectionHeading,
  SiteSection,
} from "@/components/public/site/primitives";

const ACCESS: readonly {
  key: "authSession" | "roleAccess" | "adminGovernance" | "routeBoundaries";
  icon: string;
  pattern: PatternVariant;
}[] = [
  { key: "authSession", icon: "shield", pattern: "diagonal" },
  { key: "roleAccess", icon: "group", pattern: "rings" },
  { key: "adminGovernance", icon: "tune", pattern: "diamonds" },
  { key: "routeBoundaries", icon: "alt_route", pattern: "crosshair" },
];

export function SecurityAccess() {
  const t = useTranslations("public.security.accessGovernance");

  return (
    <SiteSection
      labelledBy="security-access-title"
      className="bg-site-surface border-site-border border-t"
    >
      <SectionHeading
        id="security-access-title"
        eyebrow={t("eyebrow")}
        title={t("heading")}
        description={t("description")}
      />
      <ul className="mt-12 grid grid-cols-1 gap-6 md:grid-cols-2 lg:grid-cols-4">
        {ACCESS.map((item) => (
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
