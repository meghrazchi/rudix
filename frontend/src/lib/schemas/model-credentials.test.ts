import { describe, expect, it } from "vitest";

import {
  modelKeyFormSchema,
  reauthPasswordSchema,
} from "@/lib/schemas/model-credentials";

const valid = { api_key: "sk-abcdef123456", label: "Prod", base_url: "" };

describe("modelKeyFormSchema", () => {
  it("accepts a key, trims it, and allows an empty or https base URL", () => {
    const parsed = modelKeyFormSchema.parse({
      ...valid,
      api_key: "  sk-abcdef123456 ",
    });
    expect(parsed.api_key).toBe("sk-abcdef123456");
    expect(
      modelKeyFormSchema.safeParse({
        ...valid,
        base_url: "https://x.example.com",
      }).success,
    ).toBe(true);
  });

  it.each([
    [{ api_key: "short" }, "tooShort"],
    [{ api_key: "a".repeat(513) }, "tooLong"],
    [{ api_key: "sk-abc def12345" }, "invalidCharacters"],
    [{ label: "  " }, "labelRequired"],
    [{ label: "x".repeat(81) }, "labelTooLong"],
    [{ base_url: "http://insecure.example" }, "baseUrlInvalid"],
    [{ base_url: "x".repeat(513) }, "baseUrlInvalid"],
  ])("rejects %j", (override, code) => {
    const result = modelKeyFormSchema.safeParse({ ...valid, ...override });
    expect(result.success).toBe(false);
    expect(result.error?.issues.map((issue) => issue.message)).toContain(code);
  });
});

describe("reauthPasswordSchema", () => {
  it("requires a password", () => {
    expect(reauthPasswordSchema.safeParse({ password: "" }).success).toBe(
      false,
    );
    expect(reauthPasswordSchema.safeParse({ password: "x" }).success).toBe(
      true,
    );
  });
});
