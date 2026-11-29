import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { DocumentChunksTab } from "@/components/documents/detail/DocumentChunksTab";
import { makeCtl } from "@/components/documents/detail/tests/fake-ctl";

describe("DocumentChunksTab sample count", () => {
  it("uses the singular label for one loaded chunk", () => {
    render(
      <DocumentChunksTab
        ctl={makeCtl({
          selectedChunks: { items: [{ chunk_id: "c1" }], total: 1 },
          filteredChunks: [],
        })}
      />,
    );

    expect(
      screen.getByText('loadedChunkSample{"count":1}'),
    ).toBeInTheDocument();
    expect(screen.queryByText(/loadedChunkSamples/)).not.toBeInTheDocument();
  });
});
