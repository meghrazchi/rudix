import { fireEvent, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  ItemPicker,
  canPick,
  type ItemKind,
} from "@/components/admin/access/ItemPicker";
import type { PickerOption } from "@/components/admin/kit/SearchPicker";
import { apiFailure, createFakeApi } from "@/test/fake-api";
import { renderWithProviders } from "@/test/render";

const { api } = vi.hoisted(() => ({
  api: { current: null as unknown as ReturnType<typeof createFakeApi> },
}));
vi.mock("@/lib/api/request", async (original) => ({
  ...(await original<object>()),
  apiRequest: (...args: Parameters<typeof api.current.request>) =>
    api.current.request(...args),
}));

const ID = "123e4567-e89b-12d3-a456-426614174000";
const TIME = "2026-12-20T10:00:00Z";
const picked = vi.fn();

function Example({ kind }: { kind: ItemKind }) {
  const [value, setValue] = useState<PickerOption | null>(null);
  return (
    <ItemPicker
      kind={kind}
      label="Which one"
      value={value}
      onSelect={(option) => {
        picked(option);
        setValue(option);
      }}
    />
  );
}
const field = () => screen.getByRole("combobox", { name: "Which one" });
const type = (value: string) =>
  fireEvent.change(field(), { target: { value } });
const names = () =>
  screen.getAllByRole("option").map((option) => option.textContent);

beforeEach(() => {
  picked.mockReset();
  api.current = createFakeApi();
  api.current.reply({
    "/documents": { items: [{ document_id: "d1", filename: "Plan.pdf" }] },
    "/collections": { items: [{ collection_id: "c1", name: "Sales" }] },
    "/verified-answers": {
      items: [{ answer_id: "a1", question: "How long is leave?" }],
    },
    "/connectors/connections": {
      items: [
        {
          id: "k1",
          display_name: "Team wiki",
          provider: { display_name: "Confluence" },
        },
        {
          id: "k2",
          display_name: "Shared drive",
          provider: { display_name: "Google Drive" },
        },
      ],
    },
    "/connectors/k1/sync-runs": {
      items: [
        { id: "s0", started_at: null },
        { id: "s1", started_at: "2026-12-01T10:00:00Z" },
        { id: "s3", started_at: null },
      ],
    },
    "/connectors/k2/sync-runs": {
      items: [{ id: "s2", started_at: TIME }],
    },
    "/chat/sessions": { items: [{ session_id: "h1" }] },
    "/chat/sessions/h1/messages": {
      items: [
        { message_id: "m2", role: "assistant", content: "20 days." },
        {
          message_id: "m1",
          role: "user",
          content: "How many days?",
          created_at: TIME,
        },
      ],
    },
    "/evaluations/runs": {
      items: [
        { evaluation_run_id: "e1", run_name: "Nightly", created_at: TIME },
        { evaluation_run_id: ID, run_name: null, created_at: TIME },
      ],
    },
    "/admin/failed-jobs": {
      items: [
        {
          id: "j1",
          job_type: "reindex",
          error_code: "timeout",
          last_attempted_at: TIME,
        },
        {
          id: "j2",
          job_type: "extraction",
          error_code: null,
          last_attempted_at: null,
        },
      ],
    },
  });
});

describe("ItemPicker", () => {
  it.each<[ItemKind, string[]]>([
    ["document", ["Plan.pdf"]],
    ["collection", ["Sales"]],
    ["saved_answer", ["How long is leave?"]],
    ["connector", ["Team wikiConfluence", "Shared driveGoogle Drive"]],
  ])("lists every %s by name", async (kind, expected) => {
    renderWithProviders(<Example kind={kind} />);
    fireEvent.focus(field());
    await screen.findAllByRole("option");
    expect(names()).toEqual(expected);
  });

  it("tells runs and jobs apart by their time, newest first", async () => {
    const { unmount } = renderWithProviders(<Example kind="connector_sync" />);
    fireEvent.focus(field());
    await screen.findAllByRole("option");
    expect(names()[0]).toMatch(/^Shared drive.+/);
    expect(names()[1]).toMatch(/^Team wiki.+/);
    expect(names()[2]).toBe("Team wiki");
    unmount();

    const runs = renderWithProviders(<Example kind="evaluation_run" />);
    fireEvent.focus(field());
    await screen.findAllByRole("option");
    expect(names()[0]).toMatch(/^Nightly/);
    expect(names()[1]).toMatch(/^123e4567/);
    runs.unmount();

    const chat = renderWithProviders(<Example kind="chat_message" />);
    fireEvent.focus(field());
    await screen.findAllByRole("option");
    expect(names()[0]).toMatch(/^How many days\?/);
    chat.unmount();

    renderWithProviders(<Example kind="failed_job" />);
    fireEvent.focus(field());
    await screen.findAllByRole("option");
    expect(names()[0]).toMatch(/timeout · /);
    type("nothing like this");
    expect(await screen.findByText("Nothing found")).toBeInTheDocument();
    type("TIMEOUT");
    expect(names()).toHaveLength(1);
  });

  it("lets the server search where it can", async () => {
    renderWithProviders(<Example kind="document" />);
    type("plan");
    await waitFor(() =>
      expect(api.current.callsTo("/documents").at(-1)?.query).toMatchObject({
        search: "plan",
      }),
    );
  });

  it("takes a pasted ID that is not in the list", async () => {
    renderWithProviders(<Example kind="document" />);
    type(ID);
    const option = await screen.findByRole("option", { name: /Use this ID/ });
    fireEvent.mouseDown(option);
    expect(picked).toHaveBeenLastCalledWith({ id: ID, name: ID });
    expect(field()).toHaveValue(ID);
    // Typing again starts a new search.
    type("Plan");
    expect(picked).toHaveBeenLastCalledWith(null);
    expect(field()).toHaveValue("Plan");
  });

  it("closes its list on Escape without closing what is around it", async () => {
    const outside = vi.fn();
    renderWithProviders(
      <div onKeyDown={outside}>
        <Example kind="document" />
      </div>,
    );
    fireEvent.keyDown(field(), { key: "Escape" });
    expect(outside).toHaveBeenCalledTimes(1);
    fireEvent.focus(field());
    await screen.findAllByRole("option");
    // From nowhere, up means the last one.
    fireEvent.keyDown(field(), { key: "ArrowUp" });
    expect(screen.getByRole("option")).toHaveAttribute("aria-selected", "true");
    fireEvent.keyDown(field(), { key: "Escape" });
    expect(outside).toHaveBeenCalledTimes(2);
    expect(field()).toHaveAttribute("aria-expanded", "false");
  });

  it("says when the list could not be loaded", async () => {
    api.current.reply({ "/documents": apiFailure(500, "down") });
    renderWithProviders(<Example kind="document" />);
    fireEvent.focus(field());
    expect(
      await screen.findByText("The list could not be loaded."),
    ).toBeInTheDocument();
  });

  it("knows which kinds have a list", () => {
    expect(canPick("document")).toBe(true);
    expect(canPick("api_key")).toBe(false);
  });
});
