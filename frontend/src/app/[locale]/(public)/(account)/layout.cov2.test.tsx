import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { setLocale } = vi.hoisted(() => ({ setLocale: vi.fn() }));

vi.mock("next-intl/server", () => ({ setRequestLocale: setLocale }));
vi.mock("next-intl", () => ({
  NextIntlClientProvider: ({
    children,
    locale,
    messages,
  }: {
    children: React.ReactNode;
    locale: string;
    messages: Record<string, unknown>;
  }) => (
    <div
      data-testid="provider"
      data-locale={locale}
      data-namespaces={Object.keys(messages).sort().join(",")}
    >
      {children}
    </div>
  ),
}));
vi.mock("next/navigation", () => ({
  notFound: () => {
    throw new Error("NEXT_NOT_FOUND");
  },
}));

import AccountLayout from "./layout";

describe("account layout", () => {
  beforeEach(() => setLocale.mockClear());

  it("provides locale and account namespaces for a valid locale", async () => {
    const element = await AccountLayout({
      children: <span>child</span>,
      params: Promise.resolve({ locale: "en" }),
    });
    render(element);
    const provider = screen.getByTestId("provider");
    expect(provider).toHaveAttribute("data-locale", "en");
    expect(provider.dataset.namespaces).toContain("authAccount");
    expect(screen.getByText("child")).toBeInTheDocument();
    expect(setLocale).toHaveBeenCalledWith("en");
  });

  it("calls notFound for an unsupported locale", async () => {
    await expect(
      AccountLayout({
        children: null,
        params: Promise.resolve({ locale: "xx" }),
      }),
    ).rejects.toThrow("NEXT_NOT_FOUND");
    expect(setLocale).not.toHaveBeenCalled();
  });
});
