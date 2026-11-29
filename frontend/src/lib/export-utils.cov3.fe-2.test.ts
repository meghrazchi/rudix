import { describe, expect, it } from "vitest";

import type { ChatCitationResponse } from "@/lib/api/chat";
import { formatSourceListAsMarkdown } from "@/lib/export-utils";

describe("formatSourceListAsMarkdown without a filename", () => {
  it("labels the source as a generic document and omits an unknown page", () => {
    const citation = {
      document_id: "d1",
      chunk_id: "c1",
      filename: null,
      page_number: null,
    } as unknown as ChatCitationResponse;

    expect(
      formatSourceListAsMarkdown([
        {
          question: "q",
          answer: "a",
          citations: [citation],
          created_at: "2026-01-01T00:00:00Z",
        },
      ]),
    ).toBe("# Source List\n\n1. **Document**\n");
  });
});
