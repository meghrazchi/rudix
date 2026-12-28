import { createHash, randomBytes } from "node:crypto";
import { describe, expect, it, vi } from "vitest";

import { Sha256, sha256File } from "@/lib/crypto/sha256";

function reference(data: Uint8Array): string {
  return createHash("sha256").update(data).digest("hex");
}

describe("Sha256", () => {
  it.each([0, 1, 55, 56, 57, 63, 64, 65, 119, 120, 128, 1000, 70000])(
    "matches node for %i bytes, in one piece and in odd slices",
    (size) => {
      const data = new Uint8Array(randomBytes(size));
      expect(new Sha256().update(data).digestHex()).toBe(reference(data));
      const sliced = new Sha256();
      for (let i = 0; i < data.length; i += 37)
        sliced.update(data.subarray(i, i + 37));
      expect(sliced.digestHex()).toBe(reference(data));
    },
  );

  it("knows the empty digest", () => {
    expect(new Sha256().digestHex()).toBe(
      "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
    );
  });
});

describe("sha256File", () => {
  it("hashes a multi-slice blob and reports progress", async () => {
    const data = new Uint8Array(randomBytes(9 * 1024 * 1024));
    const onProgress = vi.fn();
    const digest = await sha256File(new Blob([data]), { onProgress });
    expect(digest).toBe(reference(data));
    expect(onProgress).toHaveBeenLastCalledWith(data.length, data.length);
    expect(onProgress).toHaveBeenCalledTimes(3);
  });

  it("works without options and for an empty blob", async () => {
    expect(await sha256File(new Blob([]))).toBe(reference(new Uint8Array()));
  });

  it("stops when aborted", async () => {
    const controller = new AbortController();
    controller.abort();
    await expect(
      sha256File(new Blob([new Uint8Array(10)]), { signal: controller.signal }),
    ).rejects.toThrow("Aborted");
  });
});
