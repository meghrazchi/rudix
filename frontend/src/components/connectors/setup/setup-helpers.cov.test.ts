import { describe, expect, it } from "vitest";

import {
  buildConfigFieldState,
  buildProviderConfig,
  fieldLabel,
  normalizeFieldValue,
  parseConfigValue,
  toStringArray,
  validateConfigField,
} from "@/components/connectors/setup/configHelpers";

type Field = Parameters<typeof normalizeFieldValue>[0];
const str: Field = { type: "string" };
const bool: Field = { type: "boolean" };
const arr: Field = { type: "array" };
const int: Field = { type: "integer" };
const num: Field = { type: "number" };

describe("configHelpers", () => {
  it("normalizes field values by type", () => {
    expect(normalizeFieldValue(bool, 1)).toBe(true);
    expect(normalizeFieldValue(bool, undefined)).toBe(false);
    expect(normalizeFieldValue(arr, [" a ", "", 3])).toBe("a, 3");
    expect(normalizeFieldValue(arr, "x, y")).toBe("x, y");
    expect(normalizeFieldValue(arr, 5)).toBe("");
    expect(normalizeFieldValue(str, "v")).toBe("v");
    expect(normalizeFieldValue(int, 7)).toBe("7");
    expect(normalizeFieldValue(str, true)).toBe("true");
    expect(normalizeFieldValue(str, null)).toBe("");
  });

  it("builds field state from a schema with and without existing values", () => {
    const schema = {
      type: "object",
      properties: { name: str, flag: bool, keys: arr },
    } as never;
    expect(buildConfigFieldState(schema)).toEqual({
      name: "",
      flag: false,
      keys: "",
    });
    expect(
      buildConfigFieldState(schema, { name: "n", flag: 1, keys: ["a", "b"] }),
    ).toEqual({ name: "n", flag: true, keys: "a, b" });
    expect(buildConfigFieldState({ type: "object" } as never)).toEqual({});
  });

  it("splits comma lists and handles booleans and uppercase", () => {
    expect(toStringArray(true)).toEqual(["true"]);
    expect(toStringArray(false)).toEqual([]);
    expect(toStringArray(" a, b ,, c ")).toEqual(["a", "b", "c"]);
    expect(toStringArray("ab, cd", true)).toEqual(["AB", "CD"]);
  });

  it("labels a field by its title, or by its name", () => {
    expect(fieldLabel("base_url", str)).toBe("base url");
    expect(fieldLabel("x", { type: "string", title: "Title" })).toBe("Title");
  });

  it("validates numbers and their limits", () => {
    const months: Field = { type: "integer", minimum: 1, maximum: 60 };
    const check = (field: Field, value: string) =>
      validateConfigField("months", field, value, false);
    expect(check(months, "12")).toBeNull();
    // A cleared number would silently keep the old one.
    expect(check(months, "")).toBe("required");
    expect(check(months, "1.5")).toBe("number");
    expect(check(months, "12 months")).toBe("number");
    expect(check(months, "0")).toBe("range");
    expect(check(months, "61")).toBe("range");
    expect(check(num, "1.5")).toBeNull();
  });

  it("validates required and url fields", () => {
    expect(validateConfigField("field", bool, "", true)).toBeNull();
    expect(validateConfigField("field", str, "  ", true)).toBe("required");
    expect(validateConfigField("field", str, true, true)).toBe("required");
    expect(validateConfigField("field", str, "", false)).toBeNull();
    const uri: Field = { type: "string", format: "uri" };
    expect(validateConfigField("field", uri, "ftp://x", false)).toBe("url");
    expect(validateConfigField("field", uri, "https://x.y", true)).toBeNull();
    expect(validateConfigField("field", str, "anything", true)).toBeNull();
  });

  it("accepts only plain IDs in the ID lists", () => {
    const ids: Field = { type: "array" };
    const check = (name: string, value: string) =>
      validateConfigField(name, ids, value, false);
    expect(check("folder_ids", "abc, folder:b!1:2")).toBeNull();
    expect(check("folder_ids", "drive.google.com/folders/abc")).toBe("id");
    expect(check("drive_ids", "abc def")).toBe("id");
    expect(check("include_folder_paths", "/docs/a b")).toBeNull();
  });

  it("parses values by type", () => {
    expect(parseConfigValue("f", bool, "x")).toBe(true);
    expect(parseConfigValue("project_keys", arr, "ab, cd")).toEqual([
      "AB",
      "CD",
    ]);
    expect(parseConfigValue("other", arr, "ab")).toEqual(["ab"]);
    expect(parseConfigValue("n", int, " 12 ")).toBe(12);
    expect(parseConfigValue("n", int, "abc")).toBeNull();
    expect(parseConfigValue("n", num, "1.5")).toBe(1.5);
    expect(parseConfigValue("n", num, "x")).toBeNull();
    expect(parseConfigValue("n", str, "  v ")).toBe("v");
  });

  it("builds the provider config payload skipping undefined values", () => {
    const schema = {
      type: "object",
      properties: { a: str, b: int, c: bool },
    } as never;
    expect(buildProviderConfig(schema, { a: " x ", b: "4" })).toEqual({
      a: "x",
      b: 4,
    });
    expect(
      buildProviderConfig({ type: "object" } as never, { a: "x" }),
    ).toEqual({});
  });
});
