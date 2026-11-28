/**
 * Helpers for scripts/generate-sdk-types.mjs (R09-07): the SDK package version follows the
 * backend version, and the generated types are compared as text.
 */
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import path from "node:path";

/** Return the `version = "..."` of the `[project]` table of a pyproject.toml text. */
export function readProjectVersion(pyprojectText) {
  const project = pyprojectText.split(/^\[project\]\s*$/m)[1];
  if (project === undefined) {
    throw new Error("pyproject.toml has no [project] table");
  }
  const table = project.split(/^\[/m)[0];
  const match = table.match(/^version\s*=\s*"([^"]+)"\s*$/m);
  if (!match) {
    throw new Error("pyproject.toml [project] has no version");
  }
  return match[1];
}

/** Return the first differing lines of two texts (at most `limit`), as printable strings. */
export function diffLines(committed, regenerated, limit = 30) {
  const a = committed.split("\n");
  const b = regenerated.split("\n");
  const out = [];
  const max = Math.max(a.length, b.length);
  for (let i = 0; i < max && out.length < limit; i++) {
    if (a[i] !== b[i]) {
      out.push(`  line ${i + 1}:\n  - ${a[i] ?? ""}\n  + ${b[i] ?? ""}`);
    }
  }
  return out;
}

/** Paths used by the generator, relative to the repository root. */
export function sdkPaths(repoRoot) {
  return {
    publicDocument: path.join(repoRoot, "docs/api/openapi.public.json"),
    schema: path.join(repoRoot, "sdk/typescript/src/schema.d.ts"),
    packageJson: path.join(repoRoot, "sdk/typescript/package.json"),
    pyproject: path.join(repoRoot, "backend/pyproject.toml"),
  };
}

/** Run the installed openapi-typescript CLI from `frontendRoot` and return its output. */
export function generateTypes(frontendRoot, input, output) {
  const bin = path.join(frontendRoot, "node_modules/.bin/openapi-typescript");
  execFileSync(bin, [input, "-o", output], {
    stdio: "pipe",
    cwd: frontendRoot,
  });
  return readFileSync(output, "utf8");
}
