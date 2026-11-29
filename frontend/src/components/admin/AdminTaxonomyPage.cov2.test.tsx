import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminTaxonomyPage } from "@/components/admin/AdminTaxonomyPage";
import { ApiClientError } from "@/lib/api/errors";

const m = vi.hoisted(() => ({
  role: "admin" as string,
  list: vi.fn(),
  create: vi.fn(),
  update: vi.fn(),
  del: vi.fn(),
}));

vi.mock("@/lib/use-permissions", () => ({
  usePermissions: () => ({ role: m.role }),
}));
vi.mock("@/lib/api/metadata", () => ({
  listMetadataFields: (i?: boolean) => m.list(i),
  createMetadataField: (p: unknown) => m.create(p),
  updateMetadataField: (id: string, p: unknown) => m.update(id, p),
  deleteMetadataField: (id: string) => m.del(id),
}));
vi.mock("@/lib/api/query", async (orig) => ({
  ...(await orig<typeof import("@/lib/api/query")>()),
  invalidateAfterMutation: vi.fn().mockResolvedValue(undefined),
}));

function apiError(status: number, requestId: string | null = null) {
  return new ApiClientError({
    status,
    code: "unknown_error" as never,
    message: `m${status}`,
    details: null,
    requestId,
    userMessage: `user-${status}`,
    actionMessage: null,
    retryable: false,
  });
}

function field(over: Record<string, unknown> = {}) {
  return {
    field_id: "f1",
    organization_id: "o",
    name: "department",
    display_name: "Department",
    field_type: "select",
    allowed_values: ["Eng", "Ops"],
    is_required: true,
    is_filterable: false,
    description: null,
    sort_order: 2,
    is_active: true,
    ...over,
  };
}

function renderPage() {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <AdminTaxonomyPage />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  m.role = "admin";
  m.list.mockResolvedValue({ items: [field()], total: 1 });
});

