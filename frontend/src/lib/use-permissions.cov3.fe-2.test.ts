import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook, waitFor } from "@testing-library/react";
import { createElement, type ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { AppRole } from "@/lib/auth-session";
import { useEffectivePermissions, usePermissions } from "@/lib/use-permissions";

const mocks = vi.hoisted(() => ({ role: "ghost", fetch: vi.fn() }));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: {
      status: "authenticated",
      session: {
        userId: "user-1",
        email: "u@example.com",
        role: mocks.role as AppRole,
        organizationId: "org-1",
        organizationName: "Acme",
      },
    },
  }),
}));

vi.mock("@/lib/api/auth", () => ({
  fetchEffectivePermissions: () => mocks.fetch(),
}));

function wrapper({ children }: { children: ReactNode }) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return createElement(QueryClientProvider, { client }, children);
}

beforeEach(() => {
  mocks.role = "ghost";
  mocks.fetch.mockReset();
});

describe("permissions for a role the client does not know", () => {
  it("grants nothing from the static map", () => {
    const { result } = renderHook(() => usePermissions());
    expect(result.current.role).toBe("ghost");
    expect(result.current.permissions.size).toBe(0);
    expect(result.current.hasPermission("documents:view")).toBe(false);
  });

  it("grants nothing until the server answers, then uses its list", async () => {
    let resolve: (value: unknown) => void = () => {};
    mocks.fetch.mockReturnValue(
      new Promise((res) => {
        resolve = res;
      }),
    );
    const { result } = renderHook(() => useEffectivePermissions(), {
      wrapper,
    });
    expect(result.current.permissions.size).toBe(0);
    expect(result.current.isLoading).toBe(true);

    resolve({
      permissions: ["documents:view", "chat:use"],
      custom_role_id: "role-9",
    });
    await waitFor(() => expect(result.current.customRoleId).toBe("role-9"));
    expect(result.current.hasAnyPermission("billing:manage", "chat:use")).toBe(
      true,
    );
    expect(result.current.hasAnyPermission("billing:manage")).toBe(false);
    expect(result.current.hasAllPermissions("documents:view", "chat:use")).toBe(
      true,
    );
    expect(
      result.current.hasAllPermissions("documents:view", "billing:manage"),
    ).toBe(false);
  });
});
