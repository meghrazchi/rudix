import { screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { SharedSessionPage } from "@/components/chat/SharedSessionPage";
import { getSharedSession, type SharedSessionResponse } from "@/lib/api/shares";
import { renderWithProviders } from "@/test/render";

vi.mock("@/lib/api/shares", () => ({
  getSharedSession: vi.fn(),
}));

vi.mock("@/components/chat/DocumentPreviewModal", () => ({
  CitationPreviewDrawer: () => null,
}));

describe("SharedSessionPage citation chips", () => {
  it("names a chip generically when the citation has no title or file", async () => {
    vi.mocked(getSharedSession).mockResolvedValue({
      session_id: "session-1",
      title: "Leave",
      shared_at: "2026-06-23T10:00:00Z",
      total_messages: 2,
      messages: [
        {
          message_id: "q-1",
          role: "user",
          content: "What is the policy?",
          created_at: "2026-06-23T10:00:00Z",
        },
        {
          message_id: "a-1",
          role: "assistant",
          content: "Twenty days [1].",
          citations: [{ document_id: "doc-1", chunk_id: "chunk-1" }],
          created_at: "2026-06-23T10:00:01Z",
        },
      ],
    } as unknown as SharedSessionResponse);
    renderWithProviders(<SharedSessionPage token="tok" />);

    expect(
      await screen.findByRole("button", { name: /^Source 1: document$/i }),
    ).toBeInTheDocument();
  });
});
