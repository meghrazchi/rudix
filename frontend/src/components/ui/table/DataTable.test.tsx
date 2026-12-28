import { useState } from "react";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { DataTable, type TableColumn, type TableSort } from "@/components/ui";
import { sortRows } from "@/components/ui/table/use-table-state";

type Person = { id: string; name: string; questions: number | null };

const PEOPLE: Person[] = [
  { id: "1", name: "Mia", questions: 3 },
  { id: "2", name: "Ali", questions: null },
  { id: "3", name: "Zoe", questions: 12 },
];
const COLUMNS: TableColumn<Person>[] = [
  {
    id: "name",
    header: "Name",
    cell: (p) => p.name,
    sortValue: (p) => p.name,
  },
  {
    id: "questions",
    header: "Questions",
    cell: (p) => p.questions ?? "-",
    sortValue: (p) => p.questions,
    align: "end",
  },
  { id: "note", header: "Note", cell: () => "note", defaultHidden: true },
];
const BASE = {
  label: "People",
  columns: COLUMNS,
  rows: PEOPLE,
  rowId: (p: Person) => p.id,
  rowLabel: (p: Person) => p.name,
};

function names(): string[] {
  return screen
    .getAllByRole("row")
    .slice(1)
    .map((row) => within(row).getAllByRole("cell")[0].textContent ?? "");
}

