import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminAccessDebuggerPage } from "@/components/admin/AdminAccessDebuggerPage";
import { apiError } from "@/test/api-error";
import { setAddress } from "@/test/live-navigation";
import { renderWithProviders } from "@/test/render";

const m = vi.hoisted(() => ({
  allowed: true,
  search: vi.fn(),
  collections: vi.fn(),
  simulate: vi.fn(),
}));
vi.mock("next/navigation", () => import("@/test/live-navigation"));
vi.mock("@/lib/use-permissions", () => ({
  usePermissions: () => ({ hasPermission: () => m.allowed }),
}));
vi.mock("@/lib/api/collections", () => ({
  listCollections: (options: unknown) => m.collections(options),
}));
vi.mock("@/lib/api/access-debugger", () => ({
  searchOrgUsers: (params: unknown) => m.search(params),
  simulateAccess: (request: unknown) => m.simulate(request),
}));

const ada = {
  user_id: "u1",
  display_name: "Ada",
  email: "ada@example.com",
  role: "member",
};
const bob = {
  user_id: "u2",
  display_name: null,
  email: "bob@example.com",
  role: "viewer",
};
const result = (over: Record<string, unknown> = {}) => ({
  extended_status: "denied",
  matched_rule: "explicit_deny",
  deny_reason: "explicit_deny_matched",
  subject_display_name: "Ada",
  subject_email: "ada@example.com",
  subject_role: "member",
  resource_type: "document",
  resource_id: "doc-1",
  action: "view",
  reason_chain: [
    { layer: "role", outcome: "pass", detail: "member" },
    { layer: "document_acl", outcome: "deny", detail: null },
    { layer: "moon_phase", outcome: "allow", detail: null },
  ],
  remediation: ["Remove the block rule"],
  troubleshooting_links: [
    { label: "x", href: "/admin/audit-logs" },
    { label: "x", href: "/admin/permissions" },
    { label: "Open document", href: "/documents/doc-1" },
  ],
  effective_permissions: ["documents:view"],
  trace: [
    { rule: "membership", outcome: "pass", detail: "active" },
    { rule: "explicit_deny", outcome: "deny", detail: null },
  ],
  request_id: "req-7",
  ...over,
});

const picker = () => screen.getByRole("combobox", { name: /^Person/ });
const which = () => screen.getByRole("combobox", { name: /^Which one/ });
const check = () => screen.getByRole("button", { name: "Check access" });
async function pickAda() {
  fireEvent.focus(picker());
  fireEvent.mouseDown(await screen.findByRole("option", { name: /Ada/ }));
}

beforeEach(() => {
  vi.clearAllMocks();
  m.allowed = true;
  m.search.mockResolvedValue({ items: [ada, bob], total: 2 });
  m.simulate.mockResolvedValue(result());
  setAddress("/admin/people/access");
});

it("asks for security_center:view", () => {
  m.allowed = false;
  renderWithProviders(<AdminAccessDebuggerPage />);
  expect(screen.getByText(/security_center:view/)).toBeInTheDocument();
});

it("says that checks are written to the audit log and show no content", () => {
  renderWithProviders(<AdminAccessDebuggerPage />);
  expect(screen.getByText(/No content is shown/)).toHaveTextContent(
    /audit log/,
  );
  expect(screen.getByTestId("empty-state")).toBeInTheDocument();
  expect(check()).toBeDisabled();
});

