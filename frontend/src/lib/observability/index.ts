// Frontend error monitoring entry point (R07-11).
//
// Monitoring is off unless NEXT_PUBLIC_SENTRY_DSN is set; then the client
// named by NEXT_PUBLIC_SENTRY_CLIENT loads on first use: "sdk" (default, the
// official @sentry/browser, sentry-sdk.ts) or "legacy" (the hand-rolled
// envelope client, sentry.ts, kept for one release). Both load on demand, so
// neither is part of any route's first load, and without a DSN nothing is
// imported or sent. Breadcrumbs added before the client is ready are queued.

import type { MonitoringBackend } from "@/lib/observability/sentry-sdk";
import type {
  FrontendBreadcrumb,
  FrontendObservabilityContext,
} from "@/lib/observability/types";
import { publicEnv } from "@/lib/public-env";

export { redactObservabilityValue } from "@/lib/observability/redaction";
export type {
  FrontendBreadcrumb,
  FrontendObservabilityContext,
  ObservabilityLevel,
} from "@/lib/observability/types";

const MAX_PENDING_BREADCRUMBS = 50;

export type FrontendMonitoringClient = "sdk" | "legacy";

let backendPromise: Promise<MonitoringBackend | null> | null = null;
let legacyReset: (() => void) | null = null;
const pendingBreadcrumbs: FrontendBreadcrumb[] = [];

function sentryDsn(): string | null {
  const value = publicEnv(
    "NEXT_PUBLIC_SENTRY_DSN",
    process.env.NEXT_PUBLIC_SENTRY_DSN,
  )?.trim();
  return value ? value : null;
}

/** "legacy" only when asked for; anything else is the SDK. */
export function frontendMonitoringClient(): FrontendMonitoringClient {
  const value = publicEnv(
    "NEXT_PUBLIC_SENTRY_CLIENT",
    process.env.NEXT_PUBLIC_SENTRY_CLIENT,
  );
  return value?.trim().toLowerCase() === "legacy" ? "legacy" : "sdk";
}

async function loadLegacyBackend(): Promise<MonitoringBackend | null> {
  const legacy = await import("@/lib/observability/sentry");
  legacyReset = legacy.resetFrontendBreadcrumbsForTesting;
  if (!legacy.isFrontendMonitoringEnabled()) return null;
  return {
    addBreadcrumb: legacy.pushFrontendBreadcrumb,
    captureException: legacy.captureFrontendException,
  };
}

async function loadSdkBackend(): Promise<MonitoringBackend | null> {
  const sdk = await import("@/lib/observability/sentry-sdk");
  return sdk.loadSentrySdkBackend();
}

function backend(): Promise<MonitoringBackend | null> {
  if (!backendPromise) {
    const load =
      frontendMonitoringClient() === "legacy"
        ? loadLegacyBackend
        : loadSdkBackend;
    backendPromise = load()
      .then((loaded) => {
        const queued = pendingBreadcrumbs.splice(0);
        if (loaded) for (const crumb of queued) loaded.addBreadcrumb(crumb);
        return loaded;
      })
      // Monitoring failures must never break user-facing behaviour.
      .catch(() => null);
  }
  return backendPromise;
}

export function isFrontendMonitoringEnabled(): boolean {
  return sentryDsn() !== null;
}

export function addFrontendBreadcrumb(breadcrumb: FrontendBreadcrumb): void {
  if (!isFrontendMonitoringEnabled()) return;
  const entry = {
    ...breadcrumb,
    timestamp: breadcrumb.timestamp ?? Date.now(),
  };
  pendingBreadcrumbs.push(entry);
  if (pendingBreadcrumbs.length > MAX_PENDING_BREADCRUMBS) {
    pendingBreadcrumbs.splice(
      0,
      pendingBreadcrumbs.length - MAX_PENDING_BREADCRUMBS,
    );
  }
  void backend().then((loaded) => {
    const index = pendingBreadcrumbs.indexOf(entry);
    if (index === -1) return;
    pendingBreadcrumbs.splice(index, 1);
    loaded?.addBreadcrumb(entry);
  });
}

export async function captureFrontendException(
  error: unknown,
  context?: FrontendObservabilityContext,
): Promise<void> {
  if (!isFrontendMonitoringEnabled()) return;
  try {
    const loaded = await backend();
    await loaded?.captureException(error, context);
  } catch {
    // Monitoring failures must never break user-facing behaviour.
  }
}

export function resetFrontendBreadcrumbsForTesting(): void {
  backendPromise = null;
  pendingBreadcrumbs.length = 0;
  legacyReset?.();
}
