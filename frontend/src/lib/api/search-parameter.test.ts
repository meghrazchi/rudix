import { beforeEach, describe, expect, it, vi } from "vitest";

const apiRequest = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/request", () => ({ apiRequest }));

import { listCollections } from "@/lib/api/collections";
import { listDocuments } from "@/lib/api/documents";

beforeEach(() => {
  apiRequest.mockReset();
  apiRequest.mockResolvedValue({ items: [], total: 0, limit: 20, offset: 0 });
});

// 1.0.0 (v100-A2): `search` is the canonical search parameter; the clients never
// send the deprecated aliases `filename_query` and `name_query`.
describe("search parameter (v100-A2)", () => {
  it("sends search on the documents list", async () => {
    await listDocuments({ search: "handbook", limit: 5 });
    await listDocuments({ search: "" });
    const [path, init] = apiRequest.mock.calls[0];
    expect(path).toBe("/documents");
    expect(init.query.search).toBe("handbook");
    expect(init.query).not.toHaveProperty("filename_query");
    expect(apiRequest.mock.calls[1][1].query.search).toBeUndefined();
  });

  it("sends search on the collections list", async () => {
    await listCollections({ search: "Legal", offset: 20 });
    await listCollections();
    const [path, init] = apiRequest.mock.calls[0];
    expect(path).toBe("/collections");
    expect(init.query).toMatchObject({ search: "Legal", offset: 20 });
    expect(init.query).not.toHaveProperty("name_query");
    expect(apiRequest.mock.calls[1][1].query.search).toBeUndefined();
  });
});
