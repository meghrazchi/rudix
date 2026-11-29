import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ResourceAccessTab } from "@/components/admin/permissions/ResourceAccessTab";
import { ApiClientError } from "@/lib/api/errors";
import type {
  ResourceAccessEntry,
  ResourceAccessListResponse,
} from "@/lib/api/permissions";
import { renderWithProviders } from "@/test/render";

const api = vi.hoisted(() => ({
  listResourceGrants: vi.fn(),
  createResourceGrant: vi.fn(),
  revokeResourceGrant: vi.fn(),
  listResourceDenies: vi.fn(),
  createResourceDeny: vi.fn(),
  revokeResourceDeny: vi.fn(),
}));

vi.mock("@/lib/api/permissions", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/permissions")>();
  return {
    ...actual,
    listResourceGrants: (params: unknown) => api.listResourceGrants(params),
    createResourceGrant: (req: unknown) => api.createResourceGrant(req),
    revokeResourceGrant: (id: string) => api.revokeResourceGrant(id),
    listResourceDenies: (params: unknown) => api.listResourceDenies(params),
    createResourceDeny: (req: unknown) => api.createResourceDeny(req),
    revokeResourceDeny: (id: string) => api.revokeResourceDeny(id),
  };
});

function entry(
  overrides: Partial<ResourceAccessEntry> = {},
): ResourceAccessEntry {
  return {
    id: "entry-1",
    organization_id: "org-1",
    user_id: null,
    role_name: null,
    principal_type: "team",
    principal_value: "finance",
    resource_type: "collection",
    resource_id: null,
    action: "manage",
    status: "active",
    expires_at: null,
    reason: null,
    created_by_user_id: null,
    created_at: "2026-06-18T00:00:00Z",
    updated_at: "2026-06-18T00:00:00Z",
    kind: "deny",
    ...overrides,
  };
}

function list(items: ResourceAccessEntry[]): ResourceAccessListResponse {
  return { items, total: items.length, page: 1, page_size: 50 };
}

function apiError(userMessage: string): ApiClientError {
  return new ApiClientError({
    status: 409,
    code: "conflict",
    message: userMessage,
    details: null,
    requestId: null,
    userMessage,
    actionMessage: null,
    retryable: false,
  });
}

beforeEach(() => {
  Object.values(api).forEach((fn) => fn.mockReset());
  api.listResourceGrants.mockResolvedValue(list([]));
  api.listResourceDenies.mockResolvedValue(list([]));
});

describe("ResourceAccessTab listing", () => {
  it("re-queries with the chosen filters and drops cleared ones", async () => {
    renderWithProviders(<ResourceAccessTab kind="grant" canManage={false} />);
    await screen.findByText("No grants match the selected filters.");
    expect(api.listResourceGrants).toHaveBeenLastCalledWith({
      resource_type: undefined,
      status: "active",
    });
    const [typeFilter, statusFilter] = screen.getAllByRole("combobox");

    await userEvent.selectOptions(typeFilter!, "document");
    await waitFor(() =>
      expect(api.listResourceGrants).toHaveBeenLastCalledWith({
        resource_type: "document",
        status: "active",
      }),
    );
    await userEvent.selectOptions(statusFilter!, "");
    await waitFor(() =>
      expect(api.listResourceGrants).toHaveBeenLastCalledWith({
        resource_type: "document",
        status: undefined,
      }),
    );
    expect(
      screen.queryByRole("button", { name: "+ Add Grant" }),
    ).not.toBeInTheDocument();
  });

  it("renders blanket, expiring and revoked entries", async () => {
    const expiry = "2027-01-15T12:00:00Z";
    api.listResourceDenies.mockResolvedValue(
      list([
        entry(),
        entry({
          id: "entry-2",
          principal_value: "legal",
          resource_id: "col-9",
          status: "revoked",
          expires_at: expiry,
        }),
      ]),
    );
    renderWithProviders(<ResourceAccessTab kind="deny" canManage />);

    const blanket = (await screen.findByText("finance")).closest("tr")!;
    expect(within(blanket).getByText("all")).toBeInTheDocument();
    expect(within(blanket).getByText("never")).toBeInTheDocument();
    expect(
      within(blanket).getByRole("button", { name: "Revoke" }),
    ).toBeInTheDocument();

    const revoked = screen.getByText("legal").closest("tr")!;
    expect(within(revoked).getByText("Revoked")).toBeInTheDocument();
    expect(
      within(revoked).getByText(new Date(expiry).toLocaleDateString()),
    ).toBeInTheDocument();
    expect(within(revoked).queryByRole("button")).not.toBeInTheDocument();
    expect(screen.getByText("Showing 2 of 2")).toBeInTheDocument();
  });

  it("shows the API message when the list fails", async () => {
    api.listResourceDenies.mockRejectedValue(apiError("Denies unavailable."));
    renderWithProviders(<ResourceAccessTab kind="deny" canManage />);

    expect(await screen.findByText("Denies unavailable.")).toBeInTheDocument();
  });
});

