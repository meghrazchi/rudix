// Literal build-time reads for the keys src/lib/runtime-config.ts reads from the env object
// that publicEnvSource() returns (src/lib/build-public-env.test.ts checks the list).
//
// Next.js replaces only literal `process.env.NEXT_PUBLIC_*` references in the browser
// bundle. Reading `env.NAME` or `env[key]` from `process.env` gets nothing in the browser,
// so in build mode these settings fell back to their defaults (the API URL became
// http://localhost:8000/api/v1). Other public keys are read through publicEnv(), which is
// already given the literal build value.

/** Read at call time, so tests that change process.env see the change. */
export function buildPublicEnv(): Record<string, string | undefined> {
  return {
    NEXT_PUBLIC_ANALYTICS_ENABLED: process.env.NEXT_PUBLIC_ANALYTICS_ENABLED,
    NEXT_PUBLIC_API_URL: process.env.NEXT_PUBLIC_API_URL,
    NEXT_PUBLIC_APP_URL: process.env.NEXT_PUBLIC_APP_URL,
    NEXT_PUBLIC_AUTH_PROVIDER: process.env.NEXT_PUBLIC_AUTH_PROVIDER,
    NEXT_PUBLIC_CHAT_FEEDBACK_ENABLED:
      process.env.NEXT_PUBLIC_CHAT_FEEDBACK_ENABLED,
    NEXT_PUBLIC_CHAT_RICH_ANSWERS: process.env.NEXT_PUBLIC_CHAT_RICH_ANSWERS,
    NEXT_PUBLIC_DEPLOYMENT_ENV: process.env.NEXT_PUBLIC_DEPLOYMENT_ENV,
    NEXT_PUBLIC_ENVIRONMENT: process.env.NEXT_PUBLIC_ENVIRONMENT,
    NEXT_PUBLIC_FEATURE_COLLECTIONS_ENABLED:
      process.env.NEXT_PUBLIC_FEATURE_COLLECTIONS_ENABLED,
    NEXT_PUBLIC_FEATURE_DEVELOPER_MODE:
      process.env.NEXT_PUBLIC_FEATURE_DEVELOPER_MODE,
    NEXT_PUBLIC_FEATURE_EXPORTS_ENABLED:
      process.env.NEXT_PUBLIC_FEATURE_EXPORTS_ENABLED,
    NEXT_PUBLIC_FEATURE_UNAVAILABLE_BACKEND_ENDPOINTS:
      process.env.NEXT_PUBLIC_FEATURE_UNAVAILABLE_BACKEND_ENDPOINTS,
    NEXT_PUBLIC_MATOMO_SITE_ID: process.env.NEXT_PUBLIC_MATOMO_SITE_ID,
    NEXT_PUBLIC_MATOMO_URL: process.env.NEXT_PUBLIC_MATOMO_URL,
    NEXT_PUBLIC_SENTRY_ENVIRONMENT: process.env.NEXT_PUBLIC_SENTRY_ENVIRONMENT,
  };
}
