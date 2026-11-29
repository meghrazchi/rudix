import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  contactFormSchema,
  ContactSubmissionError,
  resolveContactSubmissionConfig,
  submitContactForm,
  type ContactSubmissionConfig,
} from "@/lib/public-site/contact";
import type { PublicSiteLinks } from "@/lib/public-site/links";

const originalEnv = { ...process.env };

const CONTACT_KEYS = [
  "NEXT_PUBLIC_API_URL",
  "NEXT_PUBLIC_CONTACT_SUBMIT_API_URL",
  "NEXT_PUBLIC_CONTACT_SUBMIT_MAILTO",
  "NEXT_PUBLIC_CONTACT_SUBMIT_EXTERNAL_URL",
  "NEXT_PUBLIC_CONTACT_SCHEDULER_URL",
  "NEXT_PUBLIC_CONTACT_CAPTCHA_PROVIDER",
  "NEXT_PUBLIC_CONTACT_CAPTCHA_SITE_KEY",
  "NEXT_PUBLIC_SUPPORT_EMAIL",
];

function links(over: Partial<PublicSiteLinks> = {}): PublicSiteLinks {
  return {
    contact: "/contact",
    requestDemo: "/contact",
    ...over,
  } as PublicSiteLinks;
}

function config(
  over: Partial<ContactSubmissionConfig> = {},
): ContactSubmissionConfig {
  return {
    mode: "unavailable",
    apiEndpoint: null,
    mailtoAddress: null,
    externalSubmitUrl: null,
    schedulerUrl: null,
    captchaProvider: null,
    captchaSiteKey: null,
    ...over,
  };
}

function values(over: Record<string, unknown> = {}) {
  return {
    fullName: "Alex Rivera",
    workEmail: "alex@example.com",
    company: "Rudix Labs",
    roleTitle: "Architect",
    useCase: "RAG quality",
    teamSize: "51-250",
    message: "We need a demo focused on citations.",
    consentAccepted: true,
    ...over,
  };
}

beforeEach(() => {
  process.env = { ...originalEnv };
  for (const key of CONTACT_KEYS) delete process.env[key];
});

afterEach(() => {
  vi.unstubAllGlobals();
  process.env = { ...originalEnv };
});

describe("contactFormSchema", () => {
  it("requires consent with a field-level issue", () => {
    const result = contactFormSchema.safeParse(
      values({ consentAccepted: false }),
    );
    expect(result.success).toBe(false);
    if (!result.success) {
      expect(result.error.issues).toHaveLength(1);
      expect(result.error.issues[0].path).toEqual(["consentAccepted"]);
      expect(result.error.issues[0].message).toBe(
        "Consent is required before submitting the request.",
      );
    }
  });

  it("reports field validation messages", () => {
    const result = contactFormSchema.safeParse(
      values({ fullName: "A", workEmail: "nope", message: "short" }),
    );
    expect(result.success).toBe(false);
    if (!result.success) {
      const messages = result.error.issues.map((i) => i.message);
      expect(messages).toContain("Full name must be at least 2 characters");
      expect(messages).toContain("Enter a valid work email address");
      expect(messages).toContain("Message must be at least 10 characters");
    }
  });

  it("trims values and defaults the honeypot", () => {
    const parsed = contactFormSchema.parse(values({ fullName: "  Alex  " }));
    expect(parsed.fullName).toBe("Alex");
    expect(parsed.honeypot).toBe("");
  });
});

