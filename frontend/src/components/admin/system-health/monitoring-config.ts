import type { SignalLimits } from "@/components/admin/system-health/risk-signals";
import { publicEnv } from "@/lib/public-env";

export type MonitoringTool = { key: string; href: string };

function numberOr(value: string | undefined, fallback: number): number {
  const parsed = Number.parseFloat(value ?? "");
  return Number.isFinite(parsed) ? parsed : fallback;
}

export function signalLimits(): SignalLimits {
  return {
    confidence: numberOr(
      publicEnv(
        "NEXT_PUBLIC_MONITORING_LOW_CONFIDENCE_THRESHOLD",
        process.env.NEXT_PUBLIC_MONITORING_LOW_CONFIDENCE_THRESHOLD,
      ),
      0.65,
    ),
    latencyMs: numberOr(
      publicEnv(
        "NEXT_PUBLIC_MONITORING_HIGH_LATENCY_MS_THRESHOLD",
        process.env.NEXT_PUBLIC_MONITORING_HIGH_LATENCY_MS_THRESHOLD,
      ),
      2000,
    ),
  };
}

/** Tools of this deployment; only web addresses and own pages are linked. */
export function monitoringTools(): MonitoringTool[] {
  const addresses: [string, string | undefined][] = [
    [
      "monitoring",
      publicEnv(
        "NEXT_PUBLIC_ADMIN_MONITORING_URL",
        process.env.NEXT_PUBLIC_ADMIN_MONITORING_URL,
      ),
    ],
    [
      "sentry",
      publicEnv("NEXT_PUBLIC_SENTRY_URL", process.env.NEXT_PUBLIC_SENTRY_URL),
    ],
    [
      "logs",
      publicEnv("NEXT_PUBLIC_LOGS_URL", process.env.NEXT_PUBLIC_LOGS_URL),
    ],
    [
      "metrics",
      publicEnv("NEXT_PUBLIC_METRICS_URL", process.env.NEXT_PUBLIC_METRICS_URL),
    ],
    [
      "tracing",
      publicEnv("NEXT_PUBLIC_TRACING_URL", process.env.NEXT_PUBLIC_TRACING_URL),
    ],
  ];
  return addresses.flatMap(([key, value]) => {
    const href = (value ?? "").trim();
    return /^(\/|https?:\/\/)/i.test(href) ? [{ key, href }] : [];
  });
}
