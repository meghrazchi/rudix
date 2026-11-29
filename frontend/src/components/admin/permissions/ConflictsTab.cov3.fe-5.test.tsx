import { fireEvent, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  ConflictStatusBadge,
  SeverityBadge,
} from "@/components/admin/permissions/ConflictDrawer";
import { ConflictsTab } from "@/components/admin/permissions/ConflictsTab";
import type { ConflictEntry, ConflictSeverity } from "@/lib/api/conflicts";
import { ApiClientError } from "@/lib/api/errors";
import { renderWithProviders } from "@/test/render";

const api = vi.hoisted(() => ({
  listConflicts: vi.fn(),
  getConflict: vi.fn(),
  scanForConflicts: vi.fn(),
  updateConflictStatus: vi.fn(),
}));

vi.mock("@/lib/api/conflicts", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/conflicts")>();
  return {
    ...actual,
    listConflicts: (params: unknown) => api.listConflicts(params),
    getConflict: (id: string) => api.getConflict(id),
    scanForConflicts: () => api.scanForConflicts(),
    updateConflictStatus: (id: string, req: unknown) =>
      api.updateConflictStatus(id, req),
  };
});

function conflict(overrides: Partial<ConflictEntry> = {}): ConflictEntry {
  return {
    id: "conflict-1",
    organization_id: "org-1",
    subject_type: "user",
    subject_value: "user-abc",
    user_id: null,
    role_name: null,
    resource_type: "document",
    resource_id: "doc-1",
    action: "view",
    conflict_type: "grant_deny_overlap",
    severity: "warning",
    status: "open",
    detected_at: "2026-06-18T00:00:00Z",
    resolved_at: null,
    conflict_summary: "Grant and deny overlap",
    grant_id: "grant-9",
    deny_id: "deny-9",
    remediation: ["Revoke the grant"],
    context: {},
    ...overrides,
  };
}

function apiError(status: number, userMessage: string): ApiClientError {
  return new ApiClientError({
    status,
    code: "failed",
    message: userMessage,
    details: null,
    requestId: null,
    userMessage,
    actionMessage: null,
    retryable: false,
  });
}

function list(items: ConflictEntry[]) {
  return { items, total: items.length, page: 1, page_size: 50 };
}

beforeEach(() => {
  Object.values(api).forEach((fn) => fn.mockReset());
  api.listConflicts.mockResolvedValue(list([conflict()]));
  api.getConflict.mockResolvedValue(conflict());
  api.updateConflictStatus.mockResolvedValue(conflict());
});

describe("ConflictsTab", () => {
  it("passes the resource type filter to the query", async () => {
    renderWithProviders(<ConflictsTab canManage={false} />);
    await screen.findByText("Showing 1 of 1");
    const resourceType = screen.getAllByRole("combobox")[2]!;
    await userEvent.selectOptions(resourceType, "collection");

    await waitFor(() =>
      expect(api.listConflicts).toHaveBeenLastCalledWith({
        severity: undefined,
        status: undefined,
        resource_type: "collection",
      }),
    );
  });

  it("starts a scan from the empty state and reports the result", async () => {
    api.listConflicts.mockResolvedValue(list([]));
    let resolve: (value: unknown) => void = () => undefined;
    api.scanForConflicts.mockReturnValue(
      new Promise((done) => {
        resolve = done;
      }),
    );
    renderWithProviders(<ConflictsTab canManage />);
    await userEvent.click(
      await screen.findByRole("button", { name: "Run a scan" }),
    );
    expect(
      await screen.findByRole("button", { name: "Scanning…" }),
    ).toBeDisabled();
    resolve({
      conflicts_detected: 3,
      conflicts_created: 1,
      scan_duration_ms: 42,
      scanned_grants: 0,
      scanned_denies: 0,
      scanned_acl_mappings: 0,
    });

    expect(
      await screen.findByText(/3 conflicts detected, 1 new/),
    ).toBeInTheDocument();
    expect(screen.getByText("(42ms)")).toBeInTheDocument();
  });

  it("shows the forbidden state on 403", async () => {
    api.listConflicts.mockRejectedValue(apiError(403, "Nope."));
    renderWithProviders(<ConflictsTab canManage />);

    expect(
      await screen.findByText("You need security_center:view permission."),
    ).toBeInTheDocument();
  });

  it("shows the API message for other errors", async () => {
    api.listConflicts.mockRejectedValue(apiError(500, "Conflicts are down."));
    renderWithProviders(<ConflictsTab canManage />);

    expect(await screen.findByText("Conflicts are down.")).toBeInTheDocument();
  });

  it("opens the detail from the row and closes it from the backdrop", async () => {
    renderWithProviders(<ConflictsTab canManage={false} />);
    await userEvent.click(await screen.findByText("grant deny overlap"));

    expect(await screen.findByText("Revoke the grant")).toBeInTheDocument();
    expect(api.getConflict).toHaveBeenCalledWith("conflict-1");
    expect(screen.getByText("document/doc-1")).toBeInTheDocument();

    const drawer = screen.getByText("Conflict Detail");
    // A click inside the panel keeps it open; the backdrop closes it.
    await userEvent.click(drawer);
    expect(screen.getByText("Conflict Detail")).toBeInTheDocument();
    fireEvent.click(drawer.closest(".fixed")!);
    expect(screen.queryByText("Conflict Detail")).not.toBeInTheDocument();
  });
});

