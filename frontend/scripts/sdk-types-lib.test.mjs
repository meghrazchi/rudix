// @vitest-environment node
import { spawnSync } from "node:child_process";
import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

import { diffLines, readProjectVersion, sdkPaths } from "./sdk-types-lib.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(here, "../..");

describe("readProjectVersion", () => {
  it("reads the [project] version only", () => {
    const text = [
      "[tool.x]",
      'version = "9.9.9"',
      "[project]",
      'name = "rudix"',
      'version = "1.2.3"',
      "[tool.y]",
      'version = "0.0.1"',
    ].join("\n");
    expect(readProjectVersion(text)).toBe("1.2.3");
  });

  it("fails without a project table or version", () => {
    expect(() => readProjectVersion("[tool]\n")).toThrow(/no \[project\]/);
    expect(() =>
      readProjectVersion('[project]\nname = "x"\n[tool]\nversion = "1"\n'),
    ).toThrow(/no version/);
  });
});

describe("diffLines", () => {
  it("lists differing lines up to the limit", () => {
    expect(diffLines("a\nb", "a\nb")).toEqual([]);
    expect(diffLines("a\nb", "a\nc")).toEqual(["  line 2:\n  - b\n  + c"]);
    expect(diffLines("x\ny\nz", "1\n2\n3", 2)).toHaveLength(2);
    expect(diffLines("a", "a\nb")).toEqual(["  line 2:\n  - \n  + b"]);
  });
});

describe("committed SDK", () => {
  it("is generated from the public document at the backend version", () => {
    const paths = sdkPaths(repoRoot);
    const version = readProjectVersion(readFileSync(paths.pyproject, "utf8"));
    const pkg = JSON.parse(readFileSync(paths.packageJson, "utf8"));
    expect(pkg.name).toBe("@rudix/api-types");
    expect(pkg.version).toBe(version);
    const schema = readFileSync(paths.schema, "utf8");
    expect(schema).toContain("export interface paths");
    expect(schema).toContain('"/api/v1/chat"');
    expect(schema).not.toContain('"/api/v1/admin');
  });

  it("passes --check", () => {
    const result = spawnSync(
      process.execPath,
      [path.join(here, "generate-sdk-types.mjs"), "--check"],
      { encoding: "utf8" },
    );
    expect(result.stderr).toBe("");
    expect(result.status).toBe(0);
  });
});
