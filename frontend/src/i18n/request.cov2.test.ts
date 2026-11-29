import { beforeEach, describe, expect, it, vi } from "vitest";

const { cookiesMock, loadMessagesMock } = vi.hoisted(() => ({
  cookiesMock: vi.fn(),
  loadMessagesMock: vi.fn(async (locale: string) => ({ marker: locale })),
}));

vi.mock("next/headers", () => ({ cookies: cookiesMock }));
vi.mock("next-intl/server", () => ({
  getRequestConfig: (
    factory: (args: {
      requestLocale: Promise<string | undefined>;
    }) => Promise<unknown>,
  ) => factory,
}));
vi.mock("./messages", () => ({ loadMessages: loadMessagesMock }));

import requestConfig from "./request";

type Factory = (args: {
  requestLocale: Promise<string | undefined>;
}) => Promise<{ locale: string; messages: unknown }>;
const factory = requestConfig as unknown as Factory;

function cookieStore(value: string | undefined) {
  return { get: () => (value === undefined ? undefined : { value }) };
}

describe("i18n request config", () => {
  beforeEach(() => {
    cookiesMock.mockReset();
    loadMessagesMock.mockClear();
  });

  it("uses the URL locale without reading cookies", async () => {
    const result = await factory({ requestLocale: Promise.resolve("fr") });
    expect(result).toEqual({ locale: "fr", messages: { marker: "fr" } });
    expect(cookiesMock).not.toHaveBeenCalled();
  });

  it("falls back to a valid locale cookie", async () => {
    cookiesMock.mockResolvedValue(cookieStore("es"));
    const result = await factory({ requestLocale: Promise.resolve("xx") });
    expect(result.locale).toBe("es");
    expect(loadMessagesMock).toHaveBeenCalledWith("es");
  });

  it("falls back to the default locale for an invalid cookie", async () => {
    cookiesMock.mockResolvedValue(cookieStore("zz"));
    const result = await factory({ requestLocale: Promise.resolve(undefined) });
    expect(result.locale).toBe("en");
  });

  it("falls back to the default locale when no cookie is set", async () => {
    cookiesMock.mockResolvedValue(cookieStore(undefined));
    const result = await factory({ requestLocale: Promise.resolve(undefined) });
    expect(result.locale).toBe("en");
  });
});
