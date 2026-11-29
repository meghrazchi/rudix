import { isValidElement, type ReactElement } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { serverMock, notFoundMock } = vi.hoisted(() => ({
  serverMock: { setRequestLocale: vi.fn() },
  notFoundMock: vi.fn(() => {
    throw new Error("NEXT_NOT_FOUND");
  }),
}));

vi.mock("next-intl/server", () => serverMock);
vi.mock("next/navigation", () => ({ notFound: notFoundMock }));

import { NextIntlClientProvider } from "next-intl";

import { PUBLIC_NAMESPACES } from "@/i18n/namespaces";

import LoginLayout from "./layout";

type ProviderElement = ReactElement<{
  locale: string;
  messages: Record<string, unknown>;
  children: unknown;
}>;

beforeEach(() => {
  serverMock.setRequestLocale.mockReset();
  notFoundMock.mockClear();
});

describe("login layout", () => {
  it("provides the public namespaces plus authMfa for a valid locale", async () => {
    const child = <p>sign in</p>;
    const element = (await LoginLayout({
      children: child,
      params: Promise.resolve({ locale: "de" }),
    })) as ProviderElement;

    expect(isValidElement(element)).toBe(true);
    expect(element.type).toBe(NextIntlClientProvider);
    expect(serverMock.setRequestLocale).toHaveBeenCalledWith("de");
    expect(element.props.locale).toBe("de");
    expect(element.props.children).toBe(child);
    const keys = Object.keys(element.props.messages);
    expect(keys).toContain("authMfa");
    for (const namespace of PUBLIC_NAMESPACES) {
      expect(keys).toContain(namespace);
    }
    expect(keys).not.toContain("admin");
  });

  it("answers not-found for an unsupported locale without setting it", async () => {
    await expect(
      LoginLayout({
        children: null,
        params: Promise.resolve({ locale: "xx" }),
      }),
    ).rejects.toThrow("NEXT_NOT_FOUND");
    expect(notFoundMock).toHaveBeenCalledTimes(1);
    expect(serverMock.setRequestLocale).not.toHaveBeenCalled();
  });
});
