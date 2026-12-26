import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClientProvider } from "@tanstack/react-query";
import { renderToString } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";

import CollectionScopeLabels from "@/components/protect/CollectionScopeLabels";
import MonitoringNotice from "@/components/protect/MonitoringNotice";
import { ProtectSettingsPage } from "@/components/protect/ProtectSettingsPage";
import { ProtectShell } from "@/components/protect/ProtectShell";
import {
  answer,
  apiError,
  findDialog,
  granted,
  renderProtect,
  sent,
  setUpProtectBackend,
} from "@/test/protect";
import { protectKeys } from "@/lib/api/protect-keys";
import { createTestQueryClient } from "@/test/render";

const location = vi.hoisted(() => ({ path: "/protect" }));
vi.mock("next/navigation", () => ({ usePathname: () => location.path }));
vi.mock("@/lib/api/request", async (original) => ({
  ...(await original<object>()),
  apiRequest: (await import("@/test/protect")).serve,
}));
vi.mock("@/lib/use-permissions", async () => {
  const { granted: names } = await import("@/test/protect");
  return {
    useEffectivePermissions: () => ({
      hasPermission: (name: string) => names.has(name),
    }),
  };
});

setUpProtectBackend();

const SETTINGS = {
  monitoring_enabled: true,
  event_retention_days: 90,
  issue_retention_days: 365,
  event_retention_is_default: true,
  issue_retention_is_default: true,
  show_monitoring_notice: true,
};
const label = (id: string, extra: object = {}) => ({
  id,
  scope_type: "customer",
  scope_value: `value-${id}`,
  display_name: `Label ${id}`,
  is_active: true,
  ...extra,
});
const detail = (id: string, extra: object = {}) => ({
  ...label(id),
  collection_count: 2,
  external_source_ids: ["s1"],
  metadata_rules: [],
  ...extra,
});
const LABELS = "GET /data-scopes";
const labels = (items: object[]) => ({ items, next_cursor: null });
const FIELDS = {
  items: [{ field_id: "f1", display_name: "Client" }],
};

describe("ProtectShell", () => {
  it("marks the current page and its sub-pages", () => {
    location.path = "/protect/issues/abc";
    const { unmount } = renderProtect(<ProtectShell>content</ProtectShell>);
    expect(screen.getByText("content")).toBeInTheDocument();
    expect(screen.getByRole("link", { current: "page" })).toHaveTextContent(
      "Issues",
    );
    unmount();
    location.path = "/protect";
    renderProtect(<ProtectShell>content</ProtectShell>);
    expect(screen.getByRole("link", { current: "page" })).toHaveTextContent(
      "Agent insights",
    );
  });

  it("shows nothing of the area without the permission", () => {
    granted.clear();
    renderProtect(<ProtectShell>content</ProtectShell>);
    expect(screen.queryByText("content")).not.toBeInTheDocument();
    expect(screen.getByText("No access to AI Protect")).toBeInTheDocument();
  });
});