describe("DataTable", () => {
  beforeEach(() => window.localStorage.clear());
  afterEach(() => vi.restoreAllMocks());

  it("sorts on the client: up, down, back; empty values stay last", async () => {
    render(<DataTable {...BASE} />);
    const questions = screen.getByRole("button", { name: "Questions" });
    await userEvent.click(questions);
    expect(names()).toEqual(["Mia", "Zoe", "Ali"]);
    expect(
      screen.getByRole("columnheader", { name: "Questions" }),
    ).toHaveAttribute("aria-sort", "ascending");
    await userEvent.click(questions);
    expect(names()).toEqual(["Zoe", "Mia", "Ali"]);
    await userEvent.click(questions);
    expect(names()).toEqual(["Mia", "Ali", "Zoe"]);
    await userEvent.click(screen.getByRole("button", { name: "Name" }));
    expect(names()).toEqual(["Ali", "Mia", "Zoe"]);
  });

  it("leaves the order alone for a column without a sort value", () => {
    const sort: TableSort = { columnId: "note", direction: "asc" };
    expect(sortRows(PEOPLE, COLUMNS, sort)).toBe(PEOPLE);
  });

  it("leaves out a column on phones, heading and cells alike", () => {
    render(
      <DataTable
        {...BASE}
        columns={[COLUMNS[0], { ...COLUMNS[1], hideOnPhone: true }]}
      />,
    );
    const hidden = "max-sm:hidden";
    const [name, questions] = screen.getAllByRole("columnheader");
    expect(questions).toHaveClass(hidden);
    expect(name).not.toHaveClass(hidden);
    const cells = within(screen.getAllByRole("row")[1]).getAllByRole("cell");
    expect(cells[1]).toHaveClass(hidden);
    expect(cells[0]).not.toHaveClass(hidden);
  });

  it("hands sorting to the server when asked to", async () => {
    const onSortChange = vi.fn();
    const columns: TableColumn<Person>[] = [
      { id: "name", header: "Name", cell: (p) => p.name, sortable: true },
    ];
    const { rerender } = render(
      <DataTable {...BASE} columns={columns} onSortChange={onSortChange} />,
    );
    await userEvent.click(screen.getByRole("button", { name: "Name" }));
    expect(onSortChange).toHaveBeenCalledWith({
      columnId: "name",
      direction: "asc",
    });
    rerender(
      <DataTable
        {...BASE}
        columns={columns}
        sort={{ columnId: "name", direction: "desc" }}
        onSortChange={onSortChange}
      />,
    );
    expect(names()).toEqual(["Mia", "Ali", "Zoe"]);
    expect(screen.getByRole("columnheader")).toHaveAttribute(
      "aria-sort",
      "descending",
    );
  });

  it("opens a row by click and by its button, once each", async () => {
    const onRowOpen = vi.fn();
    render(<DataTable {...BASE} onRowOpen={onRowOpen} />);
    await userEvent.click(screen.getByRole("button", { name: "Mia" }));
    await userEvent.click(screen.getByText("12"));
    expect(onRowOpen.mock.calls.map(([p]) => p.name)).toEqual(["Mia", "Zoe"]);
  });

  it("remembers the chosen columns", async () => {
    const { unmount } = render(<DataTable {...BASE} storageKey="people" />);
    expect(screen.queryByRole("columnheader", { name: "Note" })).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Columns" }));
    await userEvent.click(screen.getByRole("checkbox", { name: "Note" }));
    await userEvent.click(screen.getByRole("checkbox", { name: "Questions" }));
    unmount();
    render(<DataTable {...BASE} storageKey="people" />);
    expect(
      screen.getByRole("columnheader", { name: "Note" }),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("columnheader", { name: /Questions/ }),
    ).toBeNull();
  });

  it.each(["not json", '{"a":1}'])(
    "ignores a broken stored choice (%s) and a full storage",
    async (stored) => {
      window.localStorage.setItem("rudix.table.people", stored);
      vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
        throw new Error("full");
      });
      render(<DataTable {...BASE} storageKey="people" />);
      await userEvent.click(screen.getByRole("button", { name: "Columns" }));
      await userEvent.click(screen.getByRole("checkbox", { name: "Note" }));
      expect(
        screen.getByRole("columnheader", { name: "Note" }),
      ).toBeInTheDocument();
    },
  );

  it("keeps the choice for the visit without a storage key", async () => {
    render(<DataTable {...BASE} columns={COLUMNS.slice(0, 2)} />);
    await userEvent.click(screen.getByRole("button", { name: "Columns" }));
    await userEvent.click(screen.getByRole("checkbox", { name: "Questions" }));
    expect(screen.getAllByRole("columnheader")).toHaveLength(1);
    expect(window.localStorage).toHaveLength(0);
  });

  it("selects rows for bulk actions without opening them", async () => {
    const onRowOpen = vi.fn();
    const run = vi.fn();
    render(
      <DataTable
        {...BASE}
        onRowOpen={onRowOpen}
        bulkActions={(ids, clear) => (
          <button
            type="button"
            onClick={() => {
              run(ids);
              clear();
            }}
          >
            Remove
          </button>
        )}
      />,
    );
    expect(screen.queryByRole("group", { name: /selected rows/ })).toBeNull();
    const mia = screen.getByRole("checkbox", { name: "Select Mia" });
    await userEvent.click(mia);
    expect(screen.getByText("1 selected")).toBeInTheDocument();
    await userEvent.click(mia);
    await userEvent.click(mia);
    await userEvent.click(screen.getByRole("button", { name: "Remove" }));
    expect(run).toHaveBeenCalledWith(["1"]);
    expect(onRowOpen).not.toHaveBeenCalled();

    const all = screen.getByRole("checkbox", { name: /Select all/ });
    await userEvent.click(all);
    expect(screen.getByText("3 selected")).toBeInTheDocument();
    await userEvent.click(all);
    expect(screen.queryByText(/ selected$/)).toBeNull();
    await userEvent.click(all);
    await userEvent.click(
      screen.getByRole("button", { name: "Clear selection" }),
    );
    expect(all).not.toBeChecked();
  });

  it("names a row by its id without a row label", () => {
    render(
      <DataTable {...BASE} rowLabel={undefined} bulkActions={() => null} />,
    );
    expect(
      screen.getByRole("checkbox", { name: "Select 2" }),
    ).toBeInTheDocument();
  });

  it("searches and filters, and explains an empty result", async () => {
    function Example() {
      const [query, setQuery] = useState("");
      const [role, setRole] = useState<string | null>(null);
      const rows = PEOPLE.filter((p) => p.name.includes(query) && !role);
      return (
        <DataTable
          {...BASE}
          rows={rows}
          emptyTitle="No people yet"
          emptyAction={<button type="button">Invite</button>}
          toolbarActions={<button type="button">Export</button>}
          search={{ value: query, onChange: setQuery, placeholder: "Find" }}
          filters={[
            {
              id: "role",
              label: "Role",
              options: [{ value: "owner", label: "Owner" }],
              value: role,
              onChange: setRole,
            },
          ]}
        />
      );
    }
    render(<Example />);
    expect(screen.getByRole("button", { name: "Export" })).toBeInTheDocument();
    await userEvent.type(screen.getByRole("searchbox", { name: "Find" }), "Q");
    expect(screen.getByText("Nothing matches")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Invite" })).toBeNull();
    await userEvent.clear(screen.getByRole("searchbox"));

    const role = screen.getByRole("combobox", { name: "Role" });
    await userEvent.selectOptions(role, "owner");
    expect(screen.getByText("Nothing matches")).toBeInTheDocument();
    await userEvent.click(
      screen.getByRole("button", { name: "Remove filter Role" }),
    );
    expect(names()).toHaveLength(3);
    await userEvent.selectOptions(role, "owner");
    await userEvent.click(
      screen.getByRole("button", { name: "Clear filters" }),
    );
    await userEvent.selectOptions(role, "");
    expect(names()).toHaveLength(3);
  });

  it("shows its own empty text without a search", () => {
    render(<DataTable {...BASE} rows={[]} emptyTitle="No people yet" />);
    expect(screen.getByText("No people yet")).toBeInTheDocument();
  });

  it("does not count the starting value of a filter as narrowed", () => {
    const filter = {
      id: "status",
      label: "Status",
      options: [
        { value: "open", label: "Open" },
        { value: "closed", label: "Closed" },
      ],
      initial: "open",
      onChange: vi.fn(),
    };
    const view = (value: string) => (
      <DataTable
        {...BASE}
        rows={[]}
        emptyTitle="Nothing open"
        filters={[{ ...filter, value }]}
      />
    );
    const { rerender } = render(view("open"));
    expect(screen.getByText("Nothing open")).toBeInTheDocument();
    rerender(view("closed"));
    expect(screen.getByText("Nothing matches")).toBeInTheDocument();
  });

  it("pages by number", async () => {
    const onPageChange = vi.fn();
    const paging = { kind: "pages" as const, pageSize: 3, onPageChange };
    const { rerender } = render(
      <DataTable {...BASE} paging={{ ...paging, page: 2, total: 7 }} />,
    );
    expect(screen.getByText("4 to 6 of 7")).toBeInTheDocument();
    expect(screen.getByText("Page 2 of 3")).toBeInTheDocument();
    await userEvent.click(
      screen.getByRole("button", { name: "Previous page" }),
    );
    await userEvent.click(screen.getByRole("button", { name: "Next page" }));
    expect(onPageChange.mock.calls).toEqual([[1], [3]]);
    rerender(<DataTable {...BASE} paging={{ ...paging, page: 1, total: 0 }} />);
    expect(screen.getByText("0 to 0 of 0")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Next page" })).toBeDisabled();
  });

  it("loads more for cursor-paged lists", async () => {
    const onLoadMore = vi.fn();
    const paging = {
      kind: "more" as const,
      shown: 3,
      hasMore: true,
      isLoadingMore: false,
      onLoadMore,
    };
    const { rerender } = render(<DataTable {...BASE} paging={paging} />);
    await userEvent.click(screen.getByRole("button", { name: /more/i }));
    expect(onLoadMore).toHaveBeenCalledOnce();
    rerender(<DataTable {...BASE} paging={{ ...paging, total: 9 }} />);
    expect(screen.getByText(/9/)).toBeInTheDocument();
  });
});