describe("resolveContactSubmissionConfig", () => {
  it("treats whitespace-only env values as unset and uses the default api", () => {
    process.env.NEXT_PUBLIC_CONTACT_SUBMIT_API_URL = "   ";
    process.env.NEXT_PUBLIC_CONTACT_SUBMIT_MAILTO = "  ";
    const result = resolveContactSubmissionConfig(links());
    expect(result.apiEndpoint).toMatch(/\/contact$/);
    expect(result.mode).toBe("api");
  });

  it("keeps an explicit mailto: href and a non-email value as is", () => {
    process.env.NEXT_PUBLIC_CONTACT_SUBMIT_MAILTO = "mailto:a@b.co";
    expect(resolveContactSubmissionConfig(links()).mailtoAddress).toBe(
      "mailto:a@b.co",
    );
    process.env.NEXT_PUBLIC_CONTACT_SUBMIT_MAILTO = "https://form.test/x";
    expect(resolveContactSubmissionConfig(links()).mailtoAddress).toBe(
      "https://form.test/x",
    );
  });

  it("falls back to a mailto contact link", () => {
    const result = resolveContactSubmissionConfig(
      links({ contact: "mailto:hello@rudix.test" }),
    );
    expect(result).toMatchObject({
      mode: "mailto",
      mailtoAddress: "mailto:hello@rudix.test",
      apiEndpoint: null,
    });
  });

  it("prefers the configured external submit url over the demo link", () => {
    process.env.NEXT_PUBLIC_CONTACT_SUBMIT_EXTERNAL_URL = "https://x.test/book";
    process.env.NEXT_PUBLIC_CONTACT_SCHEDULER_URL = "https://x.test/sched";
    process.env.NEXT_PUBLIC_CONTACT_CAPTCHA_PROVIDER = "turnstile";
    process.env.NEXT_PUBLIC_CONTACT_CAPTCHA_SITE_KEY = "site-key";
    const result = resolveContactSubmissionConfig(
      links({ requestDemo: "https://demo.test" }),
    );
    expect(result).toMatchObject({
      mode: "external",
      externalSubmitUrl: "https://x.test/book",
      schedulerUrl: "https://x.test/sched",
      captchaProvider: "turnstile",
      captchaSiteKey: "site-key",
      apiEndpoint: null,
    });
  });

  it("uses the external demo link as scheduler when none is configured", () => {
    const result = resolveContactSubmissionConfig(
      links({ requestDemo: "https://demo.test" }),
    );
    expect(result.schedulerUrl).toBe("https://demo.test");
    expect(result.mode).toBe("external");
  });
});

describe("submitContactForm", () => {
  it("sends the api payload with normalized team size and captcha token", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValue(new Response("{}", { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    const result = await submitContactForm(
      values({ teamSize: "12 people", captchaToken: "  tok  " }),
      config({ mode: "api", apiEndpoint: "https://api.test/contact" }),
    );
    expect(result).toEqual({
      channel: "api",
      redirectTo: null,
      successMessage: "Thanks. We will contact you shortly.",
    });
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("https://api.test/contact");
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body as string)).toMatchObject({
      team_size: "custom",
      captcha_token: "tok",
      consent_accepted: true,
      source: "public_contact_page",
    });
  });

  it("sends a null captcha token when none is provided", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValue(new Response("{}", { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    await submitContactForm(
      values(),
      config({ mode: "api", apiEndpoint: "https://api.test/contact" }),
    );
    const init = fetchMock.mock.calls[0][1] as RequestInit;
    expect(JSON.parse(init.body as string).captcha_token).toBeNull();
  });

  it("returns a fake success for honeypot submissions without calling the api", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    const result = await submitContactForm(
      values({ honeypot: "bot" }),
      config({ mode: "api", apiEndpoint: "https://api.test/contact" }),
    );
    expect(result.successMessage).toBe("Thanks. Your request was received.");
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it.each([
    [400, "validation_failure"],
    [422, "validation_failure"],
    [429, "rate_limited"],
    [502, "network_failure"],
    [503, "network_failure"],
    [504, "network_failure"],
    [500, "unknown"],
  ])("maps http %i to %s", async (status, kind) => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(new Response("{}", { status })),
    );
    await expect(
      submitContactForm(
        values(),
        config({ mode: "api", apiEndpoint: "https://api.test/contact" }),
      ),
    ).rejects.toMatchObject({ kind, name: "ContactSubmissionError" });
  });

  it("maps a network failure to a safe error without leaking the cause", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("secret host")));
    const promise = submitContactForm(
      values(),
      config({ mode: "api", apiEndpoint: "https://api.test/contact" }),
    );
    await expect(promise).rejects.toMatchObject({ kind: "network_failure" });
    await expect(promise).rejects.not.toMatchObject({
      safeMessage: expect.stringContaining("secret"),
    });
  });

  it("appends mailto parameters with & when the address has a query", async () => {
    const result = await submitContactForm(
      values(),
      config({ mode: "mailto", mailtoAddress: "mailto:s@x.co?cc=a@b.co" }),
    );
    expect(result.channel).toBe("mailto");
    expect(result.redirectTo).toContain("mailto:s@x.co?cc=a@b.co&subject=");
    expect(result.redirectTo).toContain(
      encodeURIComponent("Company: Rudix Labs"),
    );
  });

  it("throws not_configured when no channel is available", async () => {
    await expect(submitContactForm(values(), config())).rejects.toBeInstanceOf(
      ContactSubmissionError,
    );
    await expect(submitContactForm(values(), config())).rejects.toMatchObject({
      kind: "not_configured",
    });
    await expect(
      submitContactForm(values(), config({ mode: "api" })),
    ).rejects.toMatchObject({ kind: "not_configured" });
  });

  it("rejects invalid input via schema parse", async () => {
    await expect(
      submitContactForm(values({ consentAccepted: false }), config()),
    ).rejects.toThrow();
  });
});