describe("settings", () => {
  it("saves the periods; an empty field means the default", async () => {
    answer("GET /ai-security/settings", {
      ...SETTINGS,
      issue_retention_is_default: false,
      issue_retention_days: 400,
    });
    answer(LABELS, labels([]));
    answer("PUT /ai-security/settings", SETTINGS);
    const user = userEvent.setup();
    renderProtect(<ProtectSettingsPage />);
    const events = await screen.findByLabelText("Days to keep activity");
    const issues = screen.getByLabelText("Days to keep issues");
    expect(events).toHaveValue("");
    expect(events).toHaveAccessibleDescription(
      "Default of this installation: 90",
    );
    expect(issues).toHaveValue("400");
    expect(screen.getByText("AI activity monitoring is on.")).toBeVisible();

    await user.type(events, "3");
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(
      await screen.findByText("Enter a whole number within the limits"),
    ).toBeInTheDocument();
    await user.type(events, "0");
    await user.clear(issues);
    await user.click(screen.getByLabelText(/Tell members/));
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Saved")).toBeInTheDocument();
    expect(sent("PUT /ai-security/settings")[0].json).toEqual({
      event_retention_days: 30,
      issue_retention_days: null,
      show_monitoring_notice: false,
    });
  });

  it("is read-only for a reader, and reports a failed save", async () => {
    answer("GET /ai-security/settings", {
      ...SETTINGS,
      monitoring_enabled: false,
      event_retention_is_default: false,
    });
    answer(LABELS, labels([label("a", { is_active: false })]));
    granted.delete("ai_security:manage");
    const { unmount } = renderProtect(<ProtectSettingsPage />);
    expect(await screen.findByLabelText("Days to keep issues")).toBeDisabled();
    expect(await screen.findByText("Label a")).toBeInTheDocument();
    expect(screen.getByText("AI activity monitoring is off.")).toBeVisible();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
    unmount();

    granted.add("ai_security:manage");
    answer("PUT /ai-security/settings", apiError(0));
    renderProtect(<ProtectSettingsPage />);
    await userEvent.click(await screen.findByRole("button", { name: "Save" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("No connection");
  });
});

describe("scope labels", () => {
  const page = async () => {
    answer("GET /ai-security/settings", SETTINGS);
    renderProtect(<ProtectSettingsPage />);
    await screen.findByLabelText("Days to keep issues");
  };

  it("creates a label with a metadata rule", async () => {
    answer(LABELS, labels([]));
    answer("GET /admin/metadata/fields", FIELDS);
    answer("POST /data-scopes", detail("n"));
    const user = userEvent.setup();
    await page();
    expect(await screen.findByText("No scope labels yet")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "New label" }));
    const dialog = await findDialog();
    const field = (name: string) => within(dialog).getByLabelText(name);
    const add = within(dialog).getByRole("button", { name: "Add rule" });
    await waitFor(() => expect(add).toBeEnabled());
    await user.click(add);
    await user.clear(field("Type"));
    await user.type(field("Type"), "Big Customer");
    await user.click(within(dialog).getByRole("button", { name: "Save" }));
    expect(await within(dialog).findAllByText("Required")).toHaveLength(3);
    expect(within(dialog).getByText("Choose at least one")).toBeInTheDocument();
    expect(
      within(dialog).getByText(/Use lower case letters/),
    ).toBeInTheDocument();

    await user.clear(field("Type"));
    await user.type(field("Type"), "customer");
    await user.type(field("Name shown to people"), "Acme");
    await user.type(field("Identifier"), "acme");
    await user.selectOptions(field("Field"), "f1");
    await user.type(field("Value"), "ACME Inc");
    await user.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument(),
    );
    expect(sent("POST /data-scopes")[0].json).toEqual({
      scope_type: "customer",
      scope_value: "acme",
      display_name: "Acme",
      metadata_rules: [{ field_id: "f1", match_value: "ACME Inc" }],
    });
  });

  it("changes a label, also without access to the metadata fields", async () => {
    answer(LABELS, labels([label("a")]));
    answer("GET /admin/metadata/fields", apiError(403));
    answer(
      "GET /data-scopes/a",
      detail("a", {
        metadata_rules: [
          { field_id: "f9", match_value: "one" },
          { field_id: "f9", match_value: "two" },
        ],
      }),
    );
    answer("PUT /data-scopes/a", detail("a"));
    const user = userEvent.setup();
    await page();
    await user.click(
      await screen.findByRole("button", { name: "Edit Label a" }),
    );
    const dialog = await findDialog();
    expect(
      await within(dialog).findByText("Collections: 2, connector sources: 1"),
    ).toBeInTheDocument();
    expect(within(dialog).getByLabelText("Identifier")).toBeDisabled();
    expect(
      await within(dialog).findByText(/cannot see the metadata fields/),
    ).toBeInTheDocument();
    await user.click(
      within(dialog).getAllByRole("button", { name: "Remove" })[0],
    );
    await user.click(within(dialog).getByLabelText("Label is in use"));
    await user.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(sent("PUT /data-scopes/a")[0]?.json).toEqual({
        display_name: "Label a",
        is_active: false,
        metadata_rules: [{ field_id: "f9", match_value: "two" }],
      }),
    );
    await waitFor(() =>
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument(),
    );
  });

  it("keeps the dialog open when the value is already in use", async () => {
    answer(LABELS, labels([label("a")]));
    answer("GET /admin/metadata/fields", FIELDS);
    answer(
      "GET /data-scopes/a",
      detail("a", { metadata_rules: [{ field_id: "f1", match_value: "x" }] }),
    );
    answer("PUT /data-scopes/a", apiError(409, "data_scope_exists"));
    const user = userEvent.setup();
    await page();
    await user.click(
      await screen.findByRole("button", { name: "Edit Label a" }),
    );
    const dialog = await findDialog();
    await within(dialog).findByRole("option", { name: "Client" });
    await user.click(within(dialog).getByRole("button", { name: "Save" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      "already in use",
    );
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
});

describe("labels of a collection", () => {
  const ROUTE = "/collections/c1/scope-labels";
  const view = (canManage = true) =>
    renderProtect(
      <CollectionScopeLabels collectionId="c1" canManage={canManage} />,
    );

  it("chooses labels, also one that is not on the first page", async () => {
    answer(`GET ${ROUTE}`, {
      collection_id: "c1",
      labels: [label("far", { is_active: false })],
    });
    answer(
      LABELS,
      labels([label("a"), label("far"), label("old", { is_active: false })]),
    );
    answer(`PUT ${ROUTE}`, { collection_id: "c1", labels: [label("a")] });
    const user = userEvent.setup();
    view();
    expect(await screen.findByText("Label far")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Edit" }));
    const far = await screen.findByLabelText("Label far (customer)");
    expect(far).toBeChecked();
    expect(screen.getAllByRole("checkbox")).toHaveLength(2);
    await user.click(far);
    await user.click(screen.getByLabelText("Label a (customer)"));
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Label a")).toBeInTheDocument();
    expect(sent(`PUT ${ROUTE}`)[0].json).toEqual({ label_ids: ["a"] });
  });

  it("handles no labels, a refusal, and a reader", async () => {
    answer(`GET ${ROUTE}`, { collection_id: "c1", labels: [] });
    answer(LABELS, labels([]));
    answer(`PUT ${ROUTE}`, apiError(422, "too_many_labels"));
    const user = userEvent.setup();
    const { unmount } = view();
    expect(await screen.findByText("No label")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Edit" }));
    expect(await screen.findByText("No scope labels yet")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("limit");
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(await screen.findByText("No label")).toBeInTheDocument();
    unmount();
    view(false);
    expect(await screen.findByText("No label")).toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });
});

describe("MonitoringNotice", () => {
  const NOTICE = "GET /ai-security/notice";
  afterEach(() => window.localStorage.clear());
  const view = (organizationId = "org-1") =>
    renderProtect(<MonitoringNotice organizationId={organizationId} />);

  it("stays closed until the organization or the period changes", async () => {
    answer(NOTICE, { show: true, event_retention_days: 90 });
    const { unmount } = view();
    expect(await screen.findByText(/activity is kept: 90/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Got it" }));
    expect(screen.queryByTestId("monitoring-notice")).not.toBeInTheDocument();
    unmount();

    const again = view();
    await waitFor(() => expect(sent(NOTICE)).toHaveLength(2));
    expect(screen.queryByTestId("monitoring-notice")).not.toBeInTheDocument();
    again.unmount();
    view("org-2");
    expect(await screen.findByTestId("monitoring-notice")).toBeInTheDocument();
  });

  it("is not part of the HTML from the server", () => {
    const client = createTestQueryClient();
    client.setQueryData(protectKeys.notice, {
      show: false,
      event_retention_days: null,
    });
    expect(
      renderToString(
        <QueryClientProvider client={client}>
          <MonitoringNotice organizationId="org-1" />
        </QueryClientProvider>,
      ),
    ).toBe("");
  });

  it("shows nothing when the organization does not want it", async () => {
    answer(NOTICE, { show: false, event_retention_days: null });
    view();
    await waitFor(() => expect(sent(NOTICE)).toHaveLength(1));
    expect(screen.queryByTestId("monitoring-notice")).not.toBeInTheDocument();
  });

  it("works without storage", async () => {
    answer(NOTICE, { show: true, event_retention_days: null });
    const spies = (["getItem", "setItem"] as const).map((method) =>
      vi.spyOn(Storage.prototype, method).mockImplementation(() => {
        throw new Error("blocked");
      }),
    );
    view();
    await userEvent.click(
      await screen.findByRole("button", { name: "Got it" }),
    );
    expect(screen.getByTestId("monitoring-notice")).toBeInTheDocument();
    expect(screen.queryByText(/activity is kept/)).not.toBeInTheDocument();
    spies.forEach((spy) => spy.mockRestore());
  });
});
