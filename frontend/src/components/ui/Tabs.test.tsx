import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

const nav = vi.hoisted(() => ({ query: "", replace: vi.fn() }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: nav.replace }),
  usePathname: () => "/admin/people/roles",
  useSearchParams: () => new URLSearchParams(nav.query),
}));

import { Tabs } from "@/components/ui";

const TABS = [
  { id: "roles", label: "Roles", count: 8, content: <p>Role list</p> },
  { id: "access", label: "Access", content: <p>Access list</p> },
] as const;

describe("Tabs", () => {
  beforeEach(() => {
    nav.query = "";
    nav.replace.mockReset();
  });

  it("shows the first tab and keeps the other query values on a switch", async () => {
    nav.query = "q=anna&tab=unknown";
    render(<Tabs label="Roles" tabs={TABS} />);
    expect(screen.getByRole("tab", { name: "Roles 8" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    expect(screen.getByRole("tabpanel")).toHaveTextContent("Role list");
    await userEvent.click(screen.getByRole("tab", { name: "Access" }));
    expect(nav.replace).toHaveBeenCalledWith(
      "/admin/people/roles?q=anna&tab=access",
      { scroll: false },
    );
  });

  it("opens the tab named in the URL, under its own parameter", () => {
    nav.query = "view=access";
    render(<Tabs label="Roles" tabs={TABS} param="view" />);
    expect(screen.getByRole("tabpanel")).toHaveTextContent("Access list");
  });

  it("moves with the arrow keys and ignores other keys", () => {
    render(<Tabs label="Roles" tabs={TABS} />);
    const list = screen.getByRole("tablist", { name: "Roles" });
    fireEvent.keyDown(list, { key: "a" });
    expect(nav.replace).not.toHaveBeenCalled();
    fireEvent.keyDown(list, { key: "ArrowRight" });
    expect(nav.replace).toHaveBeenCalledOnce();
    expect(screen.getByRole("tab", { name: "Access" })).toHaveFocus();
  });

  it("renders nothing without tabs", () => {
    const { container } = render(<Tabs label="None" tabs={[]} />);
    expect(container).toBeEmptyDOMElement();
  });
});
