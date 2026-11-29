import { act, fireEvent, render, screen } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  ConsentProvider,
  useConsentContext,
} from "@/components/consent/ConsentProvider";
import { CookiePreferencesModal } from "@/components/consent/CookiePreferencesModal";
import { CONSENT_POLICY_VERSION, type ConsentDecisions } from "@/lib/consent";
import { renderWithProviders } from "@/test/render";

const CONSENT_STORAGE_KEY = "rudix.consent.v1";

const runtime = vi.hoisted(() => ({
  analytics: { matomoUrl: null, matomoSiteId: null } as {
    matomoUrl: string | null;
    matomoSiteId: string | null;
  },
  analyticsEnabled: true,
}));

vi.mock("@/lib/runtime-config", () => ({
  getFrontendRuntimeConfig: () => ({
    analytics: runtime.analytics,
    features: { analyticsEnabled: runtime.analyticsEnabled },
  }),
}));

vi.mock("next/script", () => ({
  default: ({
    id,
    src,
    children,
  }: {
    id?: string;
    src?: string;
    children?: ReactNode;
  }) => (
    <script data-testid={id ?? "ga-src"} data-src={src}>
      {children}
    </script>
  ),
}));

function Probe() {
  const ctx = useConsentContext();
  return (
    <div>
      <span data-testid="state">
        {JSON.stringify({
          loaded: ctx.isLoaded,
          responded: ctx.hasResponded,
          decisions: ctx.decisions,
          open: ctx.preferencesOpen,
        })}
      </span>
      <button onClick={ctx.acceptAll}>accept</button>
      <button onClick={ctx.rejectNonEssential}>reject</button>
      <button onClick={() => ctx.updateDecisions({ functional: true })}>
        update
      </button>
      <button onClick={ctx.openPreferences}>open</button>
      <button onClick={ctx.closePreferences}>close</button>
    </div>
  );
}

function state() {
  return JSON.parse(screen.getByTestId("state").textContent ?? "{}");
}

async function renderProvider() {
  const view = render(
    <ConsentProvider>
      <Probe />
    </ConsentProvider>,
  );
  await act(async () => {
    await Promise.resolve();
  });
  return view;
}

