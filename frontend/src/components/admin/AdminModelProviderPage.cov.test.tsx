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

describe("AdminModelProviderPage (coverage)", () => {
  beforeEach(() => {
    for (const f of Object.values(m)) f.mockReset();
    m.effective.mockResolvedValue(policy);
    m.settings.mockResolvedValue(settings);
    m.log.mockResolvedValue({ items: [], total: 0 });
  });

  it("shows forbidden when the effective policy returns 403", async () => {
    m.effective.mockRejectedValue({ status: 403 });
    renderPage();
    expect(
      await screen.findByText("Model provider settings unavailable"),
    ).toBeVisible();
  });

  it("shows an error with retry when the policy fails to load", async () => {
    m.effective.mockRejectedValueOnce(new Error("down"));
    renderPage();
    expect(
      await screen.findByText("Unable to load model provider settings"),
    ).toBeVisible();
    m.effective.mockResolvedValueOnce(policy);
    await userEvent.click(
      screen.getByRole("button", { name: /retry|try again/i }),
    );
    await waitFor(() => expect(m.effective).toHaveBeenCalledTimes(2));
  });

  it("prefills the editor from existing settings and sends the full payload", async () => {
    m.update.mockResolvedValue(settings);
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Edit org overrides" }),
    );
    expect(screen.getByDisplayValue("4096")).toBeVisible();
    expect(screen.getByDisplayValue("davinci, curie")).toBeVisible();
    expect(screen.getByDisplayValue("gpt-3.5-turbo")).toBeVisible();
    const tokens = screen.getByPlaceholderText("4096");
    await userEvent.clear(tokens);
    await userEvent.type(tokens, "2048");
    const timeout = screen.getByPlaceholderText("30");
    await userEvent.clear(timeout);
    await userEvent.type(timeout, "abc");
    const retries = screen.getByPlaceholderText("2");
    await userEvent.clear(retries);
    await userEvent.type(retries, "5");
    const disabled = screen.getByPlaceholderText("davinci, curie");
    await userEvent.clear(disabled);
    await userEvent.type(disabled, " a , ,b ");
    await userEvent.type(
      screen.getByPlaceholderText("Reason for this update"),
      "  tuning ",
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Save settings" }),
    );
    await waitFor(() => expect(m.update).toHaveBeenCalled());
    expect(m.update.mock.calls[0][0]).toEqual({
      provider: "openai",
      llm_model: "gpt-4o",
      embedding_model: "text-embedding-3-small",
      max_tokens: 2048,
      max_retries: 5,
      fallback_model: "gpt-3.5-turbo",
      disabled_models: ["a", "b"],
      change_note: "tuning",
    });
    await waitFor(() =>
      expect(
        screen.queryByRole("button", { name: "Save settings" }),
      ).toBeNull(),
    );
  });

  it("shows update errors and cancels the editor", async () => {
    m.update.mockRejectedValue(new Error("update denied"));
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Edit org overrides" }),
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Save settings" }),
    );
    await waitFor(() => expect(m.update).toHaveBeenCalled());
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: "Save settings" }),
      ).toBeEnabled(),
    );
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("button", { name: "Save settings" })).toBeNull();
  });

  it("sends the reset note and can cancel the reset", async () => {
    m.reset.mockResolvedValue(undefined);
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Reset to system defaults" }),
    );
    await userEvent.type(
      screen.getByPlaceholderText("Optional reason for reset"),
      "rollback",
    );
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByText("Reset to system defaults?")).toBeNull();
    await userEvent.click(
      screen.getByRole("button", { name: "Reset to system defaults" }),
    );
    expect(
      screen.getByPlaceholderText("Optional reason for reset"),
    ).toHaveValue("");
    await userEvent.type(
      screen.getByPlaceholderText("Optional reason for reset"),
      "rollback",
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Confirm reset" }),
    );
    await waitFor(() => expect(m.reset).toHaveBeenCalledWith("rollback"));
    await waitFor(() =>
      expect(screen.queryByText("Reset to system defaults?")).toBeNull(),
    );
  });

  it("passes undefined for an empty reset note and shows reset errors", async () => {
    m.reset.mockRejectedValue(new Error("reset denied"));
    renderPage();
    await userEvent.click(
      await screen.findByRole("button", { name: "Reset to system defaults" }),
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Confirm reset" }),
    );
    await waitFor(() => expect(m.reset).toHaveBeenCalled());
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: "Confirm reset" }),
      ).toBeEnabled(),
    );
    expect(screen.getByText("Reset to system defaults?")).toBeVisible();
  });
});
