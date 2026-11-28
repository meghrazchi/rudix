#!/usr/bin/env node
/**
 * Generate the SDK types (R09-07): sdk/typescript/src/schema.d.ts from
 * docs/api/openapi.public.json with the installed openapi-typescript, and keep
 * sdk/typescript/package.json at the backend version (backend/pyproject.toml).
 *
 *   node scripts/generate-sdk-types.mjs           # write the types and the version
 *   node scripts/generate-sdk-types.mjs --check   # exit 1 when either is stale
 *
 * Regenerate the public document first when the API changed:
 *   cd backend && .venv/bin/python scripts/export_openapi.py --public ../docs/api/openapi.public.json
 */
import { mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

import {
  diffLines,
  generateTypes,
  readProjectVersion,
  sdkPaths,
} from "./sdk-types-lib.mjs";

const frontendRoot = path.resolve(
  path.dirname(fileURLToPath(import.meta.url)),
  "..",
);
const repoRoot = path.resolve(frontendRoot, "..");
const paths = sdkPaths(repoRoot);
const check = process.argv.includes("--check");

const version = readProjectVersion(readFileSync(paths.pyproject, "utf8"));
const pkg = JSON.parse(readFileSync(paths.packageJson, "utf8"));
const tmpPath = path.join(
  tmpdir(),
  `rudix-sdk-types-${process.pid}-${Date.now()}.d.ts`,
);

try {
  const regenerated = generateTypes(
    frontendRoot,
    paths.publicDocument,
    tmpPath,
  );
  if (check) {
    let failed = false;
    let committed = "";
    try {
      committed = readFileSync(paths.schema, "utf8");
    } catch {
      committed = "";
    }
    if (committed !== regenerated) {
      failed = true;
      console.error(
        "SDK types are stale. Run `node scripts/generate-sdk-types.mjs` in frontend/ and commit:",
      );
      for (const line of diffLines(committed, regenerated)) console.error(line);
    }
    if (pkg.version !== version) {
      failed = true;
      console.error(
        `sdk/typescript/package.json version ${pkg.version} != backend version ${version}.`,
      );
    }
    if (failed) process.exit(1);
    console.log("SDK types and version are up to date.");
  } else {
    mkdirSync(path.dirname(paths.schema), { recursive: true });
    writeFileSync(paths.schema, regenerated);
    if (pkg.version !== version) {
      pkg.version = version;
      writeFileSync(paths.packageJson, `${JSON.stringify(pkg, null, 2)}\n`);
    }
    console.log(
      `SDK types written to ${path.relative(repoRoot, paths.schema)} (v${version}).`,
    );
  }
} finally {
  rmSync(tmpPath, { force: true });
}