describe("ResourceAccessTab create form", () => {
  async function openAndFill(): Promise<void> {
    await userEvent.click(
      await screen.findByRole("button", { name: "+ Add Grant" }),
    );
    const [, , principalType, resourceType, action] =
      screen.getAllByRole("combobox");
    await userEvent.selectOptions(principalType!, "role");
    await userEvent.type(
      screen.getByPlaceholderText("e.g. user-uuid or team-name"),
      "  auditor ",
    );
    await userEvent.selectOptions(resourceType!, "document");
    await userEvent.type(
      screen.getByPlaceholderText("Leave blank to apply to all"),
      " doc-7 ",
    );
    await userEvent.selectOptions(action!, "export");
    await userEvent.type(
      screen.getByPlaceholderText("Optional audit note"),
      " quarterly audit ",
    );
  }

  it("submits trimmed values and closes the form", async () => {
    api.createResourceGrant.mockResolvedValue(entry({ kind: "grant" }));
    renderWithProviders(<ResourceAccessTab kind="grant" canManage />);
    await openAndFill();
    await userEvent.click(screen.getByRole("button", { name: "Create grant" }));

    await waitFor(() =>
      expect(screen.queryByText("New resource grant")).not.toBeInTheDocument(),
    );
    expect(api.createResourceGrant).toHaveBeenCalledWith({
      principal_type: "role",
      principal_value: "auditor",
      resource_type: "document",
      resource_id: "doc-7",
      action: "export",
      reason: "quarterly audit",
    });
    await waitFor(() =>
      expect(api.listResourceGrants).toHaveBeenCalledTimes(2),
    );
  });

  it("keeps the form open with the error, and cancel resets it", async () => {
    api.createResourceGrant.mockRejectedValue(apiError("Already granted."));
    renderWithProviders(<ResourceAccessTab kind="grant" canManage />);
    await openAndFill();
    await userEvent.click(screen.getByRole("button", { name: "Create grant" }));
    expect(await screen.findByText("Already granted.")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByText("New resource grant")).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "+ Add Grant" }));

    expect(screen.queryByText("Already granted.")).not.toBeInTheDocument();
    expect(
      screen.getByPlaceholderText("e.g. user-uuid or team-name"),
    ).toHaveValue("");
    const [, , principalType, , action] = screen.getAllByRole("combobox");
    expect(principalType).toHaveValue("user");
    expect(action).toHaveValue("read_only");
  });
});

describe("ResourceAccessTab revoke", () => {
  it("revokes a deny entry and closes the dialog", async () => {
    api.listResourceDenies.mockResolvedValue(list([entry()]));
    let resolve: () => void = () => undefined;
    api.revokeResourceDeny.mockReturnValue(
      new Promise<void>((done) => {
        resolve = done;
      }),
    );
    renderWithProviders(<ResourceAccessTab kind="deny" canManage />);
    await userEvent.click(
      await screen.findByRole("button", { name: "Revoke" }),
    );
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByText("Revoke deny?")).toBeInTheDocument();
    expect(dialog).toHaveTextContent("Resource: collection (all)");

    await userEvent.click(
      within(dialog).getByRole("button", { name: "Revoke" }),
    );
    expect(
      await within(dialog).findByRole("button", { name: "Revoking…" }),
    ).toBeDisabled();
    expect(
      within(dialog).getByRole("button", { name: "Cancel" }),
    ).toBeDisabled();
    resolve();

    await waitFor(() =>
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument(),
    );
    expect(api.revokeResourceDeny).toHaveBeenCalledWith("entry-1");
    expect(api.revokeResourceGrant).not.toHaveBeenCalled();
  });

  it("shows a failed grant revoke and lets the user back out", async () => {
    api.listResourceGrants.mockResolvedValue(
      list([entry({ kind: "grant", resource_id: "col-3" })]),
    );
    api.revokeResourceGrant.mockRejectedValue(apiError("Last admin grant."));
    renderWithProviders(<ResourceAccessTab kind="grant" canManage />);
    await userEvent.click(
      await screen.findByRole("button", { name: "Revoke" }),
    );
    const dialog = screen.getByRole("dialog");
    expect(dialog).toHaveTextContent("Resource: collection / col-3");
    await userEvent.click(
      within(dialog).getByRole("button", { name: "Revoke" }),
    );

    expect(
      await within(dialog).findByText("Last admin grant."),
    ).toBeInTheDocument();
    expect(api.revokeResourceGrant).toHaveBeenCalledWith("entry-1");
    await userEvent.click(
      within(dialog).getByRole("button", { name: "Cancel" }),
    );
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
});
