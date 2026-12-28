import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ConnectionSetup } from "@/components/connectors/setup/ConnectionSetup";
import type { ConnectorSetup } from "@/lib/api/connector-setup";
import { renderWithProviders } from "@/test/render";

const api = vi.hoisted(() => ({
  save: vi.fn(),
  list: vi.fn(),
}));

vi.mock("@/lib/api/connector-setup", () => ({
  saveConnectorSettings: api.save,
  listSelectableSources: api.list,
}));

const source = (id: string, name: string, selectable = true) => ({
  id,
  name,
  source_type: "room",
  parent_id: null,
  url: null,
  selectable,
});

const SETUP: ConnectorSetup = {
  connection_id: "c1",
  complete: false,
  confirmed: false,
  missing: ["rooms"],
  has_source_list: true,
  warnings: ["Demo can read every room."],
  values: { months: 12, order: "new_first", archived: false, tags: [] },
  fields: [
    {
      name: "rooms",
      step: "choose",
      required: true,
      definition: { type: "array", title: "Rooms" },
    },
    {
      name: "months",
      step: "advanced",
      required: false,
      definition: {
        type: "integer",
        title: "Months",
        minimum: 1,
        maximum: 60,
      },
    },
    {
      name: "order",
      step: "advanced",
      required: false,
      definition: {
        type: "string",
        title: "Order",
        enum: ["new_first", "old_first"],
      },
    },
    {
      name: "archived",
      step: "advanced",
      required: false,
      definition: { type: "boolean", title: "Archived rooms" },
    },
    {
      name: "tags",
      step: "advanced",
      required: false,
      definition: {
        type: "array",
        title: "Tags",
        description: "Only these tags.",
      },
    },
    {
      name: "label",
      step: "advanced",
      required: false,
      definition: { type: "string", title: "Label" },
    },
  ],
};

function show(setup: ConnectorSetup = SETUP, providerKey = "demo") {
  return renderWithProviders(
    <ConnectionSetup
      connectionId="c1"
      providerKey={providerKey}
      providerName="Demo"
      setup={setup}
    />,
  );
}

const start = () => screen.getByRole("button", { name: "Start syncing" });

