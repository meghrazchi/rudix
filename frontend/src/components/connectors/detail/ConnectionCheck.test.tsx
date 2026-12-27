import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ConnectionCheck } from "@/components/connectors/detail/ConnectionCheck";

const request = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/request", () => ({ apiRequest: request }));

function step(name: string, status: string, code: string) {
  return { name, status, code, message: `Message of ${code}` };
}

async function check() {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <ConnectionCheck connectionId="conn 1" />
    </QueryClientProvider>,
  );
  await userEvent.click(
    screen.getByRole("button", { name: "Check connection" }),
  );
}

describe("ConnectionCheck", () => {
  beforeEach(() => {
    request.mockReset();
  });

  it("shows that every step works", async () => {
    request.mockResolvedValue({
      ok: true,
      steps: [
        step("sign_in", "ok", "signed_in"),
        step("list", "ok", "nothing_found"),
        step("read", "skipped", "nothing_to_read"),
      ],
    });
    await check();
    expect(await screen.findByText("The connection works.")).toBeVisible();
    expect(screen.getByText("There is nothing to sync yet.")).toBeVisible();
    expect(screen.getByText("Not checked")).toBeVisible();
    expect(screen.queryByText("Message of signed_in")).toBeNull();
    expect(request).toHaveBeenCalledWith("/connectors/conn%201/check", {
      method: "POST",
    });
  });

  it("says in plain words what failed", async () => {
    request.mockResolvedValue({
      ok: false,
      steps: [
        step("sign_in", "ok", "signed_in"),
        step("list", "failed", "permission_denied"),
        step("read", "failed", "something_new"),
      ],
    });
    await check();
    expect(
      await screen.findByText("The connection has a problem."),
    ).toBeVisible();
    expect(
      screen.getByText("The account may not read this source."),
    ).toBeVisible();
    expect(screen.getByText("Message of something_new")).toBeVisible();
  });

  it("shows that it is checking and an error of the request", async () => {
    let fail: (error: Error) => void = () => undefined;
    request.mockReturnValue(
      new Promise((_, reject) => {
        fail = reject;
      }),
    );
    await check();
    expect(await screen.findByText("Checking…")).toBeVisible();
    fail(new Error("offline"));
    await waitFor(() => expect(screen.getByRole("alert")).toBeVisible());
  });
});
