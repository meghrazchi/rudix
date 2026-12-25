import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminApiKeysPage } from "@/components/admin/AdminApiKeysPage";
import { StepUpCancelledError } from "@/lib/auth/step-up";
import { apiError } from "@/test/api-error";
import { renderWithProviders } from "@/test/render";
import { chooseRowAction } from "@/test/row-menu";

const m = vi.hoisted(() => ({
  permissions: new Set<string>(),
  list: vi.fn(),
  create: vi.fn(),
  update: vi.fn(),
  revoke: vi.fn(),
  rotate: vi.fn(),
}));
vi.mock("@/lib/use-permissions", () => ({
  usePermissions: () => ({
    hasPermission: (name: string) => m.permissions.has(name),
  }),
}));
vi.mock("@/lib/api/api-keys", async (original) => ({
  VALID_SCOPES: [
    ...(await original<typeof import("@/lib/api/api-keys")>()).VALID_SCOPES,
    "planets:visit",
  ],
  listApiKeys: () => m.list(),
  createApiKey: (request: unknown) => m.create(request),
  updateApiKey: (...args: unknown[]) => m.update(...args),
  revokeApiKey: (id: string) => m.revoke(id),
  rotateApiKey: (id: string) => m.rotate(id),
}));

const key = (over: Record<string, unknown> = {}) => ({
  id: "k1",
  name: "CI key",
  description: "Used by CI",
  key_prefix: "rudix_ab",
  scopes: ["documents:read", "x:y"],
  status: "active",
  last_used_at: "2026-06-01T00:00:00Z",
  expires_at: null,
  ...over,
});
const press = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }));
const type = (label: RegExp, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
const closed = () =>
  waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());

beforeEach(() => {
  vi.resetAllMocks();
  m.permissions = new Set([
    "api_keys:list",
    "api_keys:create",
    "api_keys:revoke",
  ]);
  m.list.mockResolvedValue({ items: [key()] });
});

describe("key list", () => {
  it("needs api_keys:list", () => {
    m.permissions = new Set();
    renderWithProviders(<AdminApiKeysPage />);
    expect(screen.getByText(/api_keys:list permission/)).toBeInTheDocument();
    expect(m.list).not.toHaveBeenCalled();
  });

  it("says when the server denies, with the request ID", async () => {
    m.list.mockRejectedValue(apiError(403, "No", "req-7"));
    renderWithProviders(<AdminApiKeysPage />);
    expect(await screen.findByText("req-7")).toBeInTheDocument();
  });

  it("shows an error with retry, then the empty list", async () => {
    m.list.mockRejectedValueOnce(apiError(500, "Keys are down"));
    m.list.mockResolvedValueOnce({});
    renderWithProviders(<AdminApiKeysPage />);
    expect(await screen.findByText("Keys are down")).toBeInTheDocument();
    press("Retry");
    expect(await screen.findByText("No API keys")).toBeInTheDocument();
  });

  it("shows active keys; revoked ones on request and without actions", async () => {
    m.list.mockResolvedValue({
      items: [
        key(),
        key({
          id: "k2",
          name: "Old",
          description: null,
          status: "revoked",
          scopes: [],
          last_used_at: null,
          expires_at: "2027-01-02T00:00:00Z",
        }),
      ],
    });
    renderWithProviders(<AdminApiKeysPage />);
    const row = within((await screen.findByText("CI key")).closest("tr")!);
    expect(row.getByText("Used by CI")).toBeInTheDocument();
    expect(row.getByText("rudix_ab…")).toBeInTheDocument();
    expect(row.getByText("Read documents, x:y")).toBeInTheDocument();
    expect(row.getByText("Active")).toBeInTheDocument();
    expect(screen.queryByText("Old")).toBeNull();

    type(/^Status/, "");
    const old = within(screen.getByText("Old").closest("tr")!);
    for (const text of ["Nothing", "Never used", "Revoked"]) {
      expect(old.getByText(text)).toBeInTheDocument();
    }
    expect(old.getByText(/Expires/)).toBeInTheDocument();
    expect(old.queryByRole("button")).toBeNull();
    press("Name");
    press("Last used");
    expect(screen.getAllByRole("row")).toHaveLength(3);
  });

  it("offers nothing to change without create and revoke", async () => {
    m.permissions = new Set(["api_keys:list", "api_keys:create"]);
    renderWithProviders(<AdminApiKeysPage />);
    await screen.findByText("CI key");
    expect(screen.queryByRole("button", { name: "Create key" })).toBeNull();
    expect(screen.queryByRole("button", { name: /^Actions for/ })).toBeNull();
  });
});

