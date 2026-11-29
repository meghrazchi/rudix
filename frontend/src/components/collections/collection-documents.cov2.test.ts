import { beforeEach, describe, expect, it, vi } from "vitest";

const { listMock } = vi.hoisted(() => ({ listMock: vi.fn() }));
vi.mock("@/lib/api/collections", () => ({
  listCollectionDocuments: listMock,
}));

import { fetchAllCollectionDocuments } from "./collection-documents";

const item = (id: string) => ({ document_id: id }) as never;

beforeEach(() => listMock.mockReset());

describe("fetchAllCollectionDocuments", () => {
  it("pages until every item is read", async () => {
    listMock
      .mockResolvedValueOnce({ items: [item("a")], total: 2 })
      .mockResolvedValueOnce({ items: [item("b")], total: 2 });
    const result = await fetchAllCollectionDocuments("c1");
    expect(listMock).toHaveBeenNthCalledWith(1, "c1", { limit: 200 });
    expect(listMock).toHaveBeenNthCalledWith(2, "c1", {
      limit: 200,
      offset: 200,
    });
    expect(result).toEqual({
      items: [item("a"), item("b")],
      total: 2,
      limit: 2,
      offset: 0,
    });
  });

  it("stops on an empty page and tolerates missing items/total", async () => {
    listMock.mockResolvedValueOnce({});
    const result = await fetchAllCollectionDocuments("c1");
    expect(listMock).toHaveBeenCalledTimes(1);
    expect(result).toEqual({ items: [], total: 0, limit: 0, offset: 0 });
  });
});
