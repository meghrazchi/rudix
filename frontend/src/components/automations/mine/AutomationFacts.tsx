"use client";

import { useLocale, useTranslations } from "next-intl";

import { Facts } from "@/components/admin/kit/Section";
import { When } from "@/components/admin/kit/When";
import {
  usePlaceName,
  type NamedMode,
} from "@/components/automations/card/places";
import { useAutomationGallery } from "@/components/automations/shared/use-automations";
import {
  useNextText,
  useScheduleText,
} from "@/components/automations/shared/use-schedule-text";
import type { SupportedLocale } from "@/i18n/routing";
import type { Automation, AutomationScope } from "@/lib/api/automations";
import { formatDate } from "@/lib/i18n-format";

function PlaceName({
  mode,
  id,
  everyState,
}: {
  mode: NamedMode;
  id: string;
  everyState: boolean;
}) {
  const t = useTranslations("automations.card");
  const { name, isLoading } = usePlaceName(mode, id, everyState);
  return <bdi>{name ?? (isLoading ? "..." : t("gone"))}</bdi>;
}

/** Everything that was chosen, in words. */
export function AutomationFacts({ automation }: { automation: Automation }) {
  const t = useTranslations("automations");
  const locale = useLocale() as SupportedLocale;
  const scheduleText = useScheduleText();
  const nextText = useNextText();
  const gallery = useAutomationGallery();
  const { settings, options, recipe_key: recipe } = automation;
  const scope = (settings.scope ?? { mode: "all" }) as AutomationScope;
  const { mode } = scope;
  const ids =
    mode === "all"
      ? []
      : (scope[
          `${mode.slice(0, -1) as "collection" | "connection" | "document"}_ids`
        ] ?? []);
  const cost = gallery.data?.items.find(
    (item) => item.recipe_key === recipe,
  )?.cost;
  const items = [
    ...(settings.question
      ? [
          {
            label: t("detail.question"),
            value: <bdi>{String(settings.question)}</bdi>,
          },
        ]
      : []),
    ...(settings.topic
      ? [
          {
            label: t("detail.topic"),
            value: <bdi>{String(settings.topic)}</bdi>,
          },
        ]
      : []),
    ...(settings.days
      ? [
          {
            label: t("detail.days"),
            value: t("card.daysBefore", { count: Number(settings.days) }),
          },
        ]
      : []),
    { label: t("detail.when"), value: scheduleText(automation.schedule) },
    { label: t("detail.next"), value: nextText(automation) },
    {
      label: t("detail.where"),
      value:
        mode === "all" ? (
          t("card.places.all")
        ) : (
          <ul>
            {ids.map((id) => (
              <li key={id}>
                <PlaceName
                  mode={mode}
                  id={id}
                  everyState={recipe === "source_problems"}
                />
              </li>
            ))}
          </ul>
        ),
    },
    {
      label: t("detail.last"),
      value: <When value={automation.last_news_at} empty={t("mine.never")} />,
    },
    {
      label: t("detail.email"),
      value: t(options.email ? "detail.emailOn" : "detail.emailOff"),
    },
    ...(options.ends_at
      ? [
          {
            label: t("detail.ends"),
            value: formatDate(options.ends_at, locale),
          },
        ]
      : []),
    ...(cost ? [{ label: t("detail.cost"), value: t(`cost.${cost}`) }] : []),
  ];
  return <Facts items={items} />;
}
