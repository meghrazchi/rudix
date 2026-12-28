import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

import { AdminOrgMemoryPage } from "@/components/admin/AdminOrgMemoryPage";
import { apiError } from "@/test/api-error";
import { renderWithProviders } from "@/test/render";
import { chooseRowAction, openRowMenu } from "@/test/row-menu";

const m = vi.hoisted(() => ({
  state: {} as unknown,
  list: vi.fn(),
  archive: vi.fn(),
  remove: vi.fn(),
}));
vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({ state: m.state }),
}));
vi.mock("@/lib/api/org-memory", () => ({
  adminListWorkflows: (params: unknown) => m.list(params),
  adminArchiveWorkflow: (id: string) => m.archive(id),
  adminDeleteWorkflow: (id: string) => m.remove(id),
}));

const workflow = (over: Record<string, unknown> = {}) => ({
  workflow_id: "w1",
  name: "Check a contract",
  description: "Three steps",
  workflow_type: "contract_review",
  status: "active",
  steps: [
    { label: "Find terms", query_template: "List the terms" },
    { label: "Compare", query_template: null },
  ],
  use_count: 4,
  role_scope: ["admin", "security_admin"],
  ...over,
});
const press = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }));
const type = (label: string, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
const closed = () =>
  waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());

beforeEach(() => {
  vi.resetAllMocks();
  m.state = { status: "authenticated", session: { role: "admin" } };
  m.list.mockResolvedValue({ items: [workflow()], total: 1 });
});

it("is for signed-in owners and admins", () => {
  for (const state of [
    { status: "unauthenticated", session: null },
    { status: "authenticated", session: null },
    { status: "authenticated", session: { role: "member" } },
  ]) {
    m.state = state;
    const { unmount } = renderWithProviders(<AdminOrgMemoryPage />);
    expect(screen.getByText("You do not have access")).toBeInTheDocument();
    unmount();
  }
  expect(m.list).not.toHaveBeenCalled();
});

it("shows an error with retry, then the empty list", async () => {
  m.list.mockRejectedValueOnce(apiError(500, "Memory is down"));
  m.list.mockResolvedValueOnce({});
  renderWithProviders(<AdminOrgMemoryPage />);
  await screen.findByText("Memory is down");
  press("Retry");
  expect(await screen.findByText("Nothing saved yet")).toBeInTheDocument();
});

it("lists workflows and shows their steps", async () => {
  m.list.mockResolvedValue({
    items: [
      workflow(),
      workflow({
        workflow_id: "w2",
        name: "Old one",
        description: null,
        status: "archived",
        role_scope: null,
        workflow_type: "custom",
      }),
    ],
    total: 2,
  });
  renderWithProviders(<AdminOrgMemoryPage />);
  const row = within(
    (await screen.findByText("Check a contract")).closest("tr")!,
  );
  for (const text of [
    "Three steps",
    "Contract review",
    "Admin, Security Admin",
    "4",
    "In use",
  ]) {
    expect(row.getByText(text)).toBeInTheDocument();
  }
  const old = within(screen.getByText("Old one").closest("tr")!);
  for (const text of ["Own", "Everyone", "Archived"]) {
    expect(old.getByText(text)).toBeInTheDocument();
  }
  press("Columns");
  fireEvent.click(screen.getByRole("checkbox", { name: "Steps" }));
  expect(row.getByText("2")).toBeInTheDocument();

  fireEvent.click(screen.getByText("Old one"));
  const drawer = within(screen.getByRole("dialog"));
  expect(drawer.getByText("1. Find terms")).toBeInTheDocument();
  expect(drawer.getByText("List the terms")).toBeInTheDocument();
  expect(drawer.getByText("2. Compare")).toBeInTheDocument();
  press("Close");
  await closed();
  await chooseRowAction("Show steps", "Check a contract");
  expect(screen.getByRole("dialog")).toHaveTextContent("Three steps");
});

it("searches and filters on the server from the first page", async () => {
  m.list.mockImplementation(async (params: { offset: number }) => ({
    items: [workflow({ name: `From ${params.offset}` })],
    total: 30,
  }));
  renderWithProviders(<AdminOrgMemoryPage />);
  await screen.findByText("From 0");
  press("Next page");
  await screen.findByText("From 25");
  type("Search workflows", " con ");
  type("Kind", "custom");
  type("Status", "archived");
  await waitFor(() =>
    expect(m.list).toHaveBeenLastCalledWith({
      status: "archived",
      workflow_type: "custom",
      query: "con",
      limit: 25,
      offset: 0,
    }),
  );
});

it("archives a workflow and shows a failure", async () => {
  m.archive.mockRejectedValueOnce(apiError(500, "Not archived"));
  renderWithProviders(<AdminOrgMemoryPage />);
  await chooseRowAction("Archive");
  expect(await screen.findByRole("alert")).toHaveTextContent("Not archived");
  press("Dismiss");
  await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
  m.list.mockResolvedValue({
    items: [workflow({ status: "archived" })],
    total: 1,
  });
  await chooseRowAction("Archive");
  expect(await screen.findByText("Archived")).toBeInTheDocument();
  await openRowMenu();
  expect(screen.queryByRole("button", { name: "Archive" })).toBeNull();
});

it("asks before it deletes", async () => {
  m.remove.mockRejectedValueOnce(apiError(500, "Not deleted"));
  renderWithProviders(<AdminOrgMemoryPage />);
  await chooseRowAction("Delete");
  press("Cancel");
  await closed();
  expect(m.remove).not.toHaveBeenCalled();
  await chooseRowAction("Delete");
  press("Delete");
  expect(await screen.findByRole("alert")).toHaveTextContent("Not deleted");
  press("Delete");
  await closed();
  expect(m.remove).toHaveBeenLastCalledWith("w1");
  await waitFor(() => expect(m.list).toHaveBeenCalledTimes(2));
});
