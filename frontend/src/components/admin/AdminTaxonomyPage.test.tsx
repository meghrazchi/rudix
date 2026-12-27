import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminTaxonomyPage } from "@/components/admin/AdminTaxonomyPage";
import { apiError } from "@/test/api-error";
import { renderWithProviders } from "@/test/render";
import { chooseRowAction } from "@/test/row-menu";

const m = vi.hoisted(() => ({
  role: "admin" as string | null,
  list: vi.fn(),
  create: vi.fn(),
  update: vi.fn(),
  remove: vi.fn(),
}));
vi.mock("@/lib/use-permissions", () => ({
  usePermissions: () => ({ role: m.role }),
}));
vi.mock("@/lib/api/metadata", () => ({
  listMetadataFields: (all: boolean) => m.list(all),
  createMetadataField: (body: unknown) => m.create(body),
  updateMetadataField: (...args: unknown[]) => m.update(...args),
  deleteMetadataField: (id: string) => m.remove(id),
}));

const field = (over: Record<string, unknown> = {}) => ({
  field_id: "f1",
  name: "department",
  display_name: "Department",
  field_type: "select",
  allowed_values: ["Sales", "Support"],
  is_required: true,
  is_filterable: false,
  description: "Who owns it",
  sort_order: 3,
  is_active: true,
  ...over,
});
const press = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }));
const type = (label: RegExp, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
const check = (name: string) =>
  fireEvent.click(screen.getByRole("checkbox", { name }));
const closed = () =>
  waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());

beforeEach(() => {
  vi.resetAllMocks();
  m.role = "admin";
  m.list.mockResolvedValue({ items: [field()] });
});

describe("list of fields", () => {
  it("is for owners and admins", () => {
    m.role = "member";
    renderWithProviders(<AdminTaxonomyPage />);
    expect(screen.getByText("You do not have access")).toBeInTheDocument();
    expect(m.list).not.toHaveBeenCalled();
  });

  it("shows an error with retry, then the empty list", async () => {
    m.list.mockRejectedValueOnce(apiError(500, "Fields are down"));
    m.list.mockResolvedValueOnce({});
    renderWithProviders(<AdminTaxonomyPage />);
    await screen.findByText("Fields are down");
    press("Retry");
    expect(await screen.findByText("No fields yet")).toBeInTheDocument();
  });

  it("lists fields that are off as well", async () => {
    m.list.mockResolvedValue({
      items: [
        field(),
        field({
          field_id: "f2",
          display_name: "Region",
          field_type: "text",
          description: null,
          is_required: false,
          is_filterable: true,
          is_active: false,
        }),
      ],
    });
    renderWithProviders(<AdminTaxonomyPage />);
    const row = within((await screen.findByText("Department")).closest("tr")!);
    for (const text of [
      "Who owns it",
      "One choice from a list",
      "Yes",
      "No",
      "In use",
    ]) {
      expect(row.getByText(text)).toBeInTheDocument();
    }
    const off = within(screen.getByText("Region").closest("tr")!);
    expect(off.getByText("Off")).toBeInTheDocument();
    expect(m.list).toHaveBeenCalledWith(true);
    press("Columns");
    check("Internal name");
    expect(row.getByText("department")).toBeInTheDocument();
    for (const name of ["Name", "Status"]) press(name);
  });

  it("turns a field off and on, and shows a failure", async () => {
    m.update.mockRejectedValueOnce(apiError(500, "Not changed"));
    renderWithProviders(<AdminTaxonomyPage />);
    await chooseRowAction("Turn off");
    expect(await screen.findByRole("alert")).toHaveTextContent("Not changed");
    expect(m.update).toHaveBeenCalledWith("f1", { is_active: false });
    press("Dismiss");
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
    m.list.mockResolvedValue({ items: [field({ is_active: false })] });
    await chooseRowAction("Turn off");
    expect(await screen.findByText("Off")).toBeInTheDocument();
    await chooseRowAction("Turn on");
    await waitFor(() =>
      expect(m.update).toHaveBeenLastCalledWith("f1", { is_active: true }),
    );
  });

  it("deletes only after the internal name is typed", async () => {
    m.remove.mockRejectedValueOnce(apiError(500, "Not deleted"));
    renderWithProviders(<AdminTaxonomyPage />);
    await chooseRowAction("Delete");
    const dialog = within(screen.getByRole("dialog"));
    expect(dialog.getByText(/removed from every document/)).toBeInTheDocument();
    const confirm = dialog.getByRole("button", { name: "Delete" });
    expect(confirm).toBeDisabled();
    fireEvent.change(dialog.getByRole("textbox"), {
      target: { value: "department" },
    });
    fireEvent.click(confirm);
    expect(await dialog.findByRole("alert")).toHaveTextContent("Not deleted");
    fireEvent.click(confirm);
    await closed();
    expect(m.remove).toHaveBeenLastCalledWith("f1");
    await chooseRowAction("Delete");
    press("Cancel");
    await closed();
  });
});

