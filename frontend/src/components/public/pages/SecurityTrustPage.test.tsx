import { render, screen, within } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";

import { SecurityTrustPage } from "@/components/public/pages/SecurityTrustPage";
import en from "@/i18n/messages/en.json";

vi.mock("@/components/public/PublicActionLink", () => ({
  PublicActionLink: ({
    href,
    children,
    className,
  }: {
    href: string;
    children: ReactNode;
    className?: string;
  }) => (
    <a href={href} className={className}>
      {children}
    </a>
  ),
}));

const security = en.public.security;

function renderSecurity() {
  return render(
    <NextIntlClientProvider locale="en" messages={en}>
      <SecurityTrustPage />
    </NextIntlClientProvider>,
  );
}

describe("SecurityTrustPage", () => {
  it("renders the centered hero with three trust highlights", () => {
    renderSecurity();

    const hero = screen
      .getByRole("heading", { level: 1, name: security.hero.heading })
      .closest("section") as HTMLElement;

    for (const callout of [
      security.pillars.orgIsolationCallout,
      security.pillars.accessControlCallout,
      security.pillars.auditLogsCallout,
    ]) {
      expect(within(hero).getByText(callout)).toBeInTheDocument();
    }
  });

  it("renders all four core security pillars and the local LLM deployment pipeline", () => {
    renderSecurity();

    const pillars = screen.getByRole("region", {
      name: security.pillars.heading,
    });
    expect(within(pillars).getAllByRole("heading", { level: 3 })).toHaveLength(
      4,
    );

    const deployment = screen.getByRole("region", {
      name: security.deployment.heading,
    });
    const steps = within(deployment)
      .getAllByRole("heading", { level: 3 })
      .map((h) => h.textContent);
    expect(steps).toEqual([
      security.deployment.step1Title,
      security.deployment.step2Title,
      security.deployment.step3Title,
    ]);
    expect(
      within(deployment).getByText(security.deployment.step3Meta),
    ).toBeInTheDocument();
  });

  it("renders all four access and governance cards", () => {
    renderSecurity();

    const access = screen.getByRole("region", {
      name: security.accessGovernance.heading,
    });
    expect(within(access).getAllByRole("heading", { level: 3 })).toHaveLength(
      4,
    );
  });

  it("keeps the no-certification-claim wording", () => {
    renderSecurity();

    expect(
      screen.getByText(security.compliance.readiness2),
    ).toBeInTheDocument();
  });

  it("points every security contact CTA at the security contact", () => {
    renderSecurity();

    const links = screen.getAllByRole("link", {
      name: /Talk to Security|Request Security Review/,
    });
    expect(links.length).toBeGreaterThanOrEqual(3);
    for (const link of links) {
      expect(link).toHaveAttribute("href", "/contact");
    }
  });
});
