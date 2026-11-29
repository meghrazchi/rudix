// Plain ES module (no TypeScript) so next.config.ts can import it during
// `next build`, where src/*.ts cannot be loaded.

import { isProductionLikeEnvironment } from "./deployment-env.mjs";

function isLoopbackPublicHost(host) {
  const normalized = host.toLowerCase().replace(/^\[|\]$/g, "");
  return (
    normalized === "localhost" ||
    normalized.endsWith(".localhost") ||
    normalized === "::1" ||
    normalized === "0.0.0.0" ||
    normalized.startsWith("127.")
  );
}

export const DEV_ONLY_FLAGS = [
  "NEXT_PUBLIC_AUTH_LOCAL_FALLBACK",
  "NEXT_PUBLIC_AUTH_SIGNUP_LOCAL_FALLBACK",
  // Makes /admin/error-probe throw on purpose (route boundary e2e, R07-08).
  "NEXT_PUBLIC_E2E_ERROR_PROBE",
];

export const DEV_ONLY_SECRETS = [
  "NEXT_PUBLIC_AUTH_LOCAL_PASSWORD",
  "NEXT_PUBLIC_AUTH_SIGNUP_LOCAL_PASSWORD",
  "NEXT_PUBLIC_AUTH_DEFAULT_ACCESS_TOKEN",
  "NEXT_PUBLIC_AUTH_DEFAULT_REFRESH_TOKEN",
];

/**
 * Validate build-time public configuration. Never echoes variable values.
 * @param {Record<string, string | undefined>} env
 * @returns {string[]} human-readable errors (empty when valid)
 */
export function validateBuildEnvironment(env) {
  const errors = [];
  const isProductionLike = isProductionLikeEnvironment(env);

  for (const key of ["NEXT_PUBLIC_API_URL", "NEXT_PUBLIC_APP_URL"]) {
    const val = (env[key] ?? "").trim();
    if (!val) {
      errors.push(`${key} is required and must be an absolute http(s) URL.`);
    } else {
      try {
        const { protocol, hostname } = new URL(val);
        if (protocol !== "http:" && protocol !== "https:") {
          errors.push(`${key} must use http:// or https://.`);
        }
        if (isProductionLike && protocol !== "https:") {
          errors.push(
            `${key} must use https:// when NEXT_PUBLIC_DEPLOYMENT_ENV is staging or production.`,
          );
        }
        if (isProductionLike && isLoopbackPublicHost(hostname)) {
          errors.push(
            `${key} must not point to localhost when NEXT_PUBLIC_DEPLOYMENT_ENV is staging or production.`,
          );
        }
      } catch {
        errors.push(`${key} must be a valid absolute URL.`);
      }
    }
  }

  errors.push(...validateDeliveryEnvironment(env, isProductionLike));
  errors.push(...validateClientFeatureEnvironment(env));

  if (isProductionLike) {
    for (const key of DEV_ONLY_FLAGS) {
      if ((env[key] ?? "").trim().toLowerCase() === "true") {
        errors.push(
          `${key} is development-only and must not be enabled in staging or production builds.`,
        );
      }
    }
    for (const key of DEV_ONLY_SECRETS) {
      if ((env[key] ?? "").trim()) {
        errors.push(
          `${key} is development-only and must be empty in staging or production builds.`,
        );
      }
    }
  }
  return errors;
}

const BOOLEAN_FLAG_VALUES = [
  "1",
  "0",
  "true",
  "false",
  "yes",
  "no",
  "on",
  "off",
];

/**
 * True for a same-origin absolute path such as /monitoring/sentry: one leading
 * slash, no scheme or host, no query, fragment, backslash or whitespace.
 * @param {string} value
 * @returns {boolean}
 */
export function isSameOriginPath(value) {
  return /^\/(?!\/)[A-Za-z0-9._~\-/%]*$/.test(value);
}

/**
 * Rich answers and the Sentry client (R05-12, R07-11). Never echoes values.
 * @param {Record<string, string | undefined>} env
 * @returns {string[]}
 */
function validateClientFeatureEnvironment(env) {
  const errors = [];
  const rich = (env.NEXT_PUBLIC_CHAT_RICH_ANSWERS ?? "").trim().toLowerCase();
  if (rich && !BOOLEAN_FLAG_VALUES.includes(rich)) {
    errors.push("NEXT_PUBLIC_CHAT_RICH_ANSWERS must be true or false.");
  }
  const client = (env.NEXT_PUBLIC_SENTRY_CLIENT ?? "").trim().toLowerCase();
  if (client && !["sdk", "legacy"].includes(client)) {
    errors.push("NEXT_PUBLIC_SENTRY_CLIENT must be sdk or legacy.");
  }
  const tunnel = (env.NEXT_PUBLIC_SENTRY_TUNNEL ?? "").trim();
  if (tunnel && !isSameOriginPath(tunnel)) {
    errors.push(
      "NEXT_PUBLIC_SENTRY_TUNNEL must be a same-origin path such as /monitoring/sentry (no host, query or fragment).",
    );
  }
  return errors;
}

/**
 * Request-time configuration and CDN inputs (R08-11, R08-12). Never echoes values.
 * @param {Record<string, string | undefined>} env
 * @param {boolean} isProductionLike
 * @returns {string[]}
 */
function validateDeliveryEnvironment(env, isProductionLike) {
  const errors = [];
  const source = (env.NEXT_PUBLIC_RUNTIME_CONFIG_SOURCE ?? "").trim();
  if (source && !["build", "request"].includes(source.toLowerCase())) {
    errors.push("NEXT_PUBLIC_RUNTIME_CONFIG_SOURCE must be build or request.");
  }

  const assetPrefix = (env.NEXT_PUBLIC_ASSET_PREFIX ?? "").trim();
  if (assetPrefix) {
    try {
      const { protocol, search, hash } = new URL(assetPrefix);
      if (protocol !== "http:" && protocol !== "https:") {
        errors.push("NEXT_PUBLIC_ASSET_PREFIX must use http:// or https://.");
      } else if (isProductionLike && protocol !== "https:") {
        errors.push(
          "NEXT_PUBLIC_ASSET_PREFIX must use https:// when NEXT_PUBLIC_DEPLOYMENT_ENV is staging or production.",
        );
      }
      if (search || hash) {
        errors.push(
          "NEXT_PUBLIC_ASSET_PREFIX must not have a query string or fragment.",
        );
      }
    } catch {
      errors.push("NEXT_PUBLIC_ASSET_PREFIX must be a valid absolute URL.");
    }
  }

  const cacheControl = (env.PUBLIC_ASSET_CACHE_CONTROL ?? "").trim();
  if (cacheControl) {
    if (!/^[A-Za-z0-9=,\- ]+$/.test(cacheControl)) {
      errors.push(
        "PUBLIC_ASSET_CACHE_CONTROL may hold only Cache-Control directives (letters, digits, =, -, commas).",
      );
    } else if (/\bimmutable\b/i.test(cacheControl)) {
      errors.push(
        "PUBLIC_ASSET_CACHE_CONTROL must not be immutable: /brand, /fonts and /images are not content-hashed.",
      );
    }
  }
  return errors;
}
