// Official Sentry browser SDK client (R07-11), the default since 0.9.0
// (NEXT_PUBLIC_SENTRY_CLIENT=sdk; "legacy" keeps sentry.ts for one release).
//
// index.ts imports this module on demand, and only when NEXT_PUBLIC_SENTRY_DSN
// is set; this module in turn imports @sentry/browser on demand. Without a DSN
// neither is downloaded and no request is made.
//
// Errors only: tracesSampleRate 0, no Replay, no performance or breadcrumb
// integrations, no automatic PII (dataCollection, the 11.x successor of
// sendDefaultPii: false). Every event and breadcrumb goes through
// redaction.ts. Events go to NEXT_PUBLIC_SENTRY_TUNNEL (a same-origin path the
// operator proxies to Sentry) when set, else to the DSN host.

import type { BrowserOptions } from "@sentry/browser";

import {
  scrubSentryBreadcrumb,
  scrubSentryEvent,
} from "@/lib/observability/redaction";
import type {
  FrontendBreadcrumb,
  FrontendObservabilityContext,
} from "@/lib/observability/types";
import { publicEnv } from "@/lib/public-env";

export type SentrySdkConfig = {
  dsn: string;
  environment: string;
  release: string | undefined;
  sampleRate: number;
  tunnel: string | undefined;
};

/** What index.ts calls on a loaded client (shared with the legacy client). */
export type MonitoringBackend = {
  addBreadcrumb(breadcrumb: FrontendBreadcrumb): void;
  captureException(
    error: unknown,
    context?: FrontendObservabilityContext,
  ): Promise<void>;
};

type SentryModule = typeof import("@sentry/browser");

function trimmed(value: string | undefined): string | undefined {
  const result = value?.trim();
  return result ? result : undefined;
}

function parseRate(value: string | undefined): number {
  const parsed = Number.parseFloat(value ?? "");
  return Number.isFinite(parsed) ? Math.max(0, Math.min(1, parsed)) : 1;
}

function isSameOriginPath(value: string): boolean {
  // Same rule as isSameOriginPath in config/build-env-validation.mjs.
  return /^\/(?!\/)[A-Za-z0-9._~\-/%]*$/.test(value);
}

export function readSentrySdkConfig(): SentrySdkConfig | null {
  const dsn = trimmed(
    publicEnv("NEXT_PUBLIC_SENTRY_DSN", process.env.NEXT_PUBLIC_SENTRY_DSN),
  );
  if (!dsn) return null;
  const tunnel = trimmed(
    publicEnv(
      "NEXT_PUBLIC_SENTRY_TUNNEL",
      process.env.NEXT_PUBLIC_SENTRY_TUNNEL,
    ),
  );
  return {
    dsn,
    environment:
      trimmed(
        publicEnv(
          "NEXT_PUBLIC_SENTRY_ENVIRONMENT",
          process.env.NEXT_PUBLIC_SENTRY_ENVIRONMENT,
        ),
      ) ??
      trimmed(process.env.NODE_ENV) ??
      "development",
    release: trimmed(
      publicEnv(
        "NEXT_PUBLIC_SENTRY_RELEASE",
        process.env.NEXT_PUBLIC_SENTRY_RELEASE,
      ),
    ),
    sampleRate: parseRate(
      publicEnv(
        "NEXT_PUBLIC_SENTRY_ERROR_SAMPLE_RATE",
        process.env.NEXT_PUBLIC_SENTRY_ERROR_SAMPLE_RATE,
      ),
    ),
    tunnel: tunnel && isSameOriginPath(tunnel) ? tunnel : undefined,
  };
}

/** Init options: errors only, minimal integrations, everything scrubbed. */
export function buildSentryInitOptions(
  sentry: Pick<
    SentryModule,
    | "eventFiltersIntegration"
    | "functionToStringIntegration"
    | "linkedErrorsIntegration"
    | "dedupeIntegration"
    | "globalHandlersIntegration"
  >,
  config: SentrySdkConfig,
): BrowserOptions {
  return {
    dsn: config.dsn,
    environment: config.environment,
    release: config.release,
    sampleRate: config.sampleRate,
    tracesSampleRate: 0,
    tunnel: config.tunnel,
    dataCollection: {
      userInfo: false,
      cookies: false,
      httpHeaders: false,
      httpBodies: [],
      urlQueryParams: false,
    },
    defaultIntegrations: false,
    integrations: [
      sentry.eventFiltersIntegration(),
      sentry.functionToStringIntegration(),
      sentry.linkedErrorsIntegration(),
      sentry.dedupeIntegration(),
      sentry.globalHandlersIntegration(),
    ],
    beforeSend: (event) => scrubSentryEvent(event),
    beforeBreadcrumb: (breadcrumb) => scrubSentryBreadcrumb(breadcrumb),
  };
}

function toScopeContext(context: FrontendObservabilityContext | undefined) {
  const tags: Record<string, string> = {};
  if (context?.feature) tags.feature = context.feature;
  if (context?.route) tags.route = context.route;
  if (context?.requestId) tags.request_id = context.requestId;
  if (context?.traceId) tags.trace_id = context.traceId;
  for (const [key, value] of Object.entries(context?.tags ?? {})) {
    if (value !== null && value !== undefined) tags[key] = String(value);
  }
  return {
    level: context?.level ?? "error",
    tags,
    extra: context?.extra ? { context: context.extra } : undefined,
  };
}

/** A backend over an initialised SDK module (exported for tests). */
export function createSdkBackend(
  sentry: Pick<SentryModule, "addBreadcrumb" | "captureException">,
): MonitoringBackend {
  return {
    addBreadcrumb(breadcrumb) {
      sentry.addBreadcrumb({
        category: breadcrumb.category,
        message: breadcrumb.message,
        level: breadcrumb.level ?? "info",
        data: breadcrumb.data,
        timestamp: (breadcrumb.timestamp ?? Date.now()) / 1_000,
      });
    },
    async captureException(error, context) {
      sentry.captureException(error, toScopeContext(context));
    },
  };
}

/**
 * Loads and initialises the SDK; null without a DSN or outside a browser.
 * `importSdk` is replaceable for tests.
 */
export async function loadSentrySdkBackend(
  importSdk: () => Promise<SentryModule> = () => import("@sentry/browser"),
): Promise<MonitoringBackend | null> {
  if (typeof window === "undefined") return null;
  const config = readSentrySdkConfig();
  if (!config) return null;
  const sentry = await importSdk();
  sentry.init(buildSentryInitOptions(sentry, config));
  return createSdkBackend(sentry);
}
