import { describe, expect, it } from "vitest";

import {
  buildConfigFieldState,
  buildProviderConfig,
  configSummary,
  externalAccountPlaceholder,
  fieldLabel,
  fieldPlaceholder,
  normalizeFieldValue,
  parseConfigValue,
  toStringArray,
  validateConfigField,
} from "@/components/connectors/setup/configHelpers";
import { detectScopeRisks } from "@/components/connectors/setup/scopeRisk";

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

  it("builds labels and placeholders per provider", () => {
    expect(fieldLabel("base_url", str)).toBe("base url");
    expect(fieldLabel("x", { type: "string", title: "Title" })).toBe("Title");
    const uri: Field = { type: "string", format: "uri" };
    expect(fieldPlaceholder("u", uri, "microsoft-sharepoint-onedrive")).toBe(
      "https://contoso.sharepoint.com",
    );
    expect(fieldPlaceholder("u", uri)).toBe("https://example.atlassian.net");
    expect(fieldPlaceholder("space_keys", arr)).toBe(
      "space keys separated by commas",
    );
    expect(fieldPlaceholder("flag", bool)).toBe("true");
    expect(
      fieldPlaceholder(
        "external_account_id",
        str,
        "microsoft-sharepoint-onedrive",
      ),
    ).toBe("contoso.onmicrosoft.com or user@contoso.com");
    expect(fieldPlaceholder("external_account_id", str)).toBe(
      "acme.atlassian.net",
    );
    expect(fieldPlaceholder("some_name", str)).toBe("some name");
    expect(externalAccountPlaceholder("microsoft-sharepoint-onedrive")).toBe(
      "contoso.onmicrosoft.com or user@contoso.com",
    );
    expect(externalAccountPlaceholder("confluence")).toBe("acme.atlassian.net");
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

  it("summarises configuration including ACL line", () => {
    const provider = {
      capabilities: { capabilities: ["acls"] },
      config_schema: {
        type: "object",
        properties: {
          on: bool,
          off: bool,
          keys: arr,
          emptyKeys: arr,
          name: { type: "string", title: "Name" },
          blank: str,
          spaces: str,
        },
      },
    } as never;
    const summary = configSummary(
      provider,
      {
        on: true,
        off: false,
        keys: "a, b",
        emptyKeys: true,
        name: " Acme ",
        blank: true,
        spaces: "  ",
      },
      "Enabled",
      "ACLs synced",
    );
    expect(summary).toEqual([
      "on: Enabled",
      "keys: a, b",
      "Name: Acme",
      "ACLs synced",
    ]);
    const bare = configSummary(
      {
        capabilities: { capabilities: [] },
        config_schema: { type: "object" },
      } as never,
      {},
      "Enabled",
      "ACLs",
    );
    expect(bare).toEqual([]);
  });
});

describe("detectScopeRisks", () => {
  it("flags write, admin, org-wide and broad scopes", () => {
    const risks = detectScopeRisks(
      [
        "files.ReadWrite",
        "Directory.Admin",
        "Sites.Read.All",
        "https://www.googleapis.com/auth/drive.readonly",
        "vendor.scope.all",
        "plain.read",
      ],
      "microsoft-sharepoint-onedrive",
      {},
    );
    expect(risks.map((r) => [r.code, r.scope])).toEqual([
      ["write_permission", "files.ReadWrite"],
      ["admin_scope", "Directory.Admin"],
      ["org_wide_access", "Sites.Read.All"],
      ["broad_read", "vendor.scope.all"],
    ]);
    expect(risks[0].message).toContain("read-only");
  });

  it("suppresses org-wide warnings when a source filter is configured", () => {
    const scopes = ["https://www.googleapis.com/auth/drive.readonly"];
    expect(detectScopeRisks(scopes, "google_drive", {})).toHaveLength(1);
    expect(
      detectScopeRisks(scopes, "google_drive", { folder_ids: "abc" }),
    ).toEqual([]);
    expect(
      detectScopeRisks(scopes, "google_drive", { folder_ids: "   " }),
    ).toHaveLength(1);
    expect(
      detectScopeRisks(scopes, "google_drive", { site_ids: true }),
    ).toEqual([]);
    expect(detectScopeRisks(scopes, "unknown_provider", {})).toEqual([]);
  });
});
