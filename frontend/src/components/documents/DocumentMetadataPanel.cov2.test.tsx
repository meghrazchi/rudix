import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { DocumentMetadataPanel } from "@/components/documents/DocumentMetadataPanel";
import type { MetadataFieldResponse } from "@/lib/api/metadata";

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

vi.mock("@/lib/api/errors", () => ({
  getApiErrorMessage: (err: unknown) =>
    err instanceof Error ? err.message : "Error",
}));

vi.mock("@/lib/api/query", async (importOriginal) => {
  const real = await importOriginal<typeof import("@/lib/api/query")>();
  return {
    ...real,
    invalidateAfterMutation: vi.fn().mockResolvedValue(undefined),
  };
});

function field(
  id: string,
  type: MetadataFieldResponse["field_type"],
  overrides: Partial<MetadataFieldResponse> = {},
): MetadataFieldResponse {
  return {
    field_id: id,
    organization_id: "org-1",
    name: id,
    display_name: `Name ${id}`,
    field_type: type,
    allowed_values: null,
    is_required: false,
    is_filterable: true,
    description: null,
    sort_order: 0,
    is_active: true,
    created_at: "2026-06-25T10:00:00Z",
    updated_at: "2026-06-25T10:00:00Z",
    ...overrides,
  };
}

function val(fieldId: string, value: unknown, type = "text") {
  return {
    field_id: fieldId,
    field_name: fieldId,
    display_name: fieldId,
    field_type: type,
    value,
    updated_at: "2026-06-25T10:00:00Z",
  };
}

function setup(
  fields: MetadataFieldResponse[],
  values: ReturnType<typeof val>[] = [],
) {
  mockApi.listMetadataFields.mockResolvedValue({
    items: fields,
    total: fields.length,
  });
  mockApi.getDocumentMetadata.mockResolvedValue({
    document_id: "doc-1",
    values,
  });
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <DocumentMetadataPanel documentId="doc-1" canEdit />
    </QueryClientProvider>,
  );
}

async function startEdit() {
  fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
}

beforeEach(() => {
  for (const m of Object.values(mockApi)) m.mockReset();
  mockApi.suggestTagValues.mockResolvedValue({ suggestions: [] });
  mockApi.getDocumentMetadataAudit.mockResolvedValue({ items: [], total: 0 });
  mockApi.setDocumentMetadata.mockResolvedValue({});
});

describe("read mode value formatting", () => {
  it("formats arrays, booleans, numbers and empties", async () => {
    setup(
      [
        field("tags", "multi_select"),
        field("none", "multi_select"),
        field("flag", "boolean"),
        field("off", "boolean"),
        field("num", "number"),
        field("blank", "text"),
        field("nul", "text"),
      ],
      [
        val("tags", ["a", "b"], "multi_select"),
        val("none", [], "multi_select"),
        val("flag", true, "boolean"),
        val("off", false, "boolean"),
        val("num", 42, "number"),
        val("blank", ""),
        val("nul", null),
      ],
    );
    await screen.findByText("Name tags");
    const dd = (label: string) =>
      screen.getByText(label).closest("div")!.querySelector("dd")!;
    expect(dd("Name tags")).toHaveTextContent("a, b");
    expect(dd("Name none")).toHaveTextContent("—");
    expect(dd("Name flag")).toHaveTextContent("True");
    expect(dd("Name off")).toHaveTextContent("False");
    expect(dd("Name num")).toHaveTextContent("42");
    expect(dd("Name blank")).toHaveTextContent("—");
    expect(dd("Name nul")).toHaveTextContent("—");
  });
});

