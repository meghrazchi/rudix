import { render, screen } from "@testing-library/react";
import { createTranslator } from "next-intl";
import { describe, expect, it } from "vitest";

import { syncState } from "@/components/connectors/detail/connection-format";
import { RunProgress } from "@/components/connectors/detail/RunProgress";
import ar from "@/i18n/messages/ar.json";
import de from "@/i18n/messages/de.json";
import en from "@/i18n/messages/en.json";
import es from "@/i18n/messages/es.json";
import fa from "@/i18n/messages/fa.json";
import fr from "@/i18n/messages/fr.json";
import type { SyncRun } from "@/lib/api/connector-sync";
import { formatTime } from "@/lib/i18n-format";

const AT = "2026-01-01T12:30:00Z";

function run(progress: object | null, rest: object = {}): SyncRun {
  return {
    id: "run-1",
    status: "running",
    error_message: null,
    progress: progress && {
      items_seen: 1200,
      items_skipped: 0,
      deletions_held: 0,
      message: "English sentence",
      ...progress,
    },
    ...rest,
  } as unknown as SyncRun;
}

function text(value: SyncRun): string {
  return render(<RunProgress run={value} />).container.textContent ?? "";
}

describe("RunProgress", () => {
  it("shows how many items were read and when the last step was", () => {
    const shown = text(
      run({ state: "syncing", last_progress_at: new Date().toISOString() }),
    );
    expect(shown).toMatch(/Syncing, 1,200 items so far.*Last progress/);
    expect(screen.getByRole("time")).toBeInTheDocument();
  });

  it("shows until when it waits for the source", () => {
    expect(text(run({ state: "waiting_for_source", resume_at: AT }))).toBe(
      `The source asked us to wait. Continues at ${formatTime(AT, "en")}`,
    );
  });

  it("shows which try comes next and why", () => {
    const shown = text(
      run({
        state: "retrying",
        resume_at: AT,
        attempt: 2,
        max_attempts: 6,
        reason_code: "source_timeout",
      }),
    );
    expect(shown).toContain("(attempt 2 of 6)");
    expect(shown).toContain("The source took too long to answer.");
  });

  it("says why it stopped and what to do", () => {
    const shown = text(run({ state: "failed", reason_code: "auth_error" }));
    expect(shown).toContain("The source refused the sign-in.");
    expect(shown).toContain('Sign in again with "Reconnect".');
  });

  it("falls back to the stored message and the next sync", () => {
    const shown = text(run({ state: "failed" }, { error_message: "Broken." }));
    expect(shown).toBe("Broken.The next sync tries again.");
    expect(text(run({ state: "retrying" }))).toContain("attempt 0 of 0");
  });

  it("counts items that were left out or kept", () => {
    const shown = text(
      run({ state: "completed", items_skipped: 1, deletions_held: 30 }),
    );
    expect(shown).toBe(
      "1 item could not be read30 missing items were kept until a second check",
    );
    expect(
      text(
        run({ state: "completed", items_skipped: null, deletions_held: null }),
      ),
    ).toBe("");
  });

  it("shows the message of a server without progress", () => {
    expect(text(run(null, { error_message: "Old." }))).toBe("Old.");
    expect(text(run(null))).toBe("");
  });

  it("names every state and reason in every language", () => {
    const states = [
      "syncing",
      "queued",
      "waiting_for_other_syncs",
      "waiting_for_source",
      "retrying",
      "confirming",
      "interrupted",
      "skipped",
      "held",
    ];
    const reasons = Object.keys(en.connectors.detail.progress.reasons);
    for (const [locale, messages] of Object.entries({
      ar,
      de,
      en,
      es,
      fa,
      fr,
    })) {
      const t = createTranslator({
        locale,
        messages: messages as typeof en,
        namespace: "connectors.detail.progress",
        onError: (error) => {
          throw error;
        },
      });
      for (const state of states) {
        const values = { count: 3, time: "12:30", attempt: 1, max: 6 };
        expect(t(state as "syncing", values)).not.toMatch(/[{}\u2014]/);
      }
      for (const reason of reasons) {
        expect(t(`reasons.${reason}` as "reasons.auth_error")).toBeTruthy();
      }
    }
  });
});

describe("syncState", () => {
  it("tells waiting from running", () => {
    const base = {
      connectionStatus: "active",
      credentialStatus: "active",
      latestRun: undefined,
      job: undefined,
    };
    const waiting = run({ state: "retrying" });
    expect(syncState({ ...base, activeRun: waiting })).toBe("waiting");
    const running = run({ state: "syncing" });
    expect(syncState({ ...base, activeRun: running })).toBe("running");
  });
});
