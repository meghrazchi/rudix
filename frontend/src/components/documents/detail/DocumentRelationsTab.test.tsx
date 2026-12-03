import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  DocumentRelationsTab,
  groupByReason,
  RELATIONS_PAGE_SIZE,
} from "@/components/documents/detail/DocumentRelationsTab";
import {
  layoutNodes,
  RelationGraphView,
} from "@/components/documents/detail/RelationGraphView";
import type {
  RelatedDocumentItem,
  RelationGraphResponse,
} from "@/lib/api/document-relations";
import { ApiClientError } from "@/lib/api/errors";
import { renderWithProviders } from "@/test/render";

const getDocumentRelations = vi.hoisted(() => vi.fn());
const getDocumentRelationGraph = vi.hoisted(() => vi.fn());

vi.mock("@/lib/api/document-relations", () => ({
  getDocumentRelations: (...args: unknown[]) => getDocumentRelations(...args),
  getDocumentRelationGraph: (...args: unknown[]) =>
    getDocumentRelationGraph(...args),
}));

function apiError(status: number): ApiClientError {
  return new ApiClientError({
    status,
    code: "unknown_error" as never,
    message: "failed",
    details: null,
    requestId: "req-1",
    userMessage: "Something went wrong.",
    actionMessage: null,
    retryable: true,
  });
}

function item(
  id: string,
  reason: string,
  evidence: Partial<RelatedDocumentItem["evidence"]> = {},
): RelatedDocumentItem {
  return {
    document: { document_id: id, filename: `${id}.pdf`, file_type: null },
    relation_type: "REFERENCES",
    relation_id: `rel-${id}`,
    direction: "out",
    reason,
    source: null,
    confidence: 0.9,
    score: 0.8,
    updated_at: null,
    evidence: {
      anchor: null,
      match: null,
      page_number: null,
      reviewed: null,
      similarity: null,
      overlap: null,
      entity_count: null,
      shared_entity_ids: [],
      count: null,
      ...evidence,
    },
  } as RelatedDocumentItem;
}

function page(items: RelatedDocumentItem[], hasMore = false, offset = 0) {
  return {
    document_id: "doc-1",
    groups: [{ relation_type: "REFERENCES", count: items.length, items }],
    count: items.length,
    limit: RELATIONS_PAGE_SIZE,
    offset,
    has_more: hasMore,
  };
}

const graph: RelationGraphResponse = {
  document_id: "doc-1",
  depth: 1,
  nodes: [
    {
      document: {
        document_id: "doc-1",
        filename: "a-very-long-file-name-here.pdf",
      },
      hops: 0,
      score: 1,
      is_seed: true,
    },
    {
      document: { document_id: "doc-2", filename: "b.pdf" },
      hops: 1,
      score: 0.5,
      is_seed: false,
    },
    {
      document: { document_id: "doc-3", filename: "c.pdf" },
      hops: 3,
      score: 0.2,
      is_seed: false,
    },
  ],
  edges: [
    {
      relation_type: "SUPERSEDES",
      relation_id: "e1",
      from_document_id: "doc-1",
      to_document_id: "doc-2",
      reason: "supersedes",
      confidence: 1,
    },
    {
      relation_type: "REFERENCES",
      relation_id: "e2",
      from_document_id: "doc-2",
      to_document_id: "ghost",
      reason: "unknown_reason",
      confidence: 0.5,
    },
  ],
} as RelationGraphResponse;

beforeEach(() => {
  getDocumentRelations.mockReset();
  getDocumentRelationGraph.mockReset();
});

describe("groupByReason", () => {
  it("groups items by reason in first-seen order", () => {
    const groups = groupByReason([
      item("a", "references"),
      item("b", "supersedes"),
      item("c", "references"),
    ]);
    expect(groups.map(([reason, rows]) => [reason, rows.length])).toEqual([
      ["references", 2],
      ["supersedes", 1],
    ]);
  });
});

describe("layoutNodes", () => {
  it("places seeds at the centre and others on rings", () => {
    const positions = layoutNodes(graph);
    expect(positions.get("doc-1")).toEqual({ x: 180, y: 130 });
    expect(positions.get("doc-2")).toEqual({ x: 180, y: 50 });
    expect(positions.get("doc-3")).toEqual({ x: 180, y: 15 });
  });
});

describe("RelationGraphView", () => {
  it("skips unplaced nodes and names unknown documents", () => {
    renderWithProviders(
      <RelationGraphView
        graph={
          {
            document_id: "doc-1",
            depth: 1,
            nodes: [
              {
                document: { document_id: "odd", filename: "odd.pdf" },
                hops: 0,
                score: 0,
                is_seed: false,
              },
            ],
            edges: [
              {
                relation_type: "REFERENCES",
                relation_id: "e9",
                from_document_id: "ghost-a",
                to_document_id: "odd",
                reason: "references",
                confidence: 1,
              },
            ],
          } as RelationGraphResponse
        }
      />,
    );
    expect(screen.queryByText("odd.pdf", { selector: "text" })).toBeNull();
    expect(
      screen.getByRole("link", { name: "Unknown document" }),
    ).toHaveAttribute("href", "/documents/ghost-a");
    expect(screen.getByRole("link", { name: "odd.pdf" })).toBeInTheDocument();
  });
});

