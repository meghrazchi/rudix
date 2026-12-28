import { triggerBlobDownload } from "@/components/admin/portability/download";
import {
  downloadFullExport,
  downloadFullExportToSink,
} from "@/lib/api/org-portability";
import type { StreamProgress, StreamSink } from "@/lib/api/request-stream";

type SaveFilePicker = (options: {
  suggestedName: string;
}) => Promise<StreamSink>;

function picker(): SaveFilePicker | null {
  const candidate = (window as unknown as { showSaveFilePicker?: unknown })
    .showSaveFilePicker;
  return typeof candidate === "function"
    ? (candidate.bind(window) as SaveFilePicker)
    : null;
}

/** True when the browser can stream a download straight to disk. */
export function supportsStreamingSave(): boolean {
  return picker() !== null;
}

export type SaveResult = "streamed" | "buffered" | "cancelled";

/**
 * Saves the archive. With a save picker the file is streamed to disk (the picker
 * opens first, inside the click), otherwise it is buffered as a Blob.
 */
export async function saveArchive(
  jobId: string,
  filename: string,
  options: {
    signal?: AbortSignal;
    onProgress?: (progress: StreamProgress) => void;
  } = {},
): Promise<SaveResult> {
  const showPicker = picker();
  if (!showPicker) {
    triggerBlobDownload(await downloadFullExport(jobId), filename);
    return "buffered";
  }
  let handle: StreamSink;
  try {
    handle = await showPicker({ suggestedName: filename });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") {
      return "cancelled";
    }
    throw error;
  }
  try {
    await downloadFullExportToSink(jobId, handle, options);
  } catch (error) {
    if (options.signal?.aborted) return "cancelled";
    throw error;
  }
  return "streamed";
}
