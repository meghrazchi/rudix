import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { NextIntlClientProvider } from "next-intl";
import { beforeEach, describe, expect, it, vi } from "vitest";

import enMessages from "@/i18n/messages/en.json";
import { ApiClientError } from "@/lib/api/errors";
import { currentStepUpToken } from "@/lib/auth/step-up-context";
import { StepUpHost, useStepUp } from "@/lib/auth/use-step-up";

const mfaApi = vi.hoisted(() => ({ requestStepUp: vi.fn() }));
vi.mock("@/lib/api/mfa", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/mfa")>()),
  requestStepUp: (...args: unknown[]) => mfaApi.requestStepUp(...args),
}));

function stepUpRequired(): ApiClientError {
  return new ApiClientError({
    status: 403,
    code: "step_up_required",
    message: "step up",
    details: null,
    requestId: null,
    userMessage: "step up",
    actionMessage: null,
    retryable: false,
  });
}

function Probe({ action }: { action: () => Promise<string> }) {
  const { runWithStepUp, stepUpDialog } = useStepUp();
  return (
    <div>
      <button
        type="button"
        onClick={() => {
          void runWithStepUp(action).then(
            (value) => (document.title = value),
            (error: Error) => (document.title = error.name),
          );
        }}
      >
        run
      </button>
      {stepUpDialog}
    </div>
  );
}

function renderProbe(action: () => Promise<string>, withHost = false) {
  return render(
    <NextIntlClientProvider locale="en" messages={enMessages}>
      {withHost ? <StepUpHost /> : null}
      <Probe action={action} />
    </NextIntlClientProvider>,
  );
}

describe("useStepUp (R09-02)", () => {
  beforeEach(() => {
    mfaApi.requestStepUp.mockReset();
    document.title = "";
  });

  it.each([false, true])(
    "prompts on 403 step_up_required, gets a token, and retries once (host: %s)",
    async (withHost) => {
      const headers: Array<string | null> = [];
      const action = vi.fn(async () => {
        headers.push(currentStepUpToken());
        if (headers.length === 1) throw stepUpRequired();
        return "saved";
      });
      mfaApi.requestStepUp.mockResolvedValue({
        step_up_token: "tok-1",
        expires_in: 300,
      });
      renderProbe(action, withHost);

      await userEvent.click(screen.getByRole("button", { name: "run" }));
      const dialog = await screen.findByRole("dialog");
      expect(dialog).toBeDefined();
      const input = screen.getByLabelText("Authentication code");
      expect(input.getAttribute("inputmode")).toBe("numeric");
      expect(input.getAttribute("autocomplete")).toBe("one-time-code");
      await userEvent.type(input, "123456");
      await userEvent.click(screen.getByRole("button", { name: "Confirm" }));

      await waitFor(() => expect(document.title).toBe("saved"));
      expect(mfaApi.requestStepUp).toHaveBeenCalledWith({ code: "123456" });
      expect(headers).toEqual([null, "tok-1"]);
      expect(screen.queryByRole("dialog")).toBeNull();
    },
  );

  it("uses a recovery code, shows a wrong code, and cancels", async () => {
    mfaApi.requestStepUp.mockRejectedValue(stepUpRequired());
    const action = vi.fn(async () => {
      throw stepUpRequired();
    });
    renderProbe(action);
    await userEvent.click(screen.getByRole("button", { name: "run" }));
    await screen.findByRole("dialog");
    await userEvent.click(screen.getByText("Use a recovery code"));
    await userEvent.type(screen.getByLabelText("Recovery code"), "abcde-fghjk");
    await userEvent.click(screen.getByRole("button", { name: "Confirm" }));
    expect(await screen.findByRole("alert")).toBeDefined();
    expect(mfaApi.requestStepUp).toHaveBeenCalledWith({
      recoveryCode: "abcde-fghjk",
    });
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(document.title).toBe("StepUpCancelledError"));
    expect(action).toHaveBeenCalledTimes(1);
  });

  it("refuses an incomplete code without calling the API", async () => {
    renderProbe(async () => {
      throw stepUpRequired();
    });
    await userEvent.click(screen.getByRole("button", { name: "run" }));
    await screen.findByRole("dialog");
    await userEvent.type(screen.getByLabelText("Authentication code"), "12");
    await userEvent.click(screen.getByRole("button", { name: "Confirm" }));
    expect(await screen.findByRole("alert")).toBeDefined();
    expect(mfaApi.requestStepUp).not.toHaveBeenCalled();
  });
});

describe("StepUpHost registration", () => {
  it("keeps a newer host registered when an older one unmounts", async () => {
    mfaApi.requestStepUp.mockResolvedValue({
      step_up_token: "tok-2",
      expires_in: 300,
    });
    const first = render(
      <NextIntlClientProvider locale="en" messages={enMessages}>
        <StepUpHost />
      </NextIntlClientProvider>,
    );
    const second = render(
      <NextIntlClientProvider locale="en" messages={enMessages}>
        <StepUpHost />
        <Probe
          action={vi
            .fn<() => Promise<string>>()
            .mockRejectedValueOnce(stepUpRequired())
            .mockResolvedValue("done")}
        />
      </NextIntlClientProvider>,
    );
    first.unmount();

    await userEvent.click(screen.getByRole("button", { name: "run" }));
    await userEvent.type(
      await screen.findByLabelText("Authentication code"),
      "123456",
    );
    await userEvent.click(screen.getByRole("button", { name: "Confirm" }));
    await waitFor(() => expect(document.title).toBe("done"));
    second.unmount();
  });
});