describe("DocumentRelationsTab", () => {
  it("shows loading, then related documents grouped by reason", async () => {
    getDocumentRelations.mockResolvedValue(
      page([
        item("ref-1", "references", {
          anchor: "see section 4",
          page_number: 3,
          similarity: 0.91,
          overlap: 0.5,
          entity_count: 2,
          count: 4,
        }),
        {
          ...item("new-1", "superseded_by"),
          document: {
            document_id: "new-1",
            filename: "new-1.pdf",
            file_type: "pdf",
          },
        },
      ]),
    );
    renderWithProviders(<DocumentRelationsTab documentId="doc-1" />);
    expect(screen.getByText("Loading related documents…")).toBeInTheDocument();
    expect(await screen.findByText("References")).toBeInTheDocument();
    expect(screen.getByText("Superseded by")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "ref-1.pdf" })).toHaveAttribute(
      "href",
      "/documents/ref-1",
    );
    expect(screen.getByText("“see section 4”")).toBeInTheDocument();
    expect(
      screen.getByText(
        "Page 3 · Similarity 91% · Overlap 50% · 2 shared entities · Cited together 4 times · Confidence 90%",
      ),
    ).toBeInTheDocument();
    expect(screen.getByText("pdf")).toBeInTheDocument();
    expect(screen.queryByText("Next")).not.toBeInTheDocument();
    expect(getDocumentRelations).toHaveBeenCalledWith("doc-1", {
      limit: RELATIONS_PAGE_SIZE,
      offset: 0,
    });
  });

  it("pages forward and back", async () => {
    getDocumentRelations.mockImplementation(
      (_id: string, params: { offset: number }) =>
        Promise.resolve(
          params.offset === 0
            ? page([item("a", "references")], true)
            : page([item("b", "references")], false, params.offset),
        ),
    );
    renderWithProviders(<DocumentRelationsTab documentId="doc-1" />);
    expect(await screen.findByText("a.pdf")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Previous" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(await screen.findByText("b.pdf")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Next" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Previous" }));
    expect(await screen.findByText("a.pdf")).toBeInTheDocument();
  });

  it("shows the empty state", async () => {
    getDocumentRelations.mockResolvedValue(page([]));
    renderWithProviders(<DocumentRelationsTab documentId="doc-1" />);
    expect(
      await screen.findByText("No related documents yet"),
    ).toBeInTheDocument();
  });

  it("shows the forbidden state", async () => {
    getDocumentRelations.mockRejectedValue(apiError(403));
    renderWithProviders(<DocumentRelationsTab documentId="doc-1" />);
    expect(
      await screen.findByText("You cannot view relations"),
    ).toBeInTheDocument();
  });

  it("shows the unavailable state", async () => {
    getDocumentRelations.mockRejectedValue(apiError(503));
    renderWithProviders(<DocumentRelationsTab documentId="doc-1" />);
    expect(
      await screen.findByText("Relations are not available"),
    ).toBeInTheDocument();
  });

  it("shows an error with retry", async () => {
    getDocumentRelations.mockRejectedValueOnce(apiError(500));
    getDocumentRelations.mockResolvedValue(page([item("a", "references")]));
    renderWithProviders(<DocumentRelationsTab documentId="doc-1" />);
    const retry = await screen.findByRole("button", {
      name: /retry|try again/i,
    });
    fireEvent.click(retry);
    expect(await screen.findByText("a.pdf")).toBeInTheDocument();
  });

  it("switches to the graph view and changes depth", async () => {
    getDocumentRelations.mockResolvedValue(page([]));
    getDocumentRelationGraph.mockResolvedValue(graph);
    renderWithProviders(<DocumentRelationsTab documentId="doc-1" />);
    fireEvent.click(screen.getByRole("button", { name: "Graph" }));
    expect(screen.getByRole("button", { name: "Graph" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    expect(
      await screen.findByRole("img", {
        name: "Relation graph with 2 relations",
      }),
    ).toBeInTheDocument();
    expect(screen.getByText("a-very-long-file-…")).toBeInTheDocument();
    expect(screen.getAllByText("b.pdf").length).toBeGreaterThan(0);
    expect(screen.getByText("Unknown document")).toBeInTheDocument();
    expect(screen.getByText("Supersedes")).toBeInTheDocument();
    expect(screen.getByText("Related")).toBeInTheDocument();
    expect(getDocumentRelationGraph).toHaveBeenCalledWith("doc-1", {
      depth: 1,
    });

    fireEvent.change(screen.getByRole("combobox"), { target: { value: "2" } });
    await waitFor(() =>
      expect(getDocumentRelationGraph).toHaveBeenCalledWith("doc-1", {
        depth: 2,
      }),
    );
    fireEvent.change(screen.getByRole("combobox"), { target: { value: "1" } });
    fireEvent.click(screen.getByRole("button", { name: "List" }));
    expect(
      await screen.findByText("No related documents yet"),
    ).toBeInTheDocument();
  });

  it("shows graph empty and error states", async () => {
    getDocumentRelations.mockResolvedValue(page([]));
    getDocumentRelationGraph.mockResolvedValueOnce({ ...graph, edges: [] });
    renderWithProviders(<DocumentRelationsTab documentId="doc-1" />);
    fireEvent.click(screen.getByRole("button", { name: "Graph" }));
    expect(
      await screen.findByText("No related documents yet"),
    ).toBeInTheDocument();

    getDocumentRelationGraph.mockRejectedValueOnce(apiError(500));
    getDocumentRelationGraph.mockResolvedValue(graph);
    fireEvent.change(screen.getByRole("combobox"), { target: { value: "2" } });
    const retry = await screen.findByRole("button", {
      name: /retry|try again/i,
    });
    fireEvent.click(retry);
    expect(
      await screen.findByRole("img", {
        name: "Relation graph with 2 relations",
      }),
    ).toBeInTheDocument();
  });
});
