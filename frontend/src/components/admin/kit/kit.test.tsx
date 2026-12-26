import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { renderToString } from "react-dom/server";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AdminPage, TabPage } from "@/components/admin/kit/AdminPage";
import { AdminTable } from "@/components/admin/kit/AdminTable";
import { CopyField } from "@/components/admin/kit/CopyField";
import { Notice } from "@/components/admin/kit/Notice";
import { RowMenu } from "@/components/admin/kit/RowMenu";
import { SecretDialog } from "@/components/admin/kit/SecretDialog";
import { Disclosure, Facts, Section } from "@/components/admin/kit/Section";
import { StateText } from "@/components/admin/kit/StateText";
import { When } from "@/components/admin/kit/When";
import type { TableColumn } from "@/components/ui";
import { chooseRowAction } from "@/test/row-menu";

type Key = { id: string; name: string; owner: string };
const ROWS: Key[] = [
  { id: "1", name: "Build", owner: "Mia" },
  { id: "2", name: "Deploy", owner: "Ali" },
];
const COLUMNS: TableColumn<Key>[] = [
  { id: "name", header: "Name", cell: (row) => row.name },
  { id: "owner", header: "Owner", cell: (row) => row.owner },
  { id: "id", header: "ID", cell: (row) => row.id, defaultHidden: true },
];
const TABLE = {
  label: "Keys",
  columns: COLUMNS,
  rows: ROWS,
  rowId: (row: Key) => row.id,
  rowLabel: (row: Key) => row.name,
};

/** A window of phone or desktop width that can change. */
function setWidth(initial: boolean) {
  let phone = initial;
  const listeners = new Set<() => void>();
  vi.stubGlobal("matchMedia", () => ({
    get matches() {
      return phone;
    },
    addEventListener: (_: string, listener: () => void) =>
      listeners.add(listener),
    removeEventListener: (_: string, listener: () => void) =>
      listeners.delete(listener),
  }));
  return (next: boolean) => {
    phone = next;
    listeners.forEach((listener) => listener());
  };
}

beforeEach(() => window.localStorage.clear());
afterEach(() => vi.unstubAllGlobals());

describe("RowMenu", () => {
  it("shows nothing without actions and one action as a button", () => {
    const onSelect = vi.fn();
    const { container, rerender } = render(
      <RowMenu name="Build" actions={[]} />,
    );
    expect(container).toBeEmptyDOMElement();
    rerender(
      <RowMenu
        name="Build"
        actions={[{ label: "Revoke", danger: true, onSelect }]}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Revoke" }));
    expect(onSelect).toHaveBeenCalledOnce();
    rerender(<RowMenu name="Build" actions={[{ label: "Edit", onSelect }]} />);
    expect(screen.getByRole("button", { name: "Edit" })).toBeEnabled();
  });
});

describe("AdminTable", () => {
  it("keeps a row action from opening the row", async () => {
    const onRowOpen = vi.fn();
    const rotate = vi.fn();
    render(
      <AdminTable
        {...TABLE}
        onRowOpen={onRowOpen}
        rowActions={(row) => [
          { label: "Rotate", onSelect: () => rotate(row.id) },
          { label: "Revoke", danger: true, disabled: true, onSelect: vi.fn() },
        ]}
      />,
    );
    await chooseRowAction("Rotate", "Deploy");
    expect(rotate).toHaveBeenCalledWith("2");
    expect(onRowOpen).not.toHaveBeenCalled();
    expect(screen.queryByRole("group", { name: /Actions/ })).toBeNull();
  });

  it("puts less common filters behind one button and counts them", async () => {
    const onChange = vi.fn();
    const filter = {
      id: "owner",
      label: "Owner",
      value: "Mia",
      onChange,
      options: [{ value: "Mia", label: "Mia" }],
    };
    render(
      <AdminTable
        {...TABLE}
        moreFilters={[filter, { ...filter, id: "x", label: "X", value: null }]}
        toolbarActions={<button type="button">Export</button>}
      />,
    );
    expect(screen.getByText("1 more filter")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Export" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Filters" }));
    await userEvent.selectOptions(screen.getByLabelText("Owner"), "");
    expect(onChange).toHaveBeenLastCalledWith(null);
    await userEvent.selectOptions(screen.getByLabelText("X"), "Mia");
    expect(onChange).toHaveBeenLastCalledWith("Mia");
  });

  it("becomes a list on a phone and a table again on a wide window", () => {
    const setPhone = setWidth(true);
    const onRowOpen = vi.fn();
    const { unmount } = render(
      <AdminTable
        {...TABLE}
        onRowOpen={onRowOpen}
        rowActions={() => [{ label: "Revoke", onSelect: vi.fn() }]}
        paging={{
          kind: "pages",
          page: 1,
          pageSize: 2,
          total: 4,
          onPageChange: vi.fn(),
        }}
      />,
    );
    const list = screen.getByRole("list", { name: "Keys" });
    expect(screen.queryByRole("table")).toBeNull();
    expect(within(list).getByText("Mia")).toBeInTheDocument();
    expect(within(list).queryByText("ID")).toBeNull();
    fireEvent.click(within(list).getByRole("button", { name: "Build" }));
    expect(onRowOpen).toHaveBeenCalledWith(ROWS[0]);
    expect(screen.getByText("1 to 2 of 4")).toBeInTheDocument();
    act(() => setPhone(false));
    expect(screen.getByRole("table")).toBeInTheDocument();
    unmount();
  });

  it("starts as a table on the server", () => {
    setWidth(true);
    expect(renderToString(<AdminTable {...TABLE} />)).toContain("<table");
  });

  it("tells an empty list from an empty search on a phone", () => {
    setWidth(true);
    const empty = {
      ...TABLE,
      rows: [],
      emptyTitle: "No keys yet",
      emptyDescription: "Create the first one.",
      emptyAction: <button type="button">Create</button>,
    };
    const { rerender } = render(<AdminTable {...empty} />);
    expect(screen.getByText("No keys yet")).toBeInTheDocument();
    rerender(
      <AdminTable
        {...empty}
        search={{ value: "zed", onChange: vi.fn(), placeholder: "Search" }}
      />,
    );
    expect(screen.getByRole("searchbox")).toBeInTheDocument();
    expect(screen.getByText("Nothing matches")).toBeInTheDocument();
    const filter = {
      id: "owner",
      label: "Owner",
      value: null,
      onChange: vi.fn(),
      options: [],
    };
    rerender(
      <AdminTable {...empty} filters={[filter]} moreFilters={[filter]} />,
    );
    expect(screen.getByText("No keys yet")).toBeInTheDocument();
    rerender(<AdminTable {...TABLE} />);
    expect(screen.getByText("Build")).toBeInTheDocument();
  });
});

