import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ResourceAccessTab } from "@/components/admin/permissions/ResourceAccessTab";
import { renderWithProviders } from "@/test/render";

const api = vi.hoisted(() => ({ listResourceDenies: vi.fn() }));

vi.mock("@/lib/api/permissions", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api/permissions")>();
  return {
    ...actual,
    listResourceDenies: (params: unknown) => api.listResourceDenies(params),
  };
});

beforeEach(() => {
  api.listResourceDenies.mockReset();
});

describe("ResourceAccessTab deny listing", () => {
  it("drops a cleared status filter from the deny query", async () => {
    api.listResourceDenies.mockResolvedValue({ items: [], total: 0 });
    renderWithProviders(<ResourceAccessTab kind="deny" canManage={false} />);
    await screen.findByText("No deny entries match the selected filters.");

    const [, statusFilter] = screen.getAllByRole("combobox");
    await userEvent.selectOptions(statusFilter!, "");

    await waitFor(() =>
      expect(api.listResourceDenies).toHaveBeenLastCalledWith({
        resource_type: undefined,
        status: undefined,
      }),
    );
  });

  it("reports a total of zero when the response omits it", async () => {
    api.listResourceDenies.mockResolvedValue({
      items: [
        {
          id: "entry-1",
          principal_type: "team",
          principal_value: "finance",
          resource_type: "collection",
          resource_id: null,
          action: "manage",
          status: "active",
          expires_at: null,
        },
      ],
    });
    renderWithProviders(<ResourceAccessTab kind="deny" canManage={false} />);

    expect(await screen.findByText("Showing 1 of 0")).toBeInTheDocument();
  });
});
