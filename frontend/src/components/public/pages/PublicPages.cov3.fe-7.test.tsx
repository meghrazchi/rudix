import { render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ChangelogPage } from "@/components/public/pages/ChangelogPage";
import { InternalKnowledgeSolutionPage } from "@/components/public/pages/InternalKnowledgeSolutionPage";
import { LegalPageLayout } from "@/components/public/pages/legal/LegalPageLayout";
import { MarketingPageTemplate } from "@/components/public/pages/MarketingPageTemplate";
import { SolutionDetailPage } from "@/components/public/pages/SolutionDetailPage";
import { StatusPage } from "@/components/public/pages/StatusPage";
import {
  IconCard,
  SiteCtaPanel,
  SiteSplitHero,
} from "@/components/public/site/SiteBlocks";
import { MockCitation, MockFrame } from "@/components/public/site/SiteMocks";
import type { PublicStatusSnapshot } from "@/lib/api/public-status";
import type { SolutionAudience } from "@/lib/public-site/solutions";

const intl = vi.hoisted(() => ({
  locale: "en",
  overrides: {} as Record<string, unknown>,
}));

const changelog = vi.hoisted(() => ({ fallback: [] as unknown[] }));

vi.mock("@/lib/public-site/changelog", () => ({
  getPublicChangelogEntries: () => changelog.fallback,
}));

// English messages with per-test overrides and a switchable locale.
vi.mock("next-intl", async (importOriginal) => {
  const actual = await importOriginal<typeof import("next-intl")>();
  const messages = (await import("@/i18n/messages/en.json")).default;
  type Translator = {
    (key: string, values?: Record<string, string | number>): string;
    raw: (key: string) => unknown;
  };
  return {
    ...actual,
    useLocale: () => intl.locale,
    useFormatter: () => ({ dateTime: (date: Date) => date.toISOString() }),
    useTranslations: (namespace: string) => {
      const real = actual.createTranslator({
        locale: "en",
        messages: messages as Record<string, unknown>,
        namespace,
      }) as unknown as Translator;
      const translate = ((key, values) =>
        (intl.overrides[`${namespace}.${key}`] as string | undefined) ??
        real(key, values)) as Translator;
      translate.raw = (key) =>
        intl.overrides[`${namespace}.${key}`] ?? real.raw(key);
      return translate;
    },
  };
});

beforeEach(() => {
  intl.locale = "en";
  intl.overrides = {};
  changelog.fallback = [];
});

const baseSolution: SolutionAudience = {
  slug: "hr",
  name: "Test Assistant",
  shortLabel: "Testers",
  routePath: "/solutions/hr",
  teamLabel: "Quality",
  painPoint: "Answers are slow.",
  rudixWorkflow: "Centralize the documents.",
  exampleQuestions: ["What changed?"],
  summary: "Faster answers.",
};

describe("SolutionDetailPage optional sections", () => {
  it("omits every optional section for a minimal solution", () => {
    render(<SolutionDetailPage solution={baseSolution} />);

    for (const name of [
      "Common document sources",
      "Measurable outcomes",
      "Usage note",
      "Related solutions",
    ]) {
      expect(screen.queryByRole("heading", { name })).not.toBeInTheDocument();
    }
    expect(
      screen.getByText("Are answers grounded in internal sources?"),
    ).toBeInTheDocument();
  });

  it("renders all optional sections with workflow fallbacks", () => {
    render(
      <SolutionDetailPage
        solution={{
          ...baseSolution,
          documentSources: ["Test plans"],
          workflowSteps: [{ title: "Upload plans", description: "Add files." }],
          outcomes: ["Fewer repeats"],
          riskNote: "Verify before release.",
          relatedSlugs: ["support", "missing" as never],
          faqItems: [{ question: "Own question?", answer: "Own answer." }],
        }}
      />,
    );

    expect(screen.getByText("Test plans")).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: "How Testers teams use Rudix" }),
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        "A repeatable process from first upload to consistently answered questions.",
      ),
    ).toBeInTheDocument();
    expect(screen.getByText("Fewer repeats")).toBeInTheDocument();
    expect(screen.getByText("Verify before release.")).toBeInTheDocument();
    expect(screen.getByText("Own question?")).toBeInTheDocument();
    const related = screen
      .getByRole("heading", { name: "Related solutions" })
      .closest("section") as HTMLElement;
    // The unknown slug is dropped.
    expect(within(related).getAllByRole("listitem")).toHaveLength(1);
    expect(within(related).getByRole("link")).toHaveAttribute(
      "href",
      "/solutions/support",
    );
  });

  it("prefers the solution's own workflow heading", () => {
    render(
      <SolutionDetailPage
        solution={{
          ...baseSolution,
          workflowSteps: [{ title: "Step", description: "Do it." }],
          workflowTitle: "Our flow",
          workflowDescription: "Custom description.",
        }}
      />,
    );

    expect(
      screen.getByRole("heading", { name: "Our flow" }),
    ).toBeInTheDocument();
    expect(screen.getByText("Custom description.")).toBeInTheDocument();
  });

  it.each([[[]], [["missing" as never]]])(
    "hides related solutions for slugs %j",
    (relatedSlugs) => {
      render(
        <SolutionDetailPage solution={{ ...baseSolution, relatedSlugs }} />,
      );

      expect(
        screen.queryByRole("heading", { name: "Related solutions" }),
      ).not.toBeInTheDocument();
    },
  );
});