describe("ConnectionSetup", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.save.mockResolvedValue({ complete: true });
    api.list.mockResolvedValue({
      items: [source("R1", "General"), source("F1", "Folder", false)],
      next_cursor: null,
    });
  });

  it("needs one choice and one click", async () => {
    show();
    expect(screen.getByText("Demo can read every room.")).toBeInTheDocument();
    expect(start()).toBeDisabled();
    // Defaults stay out of the way.
    expect(screen.queryByLabelText("Months")).not.toBeInTheDocument();
    const user = userEvent.setup();
    const room = await screen.findByRole("checkbox", { name: "General" });
    expect(
      screen.queryByRole("checkbox", { name: "Folder" }),
    ).not.toBeInTheDocument();
    expect(screen.getByText("Nothing selected")).toBeInTheDocument();
    await user.click(room);
    await user.click(room);
    expect(start()).toBeDisabled();
    await user.click(room);
    expect(screen.getByText("1 selected")).toBeInTheDocument();
    await user.click(start());
    // Untouched settings are not sent.
    expect(api.save).toHaveBeenCalledWith("c1", { rooms: ["R1"] });
    expect(
      await screen.findByText("Saved. The next sync uses these settings."),
    ).toBeInTheDocument();
  });

  it("sends only the advanced settings that were changed", async () => {
    show({
      ...SETUP,
      complete: true,
      confirmed: true,
      values: { ...SETUP.values, rooms: ["R9"] },
    });
    const user = userEvent.setup();
    expect(
      screen.queryByText("Demo can read every room."),
    ).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Advanced settings/ }));
    const months = screen.getByLabelText("Months");
    await user.clear(months);
    await user.type(months, "99");
    await user.tab();
    expect(screen.getByRole("alert")).toHaveTextContent(
      "Enter a number from 1 to 60.",
    );
    const save = screen.getByRole("button", { name: "Save and sync" });
    expect(save).toBeDisabled();
    await user.clear(months);
    await user.type(months, "6");
    await user.selectOptions(screen.getByLabelText("Order"), "old first");
    await user.click(screen.getByLabelText("Archived rooms"));
    await user.type(screen.getByLabelText("Tags"), "a, b");
    expect(
      screen.getByText("Only these tags. Separate several with commas."),
    ).toBeInTheDocument();
    await user.click(save);
    expect(api.save).toHaveBeenCalledWith("c1", {
      rooms: ["R9"],
      months: 6,
      order: "old_first",
      archived: true,
      tags: ["a", "b"],
    });
  });

  it("takes IDs typed in under the advanced settings for a choice", async () => {
    show(
      {
        ...SETUP,
        values: { site_ids: [], drive_ids: ["drive:a"] },
        fields: [
          {
            name: "site_ids",
            step: "choose",
            required: false,
            definition: { type: "array", title: "Sites" },
          },
          {
            name: "drive_ids",
            step: "advanced",
            required: false,
            definition: { type: "array", title: "Drives" },
          },
        ],
      },
      "microsoft-sharepoint-onedrive",
    );
    // The label comes from the translations, not from the schema.
    expect(
      screen.getByRole("searchbox", {
        name: "Search Sites, libraries, and OneDrive",
      }),
    ).toBeInTheDocument();
    expect(start()).toBeEnabled();
    // Before the first sync: what stays closed, and what to do about it.
    expect(
      screen.getByText(/own groups .* stay closed until .* AllSites\.Read/),
    ).toBeInTheDocument();
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: /Advanced/ }));
    await user.clear(screen.getByLabelText("Library or drive IDs"));
    expect(start()).toBeDisabled();
  });

  it("lets a connection that syncs everything go on without a choice", async () => {
    show({ ...SETUP, complete: true, confirmed: true, missing: [] });
    expect(
      screen.getByText(/Demo syncs everything this account can open/),
    ).toBeInTheDocument();
    const user = userEvent.setup();
    const save = screen.getByRole("button", { name: "Save and sync" });
    await user.click(save);
    // No choice is sent, so nothing changes.
    expect(api.save).toHaveBeenLastCalledWith("c1", {});
    await user.click(await screen.findByRole("checkbox", { name: "General" }));
    await user.click(save);
    expect(api.save).toHaveBeenLastCalledWith("c1", { rooms: ["R1"] });
  });

  it("offers one button when there is nothing to choose", async () => {
    api.save.mockRejectedValue(new Error("months: too large"));
    show({
      ...SETUP,
      warnings: [],
      fields: [],
      values: {},
      has_source_list: false,
    });
    expect(
      screen.getByRole("heading", { name: "Ready to sync" }),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /Advanced/ }),
    ).not.toBeInTheDocument();
    await userEvent.click(start());
    expect(api.save).toHaveBeenCalledWith("c1", {});
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(api.list).not.toHaveBeenCalled();
  });

  it("searches, loads more and keeps what was picked before", async () => {
    api.list.mockImplementation(
      async (_: string, { query, cursor }: Record<string, string | null>) => {
        if (query === "none") {
          return cursor
            ? { items: [source("R7", "Nonesuch")], next_cursor: null }
            : { items: [], next_cursor: "n2" };
        }
        if (query) return { items: [], next_cursor: null };
        return cursor
          ? { items: [source("R2", "Second")], next_cursor: null }
          : { items: [source("R1", "General")], next_cursor: "p2" };
      },
    );
    show();
    const user = userEvent.setup();
    await user.click(await screen.findByRole("checkbox", { name: "General" }));
    await user.click(screen.getByRole("button", { name: "Show more" }));
    await user.click(await screen.findByRole("checkbox", { name: "Second" }));
    const search = screen.getByRole("searchbox", { name: "Search Rooms" });
    await user.type(search, "none");
    // The first page of matches is empty, the next one is not.
    await waitFor(() =>
      expect(screen.getByText("Nothing found.")).toBeInTheDocument(),
    );
    await user.click(screen.getByRole("button", { name: "Show more" }));
    expect(
      await screen.findByRole("checkbox", { name: "Nonesuch" }),
    ).not.toBeChecked();
    await user.type(search, "x");
    await waitFor(() =>
      expect(screen.getByText("Nothing found.")).toBeInTheDocument(),
    );
    expect(screen.getByText("2 selected")).toBeInTheDocument();
    await user.click(start());
    expect(api.save).toHaveBeenCalledWith("c1", { rooms: ["R1", "R2"] });
  });

  it("offers another try when the list cannot be read", async () => {
    api.list.mockRejectedValueOnce(new Error("sign in to the source again"));
    show();
    const retry = await screen.findByRole("button", { name: /retry|again/i });
    await userEvent.click(retry);
    const list = await screen.findByRole("group", { name: "Rooms" });
    expect(within(list).getByText("General")).toBeInTheDocument();
  });

  it("says so when the account has nothing to choose from", async () => {
    api.list.mockResolvedValue({ items: [], next_cursor: null });
    show();
    expect(
      await screen.findByText("This account has nothing to choose from."),
    ).toBeInTheDocument();
  });
});