describe("ConsentProvider", () => {
  const originalGa = process.env.NEXT_PUBLIC_GA_ID;

  beforeEach(() => {
    window.localStorage.clear();
    delete process.env.NEXT_PUBLIC_GA_ID;
    runtime.analytics = { matomoUrl: null, matomoSiteId: null };
    runtime.analyticsEnabled = true;
  });

  afterEach(() => {
    window.localStorage.clear();
    if (originalGa === undefined) delete process.env.NEXT_PUBLIC_GA_ID;
    else process.env.NEXT_PUBLIC_GA_ID = originalGa;
  });

  it("throws when the hook is used outside the provider", () => {
    const spy = vi.spyOn(console, "error").mockImplementation(() => {});
    expect(() => render(<Probe />)).toThrow(
      "useConsentContext must be used within ConsentProvider",
    );
    spy.mockRestore();
  });

  it("starts with default decisions when nothing is stored", async () => {
    await renderProvider();
    expect(state()).toEqual({
      loaded: true,
      responded: false,
      decisions: { functional: true, analytics: false },
      open: false,
    });
  });

  it("restores a stored record with the current policy version", async () => {
    window.localStorage.setItem(
      CONSENT_STORAGE_KEY,
      JSON.stringify({
        policyVersion: CONSENT_POLICY_VERSION,
        timestamp: 1,
        decisions: { functional: true, analytics: true },
      }),
    );
    await renderProvider();
    expect(state()).toMatchObject({
      responded: true,
      decisions: { functional: true, analytics: true },
    });
  });

  it("ignores a stored record from another policy version", async () => {
    window.localStorage.setItem(
      CONSENT_STORAGE_KEY,
      JSON.stringify({
        policyVersion: "old-version",
        timestamp: 1,
        decisions: { functional: true, analytics: true },
      }),
    );
    await renderProvider();
    expect(state()).toMatchObject({
      loaded: true,
      responded: false,
      decisions: { functional: true, analytics: false },
    });
  });

  it("accepts all, rejects, updates, and persists each choice", async () => {
    await renderProvider();
    fireEvent.click(screen.getByText("open"));
    expect(state().open).toBe(true);
    fireEvent.click(screen.getByText("close"));
    expect(state().open).toBe(false);

    fireEvent.click(screen.getByText("open"));
    fireEvent.click(screen.getByText("accept"));
    expect(state()).toMatchObject({
      responded: true,
      open: false,
      decisions: { functional: true, analytics: true },
    });
    const stored = JSON.parse(
      window.localStorage.getItem(CONSENT_STORAGE_KEY) ?? "{}",
    );
    expect(stored.policyVersion).toBe(CONSENT_POLICY_VERSION);
    expect(stored.decisions).toEqual({ functional: true, analytics: true });
    expect(typeof stored.timestamp).toBe("number");

    fireEvent.click(screen.getByText("reject"));
    expect(state().decisions).toEqual({ functional: false, analytics: false });

    fireEvent.click(screen.getByText("update"));
    expect(state().decisions).toEqual({ functional: true, analytics: false });
    expect(
      JSON.parse(window.localStorage.getItem(CONSENT_STORAGE_KEY) ?? "{}")
        .decisions,
    ).toEqual({ functional: true, analytics: false });
  });

  it("loads no analytics scripts without consent or configuration", async () => {
    process.env.NEXT_PUBLIC_GA_ID = "G-TEST123";
    await renderProvider();
    expect(screen.queryByTestId("ga-src")).not.toBeInTheDocument();
    expect(screen.queryByTestId("rudix-matomo-init")).not.toBeInTheDocument();
  });

  it("loads Google Analytics once analytics consent is granted", async () => {
    process.env.NEXT_PUBLIC_GA_ID = "  G-TEST123  ";
    await renderProvider();
    fireEvent.click(screen.getByText("accept"));
    expect(screen.getByTestId("ga-src").dataset.src).toBe(
      "https://www.googletagmanager.com/gtag/js?id=G-TEST123",
    );
    expect(screen.getByTestId("rudix-ga-init").textContent).toContain(
      "gtag('config','G-TEST123')",
    );
  });

  it("does not load analytics when the feature flag is off", async () => {
    process.env.NEXT_PUBLIC_GA_ID = "G-TEST123";
    runtime.analytics = {
      matomoUrl: "https://m.example.com",
      matomoSiteId: "3",
    };
    runtime.analyticsEnabled = false;
    await renderProvider();
    fireEvent.click(screen.getByText("accept"));
    expect(screen.queryByTestId("ga-src")).not.toBeInTheDocument();
    expect(screen.queryByTestId("rudix-matomo-init")).not.toBeInTheDocument();
  });

  it("loads Matomo with a normalized tracker URL after consent", async () => {
    runtime.analytics = {
      matomoUrl: "https://m.example.com/",
      matomoSiteId: "7",
    };
    await renderProvider();
    expect(screen.queryByTestId("rudix-matomo-init")).not.toBeInTheDocument();
    fireEvent.click(screen.getByText("accept"));
    const script = screen.getByTestId("rudix-matomo-init").textContent ?? "";
    expect(script).toContain("var u='https://m.example.com/';");
    expect(script).toContain("_paq.push(['setSiteId','7'])");
    expect(screen.queryByTestId("ga-src")).not.toBeInTheDocument();
  });

  it("needs both a Matomo URL and site id", async () => {
    runtime.analytics = {
      matomoUrl: "https://m.example.com",
      matomoSiteId: null,
    };
    await renderProvider();
    fireEvent.click(screen.getByText("accept"));
    expect(screen.queryByTestId("rudix-matomo-init")).not.toBeInTheDocument();
  });

  it("treats a blank GA id as not configured", async () => {
    process.env.NEXT_PUBLIC_GA_ID = "   ";
    await renderProvider();
    fireEvent.click(screen.getByText("accept"));
    expect(screen.queryByTestId("ga-src")).not.toBeInTheDocument();
  });
});

describe("CookiePreferencesModal analytics row", () => {
  const originalGa = process.env.NEXT_PUBLIC_GA_ID;

  afterEach(() => {
    if (originalGa === undefined) delete process.env.NEXT_PUBLIC_GA_ID;
    else process.env.NEXT_PUBLIC_GA_ID = originalGa;
  });

  function renderModal(onSave: (d: Partial<ConsentDecisions>) => void) {
    return renderWithProviders(
      <CookiePreferencesModal
        isOpen
        decisions={{ functional: false, analytics: false }}
        onClose={vi.fn()}
        onAcceptAll={vi.fn()}
        onRejectNonEssential={vi.fn()}
        onSave={onSave}
      />,
    );
  }

  it("shows a toggleable analytics switch when GA is configured", () => {
    process.env.NEXT_PUBLIC_GA_ID = "G-TEST123";
    const onSave = vi.fn();
    renderModal(onSave);
    const toggle = screen.getByRole("switch", { name: /analytics/i });
    expect(toggle).toHaveAttribute("aria-checked", "false");
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-checked", "true");
    fireEvent.click(screen.getByRole("button", { name: /save preferences/i }));
    expect(onSave).toHaveBeenCalledWith({ functional: false, analytics: true });
  });

  it("hides the analytics switch for a blank GA id", () => {
    process.env.NEXT_PUBLIC_GA_ID = "   ";
    renderModal(vi.fn());
    expect(
      screen.queryByRole("switch", { name: /analytics/i }),
    ).not.toBeInTheDocument();
  });

  it("closes when the backdrop is clicked", () => {
    const onClose = vi.fn();
    const { container } = renderWithProviders(
      <CookiePreferencesModal
        isOpen
        decisions={{ functional: false, analytics: false }}
        onClose={onClose}
        onAcceptAll={vi.fn()}
        onRejectNonEssential={vi.fn()}
        onSave={vi.fn()}
      />,
    );
    const backdrop = container.querySelector("div[aria-hidden='true']");
    expect(backdrop).not.toBeNull();
    fireEvent.click(backdrop as Element);
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});
