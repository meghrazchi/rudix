const REDACTED_VALUE = "[REDACTED]";
const TRUNCATED_VALUE = "[TRUNCATED]";
const CIRCULAR_VALUE = "[CIRCULAR]";
const MAX_DEPTH = 4;
const MAX_KEYS = 40;
// Arrays longer than this are cut to their first items plus an overflow marker.
export const MAX_ARRAY_ITEMS = 25;
const MAX_STRING_LENGTH = 240;

const SENSITIVE_KEY_PATTERN =
  /(token|secret|password|authorization|cookie|api[_-]?key|document[_-]?text|raw[_-]?text|prompt|question|answer|content|snippet|input|output|access[_-]?token|refresh[_-]?token)/i;

function clampString(value: string): string {
  if (value.length <= MAX_STRING_LENGTH) {
    return value;
  }
  return `${value.slice(0, MAX_STRING_LENGTH)}…`;
}

function isPrimitive(
  value: unknown,
): value is string | number | boolean | null {
  return (
    typeof value === "string" ||
    typeof value === "number" ||
    typeof value === "boolean" ||
    value === null
  );
}

function redactKeyValue(
  key: string,
  value: unknown,
  depth: number,
  seen: WeakSet<object>,
): unknown {
  if (SENSITIVE_KEY_PATTERN.test(key)) {
    return REDACTED_VALUE;
  }
  return redactObservabilityValue(value, depth + 1, seen);
}

export function redactObservabilityValue(
  value: unknown,
  depth = 0,
  seen = new WeakSet<object>(),
): unknown {
  if (depth > MAX_DEPTH) {
    return TRUNCATED_VALUE;
  }

  if (isPrimitive(value)) {
    if (typeof value === "string") {
      return clampString(value);
    }
    return value;
  }

  if (typeof value === "bigint") {
    return value.toString();
  }

  if (typeof value === "function") {
    return "[Function]";
  }

  if (value instanceof Date) {
    return value.toISOString();
  }

  if (Array.isArray(value)) {
    const trimmed = value.slice(0, MAX_ARRAY_ITEMS);
    const redacted = trimmed.map((item) =>
      redactObservabilityValue(item, depth + 1, seen),
    );
    if (value.length > MAX_ARRAY_ITEMS) {
      redacted.push(`[+${value.length - MAX_ARRAY_ITEMS} items]`);
    }
    return redacted;
  }

  if (typeof value === "object" && value !== null) {
    if (seen.has(value)) {
      return CIRCULAR_VALUE;
    }
    seen.add(value);

    const entries = Object.entries(value).slice(0, MAX_KEYS);
    const result: Record<string, unknown> = {};

    for (const [key, entryValue] of entries) {
      // An undefined field is absent on the wire; never stringify it to
      // "undefined" (for example an unset Sentry release).
      if (entryValue === undefined) continue;
      result[key] = redactKeyValue(key, entryValue, depth, seen);
    }

    if (Object.keys(value).length > MAX_KEYS) {
      result.__truncated__ = true;
    }

    return result;
  }

  return String(value);
}

export function redactObservabilityRecord(
  value: Record<string, unknown> | null | undefined,
): Record<string, unknown> {
  if (!value) {
    return {};
  }
  const redacted = redactObservabilityValue(value);
  if (
    typeof redacted === "object" &&
    redacted !== null &&
    !Array.isArray(redacted)
  ) {
    return redacted as Record<string, unknown>;
  }
  return {};
}

// --- Sentry SDK scrubbing (R07-11) ---------------------------------------
// beforeSend and beforeBreadcrumb of the official SDK run events through
// these. Query strings and fragments are cut from every URL (password-reset
// and verification tokens travel in fragments), emails and bearer or JWT
// tokens are masked in free text, request bodies, cookies, headers and user
// fields are dropped, and extra data goes through redactObservabilityValue
// (prompts, questions, answers, document text, chat input).

