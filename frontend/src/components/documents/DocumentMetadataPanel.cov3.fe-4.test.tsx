import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { DocumentMetadataPanel } from "@/components/documents/DocumentMetadataPanel";
import type { MetadataFieldResponse } from "@/lib/api/metadata";
import { queryKeys } from "@/lib/api/query";

const mockApi = vi.hoisted(() => ({
  listMetadataFields: vi.fn(),
  getDocumentMetadata: vi.fn(),
  setDocumentMetadata: vi.fn(),
  suggestTagValues: vi.fn(),
  getDocumentMetadataAudit: vi.fn(),
}));

vi.mock("@/lib/api/metadata", () => ({
  listMetadataFields: (...a: unknown[]) => mockApi.listMetadataFields(...a),
  getDocumentMetadata: (...a: unknown[]) => mockApi.getDocumentMetadata(...a),
  setDocumentMetadata: (...a: unknown[]) => mockApi.setDocumentMetadata(...a),
  suggestTagValues: (...a: unknown[]) => mockApi.suggestTagValues(...a),
  getDocumentMetadataAudit: (...a: unknown[]) =>
    mockApi.getDocumentMetadataAudit(...a),
}));

function field(
  id: string,
  type: MetadataFieldResponse["field_type"],
  allowed: string[] | null = null,
): MetadataFieldResponse {
  return {
    field_id: id,
    organization_id: "org-1",
    name: id,
    display_name: `Name ${id}`,
    field_type: type,
    allowed_values: allowed,
    is_required: false,
    is_filterable: true,
    description: null,
    sort_order: 0,
    is_active: true,
    created_at: "2026-06-25T10:00:00Z",
    updated_at: "2026-06-25T10:00:00Z",
  };
}

const IDS = ["bool", "pick", "chips", "tags", "when", "count"];

function wrapperOf(id: string): HTMLElement {
  const wrapper = screen.getByText(`Name ${id}`).closest("div");
  if (!wrapper) {
    throw new Error(`Field ${id} was not found`);
  }
  return wrapper;
}

describe("DocumentMetadataPanel taxonomy changes during editing", () => {
  beforeEach(() => {
    vi.resetAllMocks();
    mockApi.listMetadataFields.mockResolvedValue({
      items: IDS.map((id) => field(id, "text")),
      total: IDS.length,
    });
    mockApi.getDocumentMetadata.mockResolvedValue({
      document_id: "doc-1",
      values: IDS.map((id) => ({
        field_id: id,
        field_name: id,
        display_name: `Name ${id}`,
        field_type: "text",
        value: "old text",
        updated_at: "2026-06-25T10:00:00Z",
      })),
    });
    mockApi.setDocumentMetadata.mockResolvedValue({});
  });

  it("does not leak a text draft into a retyped field and nulls new fields", async () => {
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    render(
      <QueryClientProvider client={client}>
        <DocumentMetadataPanel documentId="doc-1" canEdit />
      </QueryClientProvider>,
    );
    await screen.findAllByText("old text");
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    expect(screen.getAllByDisplayValue("old text")).toHaveLength(IDS.length);

    const retyped = [
      field("bool", "boolean"),
      field("pick", "select", ["x", "y"]),
      field("chips", "multi_select", ["red"]),
      field("tags", "multi_select"),
      field("when", "date"),
      field("count", "number"),
      field("added", "number"),
    ];
    act(() => {
      client.setQueryData(queryKeys.metadata.fields(), {
        items: retyped,
        total: retyped.length,
      });
    });

    await screen.findByText("Name added");
    expect(screen.queryByDisplayValue("old text")).not.toBeInTheDocument();
    expect(within(wrapperOf("bool")).getByRole("checkbox")).not.toBeChecked();
    expect(wrapperOf("bool")).toHaveTextContent("False");
    expect(within(wrapperOf("pick")).getByRole("combobox")).toHaveValue("");
    expect(
      within(wrapperOf("tags")).getByPlaceholderText("Type and press Enter"),
    ).toHaveValue("");
    expect(
      within(wrapperOf("tags")).queryByRole("button"),
    ).not.toBeInTheDocument();
    expect(wrapperOf("when").querySelector('input[type="date"]')).toHaveValue(
      "",
    );
    expect(
      wrapperOf("count").querySelector('input[type="number"]'),
    ).toHaveValue(null);
    fireEvent.click(
      within(wrapperOf("chips")).getByRole("button", { name: "red" }),
    );

    fireEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() =>
      expect(mockApi.setDocumentMetadata).toHaveBeenCalledTimes(1),
    );
    expect(mockApi.setDocumentMetadata).toHaveBeenCalledWith("doc-1", {
      values: expect.arrayContaining([
        { field_id: "chips", value: ["red"] },
        { field_id: "added", value: null },
      ]),
    });
  });
});
