import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { EmbeddingSettingsSection } from "@/components/admin/model-keys/EmbeddingSettingsSection";
import { ApiClientError } from "@/lib/api/errors";

const api = vi.hoisted(() => ({
  getOrgEmbedding: vi.fn(),
  changeOrgEmbedding: vi.fn(),
}));
vi.mock("@/lib/api/org-embedding", () => api);

function err(status: number) {
  return new ApiClientError({
    status,
    code: "x",
    message: "m",
    details: null,
    requestId: null,
    userMessage: "u",
    actionMessage: null,
    retryable: false,
  });
}

function status(overrides: Record<string, unknown> = {}) {
  return {
    current: {
      index: "platform",
      provider: "openai",
      model: "text-embedding-3-small",
      vector_size: 1536,
      available: true,
    },
    building: null,
    providers: [
      {
        provider: "openai",
        supports_embeddings: true,
        available: true,
        models: [{ model: "text-embedding-3-large", vector_size: 3072 }],
      },
      {
        provider: "anthropic",
        supports_embeddings: false,
        available: true,
        models: [],
      },
      {
        provider: "gemini",
        supports_embeddings: true,
        available: false,
        models: [{ model: "g", vector_size: 1 }],
      },
    ],
    notice: null,
    ...overrides,
  };
}

const clients: QueryClient[] = [];

function wrap(canManage = true) {
  const client = new QueryClient();
  clients.push(client);
  return render(
    <QueryClientProvider client={client}>
      <EmbeddingSettingsSection canManage={canManage} />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.resetAllMocks();
});

describe("EmbeddingSettingsSection", () => {
  it("switches the model after confirmation, then refetches", async () => {
    api.getOrgEmbedding.mockResolvedValue(status());
    api.changeOrgEmbedding.mockResolvedValue({ status: "building" });
    wrap();
    expect(await screen.findByTestId("embedding-current")).toHaveTextContent(
      "openai / text-embedding-3-small",
    );
    const user = userEvent.setup();
    expect(screen.queryByText("gemini / g")).not.toBeInTheDocument();
    await user.selectOptions(
      screen.getByLabelText("Embedding model"),
      "openai::text-embedding-3-large",
    );
    await user.click(screen.getByRole("button", { name: "Switch" }));
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    await user.click(screen.getByRole("button", { name: "Switch" }));
    await user.click(screen.getByRole("button", { name: "Confirm switch" }));
    await waitFor(() => expect(api.changeOrgEmbedding).toHaveBeenCalled());
    expect(api.changeOrgEmbedding.mock.calls[0][0]).toEqual({
      provider: "openai",
      model: "text-embedding-3-large",
    });
    await waitFor(() => expect(api.getOrgEmbedding).toHaveBeenCalledTimes(2));
  });

  it("needs a chosen model before it can switch", async () => {
    api.getOrgEmbedding.mockResolvedValue(status());
    wrap();
    const select = await screen.findByLabelText("Embedding model");
    expect(screen.getByRole("button", { name: "Switch" })).toBeDisabled();
    const user = userEvent.setup();
    await user.selectOptions(select, "openai::text-embedding-3-large");
    await user.click(screen.getByRole("button", { name: "Switch" }));
    expect(
      screen.getByRole("dialog", { name: "Switch to text-embedding-3-large?" }),
    ).toBeInTheDocument();
  });

  it("shows a safe error when the switch fails", async () => {
    api.getOrgEmbedding.mockResolvedValue(status());
    api.changeOrgEmbedding.mockRejectedValue(err(429));
    wrap();
    const user = userEvent.setup();
    await user.selectOptions(
      await screen.findByLabelText("Embedding model"),
      "openai::text-embedding-3-large",
    );
    await user.click(screen.getByRole("button", { name: "Switch" }));
    await user.click(screen.getByRole("button", { name: "Confirm switch" }));
    expect(await screen.findByRole("alert")).toBeInTheDocument();
  });

  it("shows progress and hides the switcher while building", async () => {
    api.getOrgEmbedding.mockResolvedValue(
      status({
        building: {
          generation: 2,
          provider: "openai",
          model: "text-embedding-3-large",
          vector_size: 3072,
          documents_total: 10,
          documents_done: 4,
          started_at: "2026-12-01T00:00:00Z",
        },
      }),
    );
    wrap();
    expect(await screen.findByRole("status")).toHaveTextContent(
      "4 of 10 documents",
    );
    expect(screen.queryByLabelText("Embedding model")).not.toBeInTheDocument();
  });

  it("explains the Anthropic-only notices", async () => {
    api.getOrgEmbedding.mockResolvedValue(
      status({ notice: "add_embedding_key", providers: [] }),
    );
    const first = wrap(false);
    expect(
      await screen.findByText(/Add an OpenAI or Gemini key/),
    ).toBeVisible();
    first.unmount();
    api.getOrgEmbedding.mockResolvedValue(
      status({ notice: "platform_embedding_key" }),
    );
    wrap(false);
    expect(await screen.findByText(/platform embedding key/)).toBeVisible();
    expect(screen.queryByLabelText("Embedding model")).not.toBeInTheDocument();
  });

  it("renders nothing while loading or when the flag is off", async () => {
    api.getOrgEmbedding.mockReturnValue(new Promise(() => {}));
    const first = wrap();
    expect(first.container).toBeEmptyDOMElement();
    first.unmount();
    api.getOrgEmbedding.mockRejectedValue(err(404));
    const second = wrap();
    await waitFor(() =>
      expect(
        clients.at(-1)?.getQueryState(["org-embedding", "status"])?.status,
      ).toBe("error"),
    );
    expect(second.container).toBeEmptyDOMElement();
  });

  it("shows an error line for other failures", async () => {
    api.getOrgEmbedding.mockRejectedValue(err(500));
    wrap();
    expect(
      await screen.findByText("Could not load embedding settings."),
    ).toBeVisible();
  });
});