describe("person picker", () => {
  it("searches, picks with the mouse and clears", async () => {
    renderWithProviders(<AdminAccessDebuggerPage />);
    expect(m.search).not.toHaveBeenCalled();
    fireEvent.change(picker(), { target: { value: "ad" } });
    expect(screen.getByRole("status")).toHaveTextContent("Searching");
    await waitFor(() =>
      expect(m.search).toHaveBeenCalledWith({ q: "ad", limit: 10 }),
    );
    await pickAda();
    expect(picker()).toHaveValue("Ada");
    expect(screen.getByText("ada@example.com")).toBeInTheDocument();
    expect(screen.queryByRole("option", { name: /Ada/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Clear selection" }));
    expect(picker()).toHaveValue("");
    expect(check()).toBeDisabled();
  });

  it("works with the keyboard", async () => {
    renderWithProviders(<AdminAccessDebuggerPage />);
    fireEvent.focus(picker());
    await screen.findByRole("option", { name: /bob/ });
    // Nothing is marked yet, so Enter does not pick a person.
    fireEvent.keyDown(picker(), { key: "Enter" });
    expect(picker()).toHaveValue("");
    fireEvent.keyDown(picker(), { key: "ArrowDown" });
    expect(screen.getByRole("option", { name: /Ada/ })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    fireEvent.keyDown(picker(), { key: "ArrowUp" });
    expect(picker()).toHaveAttribute(
      "aria-activedescendant",
      screen.getByRole("option", { name: /bob/ }).id,
    );
    fireEvent.keyDown(picker(), { key: "a" });
    fireEvent.keyDown(picker(), { key: "Enter" });
    expect(picker()).toHaveValue("bob@example.com");
  });

  it("closes on Escape and on blur, and says when nobody matches", async () => {
    m.search.mockResolvedValue({ items: [], total: 0 });
    renderWithProviders(<AdminAccessDebuggerPage />);
    fireEvent.focus(picker());
    expect(await screen.findByText("Nothing found")).toBeInTheDocument();
    fireEvent.keyDown(picker(), { key: "ArrowDown" });
    fireEvent.keyDown(picker(), { key: "Escape" });
    expect(picker()).toHaveAttribute("aria-expanded", "false");
    fireEvent.focus(picker());
    fireEvent.blur(picker());
    expect(picker()).toHaveAttribute("aria-expanded", "false");
  });
});

describe("result", () => {
  it("sends the chosen values and answers with reasons and next steps", async () => {
    renderWithProviders(<AdminAccessDebuggerPage />);
    await pickAda();
    fireEvent.change(screen.getByLabelText("Action"), {
      target: { value: "export" },
    });
    fireEvent.change(screen.getByLabelText("Item"), {
      target: { value: "collection" },
    });
    m.collections.mockResolvedValue({
      items: [{ collection_id: "col-1", name: "Contracts" }],
    });
    fireEvent.focus(which());
    fireEvent.mouseDown(
      await screen.findByRole("option", { name: "Contracts" }),
    );
    expect(which()).toHaveValue("Contracts");
    fireEvent.click(check());
    const panel = within(await screen.findByTestId("result-panel"));
    expect(m.simulate).toHaveBeenCalledWith({
      subject_user_id: "u1",
      resource_type: "collection",
      action: "export",
      resource_id: "col-1",
    });
    expect(
      panel.getByRole("heading", { name: "No access" }),
    ).toBeInTheDocument();
    expect(panel.getByText("Remove the block rule")).toBeInTheDocument();
    expect(panel.getByText("Resource ACL")).toBeInTheDocument();
    expect(panel.getByText("moon_phase")).toBeInTheDocument();
    expect(panel.getByText(/explicit_deny_matched/)).toBeInTheDocument();
    expect(panel.getByText(/req-7/)).toBeInTheDocument();
    expect(panel.getByText("documents:view")).toBeInTheDocument();
    expect(panel.getByText("(active)")).toBeInTheDocument();
    const href = (name: string) =>
      panel.getByRole("link", { name }).getAttribute("href");
    expect(href("Open the audit log")).toBe("/admin/security/audit-log");
    expect(href("Open access rules")).toBe("/admin/people/roles?tab=access");
    expect(href("Open document")).toBe("/documents/doc-1");
  });

  it("takes an ID for kinds without a list, and none by default", async () => {
    renderWithProviders(<AdminAccessDebuggerPage />);
    await pickAda();
    fireEvent.change(screen.getByLabelText("Item"), {
      target: { value: "api_key" },
    });
    const id = screen.getByLabelText(/^Item ID/);
    fireEvent.change(id, { target: { value: " key-1 " } });
    fireEvent.click(check());
    await waitFor(() =>
      expect(m.simulate).toHaveBeenLastCalledWith(
        expect.objectContaining({ resource_id: "key-1" }),
      ),
    );
    fireEvent.change(id, { target: { value: "" } });
    fireEvent.click(check());
    await waitFor(() =>
      expect(m.simulate).toHaveBeenLastCalledWith(
        expect.objectContaining({ resource_id: null }),
      ),
    );
  });

  it("stays short when there is nothing to explain", async () => {
    m.simulate.mockResolvedValue(
      result({
        extended_status: "allowed",
        deny_reason: null,
        subject_display_name: null,
        resource_id: null,
        reason_chain: [],
        remediation: [],
        troubleshooting_links: [],
        effective_permissions: [],
        trace: [],
      }),
    );
    renderWithProviders(<AdminAccessDebuggerPage />);
    await pickAda();
    fireEvent.click(check());
    const panel = within(await screen.findByTestId("result-panel"));
    expect(
      panel.getByRole("heading", { name: "Has access" }),
    ).toBeInTheDocument();
    expect(m.simulate).toHaveBeenCalledWith(
      expect.objectContaining({ resource_id: null }),
    );
    expect(panel.queryByRole("link")).toBeNull();
    expect(panel.queryByRole("list")).toBeNull();
  });

  it("does not call an unknown status access", async () => {
    m.simulate.mockResolvedValue(result({ extended_status: "new_status" }));
    renderWithProviders(<AdminAccessDebuggerPage />);
    await pickAda();
    fireEvent.click(check());
    expect(await screen.findByText("Could not be decided")).toBeInTheDocument();
  });

  it("replaces an old answer with the error of a failed check", async () => {
    m.simulate
      .mockResolvedValueOnce(result())
      .mockRejectedValueOnce(apiError(500, "Checker is down"));
    renderWithProviders(<AdminAccessDebuggerPage />);
    await pickAda();
    fireEvent.click(check());
    await screen.findByTestId("result-panel");
    fireEvent.click(check());
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Checker is down",
    );
    expect(screen.queryByTestId("result-panel")).toBeNull();
  });

  it("does nothing when the form is sent without a person", () => {
    renderWithProviders(<AdminAccessDebuggerPage />);
    fireEvent.submit(check().closest("form")!);
    expect(m.simulate).not.toHaveBeenCalled();
  });
});

describe("link from the access report", () => {
  it("fills the form and finds the person", async () => {
    m.search.mockResolvedValue({ items: [bob, ada], total: 2 });
    setAddress(
      "/admin/people/access?user=u1&resource_type=collection&resource=c9&action=manage",
    );
    renderWithProviders(<AdminAccessDebuggerPage />);
    await waitFor(() => expect(picker()).toHaveValue("Ada"));
    expect(m.search).toHaveBeenCalledWith({ q: "u1", limit: 1 });
    expect(screen.getByLabelText("Item")).toHaveValue("collection");
    expect(screen.getByLabelText("Action")).toHaveValue("manage");
    expect(which()).toHaveValue("c9");
  });

  it("takes the first match, and stays empty without one or on an error", async () => {
    setAddress("/admin/people/access?user=other");
    m.search.mockResolvedValue({ items: [bob], total: 1 });
    const first = renderWithProviders(<AdminAccessDebuggerPage />);
    await waitFor(() => expect(picker()).toHaveValue("bob@example.com"));
    first.unmount();

    m.search.mockResolvedValue({ items: [], total: 0 });
    const second = renderWithProviders(<AdminAccessDebuggerPage />);
    await waitFor(() => expect(m.search).toHaveBeenCalledTimes(2));
    expect(picker()).toHaveValue("");
    second.unmount();

    m.search.mockRejectedValue(apiError(500));
    const third = renderWithProviders(<AdminAccessDebuggerPage />);
    third.unmount();
    await waitFor(() => expect(m.search).toHaveBeenCalledTimes(3));
  });

  it("ignores an answer that arrives after leaving", async () => {
    let finish: (value: unknown) => void = () => undefined;
    m.search.mockReturnValue(new Promise((resolve) => (finish = resolve)));
    setAddress("/admin/people/access?user=u1");
    const view = renderWithProviders(<AdminAccessDebuggerPage />);
    view.unmount();
    finish({ items: [ada], total: 1 });
    await Promise.resolve();
    expect(screen.queryByRole("combobox")).toBeNull();
  });
});
