import { renderHook } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { useDocumentStatusPolling } from "@/lib/use-document-status-polling";

const mocks = vi.hoisted(() => ({
  useQuery: vi.fn(),
  getDocumentStatus: vi.fn(),
}));

vi.mock("@tanstack/react-query", () => ({
  useQuery: (options: unknown) => mocks.useQuery(options),
}));

vi.mock("@/lib/api/documents", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/documents")>()),
  getDocumentStatus: (id: string) => mocks.getDocumentStatus(id),
}));

type Options = { enabled: boolean; queryFn: () => unknown };

describe("useDocumentStatusPolling query function", () => {
  it.each<[string | null, boolean, string]>([
    ["doc-7", true, "doc-7"],
    [null, false, ""],
  ])("for id %s is enabled=%s", (documentId, enabled, requested) => {
    mocks.useQuery.mockReset();
    mocks.useQuery.mockReturnValue({ data: undefined });
    mocks.getDocumentStatus.mockReset();

    renderHook(() => useDocumentStatusPolling(documentId));
    const options = mocks.useQuery.mock.calls[0]![0] as Options;
    expect(options.enabled).toBe(enabled);

    options.queryFn();
    expect(mocks.getDocumentStatus).toHaveBeenCalledWith(requested);
  });
});
