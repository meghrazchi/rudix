import { afterEach, describe, expect, it, vi } from "vitest";

import {
  maxUploadSizeMbFromEnv,
  validateUploadFile,
} from "@/components/documents/upload-validation";

afterEach(() => {
  vi.unstubAllEnvs();
});

describe("maxUploadSizeMbFromEnv", () => {
  it("falls back to 25 MB when unset", () => {
    vi.stubEnv("NEXT_PUBLIC_MAX_UPLOAD_SIZE_MB", "");
    expect(maxUploadSizeMbFromEnv()).toBe(25);
  });

  it("uses a positive integer from the environment", () => {
    vi.stubEnv("NEXT_PUBLIC_MAX_UPLOAD_SIZE_MB", "40");
    expect(maxUploadSizeMbFromEnv()).toBe(40);
  });

  it.each(["abc", "0", "-3"])("ignores invalid value %s", (value) => {
    vi.stubEnv("NEXT_PUBLIC_MAX_UPLOAD_SIZE_MB", value);
    expect(maxUploadSizeMbFromEnv()).toBe(25);
  });
});

describe("validateUploadFile edge cases", () => {
  it("rejects a file name with no extension", () => {
    const file = new File(["x"], "README", { type: "text/plain" });
    expect(validateUploadFile(file, 25)).toMatch(/Unsupported file type/);
  });

  it("accepts a mime type carrying parameters and upper case", () => {
    const file = new File(["x"], "a.txt", {
      type: "Text/Plain; charset=utf-8",
    });
    expect(validateUploadFile(file, 25)).toBeNull();
  });

  it("accepts a file without a declared mime type", () => {
    const file = new File(["x"], "a.docx", { type: "" });
    expect(validateUploadFile(file, 25)).toBeNull();
  });

  it("names the offending mime type in the error", () => {
    const file = new File(["x"], "a.pdf", { type: "image/png; q=1" });
    expect(validateUploadFile(file, 25)).toBe(
      "Unsupported MIME type (image/png). Use PDF, TXT, DOCX.",
    );
  });

  it("reports the configured size limit", () => {
    const file = new File([new Uint8Array(1024 * 1024 + 1)], "a.pdf", {
      type: "application/pdf",
    });
    expect(validateUploadFile(file, 1)).toBe(
      "File exceeds the 1 MB upload limit.",
    );
  });
});
