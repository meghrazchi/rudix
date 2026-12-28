"use client";

import { useRef, useState, type DragEvent } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/Button";
import { getInitials } from "@/components/user/profile/profile-values";
import { getApiErrorMessage, isApiClientError } from "@/lib/api/errors";
import {
  getProfileCapabilities,
  removeAvatar,
  uploadAvatar,
} from "@/lib/api/profile";
import { queryKeys } from "@/lib/api/query";

const PHOTO_TYPES = ["image/png", "image/jpeg", "image/webp"];
const PHOTO_MAX_BYTES = 5 * 1024 * 1024;

type PhotoFieldProps = {
  name: string;
  photoUrl: string | null;
  onDone: (message: string) => void;
};

/** Profile photo; applies at once, by button or by dropping a file on it. */
export function PhotoField({ name, photoUrl, onDone }: PhotoFieldProps) {
  const t = useTranslations("settings.profile.photo");
  const queryClient = useQueryClient();
  const inputRef = useRef<HTMLInputElement>(null);
  const [isOver, setIsOver] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const enabled = getProfileCapabilities().avatarEnabled;

  const onError = (error: unknown) =>
    setProblem(
      isApiClientError(error) && error.code === "object_storage_unavailable"
        ? t("unavailable")
        : getApiErrorMessage(error),
    );
  const upload = useMutation({
    mutationFn: uploadAvatar,
    onSuccess: (profile) => {
      queryClient.setQueryData(queryKeys.profileMe, profile);
      onDone(t("updated"));
    },
    onError,
  });
  const remove = useMutation({
    mutationFn: removeAvatar,
    onSuccess: () => {
      onDone(t("removed"));
      return queryClient.invalidateQueries({ queryKey: queryKeys.profileMe });
    },
    onError,
  });

  function choose(file: File | undefined) {
    if (!file || !enabled) return;
    if (!PHOTO_TYPES.includes(file.type)) {
      setProblem(t("wrongType"));
      return;
    }
    if (file.size > PHOTO_MAX_BYTES) {
      setProblem(t("tooLarge"));
      return;
    }
    setProblem(null);
    upload.mutate(file);
  }

  function onDrop(event: DragEvent) {
    event.preventDefault();
    setIsOver(false);
    choose(event.dataTransfer.files[0]);
  }

  return (
    <div
      data-testid="photo-field"
      className="flex items-center gap-4"
      onDragOver={(event) => {
        event.preventDefault();
        setIsOver(enabled);
      }}
      onDragLeave={() => setIsOver(false)}
      onDrop={onDrop}
    >
      <div
        className={clsx(
          "bg-app-muted text-app-ink-muted flex h-16 w-16 shrink-0 items-center justify-center overflow-hidden rounded-full text-lg font-medium",
          isOver && "outline-app-accent outline-2 outline-offset-2",
        )}
      >
        {photoUrl ? (
          // eslint-disable-next-line @next/next/no-img-element
          <img
            src={photoUrl}
            alt={t("alt")}
            className="h-full w-full object-cover"
          />
        ) : (
          <span aria-hidden="true">{getInitials(name)}</span>
        )}
      </div>
      <div className="min-w-0">
        {enabled ? (
          <>
            <input
              ref={inputRef}
              type="file"
              hidden
              accept={PHOTO_TYPES.join(",")}
              aria-label={t("upload")}
              onChange={(event) => {
                choose(event.target.files?.[0]);
                event.target.value = "";
              }}
            />
            <div className="flex flex-wrap gap-2">
              <Button
                size="sm"
                loading={upload.isPending}
                onClick={() => inputRef.current?.click()}
              >
                {t("upload")}
              </Button>
              {photoUrl ? (
                <Button
                  size="sm"
                  variant="ghost"
                  loading={remove.isPending}
                  onClick={() => {
                    setProblem(null);
                    remove.mutate();
                  }}
                >
                  {t("remove")}
                </Button>
              ) : null}
            </div>
          </>
        ) : null}
        <p className="text-app-ink-subtle mt-1.5 text-sm">
          {enabled ? t("hint") : t("unavailable")}
        </p>
        {problem ? (
          <p role="alert" className="text-app-danger mt-1 text-sm">
            {problem}
          </p>
        ) : null}
      </div>
    </div>
  );
}
