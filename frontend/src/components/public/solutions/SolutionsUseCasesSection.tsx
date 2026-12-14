"use client";

import Image from "next/image";
import { useTranslations } from "next-intl";

import { PublicActionLink } from "@/components/public/PublicActionLink";
import {
  SectionHeading,
  SiteIcon,
  SiteSection,
} from "@/components/public/site/primitives";

type SolutionItem = {
  key:
    | "knowledge"
    | "hr"
    | "operations"
    | "research"
    | "legal"
    | "compliance"
    | "procurement"
    | "riskAudit"
    | "sales"
    | "support"
    | "portal"
    | "customerSuccess";
  icon: string;
  href: string;
};

type SolutionGroup = {
  key: "knowledgeOps" | "legalCompliance" | "customerRevenue";
  imageSrc: string;
  items: readonly SolutionItem[];
};

const SOLUTION_GROUPS: readonly SolutionGroup[] = [
  {
    key: "knowledgeOps",
    imageSrc: "/images/solutions/categories/knowledge-operations.webp",
    items: [
      {
        key: "knowledge",
        icon: "menu_book",
        href: "/solutions/internal-knowledge",
      },
      { key: "hr", icon: "badge", href: "/solutions/hr" },
      {
        key: "operations",
        icon: "settings_suggest",
        href: "/solutions/operations",
      },
      { key: "research", icon: "science", href: "/solutions/research" },
    ],
  },
  {
    key: "legalCompliance",
    imageSrc: "/images/solutions/categories/legal-compliance.webp",
    items: [
      { key: "legal", icon: "gavel", href: "/solutions/legal" },
      { key: "compliance", icon: "policy", href: "/solutions/compliance" },
      {
        key: "procurement",
        icon: "inventory_2",
        href: "/solutions/procurement",
      },
      { key: "riskAudit", icon: "fact_check", href: "/solutions/risk-audit" },
    ],
  },
  {
    key: "customerRevenue",
    imageSrc: "/images/solutions/categories/customer-revenue.webp",
    items: [
      { key: "sales", icon: "trending_up", href: "/solutions/sales" },
      { key: "support", icon: "support_agent", href: "/solutions/support" },
      { key: "portal", icon: "handshake", href: "/solutions/client-portal" },
      {
        key: "customerSuccess",
        icon: "groups",
        href: "/solutions/customer-success",
      },
    ],
  },
];

/**
 * 3-column grouped Enterprise Use Cases section linking to Rudix's 10 real
 * departmental solution pages, following the Stitch public site redesign.
 */
export function SolutionsUseCasesSection() {
  const t = useTranslations("public.solutions.cards");

  return (
    <SiteSection labelledBy="solutions-cards-title" className="bg-site-surface">
      <SectionHeading
        id="solutions-cards-title"
        title={t("heading")}
        description={t("description")}
      />

      <div className="mt-12 grid grid-cols-1 gap-8 lg:grid-cols-3 lg:gap-10">
        {SOLUTION_GROUPS.map((group) => (
          <div
            key={group.key}
            className="border-site-border bg-site-surface flex flex-col overflow-hidden rounded-xl border"
          >
            <div className="border-site-border bg-site-muted relative aspect-[16/10] w-full overflow-hidden border-b">
              <Image
                src={group.imageSrc}
                alt={t(`groupAlts.${group.key}`)}
                fill
                className="object-cover"
                sizes="(max-width: 1024px) 100vw, 33vw"
              />
            </div>

            <div className="border-site-border flex items-center gap-2 border-b px-6 pt-5 pb-3">
              <span
                aria-hidden="true"
                className="bg-site-accent h-1.5 w-1.5 shrink-0 rounded-full"
              />
              <h3 className="text-site-accent text-xs font-semibold tracking-wider uppercase">
                {t(`groups.${group.key}`)}
              </h3>
            </div>

            <ul className="divide-site-border/70 divide-y">
              {group.items.map((item) => {
                const title = t(`items.${item.key}.title`);
                return (
                  <li key={item.key}>
                    <PublicActionLink
                      href={item.href}
                      ariaLabel={`${title} solution`}
                      className="group hover:bg-site-canvas flex w-full items-center justify-between gap-3 px-6 py-4 transition-colors"
                    >
                      <div className="flex min-w-0 items-start gap-3">
                        <span className="bg-site-accent-soft text-site-accent-ink mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg">
                          <SiteIcon name={item.icon} className="text-[18px]" />
                        </span>
                        <div className="min-w-0">
                          <h4 className="text-site-ink text-sm font-semibold">
                            {title}
                          </h4>
                          <p className="text-site-ink-muted mt-0.5 text-xs leading-5">
                            {t(`items.${item.key}.description`)}
                          </p>
                        </div>
                      </div>
                      <SiteIcon
                        name="arrow_forward"
                        className="rtl-mirror text-site-ink-subtle group-hover:text-site-accent shrink-0 text-base transition-all group-hover:translate-x-1 rtl:group-hover:-translate-x-1"
                      />
                    </PublicActionLink>
                  </li>
                );
              })}
            </ul>
          </div>
        ))}
      </div>
    </SiteSection>
  );
}
