import { render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import en from "@/i18n/messages/en.json";

import SecurityPage, { generateMetadata } from "./page";

const originalEnv = { ...process.env };
const security = en.public.security;

describe("Security public page", () => {
  beforeEach(() => {
    process.env = { ...originalEnv };
    delete process.env.NEXT_PUBLIC_PUBLIC_DOCS_URL;
    delete process.env.NEXT_PUBLIC_HELP_DOCS_URL;
  });

  afterEach(() => {
    process.env = { ...originalEnv };
  });

  it("renders security and trust sections with route CTAs", () => {
    render(<SecurityPage />);

    expect(
      screen.getByRole("heading", {
        level: 1,
        name: security.hero.heading,
      }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: security.pillars.heading }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: security.deployment.heading }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: security.accessGovernance.heading }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("heading", {
        level: 2,
        name: security.compliance.heading,
      }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: security.faq.title }),
    ).toBeInTheDocument();

    expect(
      screen.getByRole("link", { name: new RegExp(security.hero.primaryCta) }),
    ).toHaveAttribute("href", "/contact");
    expect(
      screen.getByRole("link", { name: security.hero.secondaryCta }),
    ).toHaveAttribute("href", "#security-pillars");
    expect(
      screen.getAllByRole("link", { name: /Talk to Security/ })[0],
    ).toHaveAttribute("href", "/contact");
    expect(
      screen.getAllByRole("link", { name: "Request Demo" }).length,
    ).toBeGreaterThanOrEqual(1);
  });

  it("defines localized SEO metadata for /security", async () => {
    const metadata = await generateMetadata({
      params: Promise.resolve({ locale: "es" }),
    });

    expect(metadata.title).toBe(
      "Seguridad y confianza para IA documental privada",
    );
    expect(metadata.alternates?.canonical).toContain("/es/security");
  });
});