describe("AdminTaxonomyPage cov2", () => {
  it("restricts members", () => {
    m.role = "member";
    renderPage();
    expect(screen.getByLabelText("Forbidden state")).toBeInTheDocument();
    expect(screen.queryByText("Metadata taxonomy")).toBeNull();
  });

  it("shows forbidden with request id and generic errors", async () => {
    m.list.mockRejectedValue(apiError(403, "req-tax"));
    const first = renderPage();
    await screen.findByLabelText("Forbidden state");
    expect(screen.getByText(/req-tax/)).toBeInTheDocument();
    first.unmount();
    m.list.mockRejectedValue(apiError(403));
    const noId = renderPage();
    await screen.findByLabelText("Forbidden state");
    expect(screen.queryByText(/Trace/i)).toBeNull();
    noId.unmount();
    m.list.mockRejectedValue(apiError(500));
    renderPage();
    expect(await screen.findByText("user-500")).toBeInTheDocument();
  });

  it("renders yes/no flags, plural count, and inactive toggle", async () => {
    m.list.mockResolvedValue({
      items: [
        field(),
        field({
          field_id: "f2",
          name: "region",
          display_name: "Region",
          field_type: "text",
          is_required: false,
          is_filterable: true,
          is_active: false,
        }),
      ],
      total: 2,
    });
    const user = userEvent.setup();
    renderPage();
    await screen.findByText("Department");
    expect(screen.getByText("1 field")).toBeInTheDocument();
    expect(screen.queryByText("Region")).toBeNull();
    await user.click(screen.getByRole("checkbox", { name: /Show inactive/ }));
    expect(await screen.findByText("Region")).toBeInTheDocument();
    expect(screen.getByText("2 fields")).toBeInTheDocument();
    expect(screen.getByText("Inactive")).toBeInTheDocument();
    expect(screen.getAllByText("Yes")).toHaveLength(2);
    expect(screen.getAllByText("No")).toHaveLength(2);
  });

  it("treats a missing items list as empty", async () => {
    m.list.mockResolvedValue({});
    renderPage();
    await screen.findByText(/No metadata fields defined yet/);
  });

  it("creates a select field with parsed allowed values and all options", async () => {
    const user = userEvent.setup();
    m.create.mockRejectedValueOnce(new Error("name taken"));
    renderPage();
    await screen.findByText("Department");
    await user.click(screen.getByRole("button", { name: "Add field" }));
    await user.type(screen.getByPlaceholderText("e.g. department"), "team");
    await user.type(screen.getByPlaceholderText("e.g. Department"), "Team");
    const form = screen
      .getByText("New metadata field")
      .closest("div") as HTMLElement;
    await user.selectOptions(
      within(form).getByRole("combobox"),
      "multi_select",
    );
    await user.type(
      screen.getByPlaceholderText("e.g. Engineering, Marketing, Sales"),
      " A, ,B ,",
    );
    await user.type(
      screen.getByPlaceholderText(
        "Optional description for this metadata field",
      ),
      "  about  ",
    );
    const boxes = within(form).getAllByRole("checkbox");
    await user.click(boxes[0]);
    await user.click(boxes[1]);
    const sort = within(form).getByRole("spinbutton");
    await user.clear(sort);
    await user.type(sort, "7");
    await user.click(screen.getByRole("button", { name: "Create field" }));
    expect(await screen.findByText("name taken")).toBeInTheDocument();
    expect(m.create).toHaveBeenCalledWith(
      expect.objectContaining({
        name: "team",
        display_name: "Team",
        field_type: "multi_select",
        allowed_values: ["A", "B"],
        description: "about",
        sort_order: 7,
      }),
    );
    m.create.mockResolvedValueOnce(field());
    await user.click(screen.getByRole("button", { name: "Create field" }));
    await waitFor(() => expect(m.create).toHaveBeenCalledTimes(2));
    await waitFor(() =>
      expect(screen.queryByText("New metadata field")).toBeNull(),
    );
  });

  it("creates a plain text field without allowed values and cancels", async () => {
    const user = userEvent.setup();
    m.create.mockResolvedValue(field());
    renderPage();
    await screen.findByText("Department");
    await user.click(screen.getByRole("button", { name: "Add field" }));
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByText("New metadata field")).toBeNull();
    await user.click(screen.getByRole("button", { name: "Add field" }));
    await user.type(screen.getByPlaceholderText("e.g. department"), "x");
    await user.type(screen.getByPlaceholderText("e.g. Department"), "X");
    await user.click(screen.getByRole("button", { name: "Create field" }));
    await waitFor(() =>
      expect(m.create).toHaveBeenCalledWith(
        expect.objectContaining({
          allowed_values: null,
          description: null,
          sort_order: 0,
        }),
      ),
    );
  });

  it("edits a field, prefilling allowed values, and surfaces update errors", async () => {
    const user = userEvent.setup();
    m.update.mockRejectedValueOnce(apiError(422));
    renderPage();
    await screen.findByText("Department");
    await user.click(screen.getByRole("button", { name: "Edit" }));
    expect(screen.getByText("Edit field")).toBeInTheDocument();
    expect(screen.getByPlaceholderText("e.g. department")).toBeDisabled();
    expect(
      screen.getByPlaceholderText("e.g. Engineering, Marketing, Sales"),
    ).toHaveValue("Eng, Ops");
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    expect(await screen.findByText("user-422")).toBeInTheDocument();
    m.update.mockResolvedValueOnce(field());
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() =>
      expect(m.update).toHaveBeenLastCalledWith(
        "f1",
        expect.objectContaining({
          display_name: "Department",
          allowed_values: ["Eng", "Ops"],
          sort_order: 2,
        }),
      ),
    );
    await user.click(screen.getByRole("button", { name: "Edit" }));
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByText("Edit field")).toBeNull();
  });

  it("deletes after confirmation and handles failure and cancel", async () => {
    const user = userEvent.setup();
    m.del.mockRejectedValueOnce(apiError(409));
    renderPage();
    await screen.findByText("Department");
    await user.click(screen.getByRole("button", { name: "Delete" }));
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByText("Delete field?")).toBeNull();
    await user.click(screen.getByRole("button", { name: "Delete" }));
    const dialogDelete = screen.getAllByRole("button", { name: "Delete" })[1];
    await user.click(dialogDelete);
    expect(await screen.findByText("user-409")).toBeInTheDocument();
    m.del.mockReturnValueOnce(new Promise(() => {}));
    await user.click(screen.getAllByRole("button", { name: "Delete" })[1]);
    expect(
      await screen.findByRole("button", { name: "Deleting…" }),
    ).toBeDisabled();
    expect(m.del).toHaveBeenCalledWith("f1");
  });

  it("closes the dialog after a successful delete", async () => {
    const user = userEvent.setup();
    m.del.mockResolvedValue(undefined);
    renderPage();
    await screen.findByText("Department");
    await user.click(screen.getByRole("button", { name: "Delete" }));
    await user.click(screen.getAllByRole("button", { name: "Delete" })[1]);
    await waitFor(() => expect(screen.queryByText("Delete field?")).toBeNull());
  });
});
