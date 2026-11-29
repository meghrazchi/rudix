import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminModelProviderPage } from "@/components/admin/AdminModelProviderPage";

const m = vi.hoisted(() => ({
  effective: vi.fn(),
  settings: vi.fn(),
  update: vi.fn(),
  reset: vi.fn(),
  log: vi.fn(),
}));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: {
      status: "authenticated",
      session: {
        userId: "u",
        email: "a@example.com",
        organizationId: "org-1",
        organizationName: "Org",
        role: "admin",
      },
    },
  }),
}));

vi.mock("@/lib/api/model-provider-settings", () => ({
  getEffectiveModelProviderPolicy: () => m.effective(),
  getModelProviderSettings: () => m.settings(),
  updateModelProviderSettings: (p: unknown) => m.update(p),
  resetModelProviderSettings: (n: unknown) => m.reset(n),
  listModelProviderChangeLog: (p: unknown) => m.log(p),
}));

const policy = {
  organization_id: "org-1",
  provider: "openai",
  llm_model: "gpt-4o",
  embedding_model: "text-embedding-3-small",
  max_tokens: null,
  timeout_seconds: 30,
  max_retries: 2,
  fallback_model: null,
  disabled_models: [],
  llm_key_configured: true,
  source: "org_override",
  version: 2,
};

const settings = {
  ...policy,
  max_tokens: 4096,
  fallback_model: "gpt-3.5-turbo",
  disabled_models: ["davinci", "curie"],
  updated_by_id: null,
  updated_at: "2026-06-05T00:00:00Z",
};

function renderPage() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <AdminModelProviderPage />
    </QueryClientProvider>,
  );
}

describe("AdminModelProviderPage cov2", () => {
  beforeEach(() => {
    for (const f of Object.values(m)) f.mockReset();
    m.effective.mockResolvedValue(policy);
    m.settings.mockResolvedValue(settings);
    m.log.mockResolvedValue({ items: [], total: 0 });
  });

  it("shows policy limits, disabled models and the missing-key warning", async () => {
    m.effective.mockResolvedValue({
      ...policy,
      max_tokens: 1024,
      disabled_models: ["davinci", "curie"],
      llm_key_configured: false,
    });
    renderPage();
    expect(await screen.findByText("1024")).toBeVisible();
    expect(screen.getByText("davinci, curie")).toBeVisible();
    expect(screen.getByText("No")).toBeVisible();
    expect(
      screen.getByText(/key/i, { selector: "p.text-amber-800" }),
    ).toBeVisible();
  });

  it("offers to create overrides when none exist (404) and edits every field", async () => {
    m.settings.mockRejectedValue({ status: 404 });
    m.update.mockResolvedValue(settings);
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Create org overrides" }),
    );
    expect(
      screen.queryByRole("button", { name: "Reset to system defaults" }),
    ).toBeNull();
    await userEvent.type(screen.getByPlaceholderText("openai"), "azure");
    await userEvent.type(
      screen.getByPlaceholderText("text-embedding-3-small"),
      "emb",
    );
    await userEvent.type(screen.getByPlaceholderText("gpt-3.5-turbo"), "fb");
    await userEvent.click(
      screen.getByRole("button", { name: "Save settings" }),
    );
    await waitFor(() => expect(m.update).toHaveBeenCalled());
    expect(m.update.mock.calls[0][0]).toEqual({
      provider: "azure",
      embedding_model: "emb",
      fallback_model: "fb",
      disabled_models: [],
    });
  });

  it("prefills empty strings for null optional settings", async () => {
    m.settings.mockResolvedValue({
      ...settings,
      provider: null,
      llm_model: null,
      embedding_model: null,
      max_tokens: null,
      timeout_seconds: null,
      max_retries: null,
      fallback_model: null,
      disabled_models: [],
    });
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Edit org overrides" }),
    );
    expect(screen.getByPlaceholderText("openai")).toHaveValue("");
    expect(screen.getByPlaceholderText("4096")).toHaveValue("");
    await userEvent.click(
      screen.getByRole("button", { name: "Save settings" }),
    );
    await waitFor(() =>
      expect(m.update).toHaveBeenCalledWith({ disabled_models: [] }),
    );
  });

  it("shows saving and resetting labels while requests are pending", async () => {
    m.update.mockReturnValue(new Promise(() => {}));
    const first = renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Edit org overrides" }),
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Save settings" }),
    );
    expect(
      await screen.findByRole("button", { name: /Saving/ }),
    ).toBeDisabled();
    first.unmount();

    m.reset.mockReturnValue(new Promise(() => {}));
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Reset to system defaults" }),
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Confirm reset" }),
    );
    expect(
      await screen.findByRole("button", { name: /Resetting/ }),
    ).toBeDisabled();
  });

  it("retries a failed settings request that is not a 404", async () => {
    m.settings.mockRejectedValue(new Error("flaky"));
    renderPage();
    await waitFor(() => expect(m.settings).toHaveBeenCalledTimes(2), {
      timeout: 4000,
    });
    expect(
      await screen.findByRole("button", { name: "Create org overrides" }),
    ).toBeVisible();
  }, 15000);

  it("renders the change history with and without notes or authors", async () => {
    m.log.mockResolvedValue({
      total: 2,
      items: [
        {
          entry_id: "e1",
          version_number: 2,
          change_note: "tuned",
          created_at: "2026-06-05T00:00:00Z",
          changed_by_id: "user-9",
        },
        {
          entry_id: "e2",
          version_number: 1,
          change_note: null,
          created_at: "2026-06-04T00:00:00Z",
          changed_by_id: null,
        },
      ],
    });
    renderPage();
    expect(await screen.findByText("tuned")).toBeVisible();
    expect(screen.getByText(/user-9/)).toBeVisible();
    expect(screen.getByText("v1")).toBeVisible();
  });
});