describe("creating and editing", () => {
  it("creates a key and shows the secret once", async () => {
    m.create
      .mockRejectedValueOnce(new StepUpCancelledError())
      .mockRejectedValueOnce(apiError(409, "Name is taken"))
      .mockResolvedValue({ ...key(), raw_key: "rudix_secret" });
    renderWithProviders(<AdminApiKeysPage />);
    press("Create key");
    const drawer = within(screen.getByRole("dialog"));
    const submit = drawer.getByRole("button", { name: "Create key" });
    expect(submit).toBeDisabled();
    type(/^Name/, " New ");
    type(/^Description/, " d ");
    const read = drawer.getByRole("checkbox", { name: "Read documents" });
    fireEvent.click(read);
    fireEvent.click(read);
    fireEvent.click(drawer.getByRole("checkbox", { name: "Ask questions" }));
    expect(
      drawer.getByRole("checkbox", { name: "planets:visit" }),
    ).toBeInTheDocument();
    fireEvent.click(submit);
    await waitFor(() => expect(m.create).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(submit).toBeEnabled());
    // Cancelling the sign-in check is not an error.
    expect(drawer.queryByRole("alert")).toBeNull();
    fireEvent.click(submit);
    expect(await drawer.findByRole("alert")).toHaveTextContent("Name is taken");
    fireEvent.click(submit);
    expect(await screen.findByText("rudix_secret")).toBeInTheDocument();
    expect(m.create).toHaveBeenLastCalledWith({
      name: "New",
      description: "d",
      scopes: ["chat:write"],
    });
    expect(screen.getByText(/shown only once/)).toBeInTheDocument();
    press("I have saved it");
    expect(screen.queryByText("rudix_secret")).toBeNull();
  });

  it("edits name and description, not the permissions", async () => {
    renderWithProviders(<AdminApiKeysPage />);
    await chooseRowAction("Edit", "CI key");
    expect(screen.queryByRole("checkbox")).toBeNull();
    type(/^Description/, " ");
    press("Save changes");
    await closed();
    expect(m.update).toHaveBeenCalledWith("k1", {
      name: "CI key",
      description: null,
    });
    expect(m.list).toHaveBeenCalledTimes(2);
  });

  it("closes the form without saving", async () => {
    m.list.mockResolvedValue({ items: [key({ description: null })] });
    renderWithProviders(<AdminApiKeysPage />);
    await chooseRowAction("Edit");
    press("Cancel");
    await closed();
    expect(m.update).not.toHaveBeenCalled();
  });
});

describe("replacing and revoking", () => {
  it("replaces a key only after a warning and shows the new one", async () => {
    m.rotate
      .mockRejectedValueOnce(new StepUpCancelledError())
      .mockResolvedValue({ ...key(), raw_key: "rudix_new" });
    renderWithProviders(<AdminApiKeysPage />);
    await chooseRowAction("Replace key");
    expect(screen.getByText(/old one stops working/)).toBeInTheDocument();
    expect(m.rotate).not.toHaveBeenCalled();
    press("Replace key");
    await waitFor(() => expect(m.rotate).toHaveBeenCalledTimes(1));
    expect(screen.queryByRole("alert")).toBeNull();
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Replace key" })).toBeEnabled(),
    );
    press("Replace key");
    expect(await screen.findByText("rudix_new")).toBeInTheDocument();
    expect(m.rotate).toHaveBeenLastCalledWith("k1");
    press("I have saved it");
    await closed();
  });

  it("revokes after a question and keeps the dialog on an error", async () => {
    m.revoke.mockRejectedValueOnce(apiError(500, "Not revoked"));
    renderWithProviders(<AdminApiKeysPage />);
    await chooseRowAction("Revoke");
    expect(screen.getByText(/cannot be undone/)).toBeInTheDocument();
    press("Cancel");
    expect(m.revoke).not.toHaveBeenCalled();
    await chooseRowAction("Revoke");
    press("Revoke key");
    expect(await screen.findByRole("alert")).toHaveTextContent("Not revoked");
    press("Revoke key");
    await closed();
    expect(m.revoke).toHaveBeenLastCalledWith("k1");
    expect(m.list).toHaveBeenCalledTimes(2);
  });
});
