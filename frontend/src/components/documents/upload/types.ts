export type UploadState =
  | "idle"
  | "uploading"
  | "queued"
  | "success"
  | "failed"
  | "canceled";

export type UploadFeedbackState = {
  state: UploadState;
  message: string;
  requestId?: string | null;
};

export type UploadProgressItemState =
  | "pending"
  | "uploading"
  | "queued"
  | "queued_duplicate"
  | "success"
  | "failed"
  | "canceled";

export type UploadProgressItem = {
  fileName: string;
  state: UploadProgressItemState;
  message?: string | null;
  requestId?: string | null;
  canRetry?: boolean;
};

export type UploadProgressState = {
  total: number;
  completed: number;
  currentFileName: string | null;
  items: UploadProgressItem[];
};

export type UploadBatchRecord = {
  id: string;
  startedAt: string;
  total: number;
  succeeded: number;
  failed: number;
  canceled: number;
  files: string[];
};