describe("edit mode field editors", () => {
  it("edits boolean, number and date fields and saves converted values", async () => {
    setup(
      [
        field("flag", "boolean", { is_required: true, description: "Is it?" }),
        field("num", "number"),
        field("when", "date"),
        field("empty-num", "number"),
      ],
      [
        val("flag", true, "boolean"),
        val("num", 7, "number"),
        val("when", "2026-01-01", "date"),
      ],
    );
    await startEdit();
    expect(screen.getByText("Is it?")).toBeInTheDocument();
    expect(screen.getByText("*")).toBeInTheDocument();
    const checkbox = screen.getByRole("checkbox");
    expect(checkbox).toBeChecked();
    expect(screen.getByText("True")).toBeInTheDocument();
    fireEvent.click(checkbox);
    expect(screen.getByText("False")).toBeInTheDocument();

    const numbers = screen.getAllByRole("spinbutton");
    expect(numbers[0]).toHaveValue(7);
    fireEvent.change(numbers[0], { target: { value: "12.5" } });
    const date = document.querySelector(
      'input[type="date"]',
    ) as HTMLInputElement;
    expect(date.value).toBe("2026-01-01");
    fireEvent.change(date, { target: { value: "2026-02-03" } });

    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(mockApi.setDocumentMetadata).toHaveBeenCalledWith("doc-1", {
        values: [
          { field_id: "flag", value: false },
          { field_id: "num", value: 12.5 },
          { field_id: "when", value: "2026-02-03" },
          { field_id: "empty-num", value: null },
        ],
      }),
    );
    await waitFor(() =>
      expect(screen.queryByRole("button", { name: "Save" })).toBeNull(),
    );
  });

  it("sends null for cleared text, select and date values", async () => {
    setup(
      [
        field("t", "text"),
        field("s", "select", { allowed_values: ["x", "y"] }),
        field("d", "date"),
      ],
      [
        val("t", "hello"),
        val("s", "x", "select"),
        val("d", "2026-01-01", "date"),
      ],
    );
    await startEdit();
    const text = screen.getByRole("textbox");
    fireEvent.change(text, { target: { value: "" } });
    fireEvent.change(screen.getByRole("combobox"), { target: { value: "" } });
    fireEvent.change(
      document.querySelector('input[type="date"]') as HTMLInputElement,
      { target: { value: "" } },
    );
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(mockApi.setDocumentMetadata).toHaveBeenCalledWith("doc-1", {
        values: [
          { field_id: "t", value: null },
          { field_id: "s", value: null },
          { field_id: "d", value: null },
        ],
      }),
    );
  });

  it("toggles options of a multi-select with allowed values", async () => {
    setup(
      [field("m", "multi_select", { allowed_values: ["red", "green"] })],
      [val("m", ["red"], "multi_select")],
    );
    await startEdit();
    fireEvent.click(screen.getByRole("button", { name: "green" }));
    fireEvent.click(screen.getByRole("button", { name: "red" }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(mockApi.setDocumentMetadata).toHaveBeenCalledWith("doc-1", {
        values: [{ field_id: "m", value: ["green"] }],
      }),
    );
  });

  it("adds and removes free-text tags with Enter", async () => {
    setup(
      [field("m", "multi_select")],
      [val("m", ["existing"], "multi_select")],
    );
    await startEdit();
    const input = screen.getByPlaceholderText("Type and press Enter");
    fireEvent.change(input, { target: { value: "  fresh  " } });
    fireEvent.keyDown(input, { key: "Enter" });
    expect(screen.getByText("fresh")).toBeInTheDocument();
    expect(input).toHaveValue("");

    fireEvent.change(input, { target: { value: "existing" } });
    fireEvent.keyDown(input, { key: "Enter" });
    expect(screen.getAllByText("existing")).toHaveLength(1);

    fireEvent.change(input, { target: { value: "   " } });
    fireEvent.keyDown(input, { key: "Enter" });
    fireEvent.change(input, { target: { value: "x" } });
    fireEvent.keyDown(input, { key: "a" });
    expect(screen.queryByText("x", { selector: "span" })).toBeNull();

    fireEvent.click(screen.getAllByRole("button", { name: "×" })[0]);
    expect(screen.queryByText("existing")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(mockApi.setDocumentMetadata).toHaveBeenCalledWith("doc-1", {
        values: [{ field_id: "m", value: ["fresh"] }],
      }),
    );
  });

  it("offers tag suggestions and ignores duplicates", async () => {
    mockApi.suggestTagValues.mockResolvedValue({
      suggestions: ["alpha", "beta"],
    });
    setup([field("m", "multi_select")], [val("m", ["alpha"], "multi_select")]);
    await startEdit();
    const input = screen.getByPlaceholderText("Type and press Enter");
    fireEvent.change(input, { target: { value: "a" } });
    const beta = await screen.findByRole("button", { name: "beta" });
    expect(mockApi.suggestTagValues).toHaveBeenCalledWith("m", "a");
    fireEvent.click(beta);
    expect(screen.getByText("beta", { selector: "span" })).toBeInTheDocument();
    expect(input).toHaveValue("");

    fireEvent.change(input, { target: { value: "a" } });
    fireEvent.click(await screen.findByRole("button", { name: "alpha" }));
    expect(screen.getAllByText("alpha", { selector: "span" })).toHaveLength(1);
  });

  it("completes text values from suggestions and clears them on blur", async () => {
    mockApi.suggestTagValues.mockResolvedValue({ suggestions: ["Legal"] });
    setup([field("t", "text")], []);
    await startEdit();
    const input = screen.getByRole("textbox");
    fireEvent.change(input, { target: { value: "Le" } });
    fireEvent.click(await screen.findByRole("button", { name: "Legal" }));
    expect(input).toHaveValue("Legal");
    expect(screen.queryByRole("button", { name: "Legal" })).toBeNull();

    vi.useFakeTimers();
    try {
      fireEvent.change(input, { target: { value: "Lex" } });
      fireEvent.blur(input);
      await act(async () => {
        vi.advanceTimersByTime(200);
      });
    } finally {
      vi.useRealTimers();
    }
    expect(input).toHaveValue("Lex");
  });
});

