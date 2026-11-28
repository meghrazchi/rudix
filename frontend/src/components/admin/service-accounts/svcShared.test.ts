import { describe, expect, it } from "vitest";

import { VALID_SCOPES as API_KEY_SCOPES } from "@/lib/api/api-keys";
import { VALID_SCOPES } from "@/lib/api/service-accounts";

import { SCOPE_LABELS } from "./svcShared";

describe("service account scope labels", () => {
  it("labels every scope the backend accepts", () => {
    for (const scope of VALID_SCOPES) {
      expect(SCOPE_LABELS[scope]).toBeTruthy();
    }
    expect(SCOPE_LABELS["collections:read"]).toBe("Collections — read");
    expect(SCOPE_LABELS["collections:write"]).toBe("Collections — write");
  });

  it("offers the same scopes as API keys", () => {
    expect([...VALID_SCOPES].sort()).toEqual([...API_KEY_SCOPES].sort());
  });
});
