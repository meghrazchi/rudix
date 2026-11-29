import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { AdminModelProfilesPage } from "@/components/admin/AdminModelProfilesPage";

const m = vi.hoisted(() => ({ upsert: vi.fn() }));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: { status: "authenticated", session: { role: "admin" } },
  }),
}));
vi.mock("@/lib/api/model-profiles", () => ({
  listModelProfiles: vi.fn(async () => ({
    items: [
      {
        profile_id: "p1",
        profile_name: "Legacy chat",
        task_type: "chat",
        provider_type: "openai",
        base_model: "model-a",
        max_tokens: "lots",
        temperature: "warm",
        json_mode: false,
        streaming: true,
        fallback_provider_key: null,
        is_experimental: false,
      },
    ],
    total: 1,
  })),
  getEffectiveModelPolicy: vi.fn(async () => ({ profiles: [] })),
  upsertModelProfile: (t: string, p: unknown) => m.upsert(t, p),
  deleteModelProfile: vi.fn(),
  validateModelProfile: vi.fn(async () => ({ valid: true, issues: [] })),
}));

describe("AdminModelProfilesPage stored values", () => {
  it("saves unparsable stored limits as null", async () => {
    m.upsert.mockResolvedValue({});
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    render(
      <QueryClientProvider client={client}>
        <AdminModelProfilesPage />
      </QueryClientProvider>,
    );
    await userEvent.click(
      await screen.findByRole("button", { name: "Update profile" }),
    );
    await waitFor(() =>
      expect(m.upsert).toHaveBeenCalledWith(
        "chat",
        expect.objectContaining({
          profile_name: "Legacy chat",
          max_tokens: null,
          temperature: null,
        }),
      ),
    );
  });
});
