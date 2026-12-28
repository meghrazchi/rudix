"use client";

import { useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Copy, Unlink } from "lucide-react";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { IconButton } from "@/components/ui/IconButton";
import { Select } from "@/components/ui/Input";
import { Dialog } from "@/components/ui/Overlay";
import { getApiErrorMessage } from "@/lib/api/errors";

/** How long a link works, in hours. */
const EXPIRY = { never: undefined, "24h": 24, "7d": 168, "30d": 720 } as const;
type Expiry = keyof typeof EXPIRY;

type ShareLink = {
  share_id: string;
  token: string;
  expires_at: string | null;
};

function linkOf(path: string, token: string): string {
  // The token is never part of a page rendered on the server.
  if (typeof window === "undefined") return "";
  return `${window.location.origin}${path}/${encodeURIComponent(token)}`;
}

function formatDate(value: string): string {
  try {
    return new Date(value).toLocaleString();
  } catch {
    return value;
  }
}

type ShareLinksDialogProps<Link extends ShareLink> = {
  title: string;
  description: string;
  notice: string;
  /** Shown while there is no link yet. */
  emptyText: string;
  /** Path of the shared page, without the token. */
  path: string;
  queryKey: readonly string[];
  list: () => Promise<{ items: Link[] }>;
  create: (expiresInHours: number | undefined) => Promise<unknown>;
  revoke: (shareId: string) => Promise<unknown>;
  /** Who may open the link; before the expiry. */
  options?: ReactNode;
  incomplete?: boolean;
  /** What is special about a link, in words. */
  details?: (link: Link) => string[];
  onClose: () => void;
};

/** Makes, copies and revokes links to a chat or to one answer. */
export function ShareLinksDialog<Link extends ShareLink>({
  title,
  description,
  notice,
  emptyText,
  path,
  queryKey,
  list,
  create,
  revoke,
  options,
  incomplete = false,
  details = () => [],
  onClose,
}: ShareLinksDialogProps<Link>) {
  const t = useTranslations("chat.share");
  const queryClient = useQueryClient();
  const [expiry, setExpiry] = useState<Expiry>("never");
  const [copied, setCopied] = useState<string | null>(null);

  const links = useQuery({ queryKey, queryFn: list });
  const onSuccess = () => void queryClient.invalidateQueries({ queryKey });
  const creating = useMutation({
    mutationFn: () => create(EXPIRY[expiry]),
    onSuccess,
  });
  const revoking = useMutation({ mutationFn: revoke, onSuccess });

  async function copy(link: Link) {
    try {
      await navigator.clipboard.writeText(linkOf(path, link.token));
      setCopied(link.share_id);
      setTimeout(() => setCopied(null), 2000);
    } catch {
      // Without a clipboard the link can still be selected in the list.
    }
  }

  const items = links.data?.items ?? [];
  return (
    <Dialog open onClose={onClose} title={title} description={description}>
      <div className="space-y-5">
        <p className="text-app-ink-muted">{notice}</p>
        {options}
        <div className="flex flex-wrap items-end gap-3">
          <div className="min-w-40 flex-1">
            <Field label={t("expiresLabel")}>
              <Select
                value={expiry}
                onChange={(event) => setExpiry(event.target.value as Expiry)}
              >
                {Object.keys(EXPIRY).map((value) => (
                  <option key={value} value={value}>
                    {t(`expiry.${value}`)}
                  </option>
                ))}
              </Select>
            </Field>
          </div>
          <Button
            variant="primary"
            disabled={creating.isPending || incomplete}
            onClick={() => creating.mutate()}
          >
            {creating.isPending ? t("creating") : t("generate")}
          </Button>
        </div>
        {creating.isError || revoking.isError ? (
          <p role="alert" className="text-app-danger">
            {getApiErrorMessage(creating.error ?? revoking.error)}
          </p>
        ) : null}

        {links.isLoading ? (
          <p className="text-app-ink-muted">{t("loadingLinks")}</p>
        ) : links.isError ? (
          <p role="alert" className="text-app-danger">
            {getApiErrorMessage(links.error)}
          </p>
        ) : items.length === 0 ? (
          <p className="text-app-ink-muted">{emptyText}</p>
        ) : (
          <section>
            <h3 className="mb-2 font-medium">{t("activeLinks")}</h3>
            <ul className="divide-app-border divide-y">
              {items.map((link) => (
                <li
                  key={link.share_id}
                  className="flex items-center gap-1 py-2.5"
                >
                  <div className="min-w-0 flex-1">
                    <p dir="ltr" className="truncate text-start">
                      {linkOf(path, link.token)}
                    </p>
                    <p className="text-app-ink-subtle mt-0.5">
                      {[
                        ...details(link),
                        t("expiresValue", {
                          value: link.expires_at
                            ? formatDate(link.expires_at)
                            : t("expiry.never"),
                        }),
                      ].join(" · ")}
                    </p>
                  </div>
                  <IconButton
                    label={
                      copied === link.share_id ? t("copied") : t("copyLink")
                    }
                    onClick={() => void copy(link)}
                    icon={
                      copied === link.share_id ? (
                        <Check aria-hidden="true" className="h-4 w-4" />
                      ) : (
                        <Copy aria-hidden="true" className="h-4 w-4" />
                      )
                    }
                  />
                  <IconButton
                    label={t("revokeLink")}
                    disabled={revoking.isPending}
                    onClick={() => revoking.mutate(link.share_id)}
                    icon={<Unlink aria-hidden="true" className="h-4 w-4" />}
                  />
                </li>
              ))}
            </ul>
          </section>
        )}
      </div>
    </Dialog>
  );
}
