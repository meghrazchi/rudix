import { afterEach, describe, expect, it, vi } from "vitest";

import {
  assertFrontendRuntimeConfigForBuild,
  getFrontendRuntimeConfig,
  getFrontendRuntimeConfigErrors,
  isChatRichAnswersEnabled,
  parseFrontendRuntimeConfig,
} from "@/lib/runtime-config";

const BASE = {
  NEXT_PUBLIC_API_URL: "http://api.local:8000/",
  NEXT_PUBLIC_APP_URL: "http://app.local:3000",
} as unknown as NodeJS.ProcessEnv;

function env(extra: Record<string, string>): NodeJS.ProcessEnv {
  return { ...BASE, ...extra } as NodeJS.ProcessEnv;
}

afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

describe("parseFrontendRuntimeConfig flags and auth provider", () => {
  it("parses boolean flags, falling back on unknown or blank values", () => {
    const { config } = parseFrontendRuntimeConfig(
      env({
        NEXT_PUBLIC_FEATURE_DEVELOPER_MODE: " YES ",
        NEXT_PUBLIC_FEATURE_EXPORTS_ENABLED: "off",
        NEXT_PUBLIC_FEATURE_COLLECTIONS_ENABLED: "maybe",
        NEXT_PUBLIC_ANALYTICS_ENABLED: "   ",
        NEXT_PUBLIC_CHAT_FEEDBACK_ENABLED: "1",
      }),
    );
    expect(config.features.developerMode).toBe(true);
    expect(config.features.exports).toBe(false);
    expect(config.features.collectionsEnabled).toBe(true);
    expect(config.features.analyticsEnabled).toBe(true);
    expect(config.features.feedback).toBe(true);
    expect(config.features.unavailableBackendEndpoints).toBe(true);
  });

  it("normalizes the auth provider and keeps the raw value", () => {
    expect(
      parseFrontendRuntimeConfig(env({ NEXT_PUBLIC_AUTH_PROVIDER: "Clerk" }))
        .config,
    ).toMatchObject({ authProvider: "clerk", authProviderRaw: "clerk" });
    expect(
      parseFrontendRuntimeConfig(env({ NEXT_PUBLIC_AUTH_PROVIDER: "APP" }))
        .config.authProvider,
    ).toBe("app");
    expect(
      parseFrontendRuntimeConfig(env({ NEXT_PUBLIC_AUTH_PROVIDER: "Okta" }))
        .config,
    ).toMatchObject({ authProvider: "other", authProviderRaw: "okta" });
    expect(parseFrontendRuntimeConfig(BASE).config).toMatchObject({
      authProvider: "other",
      authProviderRaw: "",
    });
  });

  it("reads Matomo settings and trims blanks to null", () => {
    const { config } = parseFrontendRuntimeConfig(
      env({
        NEXT_PUBLIC_MATOMO_URL: " https://m.example ",
        NEXT_PUBLIC_MATOMO_SITE_ID: " ",
      }),
    );
    expect(config.analytics).toEqual({
      matomoUrl: "https://m.example",
      matomoSiteId: null,
    });
  });
});