describe("small parts", () => {
  it("says a normal state in plain text and marks a problem", () => {
    const { container, rerender } = render(<StateText label="Active" />);
    expect(container.querySelector("[aria-hidden]")).toBeNull();
    rerender(<StateText label="Expired" tone="warning" />);
    expect(container.querySelector("[aria-hidden]")).not.toBeNull();
    expect(screen.getByText("Expired")).toBeInTheDocument();
  });

  it("shows a relative time with the full date on hover", () => {
    const { rerender } = render(
      <When value={new Date(Date.now() - 3 * 3_600_000).toISOString()} />,
    );
    expect(screen.getByText("3 hours ago")).toHaveAttribute("title");
    rerender(<When value={null} empty="Never" />);
    expect(screen.getByText("Never")).toBeInTheDocument();
    rerender(<When value="not a date" />);
    expect(screen.getByText("-")).toBeInTheDocument();
  });

  it("announces errors and results, and can be dismissed", () => {
    const onDismiss = vi.fn();
    const { rerender } = render(
      <Notice tone="danger" onDismiss={onDismiss}>
        Failed
      </Notice>,
    );
    expect(screen.getByRole("alert")).toHaveTextContent("Failed");
    fireEvent.click(screen.getByRole("button", { name: "Dismiss" }));
    expect(onDismiss).toHaveBeenCalledOnce();
    rerender(<Notice tone="success">Saved</Notice>);
    expect(screen.getByRole("status")).toHaveTextContent("Saved");
    rerender(<Notice tone="info">Hint</Notice>);
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("copies a value and says when that fails", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("navigator", { clipboard: { writeText } });
    render(<CopyField label="Token" value="abc" />);
    const button = screen.getByRole("button", { name: "Copy: Token" });
    fireEvent.click(button);
    expect(await screen.findByText("Copied")).toBeInTheDocument();
    expect(writeText).toHaveBeenCalledWith("abc");
    writeText.mockRejectedValue(new Error("denied"));
    fireEvent.click(button);
    expect(await screen.findByText(/Could not copy/)).toBeInTheDocument();
  });

  it("shows a secret once and lets the page forget it", () => {
    const onDone = vi.fn();
    const { rerender } = render(
      <SecretDialog
        title="New key"
        label="Key"
        secret="s3cret"
        onDone={onDone}
      />,
    );
    expect(screen.getByText("s3cret")).toBeInTheDocument();
    expect(screen.getByText(/shown only once/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "I have saved it" }));
    expect(onDone).toHaveBeenCalledOnce();
    rerender(
      <SecretDialog
        title="New key"
        label="Key"
        secret={null}
        onDone={onDone}
      />,
    );
    expect(screen.queryByText("s3cret")).toBeNull();
  });

  it("frames pages, sections, facts and details", () => {
    render(
      <AdminPage page="apiKeys" actions={<button type="button">New</button>}>
        <TabPage description="Help" actions={<b>Act</b>} narrow>
          <Section title="Keys" description="All keys" actions={<i>More</i>}>
            <Facts items={[{ label: "Owner", value: "Mia" }]} />
          </Section>
        </TabPage>
        <TabPage>
          <Section title="Plain">
            <Facts items={[]} columns={3} />
          </Section>
        </TabPage>
        <TabPage actions={<b>Only actions</b>}>
          <Facts items={[]} columns={1} />
          <Disclosure label="Raw">Inside</Disclosure>
        </TabPage>
      </AdminPage>,
    );
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(
      "API keys",
    );
    expect(screen.getByRole("region", { name: "Keys" })).toHaveTextContent(
      "Mia",
    );
    expect(screen.getByText("Raw")).toBeInTheDocument();
  });
});
