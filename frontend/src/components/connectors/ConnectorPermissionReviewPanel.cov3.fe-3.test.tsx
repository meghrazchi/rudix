import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ConnectorPermissionReviewPanel } from "@/components/connectors/ConnectorPermissionReviewPanel";
import type { PermissionReview } from "@/lib/api/connectors";

const mockApi = vi.hoisted(() => ({
  getPermissionReview: vi.fn(),
  confirmPermissionReview: vi.fn(),
}));

vi.mock("@/lib/api/connectors", () => ({
  getPermissionReview: (...args: unknown[]) =>
    mockApi.getPermissionReview(...args),
  confirmPermissionReview: (...args: unknown[]) =>
    mockApi.confirmPermissionReview(...args),
}));

function makeReview(
  overrides: Partial<PermissionReview> = {},
): PermissionReview {
  return {
    id: "review-1",
    connection_id: "conn-1",
    is_confirmed: false,
    is_broad_scope: false,
    scope_warnings: [],
    permission_snapshot: {},
    reviewed_by_user_id: null,
    reviewed_at: null,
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
      <ConnectorPermissionReviewPanel connectionId="conn-1" />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe("ConnectorPermissionReviewPanel details", () => {
  it("shows a load error and retries", async () => {
    mockApi.getPermissionReview.mockRejectedValue(new Error("nope"));
    renderPanel();
    expect(await screen.findByText("nope")).toBeInTheDocument();
    mockApi.getPermissionReview.mockResolvedValue(makeReview());
    await userEvent.click(screen.getByRole("button", { name: /retry/i }));
    expect(await screen.findByText("Not confirmed yet")).toBeInTheDocument();
  });

  it("applies policy defaults for an empty snapshot", async () => {
    mockApi.getPermissionReview.mockResolvedValue(makeReview());
    renderPanel();

    expect(await screen.findByText("Read only")).toBeInTheDocument();
    expect(
      screen.getByText("Kept until the connector is removed"),
    ).toBeInTheDocument();
    expect(screen.getByText("All organisation members")).toBeInTheDocument();
    expect(screen.queryByText("Granted scopes")).not.toBeInTheDocument();
    expect(
      screen.queryByText("Selected source filters"),
    ).not.toBeInTheDocument();
  });

  it("formats source filters and drops empty ones", async () => {
    mockApi.getPermissionReview.mockResolvedValue(
      makeReview({
        permission_snapshot: {
          sync_direction: "two_way",
          retention_policy: "keep_forever",
          collection_id: "col-1",
          source_filters: {
            space_keys: ["ENG", 7],
            date_range: { from: "2026-01-01" },
            max_items: 5,
            empty_value: "",
            null_value: null,
          },
        },
      }),
    );
    renderPanel();

    expect(await screen.findByText("ENG, 7")).toBeInTheDocument();
    expect(screen.getByText('{"from":"2026-01-01"}')).toBeInTheDocument();
    expect(screen.getByText("5")).toBeInTheDocument();
    expect(screen.getByText("space keys:")).toBeInTheDocument();
    expect(screen.queryByText("empty value:")).not.toBeInTheDocument();
    expect(screen.queryByText("null value:")).not.toBeInTheDocument();
    expect(screen.getByText("two way")).toBeInTheDocument();
    expect(screen.getByText("keep forever")).toBeInTheDocument();
    expect(
      screen.getByText("Restricted to assigned collection"),
    ).toBeInTheDocument();
  });

  it("labels known warnings and falls back to the code for unknown ones", async () => {
    mockApi.getPermissionReview.mockResolvedValue(
      makeReview({
        is_broad_scope: true,
        scope_warnings: [
          {
            code: "write_permission",
            message: "Can modify content",
            scope: "drive.write",
          },
          { code: "mystery_risk", message: "Something odd", scope: "" },
        ],
      }),
    );
    renderPanel();

    expect(await screen.findByText("Write access")).toBeInTheDocument();
    expect(screen.getByText("drive.write")).toBeInTheDocument();
    expect(screen.getByText("mystery_risk")).toBeInTheDocument();
    expect(
      screen.getByText("Broad permission scope detected"),
    ).toBeInTheDocument();
  });

  it("leaves the date out when a confirmed review has none", async () => {
    mockApi.getPermissionReview.mockResolvedValue(
      makeReview({ is_confirmed: true, is_broad_scope: true }),
    );
    renderPanel();

    expect(
      await screen.findByText("Permissions confirmed"),
    ).toBeInTheDocument();
    expect(
      screen.queryByText("Broad permission scope detected"),
    ).not.toBeInTheDocument();
  });

  it("disables the button while confirming", async () => {
    mockApi.getPermissionReview.mockResolvedValue(makeReview());
    mockApi.confirmPermissionReview.mockReturnValue(new Promise(() => {}));
    renderPanel();

    const button = await screen.findByTestId("confirm-permission-review");
    await userEvent.click(button);
    await waitFor(() => expect(button).toBeDisabled());
  });

  it("shows the error when confirmation fails", async () => {
    mockApi.getPermissionReview.mockResolvedValue(makeReview());
    mockApi.confirmPermissionReview.mockRejectedValue(
      new Error("admin role required"),
    );
    renderPanel();

    await userEvent.click(
      await screen.findByTestId("confirm-permission-review"),
    );
    expect(await screen.findByText("admin role required")).toBeInTheDocument();
    expect(screen.getByText("Not confirmed yet")).toBeInTheDocument();
  });
});
