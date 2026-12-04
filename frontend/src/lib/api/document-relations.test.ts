import { beforeEach, describe, expect, it, vi } from "vitest";

const apiRequest = vi.fn();
vi.mock("@/lib/api/request", () => ({
  apiRequest: (...args: unknown[]) => apiRequest(...args),
}));

import {
  getDocumentRelationGraph,
  getDocumentRelations,
} from "@/lib/api/document-relations";
import { queryKeys } from "@/lib/api/query";

beforeEach(() => {
  apiRequest.mockReset();
  apiRequest.mockResolvedValue({});
});

describe("document relations client", () => {
  it("requests related documents with paging and type filters", async () => {
    await getDocumentRelations("doc 1", {
      limit: 20,
      offset: 40,
      types: ["SUPERSEDES"],
    });
    expect(apiRequest).toHaveBeenCalledWith("/documents/doc%201/relations", {
      query: { limit: 20, offset: 40, types: ["SUPERSEDES"] },
    });
  });

  it("requests related documents without parameters", async () => {
    await getDocumentRelations("doc-1");
    expect(apiRequest).toHaveBeenCalledWith("/documents/doc-1/relations", {
      query: { limit: undefined, offset: undefined, types: undefined },
    });
  });

  it("requests the relation graph with depth and limit", async () => {
    await getDocumentRelationGraph("doc-1", { depth: 2, limit: 30 });
    expect(apiRequest).toHaveBeenCalledWith(
      "/documents/doc-1/relations/graph",
      {
        query: { depth: 2, limit: 30 },
      },
    );
    await getDocumentRelationGraph("doc-1");
    expect(apiRequest).toHaveBeenLastCalledWith(
      "/documents/doc-1/relations/graph",
      { query: { depth: undefined, limit: undefined } },
    );
  });

  it("builds stable query keys", () => {
    expect(queryKeys.documents.relations("doc-1")).toEqual([
      "documents",
      "relations",
      "doc-1",
      {},
    ]);
    expect(queryKeys.documents.relations("doc-1", { offset: 20 })).toEqual([
      "documents",
      "relations",
      "doc-1",
      { offset: 20 },
    ]);
    expect(queryKeys.documents.relationGraph("doc-1", 2)).toEqual(
      expect.arrayContaining(["doc-1", 2]),
    );
  });
});