function incident(title: string, overrides: Record<string, unknown> = {}) {
  return {
    title,
    status: "investigating",
    severity: "critical",
    kind: "incident",
    affected_services: [],
    message: "Details.",
    started_at: "2026-11-20T08:00:00.000Z",
    resolved_at: null,
    ...overrides,
  };
}

describe("StatusPage fallbacks", () => {
  it("assumes operational when there is neither data nor an error", () => {
    render(<StatusPage snapshot={null} loadError={null} />);

    expect(screen.getByText("Operational")).toBeInTheDocument();
    expect(
      screen.getByText("Rudix status information is currently unavailable."),
    ).toBeInTheDocument();
  });

  it("maps severities and fills in missing incident details", () => {
    render(
      <StatusPage
        snapshot={
          {
            generated_at: "not a date",
            overall_status: "outage",
            headline: "Major outage",
            summary: "Down.",
            uptime_notice: "No SLA implied.",
            components: [
              {
                key: "api",
                label: "API",
                status: "outage",
                summary: "Unavailable",
                affected_services: [],
                updated_at: "2026-11-20T09:00:00.000Z",
              },
            ],
            current_incidents: [
              incident("Critical one", {
                message: null,
                started_at: "garbage",
              }),
              incident("Low one", { severity: "low" }),
              incident("Odd one", { severity: "info" }),
            ],
            scheduled_maintenance: [],
            recent_history: [incident("Old one")],
          } as unknown as PublicStatusSnapshot
        }
        loadError={null}
      />,
    );

    const card = (title: string) =>
      within(
        screen
          .getByRole("heading", { name: title })
          .closest("article") as HTMLElement,
      );
    expect(card("Critical one").getByText("Outage")).toBeInTheDocument();
    expect(
      card("Critical one").getByText("Update pending."),
    ).toBeInTheDocument();
    expect(card("Critical one").getByText("Recently")).toBeInTheDocument();
    expect(
      card("Critical one").getByText("All public services"),
    ).toBeInTheDocument();
    expect(card("Low one").getByText("Degraded")).toBeInTheDocument();
    expect(card("Odd one").getByText("Unknown")).toBeInTheDocument();
    expect(
      card("API").getByText("Updated 2026-11-20T09:00:00.000Z"),
    ).toBeInTheDocument();
    expect(card("Old one").getByText("Open")).toBeInTheDocument();
  });
});

describe("ChangelogPage release sources", () => {
  it("uses translated releases and hides an empty link row", () => {
    intl.overrides["public.changelog.releases"] = [
      {
        version: "v9.9.9",
        date: "November 1, 2026",
        milestone: "Translated milestone",
        sourceTag: "v9.9.9",
        sourceMilestone: "Translated milestone",
        summary: "Translated summary",
        categories: [{ title: "Added", items: ["Translated item"] }],
        links: [],
      },
    ];
    const { container } = render(<ChangelogPage />);

    expect(
      screen.getByRole("heading", { level: 3, name: "v9.9.9" }),
    ).toBeInTheDocument();
    const entry = screen
      .getByText("Translated item")
      .closest("article") as HTMLElement;
    expect(within(entry).queryByRole("link")).not.toBeInTheDocument();
    expect(container.querySelector("aside")).toHaveTextContent("v9.9.9");
  });

  it("omits the latest release panel when there are no releases", () => {
    const { container } = render(<ChangelogPage />);

    expect(container.querySelector("#changelog-hero-title")).not.toBeNull();
    expect(
      screen.queryByRole("heading", { level: 3, name: /^v\d/ }),
    ).not.toBeInTheDocument();
    expect(container.querySelector("aside")).toBeNull();
  });
});

