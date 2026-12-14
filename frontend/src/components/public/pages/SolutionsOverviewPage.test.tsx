import { render, screen, within } from "@testing-library/react";
import * as nextIntl from "next-intl";
import { NextIntlClientProvider } from "next-intl";
import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";

import { SolutionsOverviewPage } from "@/components/public/pages/SolutionsOverviewPage";
import { PatternCard } from "@/components/public/site/PatternCard";
import { SolutionsQuestionMatrixSection } from "@/components/public/solutions/SolutionsQuestionMatrixSection";
import en from "@/i18n/messages/en.json";

vi.mock("@/components/public/PublicActionLink", () => ({
  PublicActionLink: ({
    href,
    children,
    className,
    ariaLabel,
  }: {
    href: string;
    children: ReactNode;
    className?: string;
    ariaLabel?: string;
  }) => (
    <a href={href} className={className} aria-label={ariaLabel}>
      {children}
    </a>
  ),
}));

function renderSolutions() {
  return render(
    <NextIntlClientProvider locale="en" messages={en}>
      <SolutionsOverviewPage />
    </NextIntlClientProvider>,
  );
}

describe("SolutionsOverviewPage", () => {
  it("renders the breadcrumb inside the hero section so the backdrop starts from the top", () => {
    renderSolutions();

    const hero = screen.getByRole("region", {
      name: en.public.solutions.hero.heading,
    });

    expect(within(hero).getByRole("navigation")).toBeInTheDocument();
  });

  it("renders the three enterprise use-case groups with four balanced items each", () => {
    renderSolutions();

    const section = screen.getByRole("region", {
      name: en.public.solutions.cards.heading,
    });

    for (const group of [
      "Knowledge & Operations",
      "Legal & Compliance",
      "Customer & Revenue",
    ]) {
      expect(
        within(section).getByRole("heading", { level: 3, name: group }),
      ).toBeInTheDocument();
    }

    const links = within(section).getAllByRole("link");
    expect(links).toHaveLength(12);
    expect(links.map((link) => link.getAttribute("href"))).toEqual([
      "/solutions/internal-knowledge",
      "/solutions/hr",
      "/solutions/operations",
      "/solutions/research",
      "/solutions/legal",
      "/solutions/compliance",
      "/solutions/procurement",
      "/solutions/risk-audit",
      "/solutions/sales",
      "/solutions/support",
      "/solutions/client-portal",
      "/solutions/customer-success",
    ]);
  });

  it("renders the split shared value section with all four pillars and workspace image", () => {
    renderSolutions();

    const section = screen.getByRole("region", {
      name: en.public.solutions.crossValue.heading,
    });

    for (const title of [
      en.public.solutions.crossValue.secureUploadTitle,
      en.public.solutions.crossValue.citationBackedTitle,
      en.public.solutions.crossValue.evaluationQualityTitle,
      en.public.solutions.crossValue.governanceTitle,
    ]) {
      expect(
        within(section).getByRole("heading", { level: 3, name: title }),
      ).toBeInTheDocument();
    }

    expect(
      within(section).getByRole("img", {
        name: en.public.solutions.crossValue.imageAlt,
      }),
    ).toBeInTheDocument();
  });

  it("renders the continuous improvement workflow cycle with all four stages", () => {
    renderSolutions();

    const section = screen.getByRole("region", {
      name: en.public.solutions.workflowStrip.title,
    });

    expect(
      within(section).getByRole("img", {
        name: en.public.solutions.workflowStrip.cycleDiagramAria,
      }),
    ).toBeInTheDocument();
    expect(
      within(section).getByText(en.public.solutions.workflowStrip.cycleLabel),
    ).toBeInTheDocument();

    for (const heading of ["Collect", "Prepare", "Answer", "Improve"]) {
      expect(
        within(section).getByRole("heading", { level: 3, name: heading }),
      ).toBeInTheDocument();
    }
  });

  it("renders the example question matrix with queries and retrieval outputs", () => {
    renderSolutions();

    const section = screen.getByRole("region", {
      name: en.public.solutions.questionMatrix.heading,
    });

    const table = within(section).getByRole("table");
    const rows = within(table).getAllByRole("row");
    expect(rows).toHaveLength(5);

    expect(
      within(table).getByText("Hybrid search · Exact section citation"),
    ).toBeInTheDocument();
    expect(
      within(table).getByText("Cross-document chaining · Cross-doc synthesis"),
    ).toBeInTheDocument();
    expect(
      within(table).getByText(
        "JSON/Table extraction · Structured table output",
      ),
    ).toBeInTheDocument();
    expect(
      within(table).getByText(
        "Contextual LLM verification · Compliance gap check",
      ),
    ).toBeInTheDocument();
  });

  it("applies balanced top and bottom spacing to the closing workflow CTA box", () => {
    renderSolutions();

    const ctaSection = screen.getByRole("region", {
      name: en.public.solutions.cta.heading,
    });

    expect(ctaSection).toHaveClass("py-20", "lg:py-28");
    expect(
      within(ctaSection).getByText(en.public.solutions.cta.description),
    ).toBeInTheDocument();
    expect(
      within(ctaSection).getByRole("link", {
        name: new RegExp(en.public.solutions.cta.primaryCta),
      }),
    ).toHaveAttribute("href", "/contact");
    expect(
      within(ctaSection).getByRole("link", {
        name: en.public.solutions.cta.secondaryCta,
      }),
    ).toHaveAttribute("href", "/product");
  });

  it("preserves localized custom quotes and plain strings in the question matrix", () => {
    const overrides: Record<string, string> = {
      singleHopQuery: "«Quelle est la politique de congés ?»",
      multiHopQuery: "“How do renewals map to SLAs?”",
      structuralQuery: "„Welche Fristen gelten?“",
      reasoningQuery: "Plain unquoted compliance question",
    };
    const baseTranslator = nextIntl.useTranslations(
      "public.solutions.questionMatrix",
    );
    const spy = vi
      .spyOn(nextIntl, "useTranslations")
      .mockImplementationOnce(
        (() => (key: string) =>
          overrides[key] ??
          baseTranslator(key as never)) as typeof nextIntl.useTranslations,
      );

    render(<SolutionsQuestionMatrixSection />);
    spy.mockRestore();

    expect(
      screen.getByText("«Quelle est la politique de congés ?»"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("“How do renewals map to SLAs?”"),
    ).toBeInTheDocument();
    expect(screen.getByText("„Welche Fristen gelten?“")).toBeInTheDocument();
    expect(
      screen.getByText("Plain unquoted compliance question"),
    ).toBeInTheDocument();
  });

  it("renders PatternCard cleanly without an icon or badge", () => {
    render(
      <ul>
        <PatternCard
          pattern="dots"
          title="Plain card"
          description="No icon or badge needed."
        />
      </ul>,
    );

    expect(
      screen.getByRole("heading", { level: 3, name: "Plain card" }),
    ).toBeInTheDocument();
    expect(screen.getByText("No icon or badge needed.")).toBeInTheDocument();
  });
});
