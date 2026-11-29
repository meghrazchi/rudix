import { focusManager } from "@tanstack/react-query";
import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ConnectorSetupPage } from "@/components/connectors/ConnectorSetupPage";
import type { ProviderSummary } from "@/lib/api/connector-providers";

const mockApi = vi.hoisted(() => ({ getProvider: vi.fn() }));

vi.mock("@/lib/api/connector-providers", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@/lib/api/connector-providers")>();
  return {
    ...actual,
    getProvider: (...args: unknown[]) => mockApi.getProvider(...args),
  };
});

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
}));

function makeProvider(schema: Record<string, unknown>): ProviderSummary {
  return {
    key: "acme",
    display_name: "Acme Source",
    enabled_by_default: true,
    has_oauth: false,
    capabilities: {
      auth_type: "api_token",
      capabilities: [],
      rate_limits: [],
      export_formats: [],
      max_page_size: null,
      notes: null,
    },
    config_schema: schema as ProviderSummary["config_schema"],
  };
}

beforeEach(() => {
  mockApi.getProvider.mockReset();
});

afterEach(() => {
  focusManager.setFocused(undefined);
});

describe("ConnectorSetupPage schema refreshed mid-wizard", () => {
  it.each([
    ["required", { required: ["space_key"] }, false],
    ["optional", {}, true],
  ])(
    "treats a newly added %s field as empty",
    async (_label, extra, canProceed) => {
      mockApi.getProvider.mockResolvedValueOnce(
        makeProvider({ type: "object" }),
      );
      mockApi.getProvider.mockResolvedValue(
        makeProvider({
          type: "object",
          properties: { space_key: { type: "string" } },
          ...extra,
        }),
      );
      render(<ConnectorSetupPage providerKey="acme" />);
      await screen.findByText("Connect Acme Source");
      await userEvent.click(screen.getByRole("button", { name: "Next" }));

      // the wizard keeps its state while the provider metadata is refetched
      act(() => {
        focusManager.setFocused(false);
        focusManager.setFocused(true);
      });

      expect(await screen.findByLabelText(/space key/i)).toHaveValue("");
      const next = screen.getByRole("button", { name: "Next" });
      if (canProceed) {
        expect(next).toBeEnabled();
      } else {
        expect(next).toBeDisabled();
      }
    },
  );
});
