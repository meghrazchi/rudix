import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { AdminWorkspacePortabilityPage } from "@/components/admin/AdminWorkspacePortabilityPage";

const createImport = vi.hoisted(() => vi.fn());

// The full export and import sections have their own tests; loading them here only adds
// unexecuted copies of those modules to the coverage merge.
vi.mock("@/components/admin/portability/PortabilitySectionsLazy", () => ({
  FullExportSection: () => null,
  OrgImportWizard: () => null,
}));
vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: { status: "authenticated", session: { role: "admin" } },
  }),
}));
vi.mock("@/lib/api/workspace-portability", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/workspace-portability")>()),
  listWorkspacePortabilityJobs: vi.fn(async () => ({
    items: [],
    total: 0,
    limit: 25,
    offset: 0,
  })),
  createWorkspaceImport: createImport,
}));

afterEach(() => {
  vi.restoreAllMocks();
});

describe("AdminWorkspacePortabilityPage parser failure", () => {
  it("uses the translated message when the parser throws a non-error", async () => {
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    render(
      <QueryClientProvider client={client}>
        <AdminWorkspacePortabilityPage />
      </QueryClientProvider>,
    );
    const area = await screen.findByPlaceholderText(/schema_version/);
    fireEvent.change(area, { target: { value: "unparsable-marker" } });

    const realParse = JSON.parse;
    vi.spyOn(JSON, "parse").mockImplementation((text, reviver) => {
      if (text === "unparsable-marker") {
        throw "not an Error instance";
      }
      return realParse(text, reviver);
    });
    fireEvent.click(screen.getByRole("button", { name: "Validate import" }));

    expect(await screen.findByText("Invalid JSON.")).toBeInTheDocument();
    expect(createImport).not.toHaveBeenCalled();
  });
});
