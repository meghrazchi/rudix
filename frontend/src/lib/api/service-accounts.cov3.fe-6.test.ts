import { describe, expect, it, vi } from "vitest";

const apiRequest = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/request", () => ({
  apiRequest: (...args: unknown[]) => apiRequest(...args),
}));

import { createToken } from "@/lib/api/service-accounts";

describe("createToken", () => {
  it("returns safe defaults for a non-object response", async () => {
    apiRequest.mockResolvedValue(null);

    const token = await createToken("a/1", { name: "ci" });

    expect(apiRequest).toHaveBeenCalledWith(
      "/admin/service-accounts/a%2F1/tokens",
      {
        method: "POST",
        json: { name: "ci", expires_at: null },
        retry: false,
      },
    );
    expect(token).toMatchObject({
      id: "",
      name: "",
      status: "active",
      expires_at: null,
      raw_token: "",
    });
  });
});
