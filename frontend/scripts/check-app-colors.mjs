#!/usr/bin/env node
// Hard-coded colours in application components (ADR 0001, UI-01).
//
// Components use the `--app-*` tokens through Tailwind (`bg-app-surface`,
// `text-app-ink-muted`). This script counts hex values and Tailwind palette
// classes per file and compares them with config/app-color-baseline.json,
// which can only shrink: a new file must have none, a listed file must not
// gain any. Public, legal and sign-in pages have their own theme.
//
//   node scripts/check-app-colors.mjs           fail on new colours
//   node scripts/check-app-colors.mjs --list    counts per folder and file
//   node scripts/check-app-colors.mjs --write   lower the baseline
import { readdirSync, readFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const baselinePath = path.join(root, "config/app-color-baseline.json");

const SCANNED = ["src/components", "src/app/(app)", "src/lib"];
const EXCLUDED = [
  "src/components/public/",
  "src/components/account/",
  "src/components/auth/",
  "src/components/consent/",
  "src/lib/public-site/",
  "src/lib/api/generated/",
];

const PALETTE =
  "slate|gray|zinc|neutral|stone|red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose";
const COLOR_RE = new RegExp(
  [
    // Hex values in classes, styles and SVG attributes.
    "(?<![\\w&/])#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{3,4})(?![\\w-])",
    "(?<=\\[)(?:rgba?|hsla?)\\(",
    `(?<=[\\s"'\`:!])(?:bg|text|border(?:-[xytrblse])?|ring(?:-offset)?|outline|divide|from|via|to|fill|stroke|accent|caret|decoration|placeholder|shadow)-(?:(?:${PALETTE})-\\d{2,3}|white|black)(?![\\w-])`,
  ].join("|"),
  "g",
);

/** @param {string} text @returns {number} */
export function countColors(text) {
  return [...text.matchAll(COLOR_RE)].length;
}

/** @param {string} dir @returns {string[]} */
function sourceFiles(dir) {
  return readdirSync(path.join(root, dir), { withFileTypes: true }).flatMap(
    (entry) => {
      const file = `${dir}/${entry.name}`;
      if (EXCLUDED.some((prefix) => `${file}/`.startsWith(prefix))) return [];
      if (entry.isDirectory()) return sourceFiles(file);
      return /\.tsx?$/.test(file) && !/\.test\.tsx?$/.test(file) ? [file] : [];
    },
  );
}

/** Counts of the files that still have hard-coded colours. */
export function currentCounts() {
  /** @type {Record<string, number>} */
  const counts = {};
  for (const file of SCANNED.flatMap(sourceFiles).sort()) {
    const count = countColors(readFileSync(path.join(root, file), "utf8"));
    if (count > 0) counts[file] = count;
  }
  return counts;
}

/**
 * Files with more colours than the baseline allows.
 * @param {Record<string, number>} counts
 * @param {Record<string, number>} baseline
 */
export function findRaised(counts, baseline) {
  return Object.entries(counts)
    .filter(([file, count]) => count > (baseline[file] ?? 0))
    .map(([file, count]) => ({ file, count, allowed: baseline[file] ?? 0 }));
}

/** @returns {Record<string, number>} */
export function readBaseline() {
  return JSON.parse(readFileSync(baselinePath, "utf8"));
}

/** @param {string[]} argv @returns {number} process exit code */
export function runCli(argv) {
  const counts = currentCounts();
  const files = Object.keys(counts).length;
  const total = Object.values(counts).reduce((sum, n) => sum + n, 0);
  if (argv.includes("--list")) {
    for (const [file, count] of Object.entries(counts)) {
      console.log(`${String(count).padStart(5)}  ${file}`);
    }
    console.log(`${total} hard-coded colours in ${files} files`);
    return 0;
  }
  const raised = findRaised(counts, readBaseline());
  if (raised.length > 0) {
    for (const { file, count, allowed } of raised) {
      console.error(`${file}: ${count} hard-coded colours, ${allowed} allowed`);
    }
    console.error("Use the app-* colours of src/app/app-theme.css.");
    return 1;
  }
  if (argv.includes("--write")) {
    writeFileSync(baselinePath, `${JSON.stringify(counts, null, 2)}\n`);
  }
  console.log(`colors ok: ${total} left in ${files} files`);
  return 0;
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  process.exit(runCli(process.argv.slice(2)));
}
