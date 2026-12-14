import { useTranslations } from "next-intl";

import { SiteSection } from "@/components/public/site/primitives";

const DEPLOYMENT_MODES = ["onPremise", "airGapped", "privateVpc"] as const;

const PIPELINE_STEPS = [
  { num: "01", key: "step1", highlight: false },
  { num: "02", key: "step2", highlight: false },
  { num: "03", key: "step3", highlight: true },
] as const;

/**
 * Local LLM & Private Deployment section from the Stitch security redesign.
 */
export function SecurityDeployment() {
  const t = useTranslations("public.security.deployment");

  return (
    <SiteSection
      labelledBy="security-deployment-title"
      className="bg-site-surface border-site-border border-t"
    >
      <div className="grid grid-cols-1 items-center gap-12 lg:grid-cols-12 lg:gap-16">
        <div className="lg:col-span-6">
          <h2
            id="security-deployment-title"
            className="text-site-ink text-3xl font-semibold tracking-tight text-balance break-words hyphens-auto md:text-4xl lg:hyphens-manual"
          >
            {t("heading")}
          </h2>
          <p className="text-site-ink-muted mt-4 mb-8 text-base leading-7 md:text-lg">
            {t("description")}
          </p>

          <ul className="divide-site-border border-site-border divide-y border-y">
            {DEPLOYMENT_MODES.map((mode) => (
              <li
                key={mode}
                className="flex flex-col justify-between gap-1 py-4 sm:flex-row sm:items-center sm:gap-4"
              >
                <div className="flex items-center gap-3">
                  <span
                    aria-hidden="true"
                    className="bg-site-accent h-2 w-2 shrink-0 rounded-full"
                  />
                  <span className="text-site-ink text-sm font-semibold">
                    {t(`${mode}Title`)}
                  </span>
                </div>
                <span className="text-site-ink-muted text-sm sm:text-end">
                  {t(`${mode}Desc`)}
                </span>
              </li>
            ))}
          </ul>
        </div>

        <div className="lg:col-span-6">
          <div className="border-site-border bg-site-surface rounded-2xl border p-6 sm:p-8">
            <div className="border-site-border mb-8 flex items-center justify-between gap-3 border-b pb-5">
              <span className="text-site-ink text-sm font-semibold">
                {t("pipelineTitle")}
              </span>
              <span className="bg-site-accent-soft text-site-accent-ink rounded-full px-2.5 py-1 font-mono text-xs font-medium whitespace-nowrap">
                {t("pipelineBadge")}
              </span>
            </div>

            <ol className="relative space-y-8 ps-10">
              <div
                aria-hidden="true"
                className="bg-site-accent/20 absolute start-[13px] top-3 bottom-3 w-px"
              />
              {PIPELINE_STEPS.map((step) => (
                <li
                  key={step.key}
                  className="relative flex flex-col justify-between gap-2 sm:flex-row sm:items-start sm:gap-4"
                >
                  <span className="bg-site-accent text-site-on-accent absolute -start-10 top-0.5 flex h-7 w-7 items-center justify-center rounded-full font-mono text-xs font-medium">
                    {step.num}
                  </span>
                  <div>
                    <span className="text-site-accent mb-0.5 block font-mono text-[11px] font-medium tracking-wider uppercase">
                      {t(`${step.key}Tag`)}
                    </span>
                    <h3 className="text-site-ink text-sm font-semibold">
                      {t(`${step.key}Title`)}
                    </h3>
                  </div>
                  {step.highlight ? (
                    <span className="bg-site-success-soft text-site-success mt-0.5 inline-flex w-fit rounded px-2 py-0.5 font-mono text-xs font-medium whitespace-nowrap">
                      {t(`${step.key}Meta`)}
                    </span>
                  ) : (
                    <span className="text-site-ink-muted pt-0.5 text-xs whitespace-nowrap sm:text-end">
                      {t(`${step.key}Meta`)}
                    </span>
                  )}
                </li>
              ))}
            </ol>
          </div>
        </div>
      </div>
    </SiteSection>
  );
}
