"use client";

import { Suspense, lazy, useState, type FormEvent } from "react";
import { Ellipsis, Search, X } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import clsx from "clsx";
import { useTranslations } from "next-intl";

import { useRecentChats } from "@/components/layout/shell/use-recent-chats";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { Field } from "@/components/ui/Field";
import { IconButton } from "@/components/ui/IconButton";
import { Input } from "@/components/ui/Input";
import { Dialog } from "@/components/ui/Overlay";
import { Popover } from "@/components/ui/Popover";
import { announceNewChat } from "@/lib/chat/new-chat";
import { isForbiddenError } from "@/lib/forbidden";

// Opened rarely, and shared with the chat page.
const ShareModal = lazy(() =>
  import("@/components/chat/ShareModal").then((module) => ({
    default: module.ShareModal,
  })),
);

type OpenAction = {
  kind: "rename" | "share" | "delete";
  id: string;
  title: string;
};

const MENU_ITEM =
  "app-focus block w-full rounded px-3 py-1.5 text-start text-sm hover:bg-app-muted";

/** The person's chats: search, open, rename, share, delete. */
export function RecentChats({ onNavigate }: { onNavigate?: () => void }) {
  const t = useTranslations("nav.shell.recent");
  const router = useRouter();
  const onChatPage = usePathname() === "/chat";
  const sessionParam = useSearchParams().get("session_id");
  const activeId = onChatPage ? sessionParam : null;
  const chats = useRecentChats();
  const { query, sessions, rename, remove } = chats;
  const [searching, setSearching] = useState(false);
  const [action, setAction] = useState<OpenAction | null>(null);

  // Some roles may chat but have no stored history: nothing to show then.
  if (isForbiddenError(query.error)) return null;

  function openAction(next: OpenAction) {
    rename.reset();
    remove.reset();
    setAction(next);
  }

  function closeSearch() {
    setSearching(false);
    chats.setSearch("");
  }

  return (
    <section
      aria-label={t("label")}
      className="flex min-h-0 flex-1 flex-col pt-4"
    >
      <div className="flex h-8 items-center justify-between gap-1 ps-2.5">
        {searching ? (
          <Input
            autoFocus
            type="search"
            aria-label={t("search")}
            placeholder={t("search")}
            value={chats.search}
            onChange={(event) => chats.setSearch(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Escape") closeSearch();
            }}
            className="h-8"
          />
        ) : (
          <h2 className="text-app-ink-subtle text-[13px] font-medium">
            {t("label")}
          </h2>
        )}
        <IconButton
          size="sm"
          label={searching ? t("closeSearch") : t("search")}
          icon={
            searching ? (
              <X aria-hidden="true" className="h-3.5 w-3.5" />
            ) : (
              <Search aria-hidden="true" className="h-3.5 w-3.5" />
            )
          }
          onClick={() => (searching ? closeSearch() : setSearching(true))}
        />
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto text-sm">
        {query.isLoading ? (
          <div role="status" className="space-y-3 px-2.5 py-2">
            <span className="sr-only">{t("loading")}</span>
            {["w-40", "w-28", "w-36"].map((width) => (
              <span
                key={width}
                aria-hidden="true"
                className={`bg-app-muted block h-3.5 animate-pulse rounded ${width}`}
              />
            ))}
          </div>
        ) : query.isError ? (
          <p className="text-app-ink-subtle px-2.5 py-1.5 text-[13px]">
            {t("error")}{" "}
            <button
              type="button"
              onClick={() => void query.refetch()}
              className="app-focus text-app-accent rounded font-medium hover:underline"
            >
              {t("retry")}
            </button>
          </p>
        ) : sessions.length === 0 ? (
          <p className="text-app-ink-subtle px-2.5 py-1.5 text-[13px]">
            {chats.appliedSearch ? t("noMatches") : t("empty")}
          </p>
        ) : (
          <ul>
            {sessions.map(({ session_id: id, title: storedTitle }) => {
              const title = storedTitle?.trim() || t("untitled");
              const active = id === activeId;
              return (
                <li
                  key={id}
                  className={clsx(
                    "group flex h-9 items-center rounded-lg pe-1",
                    active ? "bg-app-accent-soft" : "hover:bg-app-muted",
                  )}
                >
                  <Link
                    href={`/chat?session_id=${encodeURIComponent(id)}`}
                    onClick={onNavigate}
                    aria-current={active ? "page" : undefined}
                    title={title}
                    className={clsx(
                      "app-focus min-w-0 flex-1 truncate rounded-lg px-2.5 py-2",
                      active ? "text-app-accent font-medium" : "text-app-ink",
                    )}
                  >
                    {title}
                  </Link>
                  <div className="opacity-0 group-hover:opacity-100 focus-within:opacity-100 has-[[aria-expanded=true]]:opacity-100 [@media(hover:none)]:opacity-100">
                    <Popover
                      floating
                      size="sm"
                      label={t("actions", { title })}
                      icon={<Ellipsis aria-hidden="true" className="h-4 w-4" />}
                    >
                      {(close) => (
                        <div className="p-1">
                          {(["rename", "share", "delete"] as const).map(
                            (kind) => (
                              <button
                                key={kind}
                                type="button"
                                onClick={() => {
                                  close();
                                  openAction({ kind, id, title });
                                }}
                                className={clsx(
                                  MENU_ITEM,
                                  kind === "delete" && "text-app-danger",
                                )}
                              >
                                {t(kind)}
                              </button>
                            ),
                          )}
                        </div>
                      )}
                    </Popover>
                  </div>
                </li>
              );
            })}
          </ul>
        )}
        {query.hasNextPage ? (
          <Button
            variant="ghost"
            size="sm"
            loading={query.isFetchingNextPage}
            onClick={() => void query.fetchNextPage()}
          >
            {t("more")}
          </Button>
        ) : null}
      </div>

      {action?.kind === "rename" ? (
        <RenameDialog
          title={action.title}
          pending={rename.isPending}
          failed={rename.isError}
          onClose={() => setAction(null)}
          onSave={(title) =>
            rename.mutate(
              { id: action.id, title },
              { onSuccess: () => setAction(null) },
            )
          }
        />
      ) : null}
      {action?.kind === "share" ? (
        <Suspense fallback={null}>
          <ShareModal
            sessionId={action.id}
            sessionTitle={action.title}
            onClose={() => setAction(null)}
          />
        </Suspense>
      ) : null}
      {action?.kind === "delete" ? (
        <ConfirmDialog
          open
          title={t("deleteTitle")}
          description={t("deleteDescription", { title: action.title })}
          confirmLabel={t("delete")}
          pending={remove.isPending}
          error={remove.isError ? t("failed") : null}
          onClose={() => setAction(null)}
          onConfirm={() =>
            remove.mutate(action.id, {
              onSuccess: () => {
                setAction(null);
                if (action.id !== activeId) return;
                announceNewChat();
                router.push("/chat");
              },
            })
          }
        />
      ) : null}
    </section>
  );
}

function RenameDialog({
  title,
  pending,
  failed,
  onSave,
  onClose,
}: {
  title: string;
  pending: boolean;
  failed: boolean;
  onSave: (title: string) => void;
  onClose: () => void;
}) {
  const t = useTranslations("nav.shell.recent");
  const [value, setValue] = useState(title);
  function onSubmit(event: FormEvent) {
    event.preventDefault();
    onSave(value);
  }
  return (
    <Dialog open title={t("renameTitle")} onClose={onClose}>
      <form onSubmit={onSubmit} className="space-y-4">
        <Field label={t("name")} error={failed ? t("failed") : null}>
          <Input
            data-overlay-autofocus="true"
            maxLength={255}
            value={value}
            onChange={(event) => setValue(event.target.value)}
          />
        </Field>
        <div className="flex justify-end">
          <Button type="submit" variant="primary" loading={pending}>
            {t("save")}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
