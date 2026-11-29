import { render, screen } from "@testing-library/react";
import { Suspense } from "react";
import { describe, expect, it, vi } from "vitest";

const { applyLocale } = vi.hoisted(() => ({ applyLocale: vi.fn() }));

vi.mock("@/i18n/request-locale", () => ({
  useRequestLocale: applyLocale,
  setRequestLocaleFromParams: vi.fn(async () => undefined),
}));
vi.mock("@/components/public/PublicMarketingLayout", () => ({
  PublicMarketingLayout: ({
    children,
    pageLabel,
  }: {
    children: React.ReactNode;
    pageLabel: string;
  }) => (
    <div data-testid="layout" data-label={pageLabel}>
      {children}
    </div>
  ),
}));
vi.mock("@/components/public/pages/legal/PrivacyPolicyPage", () => ({
  PrivacyPolicyPage: () => <p>privacy body</p>,
}));
vi.mock("@/components/public/pages/SolutionDetailPage", () => ({
  SolutionDetailPage: ({ solution }: { solution: { slug: string } }) => (
    <p>solution {solution.slug}</p>
  ),
}));
vi.mock("next/navigation", () => ({
  notFound: () => {
    throw new Error("NEXT_NOT_FOUND");
  },
}));

import PrivacyPage, {
  generateMetadata as privacyMetadata,
} from "./legal/privacy/page";
import SolutionRoute, {
  generateMetadata as solutionMetadata,
  generateStaticParams,
} from "./solutions/[solutionSlug]/page";

describe("privacy route", () => {
  it("builds localized metadata from the awaited locale", async () => {
    const meta = await privacyMetadata({
      params: Promise.resolve({ locale: "en" }),
    });
    expect(meta.title).toBeTruthy();
    expect(meta.alternates?.canonical).toContain("/legal/privacy");
  });

  it("applies the request locale when route params are present", async () => {
    const params = Promise.resolve({ locale: "de" });
    await params;
    render(
      <Suspense fallback="loading">
        <PrivacyPage params={params} />
      </Suspense>,
    );
    expect(await screen.findByText("privacy body")).toBeInTheDocument();
    expect(applyLocale).toHaveBeenCalledWith(params);
    expect(screen.getByTestId("layout")).toHaveAttribute(
      "data-label",
      "Rudix privacy policy",
    );
  });
});

describe("solution detail route", () => {
  it("generates a param for every locale and solution", () => {
    const params = generateStaticParams();
    expect(params.length).toBeGreaterThan(0);
    expect(params).toContainEqual({ locale: "en", solutionSlug: "hr" });
  });

  it("indexes metadata for a known solution", async () => {
    const meta = await solutionMetadata({
      params: Promise.resolve({ locale: "en", solutionSlug: "hr" }),
    });
    expect(meta.alternates?.canonical).toContain("/solutions/hr");
    expect(meta.robots).not.toMatchObject({ index: false });
  });

  it("marks metadata noindex for an unknown solution", async () => {
    const meta = await solutionMetadata({
      params: Promise.resolve({ locale: "en", solutionSlug: "nope" }),
    });
    expect(meta.robots).toMatchObject({ index: false });
  });

  it("renders a known solution inside the marketing layout", async () => {
    const element = await SolutionRoute({
      params: Promise.resolve({ locale: "en", solutionSlug: "hr" }),
    });
    render(element);
    expect(screen.getByText("solution hr")).toBeInTheDocument();
    expect(screen.getByTestId("layout").dataset.label).toMatch(
      /solution page$/,
    );
  });

  it("calls notFound for an unknown solution", async () => {
    await expect(
      SolutionRoute({
        params: Promise.resolve({ locale: "en", solutionSlug: "nope" }),
      }),
    ).rejects.toThrow("NEXT_NOT_FOUND");
  });
});
