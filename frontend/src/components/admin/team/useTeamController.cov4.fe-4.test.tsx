import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { useTeamController } from "@/components/admin/team/useTeamController";

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: {
      status: "authenticated",
      session: { role: "member", userId: "actor-1", organizationId: "org-1" },
    },
  }),
}));

vi.mock("@/lib/auth/use-step-up", () => ({
  useStepUp: () => ({
    runWithStepUp: <T,>(action: () => Promise<T>) => action(),
    stepUpDialog: null,
  }),
}));

const client = new QueryClient();

function wrapper({ children }: { children: ReactNode }) {
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

afterEach(() => {
  vi.useRealTimers();
});

describe("useTeamController toast", () => {
  it("dismisses itself after four seconds", () => {
    vi.useFakeTimers();
    const { result } = renderHook(() => useTeamController(), { wrapper });

    act(() => result.current.setToast({ tone: "success", message: "Done" }));
    act(() => {
      vi.advanceTimersByTime(3999);
    });
    expect(result.current.toast).toEqual({ tone: "success", message: "Done" });

    act(() => {
      vi.advanceTimersByTime(1);
    });
    expect(result.current.toast).toBeNull();
  });
});
