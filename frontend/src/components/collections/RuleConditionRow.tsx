"use client";

import { X } from "lucide-react";
import { useTranslations } from "next-intl";

import { Checkbox } from "@/components/ui/Checkbox";
import { IconButton } from "@/components/ui/IconButton";
import { Input, Select } from "@/components/ui/Input";
import type {
  RuleCondition,
  RuleField,
  RuleOperator,
} from "@/lib/api/collections";

import { isListOperator, RULE_FIELDS } from "./rule-fields";

type RuleConditionRowProps = {
  condition: RuleCondition;
  index: number;
  canRemove: boolean;
  onChange: (updated: RuleCondition) => void;
  onRemove: () => void;
};

/** One rule: field, operator and value in a line, stacked on a phone. */
export function RuleConditionRow({
  condition,
  index,
  canRemove,
  onChange,
  onRemove,
}: RuleConditionRowProps) {
  const t = useTranslations("collections.rules");
  const { operators, options } = RULE_FIELDS[condition.field];
  const isList = isListOperator(condition.operator);
  const listValue = Array.isArray(condition.value) ? condition.value : [];
  const textValue = typeof condition.value === "string" ? condition.value : "";

  function handleFieldChange(field: RuleField) {
    const next = RULE_FIELDS[field];
    // No field's first operator takes a list.
    onChange({
      field,
      operator: next.operators[0]!,
      value: next.options === null ? "" : next.options[0]!,
    });
  }

  function handleOperatorChange(operator: RuleOperator) {
    const willBeList = isListOperator(operator);
    let value = condition.value;
    if (willBeList && !isList) value = textValue ? [textValue] : [];
    else if (!willBeList && isList) value = listValue[0] ?? "";
    onChange({ ...condition, operator, value });
  }

  return (
    <div
      data-testid={`condition-row-${index}`}
      className="flex items-start gap-2"
    >
      <div className="grid min-w-0 flex-1 gap-2 sm:grid-cols-3">
        <Select
          aria-label={t("field")}
          value={condition.field}
          onChange={(e) => handleFieldChange(e.target.value as RuleField)}
        >
          {(Object.keys(RULE_FIELDS) as RuleField[]).map((field) => (
            <option key={field} value={field}>
              {t(`fields.${field}`)}
            </option>
          ))}
        </Select>
        <Select
          aria-label={t("operator")}
          value={condition.operator}
          onChange={(e) => handleOperatorChange(e.target.value as RuleOperator)}
        >
          {operators.map((operator) => (
            <option key={operator} value={operator}>
              {t(`operators.${operator}`)}
            </option>
          ))}
        </Select>
        {options === null ? (
          <Input
            type="text"
            aria-label={t("value")}
            value={textValue}
            onChange={(e) => onChange({ ...condition, value: e.target.value })}
          />
        ) : isList ? (
          <div className="space-y-1.5 py-1.5">
            {options.map((option) => (
              <Checkbox
                key={option}
                label={t(`values.${option}`)}
                checked={listValue.includes(option)}
                onChange={() =>
                  onChange({
                    ...condition,
                    value: listValue.includes(option)
                      ? listValue.filter((entry) => entry !== option)
                      : [...listValue, option],
                  })
                }
              />
            ))}
          </div>
        ) : (
          <Select
            aria-label={t("value")}
            value={textValue}
            onChange={(e) => onChange({ ...condition, value: e.target.value })}
          >
            {options.map((option) => (
              <option key={option} value={option}>
                {t(`values.${option}`)}
              </option>
            ))}
          </Select>
        )}
      </div>
      {canRemove ? (
        <IconButton
          label={t("remove")}
          icon={<X aria-hidden="true" className="h-4 w-4" />}
          onClick={onRemove}
        />
      ) : null}
    </div>
  );
}