describe("form", () => {
  it("makes the internal name from the label", async () => {
    m.create.mockRejectedValueOnce(apiError(409, "Name is taken"));
    renderWithProviders(<AdminTaxonomyPage />);
    press("Add field");
    const save = screen.getByRole("button", { name: "Save" });
    expect(save).toBeDisabled();
    type(/^Name/, " Contract type! ");
    expect(screen.getByLabelText(/^Internal name/)).toHaveValue(
      "contract_type",
    );
    type(/^Kind/, "multi_select");
    expect(save).toBeDisabled();
    type(/^Choices/, "A, , B");
    check("Required");
    check("Can be filtered");
    type(/^Description/, " x ");
    type(/^Position/, "2.5");
    expect(save).toBeDisabled();
    type(/^Position/, "2");
    fireEvent.click(save);
    expect(await screen.findByRole("alert")).toHaveTextContent("Name is taken");
    fireEvent.click(save);
    await closed();
    expect(m.create).toHaveBeenLastCalledWith({
      name: "contract_type",
      display_name: "Contract type!",
      field_type: "multi_select",
      allowed_values: ["A", "B"],
      is_required: true,
      is_filterable: false,
      description: "x",
      sort_order: 2,
    });
  });

  it("asks for an internal name when the label gives none", async () => {
    renderWithProviders(<AdminTaxonomyPage />);
    press("Add field");
    type(/^Name/, "قسم");
    expect(screen.getByText(/small letters a to z/)).toBeInTheDocument();
    type(/^Internal name/, "dept");
    press("Save");
    await closed();
    expect(m.create).toHaveBeenCalledWith(
      expect.objectContaining({
        name: "dept",
        allowed_values: null,
        description: null,
      }),
    );
  });

  it("edits a field but not its name or kind", async () => {
    renderWithProviders(<AdminTaxonomyPage />);
    await chooseRowAction("Edit");
    expect(screen.getByLabelText(/^Internal name/)).toBeDisabled();
    expect(screen.getByLabelText(/^Kind/)).toBeDisabled();
    expect(screen.getByLabelText(/^Choices/)).toHaveValue("Sales, Support");
    type(/^Name/, "Team");
    press("Save");
    await closed();
    expect(m.update).toHaveBeenCalledWith("f1", {
      display_name: "Team",
      allowed_values: ["Sales", "Support"],
      is_required: true,
      is_filterable: false,
      description: "Who owns it",
      sort_order: 3,
    });
  });

  it("sends no choices for a field without a list", async () => {
    m.list.mockResolvedValue({
      items: [
        field({ field_type: "date", allowed_values: null, description: null }),
      ],
    });
    renderWithProviders(<AdminTaxonomyPage />);
    fireEvent.click(await screen.findByText("Department"));
    expect(screen.queryByLabelText(/^Choices/)).toBeNull();
    press("Save");
    await closed();
    expect(m.update.mock.calls[0][1].allowed_values).toBeUndefined();
  });
});
