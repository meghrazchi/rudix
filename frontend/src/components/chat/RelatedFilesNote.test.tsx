import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import {
  NewerVersionNote,
  RelatedFilesNote,
} from "@/components/chat/RelatedFilesNote";
import type { RelatedSourcesRecord } from "@/lib/api/trust_metadata";
import { renderWithProviders } from "@/test/render";

type Source = RelatedSourcesRecord["sources"][number];

function record(
  over: Partial<RelatedSourcesRecord> = {},
): RelatedSourcesRecord {
  return {
    applied: true,
    unavailable: false,
    added_chunk_count: 0,
    copies_removed_count: 0,
    superseded_document_ids: [],
    injection_dropped_count: 0,
    sources: [],
    ...over,
  };
}

function source(id: string, over: Partial<Source> = {}): Source {
  return {
    document_id: id,
    filename: `${id}.pdf`,
    related_to_document_id: "seed",
    relation_type: "PART_OF",
    reason: "has_part",
    chunk_ids: [],
    successor: false,
    ...over,
  };
}

describe("RelatedFilesNote", () => {
  it("renders nothing when relations changed nothing the reader needs", () => {
    for (const related of [null, undefined, record()]) {
      const { container, unmount } = renderWithProviders(
        <RelatedFilesNote related={related} />,
      );
      expect(container).toBeEmptyDOMElement();
      unmount();
    }
  });

  it("names the newer version, used or not", () => {
    const { container } = renderWithProviders(
      <NewerVersionNote
        outdated={[
          {
            document_id: "old 1",
            filename: "Rules v1.pdf",
            current_document_id: "new 1",
            current_filename: "Rules v2.pdf",
            removed: true,
          },
          {
            document_id: "old-2",
            filename: "Plan v1.pdf",
            current_document_id: "new-2",
            current_filename: "Plan v2.pdf",
            removed: false,
          },
        ]}
      />,
    );
    expect(container).toHaveTextContent(
      "The answer uses Rules v2.pdf, the newer version of Rules v1.pdf.",
    );
    expect(container).toHaveTextContent(
      "A newer version of Plan v1.pdf exists: Plan v2.pdf.",
    );
    expect(screen.getByRole("link", { name: "Rules v2.pdf" })).toHaveAttribute(
      "href",
      "/documents/new%201",
    );
  });

  it("leaves out a newer version, which has its own notice", () => {
    const { container } = renderWithProviders(
      <RelatedFilesNote
        related={record({ sources: [source("new", { successor: true })] })}
      />,
    );
    expect(container).toBeEmptyDOMElement();
  });

  it("lists at most three files that joined the context, with the reason", () => {
    renderWithProviders(
      <RelatedFilesNote
        related={record({
          sources: [
            source("log"),
            source("b", { reason: "amended_by" }),
            source("c", { reason: "not_a_known_code" }),
            source("d"),
          ],
        })}
      />,
    );
    const note = screen.getByTestId("related-files-note");
    expect(note).toHaveTextContent("Also used:");
    for (const text of [
      "log.pdf (Attachments and parts)",
      "b.pdf (Amended by)",
      "c.pdf (Related)",
    ]) {
      expect(note).toHaveTextContent(text);
    }
    expect(screen.queryByText("d.pdf")).not.toBeInTheDocument();
  });
});
