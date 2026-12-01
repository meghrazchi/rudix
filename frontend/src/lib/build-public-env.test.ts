import fs from "node:fs";
import path from "node:path";

import { afterEach, describe, expect, it } from "vitest";

import { PUBLIC_RUNTIME_KEYS } from "../../config/public-runtime-keys.mjs";
import { buildPublicEnv } from "@/lib/build-public-env";
import { publicEnvSource } from "@/lib/public-env";

const original = { ...process.env };

afterEach(() => {
  process.env = { ...original };
});

describe("buildPublicEnv", () => {
  it("covers every key runtime-config reads from its env object", () => {
    const source = fs.readFileSync(
      path.join(__dirname, "runtime-config.ts"),
      "utf8",
    );
    const read = new Set(
      [...source.matchAll(/env\.(NEXT_PUBLIC_[A-Z0-9_]+)/g)].map((m) => m[1]),
    );
    // Read as env[key] through parseRequiredHttpUrl.
    read.add("NEXT_PUBLIC_API_URL");
    read.add("NEXT_PUBLIC_APP_URL");
    expect(Object.keys(buildPublicEnv()).sort()).toEqual([...read].sort());
  });

  it("only lists keys that are public runtime keys", () => {
    for (const key of Object.keys(buildPublicEnv())) {
      expect(PUBLIC_RUNTIME_KEYS).toContain(key);
    }
  });

  it("reads the current value of each key", () => {
    process.env.NEXT_PUBLIC_API_URL = "https://api.example.test/api/v1";
    expect(buildPublicEnv().NEXT_PUBLIC_API_URL).toBe(
      "https://api.example.test/api/v1",
    );
  });
});

describe("publicEnvSource in build mode", () => {
  it("carries the built public values, which the browser cannot look up by name", () => {
    process.env.NEXT_PUBLIC_RUNTIME_CONFIG_SOURCE = "build";
    process.env.NEXT_PUBLIC_API_URL = "http://127.0.0.1:8000/api/v1";
    expect(publicEnvSource().NEXT_PUBLIC_API_URL).toBe(
      "http://127.0.0.1:8000/api/v1",
    );
  });

  it("leaves unset keys out", () => {
    delete process.env.NEXT_PUBLIC_SENTRY_DSN;
    expect("NEXT_PUBLIC_SENTRY_DSN" in publicEnvSource()).toBe(false);
  });
});
