"use client";

import { Suspense, useEffect, useRef, useState } from "react";
import Link from "next/link";
import Image from "next/image";
import { useRouter, useSearchParams } from "next/navigation";

import { refreshAccessToken } from "@/lib/api/request";
import { resolveAuthenticatedNavigationTarget } from "@/lib/app-routes";
import type { AuthenticatedSession } from "@/lib/auth-session";
import { readLegacySessionParams, safeNextPath } from "@/lib/sso-callback";
import { useAuthSession } from "@/lib/use-auth-session";

type CallbackStatus =
  | "loading"
  | "success"
  | "error_missing_token"
  | "error_exchange";

export default function SSOCallbackPage() {
  return (
    <Suspense fallback={<SSOCallbackShell status="loading" message={null} />}>
      <SSOCallbackContent />
    </Suspense>
  );
}

const EXCHANGE_FAILED_MESSAGE =
  "We could not complete your SSO sign-in. Please try again or contact your administrator.";

function SSOCallbackContent() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const { setAuthenticatedSession } = useAuthSession();
  const ran = useRef(false);

  // 0.9.0 (R09-10): `next` is accepted only as a relative in-app path.
  const next = safeNextPath(searchParams.get("next"));
  const [status, setStatus] = useState<CallbackStatus>("loading");
  const [message, setMessage] = useState<string | null>(null);

  useEffect(() => {
    if (ran.current) return;
    ran.current = true;

    const finish = (session: AuthenticatedSession) => {
      setAuthenticatedSession(session);
      // Drop any session data from the URL and the history entry.
      window.history.replaceState(null, "", window.location.pathname);
      router.replace(resolveAuthenticatedNavigationTarget(next, session));
    };
    const fail = (nextStatus: CallbackStatus, nextMessage: string) => {
      setStatus(nextStatus);
      setMessage(nextMessage);
    };

    // Legacy redirect (SSO_CALLBACK_TOKEN_IN_URL=true): the session is in the query.
    const legacySession = readLegacySessionParams(searchParams);
    if (legacySession) {
      try {
        finish(legacySession);
      } catch {
        fail("error_exchange", EXCHANGE_FAILED_MESSAGE);
      }
      return;
    }

    // Default: the callback set the refresh cookie; the coordinator restores the session.
    void refreshAccessToken({ trigger: "startup" })
      .then((session) => {
        if (session) {
          finish(session);
          return;
        }
        fail(
          "error_missing_token",
          "SSO authentication did not return the expected session data. Please try again or contact your administrator.",
        );
      })
      .catch(() => {
        fail("error_exchange", EXCHANGE_FAILED_MESSAGE);
      });
  }, [next, router, searchParams, setAuthenticatedSession]);

  return <SSOCallbackShell status={status} message={message} />;
}

function SSOCallbackShell({
  status,
  message,
}: {
  status: CallbackStatus;
  message: string | null;
}) {
  return (
    <div
      data-public-theme="system"
      className="rudix-public bg-site-canvas text-site-ink flex min-h-screen items-center justify-center bg-[radial-gradient(60%_45%_at_50%_0%,var(--site-accent-soft),transparent)] px-6"
    >
      <main className="border-site-border bg-site-surface w-full max-w-md rounded-3xl border p-8 text-center shadow-[0_24px_60px_-32px_rgba(15,17,23,0.25)]">
        <div className="mb-4 flex justify-center">
          <Image
            src="/brand/rudix-mark.svg"
            alt="Rudix logo"
            width={32}
            height={32}
            className="h-8 w-8"
          />
        </div>

        {status === "loading" || status === "success" ? (
          <>
            <h1 className="text-site-ink mb-2 text-xl font-bold">
              Completing sign-in…
            </h1>
            <p className="text-site-ink-muted text-sm">
              Verifying your SSO session. You will be redirected shortly.
            </p>
            <div className="mt-4 flex justify-center">
              <span className="border-site-accent inline-block h-5 w-5 animate-spin rounded-full border-2 border-t-transparent" />
            </div>
          </>
        ) : (
          <>
            <h1 className="text-site-ink mb-2 text-xl font-bold">
              SSO sign-in failed
            </h1>
            <p className="text-site-ink-muted text-sm">
              {message ?? "An error occurred. Please try again."}
            </p>
            <Link
              href="/login"
              className="bg-site-accent text-site-on-accent hover:bg-site-accent-hover mt-5 inline-block rounded-full px-5 py-2 text-sm font-semibold transition"
            >
              Back to sign-in
            </Link>
          </>
        )}
      </main>
    </div>
  );
}
