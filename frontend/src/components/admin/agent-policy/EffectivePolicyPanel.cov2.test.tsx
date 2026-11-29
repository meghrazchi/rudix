import {
  QueryClient,
  QueryClientProvider,
  onlineManager,
} from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { EffectivePolicyPanel } from "@/components/admin/agent-policy/EffectivePolicyPanel";

const api = vi.hoisted(() => ({ getEffectivePolicyForRun: vi.fn() }));

vi.mock("@/lib/api/admin-agent-policy", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("@/lib/api/admin-agent-policy")>();
  return { ...actual, getEffectivePolicyForRun: api.getEffectivePolicyForRun };
});

describe("EffectivePolicyPanel without data", () => {
  it("says the policy is not available while the request is paused offline", () => {
    onlineManager.setOnline(false);
    try {
      const qc = new QueryClient({
        defaultOptions: { queries: { retry: false } },
      });
      render(
        <QueryClientProvider client={qc}>
          <EffectivePolicyPanel runId="run-offline" />
        </QueryClientProvider>,
      );
      expect(screen.getByText("Policy not available")).toBeInTheDocument();
      expect(api.getEffectivePolicyForRun).not.toHaveBeenCalled();
    } finally {
      onlineManager.setOnline(true);
    }
  });
});
