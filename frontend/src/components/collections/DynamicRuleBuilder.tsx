"use client";

import { Plus } from "lucide-react";
import { useTranslations } from "next-intl";
import { useState } from "react";

import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { Select } from "@/components/ui/Input";
import type {
  DynamicRuleSet,
  RuleCondition,
  RuleLogic,
} from "@/lib/api/collections";

import { defaultCondition } from "./rule-fields";
import { RuleConditionRow } from "./RuleConditionRow";
import { RulePreview } from "./RulePreview";

export { emptyRuleSet } from "./rule-fields";

const MAX_CONDITIONS = 20;

export type DynamicRuleBuilderProps = {
  /** Null for a collection that is not saved yet: there is no preview then. */
  collectionId: string | null;
  value: DynamicRuleSet;
  onChange: (next: DynamicRuleSet) => void;
};

/** The rules that decide which documents belong to a dynamic collection. */
export function DynamicRuleBuilder({
  collectionId,
  value,
  onChange,
}: DynamicRuleBuilderProps) {
  const t = useTranslations("collections.rules");
  const [showPreview, setShowPreview] = useState(false);

  function setConditions(conditions: RuleCondition[]) {
    onChange({ ...value, conditions });
  }

  return (
    <div className="space-y-3">
      <Field label={t("match")}>
        <Select
          value={value.logic}
          onChange={(e) =>
            onChange({ ...value, logic: e.target.value as RuleLogic })
          }
        >
          <option value="and">{t("all")}</option>
          <option value="or">{t("any")}</option>
        </Select>
      </Field>

      <div className="space-y-3">
        {value.conditions.map((condition, index) => (
          <RuleConditionRow
            key={index}
            index={index}
            condition={condition}
            canRemove={value.conditions.length > 1}
            onChange={(updated) =>
              setConditions(
                value.conditions.map((c, i) => (i === index ? updated : c)),
              )
            }
            onRemove={() =>
              setConditions(value.conditions.filter((_, i) => i !== index))
            }
          />
        ))}
      </div>

      <div className="flex flex-wrap gap-2">
        {value.conditions.length < MAX_CONDITIONS ? (
          <Button
            size="sm"
            icon={<Plus aria-hidden="true" className="h-4 w-4" />}
            onClick={() =>
              setConditions([...value.conditions, defaultCondition()])
            }
          >
            {t("add")}
          </Button>
        ) : null}
        {collectionId ? (
          <Button
            size="sm"
            variant="ghost"
            aria-expanded={showPreview}
            onClick={() => setShowPreview((shown) => !shown)}
          >
            {showPreview ? t("hidePreview") : t("showPreview")}
          </Button>
        ) : null}
      </div>
      {collectionId && showPreview ? (
        <RulePreview collectionId={collectionId} ruleSet={value} />
      ) : null}
    </div>
  );
}