describe("saving and audit", () => {
  it("shows the save error and keeps the form open", async () => {
    mockApi.setDocumentMetadata.mockRejectedValue(
      new Error("Denied by policy"),
    );
    setup([field("t", "text")], [val("t", "v")]);
    await startEdit();
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Denied by policy")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByText("Denied by policy")).toBeNull();
  });

  it("lists audit entries including empty new values", async () => {
    mockApi.getDocumentMetadataAudit.mockResolvedValue({
      items: [
        {
          audit_id: "a1",
          field_name: "owner",
          action: "set",
          new_value: "Ana",
          created_at: "2026-06-25T10:00:00Z",
        },
        {
          audit_id: "a2",
          field_name: "region",
          action: "clear",
          new_value: null,
          created_at: "2026-06-26T10:00:00Z",
        },
      ],
      total: 2,
    });
    setup([field("t", "text")], []);
    fireEvent.click(
      await screen.findByRole("button", { name: "Show audit log" }),
    );
    expect(await screen.findByText("owner")).toBeInTheDocument();
    expect(screen.getByText("Ana")).toBeInTheDocument();
    expect(screen.getByText("clear")).toBeInTheDocument();
    expect(mockApi.getDocumentMetadataAudit).toHaveBeenCalledWith("doc-1", {
      limit: 20,
    });
  });

  it("disables Save while the mutation is pending", async () => {
    let release: (v: unknown) => void = () => undefined;
    mockApi.setDocumentMetadata.mockImplementation(
      () => new Promise((resolve) => (release = resolve)),
    );
    setup([field("t", "text")], [val("t", "v")]);
    await startEdit();
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    const saving = await screen.findByRole("button", { name: "Saving…" });
    expect(saving).toBeDisabled();
    await act(async () => release({}));
  });

  it("starts with empty editors for values of the wrong shape", async () => {
    setup(
      [
        field("m", "multi_select"),
        field("d", "date"),
        field("s", "select"),
        field("n", "number"),
      ],
      [
        val("m", "not-an-array", "multi_select"),
        val("d", 5, "date"),
        val("n", null, "number"),
      ],
    );
    await startEdit();
    expect(screen.getByPlaceholderText("Type and press Enter")).toHaveValue("");
    expect(
      (document.querySelector('input[type="date"]') as HTMLInputElement).value,
    ).toBe("");
    expect(screen.getByRole("spinbutton")).toHaveValue(null);
    // A select field without allowed values renders a free-text input.
    const textboxes = screen.getAllByRole("textbox");
    expect(textboxes[textboxes.length - 1]).toHaveValue("");
  });

  it("falls back to an empty editor for fields added while editing", async () => {
    setup([field("t", "text")], []);
    await startEdit();
    expect(screen.getByRole("textbox")).toHaveValue("");
  });
});
