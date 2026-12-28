import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

const { useRequestLocaleMock } = vi.hoisted(() => ({
  useRequestLocaleMock: vi.fn(),
}));

vi.mock("@/i18n/request-locale", () => ({
  useRequestLocale: useRequestLocaleMock,
}));

function stub(testId: string) {
  function Stub() {
    return <div data-testid={testId} />;
  }
  return Stub;
}

vi.mock("@/components/connectors/ConnectorNewPage", () => ({
  ConnectorNewPage: ({ providerKey }: { providerKey: string }) => (
    <div data-testid="connector-new">{providerKey}</div>
  ),
}));
vi.mock("@/components/public/PublicMarketingLayout", () => ({
  PublicMarketingLayout: ({
    children,
    pageLabel,
  }: {
    children: React.ReactNode;
    pageLabel: string;
  }) => (
    <main aria-label={pageLabel} data-testid="layout">
      {children}
    </main>
  ),
}));
vi.mock("@/components/public/pages/legal/DataProcessingAddendumPage", () => ({
  DataProcessingAddendumPage: stub("dpa-body"),
}));

import ConnectorNewRoute from "./(app)/connectors/new/[providerKey]/page";
import DpaPage, {
  generateMetadata as dpaMetadata,
} from "./[locale]/(public)/legal/dpa/page";

describe("thin route pages", () => {
  it("decodes the provider key on the connector wizard route", async () => {
    render(
      await ConnectorNewRoute({
        params: Promise.resolve({ providerKey: "google%20drive" }),
        searchParams: Promise.resolve({}),
      }),
    );
    expect(screen.getByTestId("connector-new")).toHaveTextContent(
      "google drive",
    );
  });

  it("renders the DPA page and sets the request locale", () => {
    const params = Promise.resolve({ locale: "de" });
    render(<DpaPage params={params} />);
    expect(useRequestLocaleMock).toHaveBeenCalledWith(params);
    expect(screen.getByTestId("layout")).toHaveAttribute(
      "aria-label",
      "Rudix data processing addendum",
    );
    expect(screen.getByTestId("dpa-body")).toBeInTheDocument();
  });

  it("defines localized metadata for the DPA page", async () => {
    const metadata = await dpaMetadata({
      params: Promise.resolve({ locale: "fr" }),
    });
    expect(metadata.alternates?.canonical).toContain("/fr/legal/dpa");
  });
});
