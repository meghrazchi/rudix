import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import {
  FaqSection,
  FeatureGridSection,
  FinalCtaBand,
  HeroSection,
  MetricsTrustStrip,
  TestimonialPlaceholderSection,
  WorkflowStripSection,
  type PublicFeatureItem,
} from "@/components/public/sections/PublicSections";

const ICONS: PublicFeatureItem["icon"][] = [
  "pipeline",
  "ingestion",
  "evaluation",
  "security",
  "governance",
  "speed",
];

describe("HeroSection", () => {
  it("renders the badge, actions, image and caption", () => {
    const { container } = render(
      <HeroSection
        badge="New"
        title="Ask your documents"
        description="Grounded answers."
        actions={[
          { label: "Start", href: "/contact" },
          { label: "Learn more", href: "/product", variant: "secondary" },
        ]}
        imageSrc="/preview.png"
        imageAlt="Product screenshot"
        imageCaption="The chat view"
      />,
    );

    expect(screen.getByText("New")).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { level: 1, name: "Ask your documents" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Start" })).toHaveClass(
      "bg-[#3a35e8]",
    );
    expect(screen.getByRole("link", { name: "Learn more" })).toHaveClass(
      "bg-white",
    );
    expect(
      screen.getByRole("img", { name: "Product screenshot" }),
    ).toBeInTheDocument();
    expect(container.querySelector("figcaption")).toHaveTextContent(
      "The chat view",
    );
  });

  it("omits the optional badge and figure", () => {
    const { container } = render(
      <HeroSection title="Plain" description="Text" actions={[]} />,
    );
    expect(container.querySelector("figure")).toBeNull();
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
  });

  it("uses a default alt text and no caption", () => {
    const { container } = render(
      <HeroSection
        title="Plain"
        description="Text"
        actions={[]}
        imageSrc="/preview.png"
      />,
    );
    expect(
      screen.getByRole("img", { name: "Rudix product preview" }),
    ).toBeInTheDocument();
    expect(container.querySelector("figcaption")).toBeNull();
  });
});

describe("FeatureGridSection", () => {
  const items = ICONS.map((icon) => ({
    icon,
    title: `${icon} title`,
    description: `${icon} description`,
  }));

  it("draws a distinct decorative icon for each feature kind", () => {
    const { container } = render(
      <FeatureGridSection title="Features" description="All" items={items} />,
    );

    const icons = Array.from(container.querySelectorAll("article svg"));
    expect(icons).toHaveLength(6);
    expect(new Set(icons.map((svg) => svg.innerHTML)).size).toBe(6);
    for (const svg of icons) {
      expect(svg).toHaveAttribute("aria-hidden", "true");
    }
    expect(
      screen.getByRole("region", { name: "Features" }),
    ).not.toHaveAttribute("id");
    expect(screen.getByRole("heading", { level: 2 })).toHaveAttribute(
      "id",
      "feature-grid-title",
    );
  });

  it("derives the heading id from the section id", () => {
    render(
      <FeatureGridSection
        title="Security"
        description="Safe"
        items={[]}
        sectionId="security"
      />,
    );
    const region = screen.getByRole("region", { name: "Security" });
    expect(region).toHaveAttribute("id", "security");
    expect(region).toHaveAttribute("aria-labelledby", "security-title");
  });
});

describe("content sections", () => {
  it("lists trust labels", () => {
    render(<MetricsTrustStrip heading="Trusted by" labels={["A", "B"]} />);
    const region = screen.getByRole("region", { name: "Trust and adoption" });
    expect(region).toHaveTextContent("Trusted by");
    expect(region).toHaveTextContent("A");
    expect(region).toHaveTextContent("B");
  });

  it("numbers workflow steps in order", () => {
    render(
      <WorkflowStripSection
        title="How it works"
        description="Steps"
        steps={[
          { title: "Upload", description: "Add files" },
          { title: "Ask", description: "Type a question" },
        ]}
      />,
    );
    const steps = screen.getAllByRole("listitem");
    expect(steps).toHaveLength(2);
    expect(steps[0]).toHaveTextContent("Step 1");
    expect(steps[0]).toHaveTextContent("Upload");
    expect(steps[1]).toHaveTextContent("Step 2");
  });

  it("quotes the customer perspective", () => {
    render(
      <TestimonialPlaceholderSection quote="It helps" source="A customer" />,
    );
    expect(screen.getByText("“It helps”")).toBeInTheDocument();
    expect(screen.getByText("A customer")).toBeInTheDocument();
  });

  it("renders every question with its answer", () => {
    const { container } = render(
      <FaqSection
        title="FAQ"
        items={[
          { question: "Is it safe?", answer: "Yes." },
          { question: "Is it fast?", answer: "Also yes." },
        ]}
      />,
    );
    expect(container.querySelectorAll("details")).toHaveLength(2);
    expect(screen.getByText("Is it safe?").tagName).toBe("SUMMARY");
    expect(screen.getByText("Also yes.")).toBeInTheDocument();
  });

  it("links both calls to action, opening external ones in a new tab", () => {
    render(
      <FinalCtaBand
        title="Ready?"
        description="Talk to us"
        primaryLabel="Contact"
        primaryHref="/contact"
        secondaryLabel="Docs"
        secondaryHref="https://docs.example.test"
      />,
    );
    const primary = screen.getByRole("link", { name: "Contact" });
    expect(primary).toHaveAttribute("href", "/contact");
    expect(primary).not.toHaveAttribute("target");
    const secondary = screen.getByRole("link", { name: "Docs" });
    expect(secondary).toHaveAttribute("target", "_blank");
    expect(secondary).toHaveAttribute("rel", "noreferrer noopener");
  });
});
