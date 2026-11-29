import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminSCIMPage } from "@/components/admin/AdminSCIMPage";

const m = vi.hoisted(() => ({
  domains: vi.fn(),
  check: vi.fn(),
  remove: vi.fn(),
}));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: {
      status: "authenticated",
      session: {
        userId: "u",
        email: "o@example.com",
        organizationId: "org-1",
        organizationName: "Org",
        role: "owner",
      },
    },
  }),
}));
vi.mock("@/lib/api/scim", () => ({
  getSCIMConfig: vi.fn(async () => null),
  enableSCIM: vi.fn(),
  rotateSCIMToken: vi.fn(),
  disableSCIM: vi.fn(),
  listDomainVerifications: () => m.domains(),
  initiateDomainVerification: vi.fn(),
  checkDomainVerification: (id: string) => m.check(id),
  deleteDomainVerification: (id: string) => m.remove(id),
}));

const DOMAINS_KEY = ["scim-domain-verifications"];

const domain = (id: string, name: string) => ({
  id,
  organization_id: "org-1",
  domain: name,
  status: "pending",
  verification_token: "tok",
  txt_record_name: `_rudix.${name}`,
  txt_record_value: "rudix-verify=abc",
  verified_at: null,
  last_checked_at: null,
  failure_reason: null,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
});

function renderPage() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <AdminSCIMPage />
    </QueryClientProvider>,
  );
  return client;
}

function deferred() {
  let resolve: (value: unknown) => void = () => {};
  const promise = new Promise((done) => {
    resolve = done;
  });
  return { promise, resolve };
}

beforeEach(() => {
  vi.clearAllMocks();
  m.domains.mockResolvedValue([
    domain("d1", "acme.com"),
    domain("d2", "other.io"),
  ]);
});

describe("AdminSCIMPage domain cache updates", () => {
  it("merges a check result into the matching domain only", async () => {
    m.check.mockResolvedValue({ id: "d1", status: "verified" });
    const client = renderPage();
    await screen.findByText("other.io");
    await userEvent.click(
      screen.getAllByRole("button", { name: "Check DNS" })[0],
    );
    await waitFor(() =>
      expect(
        client
          .getQueryData<Array<{ id: string; status: string }>>(DOMAINS_KEY)
          ?.map((d) => [d.id, d.status]),
      ).toEqual([
        ["d1", "verified"],
        ["d2", "pending"],
      ]),
    );
    expect(m.check).toHaveBeenCalledWith("d1");
  });

  it.each([
    ["Check DNS", m.check],
    ["Remove", m.remove],
  ])(
    "leaves an empty list if the cache was dropped during %s",
    async (label, request) => {
      const pending = deferred();
      request.mockReturnValue(pending.promise);
      const client = renderPage();
      await screen.findByText("other.io");
      await userEvent.click(screen.getAllByRole("button", { name: label })[0]);
      await waitFor(() => expect(request).toHaveBeenCalled());

      // A later refetch must not hide what the success handler wrote.
      m.domains.mockReturnValue(new Promise(() => {}));
      client.removeQueries({ queryKey: DOMAINS_KEY });
      pending.resolve({ id: "d1", status: "verified" });

      await waitFor(() => expect(client.getQueryData(DOMAINS_KEY)).toEqual([]));
    },
  );
});
