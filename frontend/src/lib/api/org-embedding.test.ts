import { beforeEach, describe, expect, it, vi } from "vitest";

import { changeOrgEmbedding, getOrgEmbedding } from "@/lib/api/org-embedding";

const request = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/request", () => ({ apiRequest: request }));

beforeEach(() => request.mockReset());

describe("org embedding client", () => {
  it("parses status", async () => {
    request.mockResolvedValue({
      current: {
        index: "platform",
        provider: "openai",
        model: "m",
        vector_size: 3,
        available: true,
      },
      providers: [],
    });
    expect((await getOrgEmbedding()).current.model).toBe("m");
    expect(request).toHaveBeenCalledWith("/admin/vector-index/embedding");
  });

  it("sends the change without retry and parses the result", async () => {
    request.mockResolvedValue({
      status: "building",
      provider: "openai",
      model: "m",
      vector_size: 3,
    });
    const out = await changeOrgEmbedding({ provider: "openai", model: "m" });
    expect(out.status).toBe("building");
    expect(request).toHaveBeenCalledWith(
      "/admin/vector-index/embedding",
      expect.objectContaining({ method: "PUT", retry: false }),
    );
  });

  it("rejects a malformed response", async () => {
    request.mockResolvedValue({ nope: true });
    await expect(getOrgEmbedding()).rejects.toThrow();
  });
});
