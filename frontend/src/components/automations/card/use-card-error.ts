"use client";

import { useTranslations } from "next-intl";
import { useFormContext } from "react-hook-form";

import type { CardForm } from "@/components/automations/card/card-schema";

const INVALID = [
  "question",
  "topic",
  "dates",
  "time",
  "day",
  "name",
  "ends",
  "maxCost",
] as const;

/** Message below a field of the card. */
export function useCardError(): (
  name: (typeof INVALID)[number],
) => string | undefined {
  const t = useTranslations("automations.card.invalid");
  const { errors } = useFormContext<CardForm>().formState;
  return (name) => (errors[name] ? t(name) : undefined);
}