describe("InternalKnowledgeSolutionPage heading", () => {
  it.each(["phrase that is absent", ""])(
    "renders the plain heading when the highlight is %j",
    (highlight) => {
      intl.overrides["public.internalKnowledge.hero.headingHighlight"] =
        highlight;
      render(<InternalKnowledgeSolutionPage />);

      const heading = screen.getByRole("heading", { level: 1 });
      expect(heading).toHaveTextContent(
        "Your team's knowledge, instantly accessible.",
      );
      expect(heading.querySelector("span")).toBeNull();
    },
  );
});

describe("LegalPageLayout", () => {
  const sections = [{ heading: "!!!", body: <p>Clause</p> }];

  it("anchors a symbol-only heading by its position", () => {
    render(
      <LegalPageLayout
        title="Terms"
        version="1"
        effectiveDate="2026-11-01"
        sections={sections}
      />,
    );

    expect(screen.getByRole("link", { name: "!!!" })).toHaveAttribute(
      "href",
      "#legal-1",
    );
    expect(
      screen.queryByText(
        "This document is currently available in English only.",
      ),
    ).not.toBeInTheDocument();
  });

  it("notes the English-only text for other locales", () => {
    intl.locale = "de";
    render(
      <LegalPageLayout
        title="Terms"
        version="1"
        effectiveDate="2026-11-01"
        sections={sections}
      />,
    );

    expect(
      screen.getByText("This document is currently available in English only."),
    ).toBeInTheDocument();
  });
});

describe("MarketingPageTemplate", () => {
  it("assembles the supplied copy with the shared calls to action", () => {
    render(
      <MarketingPageTemplate
        heroBadge="Badge"
        heroTitle="Hero title"
        heroDescription="Hero description"
        featureTitle="Feature title"
        featureDescription="Feature description"
        features={[
          { icon: "security", title: "Feature one", description: "Safe." },
        ]}
        workflowTitle="Workflow title"
        workflowDescription="Workflow description"
        workflowSteps={[{ title: "Step one", description: "Begin." }]}
        faqTitle="FAQ title"
        faqs={[{ question: "Why?", answer: "Because." }]}
      />,
    );

    for (const name of [
      "Hero title",
      "Feature title",
      "Feature one",
      "Workflow title",
      "FAQ title",
      "Build with Rudix",
    ]) {
      expect(screen.getByRole("heading", { name })).toBeInTheDocument();
    }
    expect(
      screen.getByRole("link", { name: "Contact Sales" }),
    ).toBeInTheDocument();
  });
});

describe("site building blocks", () => {
  it("leaves out optional actions and descriptions", () => {
    const { container } = render(
      <>
        <SiteSplitHero
          id="hero"
          badge="Badge"
          title="Title"
          description="Description"
        />
        <SiteCtaPanel
          id="cta"
          title="Closing"
          primary={{ label: "Start", href: "/start" }}
        />
      </>,
    );

    expect(screen.getAllByRole("link")).toHaveLength(1);
    expect(screen.getByRole("link")).toHaveAttribute("href", "/start");
    expect(container.querySelectorAll("p")).toHaveLength(2);
  });

  it("renders a card footer", () => {
    render(
      <ul>
        <IconCard
          icon="chat"
          title="Card"
          body="Body"
          footer={<span>Footer note</span>}
        />
      </ul>,
    );

    expect(screen.getByRole("listitem")).toHaveTextContent("Footer note");
  });

  it("exposes a labelled mock and numbers citations", () => {
    render(
      <MockFrame label="Product preview">
        <MockCitation n={3} />
      </MockFrame>,
    );

    const frame = screen.getByRole("figure", { name: "Product preview" });
    expect(frame).not.toHaveAttribute("aria-hidden");
    expect(frame.querySelector("sup")).toHaveTextContent("3");
  });
});