describe("deployment environment and URL validation", () => {
  it("resolves the deployment environment through the fallback chain", () => {
    const pick = (extra: Record<string, string>) =>
      parseFrontendRuntimeConfig(env(extra)).config;
    expect(
      pick({ NEXT_PUBLIC_DEPLOYMENT_ENV: "Test" }).deploymentEnvironment,
    ).toBe("test");
    expect(pick({ NEXT_PUBLIC_ENVIRONMENT: "development" })).toMatchObject({
      deploymentEnvironment: "development",
    });
    expect(pick({ NEXT_PUBLIC_SENTRY_ENVIRONMENT: "preview" })).toMatchObject({
      deploymentEnvironment: "other",
      deploymentEnvironmentRaw: "preview",
    });
    expect(pick({}).deploymentEnvironmentRaw).toBe("");
  });

  it("reports missing, malformed and non-http URLs", () => {
    const missing = parseFrontendRuntimeConfig({} as NodeJS.ProcessEnv);
    expect(missing.errors).toEqual([
      "NEXT_PUBLIC_API_URL is required and must be an absolute http(s) URL.",
      "NEXT_PUBLIC_APP_URL is required and must be an absolute http(s) URL.",
    ]);
    const bad = parseFrontendRuntimeConfig({
      NEXT_PUBLIC_API_URL: "not a url",
      NEXT_PUBLIC_APP_URL: "ftp://files.example.com",
    } as unknown as NodeJS.ProcessEnv);
    expect(bad.errors).toEqual([
      "NEXT_PUBLIC_API_URL must be a valid absolute URL.",
      "NEXT_PUBLIC_APP_URL must use http:// or https://.",
    ]);
  });

  it("requires https and non-loopback hosts in staging and production", () => {
    const errors = getFrontendRuntimeConfigErrors(
      env({ NEXT_PUBLIC_DEPLOYMENT_ENV: "production" }),
    );
    expect(errors).toContain(
      "NEXT_PUBLIC_API_URL must use https:// when NEXT_PUBLIC_DEPLOYMENT_ENV is staging or production.",
    );
    const loopback = getFrontendRuntimeConfigErrors({
      NEXT_PUBLIC_API_URL: "https://localhost:8000",
      NEXT_PUBLIC_APP_URL: "https://[::1]:3000",
      NEXT_PUBLIC_DEPLOYMENT_ENV: "staging",
    } as unknown as NodeJS.ProcessEnv);
    expect(loopback).toEqual([
      "NEXT_PUBLIC_API_URL must not point to localhost when NEXT_PUBLIC_DEPLOYMENT_ENV is staging or production.",
      "NEXT_PUBLIC_APP_URL must not point to localhost when NEXT_PUBLIC_DEPLOYMENT_ENV is staging or production.",
    ]);
    expect(
      getFrontendRuntimeConfigErrors({
        NEXT_PUBLIC_API_URL: "https://api.example.com",
        NEXT_PUBLIC_APP_URL: "https://app.example.com",
        NEXT_PUBLIC_DEPLOYMENT_ENV: "production",
      } as unknown as NodeJS.ProcessEnv),
    ).toEqual([]);
  });

  it("treats loopback variants as local hosts", () => {
    for (const host of [
      "http://app.localhost",
      "http://0.0.0.0",
      "http://127.0.0.2",
    ]) {
      expect(
        getFrontendRuntimeConfigErrors({
          NEXT_PUBLIC_API_URL: host,
          NEXT_PUBLIC_APP_URL: host,
          NEXT_PUBLIC_DEPLOYMENT_ENV: "production",
        } as unknown as NodeJS.ProcessEnv).some((e) =>
          e.includes("must not point to localhost"),
        ),
      ).toBe(true);
    }
  });
});

describe("public origin fallback", () => {
  const local = {
    NEXT_PUBLIC_API_URL: "http://localhost:8000",
    NEXT_PUBLIC_APP_URL: "http://localhost:3000",
  } as unknown as NodeJS.ProcessEnv;

  it("maps the staging origin to the staging API", () => {
    const { config, errors } = parseFrontendRuntimeConfig(local, {
      publicOrigin: "https://staging.getrudix.com",
    });
    expect(config.deploymentEnvironment).toBe("staging");
    expect(config.apiUrl).toMatch(/^https:\/\//);
    expect(config.apiUrl).not.toContain("localhost");
    expect(errors).toEqual([]);
  });

  it("maps the production origins to the production API", () => {
    for (const origin of ["https://getrudix.com", "https://www.getrudix.com"]) {
      const { config } = parseFrontendRuntimeConfig(local, {
        publicOrigin: origin,
      });
      expect(config.deploymentEnvironment).toBe("production");
    }
  });

  it("ignores unknown, loopback, non-http and malformed origins", () => {
    for (const origin of [
      "https://other.example.com",
      "http://localhost:3000",
      "ftp://getrudix.com",
      "not a url",
      "   ",
      null,
    ]) {
      expect(
        parseFrontendRuntimeConfig(local, { publicOrigin: origin }).config
          .apiUrl,
      ).toBe("http://localhost:8000");
    }
  });

  it("keeps explicit non-loopback URLs even on a known origin", () => {
    const { config } = parseFrontendRuntimeConfig(
      {
        NEXT_PUBLIC_API_URL: "https://api.custom.example",
        NEXT_PUBLIC_APP_URL: "https://app.custom.example",
      } as unknown as NodeJS.ProcessEnv,
      { publicOrigin: "https://getrudix.com" },
    );
    expect(config.apiUrl).toBe("https://api.custom.example");
    expect(config.deploymentEnvironment).toBe("other");
  });

  it("uses the browser origin in getFrontendRuntimeConfig", () => {
    const config = getFrontendRuntimeConfig(local);
    expect(config.apiUrl).toBe("http://localhost:8000");
    vi.stubGlobal("window", undefined);
    expect(getFrontendRuntimeConfig(local).apiUrl).toBe(
      "http://localhost:8000",
    );
  });
});

describe("assert and rich answers flag", () => {
  it("throws a readable error for invalid configuration", () => {
    expect(() =>
      assertFrontendRuntimeConfigForBuild({} as NodeJS.ProcessEnv),
    ).toThrow(
      /Invalid frontend runtime configuration\.\n- NEXT_PUBLIC_API_URL/,
    );
    expect(() => assertFrontendRuntimeConfigForBuild(BASE)).not.toThrow();
  });

  it("defaults rich answers on and honours an explicit off", () => {
    expect(isChatRichAnswersEnabled()).toBe(true);
    vi.stubEnv("NEXT_PUBLIC_CHAT_RICH_ANSWERS", "false");
    expect(isChatRichAnswersEnabled()).toBe(false);
  });
});
