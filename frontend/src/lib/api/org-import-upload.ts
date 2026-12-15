import {
  appendImportChunk,
  createImportUpload,
  finalizeImportUpload,
  readExpectedOffset,
} from "@/lib/api/org-portability";
import { sha256File } from "@/lib/crypto/sha256";
import type { ImportUploadStatus } from "@/lib/schemas/org-portability";

// Resumable chunked upload of an import archive (1.7.0, R17-10). The server
// owns the offset: on 409 upload_offset_mismatch the loop continues from the
// expected offset it reports. The checksum is computed slice by slice (Web
// Crypto has no streaming digest) and sent when the upload is finalized.

export type UploadProgress = {
  phase: "hashing" | "uploading" | "finalizing";
  done: number;
  total: number;
};

export type UploadOptions = {
  signal?: AbortSignal;
  onProgress?: (progress: UploadProgress) => void;
  /** Resume an existing upload instead of creating one. */
  resume?: ImportUploadStatus;
  /** Upper bound of consecutive offset corrections before giving up. */
  maxResyncs?: number;
};

function throwIfAborted(signal?: AbortSignal): void {
  if (signal?.aborted) throw new DOMException("Aborted", "AbortError");
}

export function chunkSizeFor(status: ImportUploadStatus): number {
  return Math.max(status.min_part_bytes, status.max_chunk_bytes);
}

export async function uploadImportArchive(
  file: File | Blob,
  options: UploadOptions = {},
): Promise<ImportUploadStatus> {
  const { signal, onProgress, maxResyncs = 5 } = options;
  const total = file.size;
  let status = options.resume ?? (await createImportUpload(total, signal));
  const chunk = chunkSizeFor(status);
  let offset = status.received;
  let resyncs = 0;

  while (offset < total) {
    throwIfAborted(signal);
    const end = Math.min(offset + chunk, total);
    try {
      status = await appendImportChunk(
        status.job_id,
        offset,
        file.slice(offset, end),
        signal,
      );
      offset = status.received;
      resyncs = 0;
      onProgress?.({ phase: "uploading", done: offset, total });
    } catch (error) {
      const expected = readExpectedOffset(error);
      if (expected === null || resyncs >= maxResyncs) throw error;
      resyncs += 1;
      offset = expected;
    }
  }

  throwIfAborted(signal);
  const sha256 = await sha256File(file, {
    signal,
    onProgress: (done) => onProgress?.({ phase: "hashing", done, total }),
  });
  onProgress?.({ phase: "finalizing", done: total, total });
  return finalizeImportUpload(
    status.job_id,
    { total_size: total, sha256 },
    signal,
  );
}
