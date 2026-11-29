import { screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ConflictsTab } from "@/components/admin/permissions/ConflictsTab";
import type { ConflictEntry } from "@/lib/api/conflicts";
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

function list(items: ConflictEntry[]) {
  return { items, total: items.length, page: 1, page_size: 50 };
}

beforeEach(() => {
  Object.values(api).forEach((fn) => fn.mockReset());
  api.listConflicts.mockResolvedValue(list([conflict()]));
  api.getConflict.mockResolvedValue(conflict());
  api.updateConflictStatus.mockResolvedValue(conflict());
});

describe("ConflictsTab with a partial list response", () => {
  it("counts the total as zero when the server omits it", async () => {
    api.listConflicts.mockResolvedValue({ items: [conflict()] });
    renderWithProviders(<ConflictsTab canManage={false} />);

    expect(await screen.findByText("Showing 1 of 0")).toBeInTheDocument();
  });
});
