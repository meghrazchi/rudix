import { useTranslations } from "next-intl";

import {
  SectionHeading,
  SiteIcon,
  SiteSection,
} from "@/components/public/site/primitives";

const STEPS = [
  { key: "multiModalUpload", icon: "upload_file" },
  { key: "chunkingVector", icon: "splitscreen" },
  { key: "retrievalGrids", icon: "manage_search" },
  { key: "trustedAnswer", icon: "verified" },
] as const;

export function ProductWorkflow() {
  const t = useTranslations("public.product.workflowSection");

  return (
    <SiteSection
      labelledBy="product-workflow-title"
      className="bg-site-surface border-site-border border-b"
    >
      <SectionHeading
        id="product-workflow-title"
        eyebrow={t("label")}
        title={t("heading")}
        align="center"
      />
      <div className="relative mt-14">
        <div
          aria-hidden="true"
          className="bg-site-border absolute inset-x-[12%] top-6 hidden h-px overflow-hidden md:block"
        >
          <div className="rudix-workflow-beam from-site-accent/0 via-site-accent to-site-accent/0 h-full w-1/4 bg-gradient-to-r" />
        </div>
        <ol className="relative grid gap-10 md:grid-cols-4 md:gap-6">
          {STEPS.map((step, index) => (
            <li
              key={step.key}
              className="rudix-site-rise group flex flex-col items-center text-center"
              style={{ animationDelay: `${100 + index * 120}ms` }}
            >
              <span className="border-site-border bg-site-surface text-site-accent group-hover:border-site-accent group-hover:bg-site-accent group-hover:text-site-on-accent relative flex h-12 w-12 items-center justify-center rounded-full border transition-all duration-200 group-hover:scale-110 motion-reduce:transition-none motion-reduce:group-hover:scale-100">
                <span
                  aria-hidden="true"
                  className="rudix-workflow-node border-site-accent pointer-events-none absolute -inset-1 rounded-full border-2 opacity-0"
                  style={{ animationDelay: `${index * 0.9}s` }}
                />
                <SiteIcon name={step.icon} className="relative text-xl" />
              </span>
              <h3 className="text-site-ink mt-5 text-base font-semibold">
                {t(`${step.key}Title`)}
              </h3>
              <p className="text-site-ink-muted mt-1.5 max-w-[16rem] text-sm leading-6">
                {t(`${step.key}Desc`)}
              </p>
            </li>
          ))}
        </ol>
      </div>
    </SiteSection>
  );
}
