import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ConnectorConflictPanel } from "@/components/connectors/ConnectorConflictPanel";
import type { SyncConflict } from "@/lib/api/connector-sync";

const mockApi = vi.hoisted(() => ({
  listSyncConflicts: vi.fn(),
  resolveSyncConflict: vi.fn(),
}));

vi.mock("@/lib/api/connector-sync", () => ({
  listSyncConflicts: (...args: unknown[]) => mockApi.listSyncConflicts(...args),
  resolveSyncConflict: (...args: unknown[]) =>
    mockApi.resolveSyncConflict(...args),
}));

function makeConflict(overrides: Partial<SyncConflict> = {}): SyncConflict {
  return {
    id: "conflict-1",
    organization_id: "org-1",
    connection_id: "conn-1",
    external_item_id: "item-1",
    sync_run_id: "run-1",
    provider_item_id: "provider/item",
    conflict_type: "renamed",
    status: "open",
    conflict_detail: {},
    resolved_by_user_id: null,
    resolved_at: null,
    resolution_strategy: null,
    created_at: "2026-11-01T00:00:00Z",
    updated_at: "2026-11-01T00:00:00Z",
    ...overrides,
  };
}

function renderPanel() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <ConnectorConflictPanel connectionId="conn-1" />
    </QueryClientProvider>,
  );
}

const list = (items: SyncConflict[], total = items.length) =>
  mockApi.listSyncConflicts.mockResolvedValue({ items, total });

beforeEach(() => {
  vi.resetAllMocks();
});

describe("ConnectorConflictPanel filters", () => {
  it("shows the load error and retries", async () => {
    mockApi.listSyncConflicts.mockRejectedValue(new Error("nope"));
    renderPanel();
    expect(await screen.findByText("nope")).toBeInTheDocument();
    list([]);
    await userEvent.click(screen.getByRole("button", { name: /retry/i }));
    expect(await screen.findByText("No conflicts")).toBeInTheDocument();
  });

  it("asks for every status without a status filter", async () => {
    list([]);
    renderPanel();
    await screen.findByText("No conflicts");

    await userEvent.selectOptions(screen.getByLabelText("Conflict status"), "");

    await waitFor(() =>
      expect(mockApi.listSyncConflicts).toHaveBeenLastCalledWith(
        "conn-1",
        undefined,
        50,
      ),
    );
  });

  it("refetches on refresh", async () => {
    list([]);
    renderPanel();
    await screen.findByText("No conflicts");

    await userEvent.click(
      screen.getByRole("button", { name: "Refresh conflicts" }),
    );
    await waitFor(() =>
      expect(mockApi.listSyncConflicts).toHaveBeenCalledTimes(2),
    );
  });

  it("reports truncation", async () => {
    list(
      [
        makeConflict(),
        makeConflict({ id: "c2", status: "dismissed", provider_item_id: "b" }),
      ],
      9,
    );
    renderPanel();
    await userEvent.selectOptions(screen.getByLabelText("Conflict status"), "");
    expect(await screen.findByText("Showing 2 of 9")).toBeInTheDocument();
    expect(screen.getByText("Dismissed", { selector: "span" })).toBeVisible();
  });
});

describe("ConnectorConflictPanel rows", () => {
  it("falls back to raw type and status and hides actions", async () => {
    list([
      makeConflict({ conflict_type: "checksum_drift", status: "archived" }),
    ]);
    renderPanel();

    expect(await screen.findByText("checksum_drift")).toBeInTheDocument();
    expect(screen.getByText("archived")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Resolve" }),
    ).not.toBeInTheDocument();
  });

  it("expands a row without detail and collapses it again", async () => {
    list([makeConflict({ conflict_type: "permission_revoked" })]);
    renderPanel();

    await userEvent.click(
      await screen.findByRole("button", {
        name: /page|item|access|renamed|permission/i,
      }),
    );
    expect(screen.getByText("No detail available.")).toBeInTheDocument();

    await userEvent.click(
      screen.getByRole("button", { name: /permission revoked/i }),
    );
    expect(screen.queryByText("No detail available.")).not.toBeInTheDocument();
  });

  it("shows the resolution strategy and date of a resolved conflict", async () => {
    list([
      makeConflict({
        status: "resolved",
        conflict_detail: { new_name: "b.txt" },
        resolution_strategy: "acknowledge",
        resolved_at: "2026-11-02T00:00:00Z",
      }),
    ]);
    renderPanel();

    await userEvent.click(
      await screen.findByRole("button", {
        name: /page|item|access|renamed|permission/i,
      }),
    );
    expect(screen.getByText("new name")).toBeInTheDocument();
    expect(screen.getByText("b.txt")).toBeInTheDocument();
    expect(screen.getByText("acknowledge")).toBeInTheDocument();
    expect(
      document.querySelector('time[datetime="2026-11-02T00:00:00Z"]')
        ?.parentElement,
    ).toHaveTextContent(/^Resolved \S/);
  });

  it("reloads the list after resolving", async () => {
    list([makeConflict()]);
    mockApi.resolveSyncConflict.mockResolvedValue(makeConflict());
    renderPanel();

    await userEvent.click(
      await screen.findByRole("button", { name: "Resolve" }),
    );
    expect(mockApi.resolveSyncConflict).toHaveBeenCalledWith(
      "conn-1",
      "conflict-1",
      { resolution: "resolved", resolution_strategy: "acknowledge" },
    );
    await waitFor(() =>
      expect(mockApi.listSyncConflicts).toHaveBeenCalledTimes(2),
    );
  });

  it("shows the error when dismissing fails", async () => {
    list([makeConflict()]);
    mockApi.resolveSyncConflict.mockRejectedValue(new Error("locked"));
    renderPanel();

    await userEvent.click(
      await screen.findByRole("button", { name: "Dismiss" }),
    );
    expect(await screen.findByText("locked")).toBeInTheDocument();
    expect(mockApi.resolveSyncConflict).toHaveBeenCalledWith(
      "conn-1",
      "conflict-1",
      { resolution: "dismissed", resolution_strategy: undefined },
    );
    expect(mockApi.listSyncConflicts).toHaveBeenCalledTimes(1);
  });
});