describe("ConflictDrawer", () => {
  async function openDrawer(): Promise<void> {
    await userEvent.click(await screen.findByRole("button", { name: "View" }));
    await screen.findByText("Update status");
  }

  it.each([
    ["Mark investigating", "investigating"],
    ["Dismiss", "dismissed"],
  ])("sends %s with the resolution note", async (label, status) => {
    renderWithProviders(<ConflictsTab canManage />);
    await openDrawer();
    await userEvent.type(
      screen.getByPlaceholderText("Resolution note (optional)"),
      "checked",
    );
    await userEvent.click(screen.getByRole("button", { name: label }));

    await waitFor(() =>
      expect(screen.queryByText("Conflict Detail")).not.toBeInTheDocument(),
    );
    expect(api.updateConflictStatus).toHaveBeenCalledWith("conflict-1", {
      status,
      resolution_note: "checked",
    });
  });

  it("keeps the drawer open and shows a failed update", async () => {
    api.updateConflictStatus.mockRejectedValue(
      apiError(409, "Already resolved."),
    );
    renderWithProviders(<ConflictsTab canManage />);
    await openDrawer();
    await userEvent.click(
      screen.getByRole("button", { name: "Mark resolved" }),
    );

    expect(await screen.findByText("Already resolved.")).toBeInTheDocument();
    expect(screen.getByText("Conflict Detail")).toBeInTheDocument();
    expect(api.updateConflictStatus).toHaveBeenCalledWith("conflict-1", {
      status: "resolved",
      resolution_note: null,
    });
  });

  it("handles a resource-wide conflict without a summary", async () => {
    api.getConflict.mockResolvedValue(
      conflict({
        resource_id: null,
        conflict_summary: null,
        grant_id: null,
        deny_id: null,
        remediation: [],
        status: "investigating",
      }),
    );
    renderWithProviders(<ConflictsTab canManage />);
    await openDrawer();

    expect(screen.getByText("No summary available")).toBeInTheDocument();
    expect(screen.getByText("document (all)")).toBeInTheDocument();
    expect(screen.queryByText("Grant ID")).not.toBeInTheDocument();
    expect(screen.queryByText("Suggested remediation")).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Mark investigating" }),
    ).not.toBeInTheDocument();
  });

  it("shows the API message when the detail cannot be loaded", async () => {
    api.getConflict.mockRejectedValue(apiError(404, "Conflict is gone."));
    renderWithProviders(<ConflictsTab canManage />);
    await userEvent.click(await screen.findByRole("button", { name: "View" }));

    expect(await screen.findByText("Conflict is gone.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "✕" }));
    expect(screen.queryByText("Conflict Detail")).not.toBeInTheDocument();
  });

  it("colours each status and falls back for an unknown severity", () => {
    renderWithProviders(
      <>
        <ConflictStatusBadge status="open" />
        <ConflictStatusBadge status="investigating" />
        <ConflictStatusBadge status="resolved" />
        <ConflictStatusBadge status="dismissed" />
        <SeverityBadge severity="security_risk" />
      </>,
    );
    expect(screen.getByText("Open").className).toContain("bg-red-50");
    expect(screen.getByText("Investigating").className).toContain("amber");
    expect(screen.getByText("Resolved").className).toContain("emerald");
    expect(screen.getByText("Dismissed").className).toContain("slate");
    expect(screen.getByText("Security risk").className).toContain("bg-red-50");
  });

  it("uses a neutral style for a severity it does not know", () => {
    const { container } = renderWithProviders(
      <SeverityBadge severity={"other" as ConflictSeverity} />,
    );
    expect(container.querySelector("span")?.className).toContain("bg-slate-50");
  });
});
