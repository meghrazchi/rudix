import path from "node:path";

import { defineConfig } from "vitest/config";

export default defineConfig({
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "./src"),
      "next/navigation": path.resolve(
        __dirname,
        "./node_modules/next/navigation.js",
      ),
    },
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test/setup.ts"],
    // Leaves room for the 4 s async wait in src/test/setup.ts.
    testTimeout: 15000,
    passWithNoTests: true,
    exclude: [
      "e2e/**",
      "e2e-integration/**",
      "test-results/**",
      ".next/**",
      ".next-e2e-ws/**",
      ".next-e2e-gate/**",
      ".next-e2e-runtime/**",
      "node_modules/**",
    ],
    // Coverage ratchet (R03-02): thresholds are the measured figures rounded down to one
    // decimal. Raise them when coverage rises; never lower them without a reason in the MR.
    coverage: {
      provider: "v8",
      // "text" with skipFull lists only files below 100%, so a CI log names any gap.
      reporter: ["text-summary", "json-summary", ["text", { skipFull: true }]],
      include: ["src/**"],
      exclude: [
        "src/lib/api/generated/**",
        "src/test/**",
        "**/__tests__/**",
        "**/tests/**",
        "**/*.test.{ts,tsx}",
        "**/*.spec.{ts,tsx}",
        "e2e/**",
        "e2e-integration/**",
        "**/*.stories.{ts,tsx}",
        "**/*.d.ts",
      ],
      thresholds: {
        lines: 100,
        functions: 100,
        branches: 100,
        statements: 100,
      },
    },
  },
});