const EMAIL_PATTERN = /[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/g;
const BEARER_PATTERN = /\bBearer\s+[A-Za-z0-9._~+/=-]+/gi;
const JWT_PATTERN = /\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)?/g;
// A query string or fragment after a URL or path, up to whitespace or a quote.
const URL_TAIL_PATTERN =
  /((?:[a-z][a-z0-9+.-]*:\/\/|\/)[^\s?#"'<>]*)[?#][^\s"'<>]*/gi;
const EMAIL_VALUE = "[email]";

type MutableRecord = Record<string, unknown>;

/** The URL without its query string and fragment. */
export function stripUrlSecrets(url: string): string {
  const cut = url.search(/[?#]/);
  return cut === -1 ? url : url.slice(0, cut);
}

/** Free text with URL queries and fragments, emails and tokens masked. */
export function scrubText(value: string): string {
  return value
    .replace(URL_TAIL_PATTERN, "$1")
    .replace(BEARER_PATTERN, `Bearer ${REDACTED_VALUE}`)
    .replace(JWT_PATTERN, REDACTED_VALUE)
    .replace(EMAIL_PATTERN, EMAIL_VALUE);
}

function scrubStringsDeep(value: unknown): unknown {
  if (typeof value === "string") return scrubText(value);
  if (Array.isArray(value)) return value.map(scrubStringsDeep);
  if (typeof value === "object" && value !== null) {
    return Object.fromEntries(
      Object.entries(value).map(([key, entry]) => [
        key,
        scrubStringsDeep(entry),
      ]),
    );
  }
  return value;
}

function asRecord(value: unknown): MutableRecord | null {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? (value as MutableRecord)
    : null;
}

function scrubRecord(value: unknown): MutableRecord | undefined {
  const record = asRecord(value);
  if (!record) return undefined;
  return scrubStringsDeep(redactObservabilityRecord(record)) as MutableRecord;
}

function scrubFrame(frame: unknown): unknown {
  const record = asRecord(frame);
  if (!record) return frame;
  const next: MutableRecord = { ...record };
  delete next.vars;
  for (const key of ["filename", "abs_path"]) {
    const value = next[key];
    if (typeof value === "string") next[key] = stripUrlSecrets(value);
  }
  return next;
}

function scrubExceptionValue(entry: unknown): unknown {
  const value = asRecord(entry);
  if (!value) return entry;
  const next: MutableRecord = { ...value };
  if (typeof next.value === "string") next.value = scrubText(next.value);
  const stacktrace = asRecord(next.stacktrace);
  if (stacktrace && Array.isArray(stacktrace.frames)) {
    next.stacktrace = {
      ...stacktrace,
      frames: stacktrace.frames.map(scrubFrame),
    };
  }
  return next;
}

/** A breadcrumb fit to send, or null to drop it (console and DOM crumbs). */
export function scrubSentryBreadcrumb<T extends object>(
  breadcrumb: T,
): T | null {
  const next: MutableRecord = { ...(breadcrumb as MutableRecord) };
  const category = typeof next.category === "string" ? next.category : "";
  if (category === "console" || category.startsWith("ui.")) return null;
  if (typeof next.message === "string") next.message = scrubText(next.message);
  if (next.data !== undefined) next.data = scrubRecord(next.data);
  return next as T;
}

/** An event fit to send: see the block comment above for what is removed. */
export function scrubSentryEvent<T extends object>(event: T): T {
  const next: MutableRecord = { ...(event as MutableRecord) };
  delete next.user;
  const request = asRecord(next.request);
  if (request) {
    next.request =
      typeof request.url === "string"
        ? { url: stripUrlSecrets(request.url) }
        : undefined;
  }
  for (const key of ["message", "culprit", "transaction"]) {
    const value = next[key];
    if (typeof value === "string") next[key] = scrubText(value);
  }
  const exception = asRecord(next.exception);
  if (exception && Array.isArray(exception.values)) {
    next.exception = {
      ...exception,
      values: exception.values.map(scrubExceptionValue),
    };
  }
  if (Array.isArray(next.breadcrumbs)) {
    next.breadcrumbs = next.breadcrumbs
      .map((crumb: unknown) => {
        const record = asRecord(crumb);
        return record ? scrubSentryBreadcrumb(record) : null;
      })
      .filter((crumb: unknown) => crumb !== null);
  }
  for (const key of ["extra", "contexts", "tags"]) {
    if (next[key] !== undefined) next[key] = scrubRecord(next[key]);
  }
  return next as T;
}

export const observabilityRedactionConstants = {
  REDACTED_VALUE,
  TRUNCATED_VALUE,
  CIRCULAR_VALUE,
};
