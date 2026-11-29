import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("@/components/admin/AdminSafetyEvalPage", () => ({
  AdminSafetyEvalPage: () => <p>safety-evals-surface</p>,
}));

import AdminSafetyEvalsRoutePage from "@/app/(app)/admin/safety-evals/page";
import { generateMetadata as cookiesMetadata } from "@/app/[locale]/(public)/legal/cookies/page";
import { buildLocalizedPublicMetadata } from "@/lib/public-site/seo";

describe("admin safety evals route", () => {
  it("renders the safety evaluation surface", () => {
    render(<AdminSafetyEvalsRoutePage />);
    expect(screen.getByText("safety-evals-surface")).toBeInTheDocument();
  });
});

describe("cookie policy metadata", () => {
  it("builds localized metadata for the cookie policy path", async () => {
    const metadata = await cookiesMetadata({
      params: Promise.resolve({ locale: "de" }),
    });

    expect(metadata).toEqual(
      buildLocalizedPublicMetadata({
        locale: "de",
        seoKey: "cookies",
        path: "/legal/cookies",
      }),
    );
    expect(String(metadata.alternates?.canonical)).toContain("/legal/cookies");
  });
});
