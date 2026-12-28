import { useState } from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { ConfirmDialog, Dialog, Drawer, Popover } from "@/components/ui";

describe("Dialog and Drawer", () => {
  it("renders nothing while closed", () => {
    render(
      <>
        <Dialog open={false} onClose={vi.fn()} title="A" />
        <Drawer open={false} onClose={vi.fn()} title="B" />
      </>,
    );
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("closes with the button, the backdrop and Escape", async () => {
    const onClose = vi.fn();
    render(
      <Dialog
        open
        onClose={onClose}
        title="Invite people"
        description="They get an email"
        footer={<button type="button">Send</button>}
      >
        content
      </Dialog>,
    );
    const dialog = screen.getByRole("dialog", { name: "Invite people" });
    expect(dialog).toHaveAccessibleDescription("They get an email");
    await userEvent.click(screen.getByRole("button", { name: "Close" }));
    await userEvent.click(screen.getByTestId("overlay-backdrop"));
    fireEvent.keyDown(document, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(3);
  });

  it("keeps the focus in a field when the parent renders again", async () => {
    const { rerender } = render(
      <Drawer open onClose={() => undefined} title="Edit">
        <input aria-label="Name" />
      </Drawer>,
    );
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Close" })).toHaveFocus(),
    );
    const input = screen.getByRole("textbox", { name: "Name" });
    input.focus();
    const onClose = vi.fn();
    rerender(
      <Drawer open onClose={onClose} title="Edit">
        <input aria-label="Name" />
      </Drawer>,
    );
    await new Promise((resolve) => requestAnimationFrame(resolve));
    expect(input).toHaveFocus();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(onClose).toHaveBeenCalledOnce();
  });

  it("opens drawers in two widths", () => {
    const { rerender } = render(<Drawer open onClose={vi.fn()} title="Row" />);
    expect(screen.getByRole("dialog")).toHaveClass("sm:max-w-[480px]");
    rerender(<Drawer open size="lg" onClose={vi.fn()} title="Row" />);
    expect(screen.getByRole("dialog")).toHaveClass("sm:max-w-[720px]");
  });
});

describe("ConfirmDialog", () => {
  it("asks for the name first and forgets it after closing", async () => {
    const onConfirm = vi.fn();
    function Example() {
      const [open, setOpen] = useState(true);
      return (
        <>
          <button type="button" onClick={() => setOpen(true)}>
            Reopen
          </button>
          <ConfirmDialog
            open={open}
            title="Delete Docs"
            description="This cannot be undone."
            confirmLabel="Delete"
            typeToConfirm="Docs"
            error="The last try failed"
            onConfirm={onConfirm}
            onClose={() => setOpen(false)}
          />
        </>
      );
    }
    render(<Example />);
    const confirm = screen.getByRole("button", { name: "Delete" });
    expect(confirm).toBeDisabled();
    expect(screen.getByRole("alert")).toHaveTextContent("The last try failed");
    await waitFor(() => expect(screen.getByRole("textbox")).toHaveFocus());
    await userEvent.type(screen.getByRole("textbox"), "Docs ");
    await userEvent.click(confirm);
    expect(onConfirm).toHaveBeenCalledOnce();

    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await userEvent.click(screen.getByRole("button", { name: "Reopen" }));
    expect(screen.getByRole("textbox")).toHaveValue("");
  });

  it("confirms a harmless action without typing", async () => {
    const onConfirm = vi.fn();
    const props = {
      open: true,
      title: "Start sync",
      description: "Takes a few minutes.",
      confirmLabel: "Start",
      onConfirm,
      onClose: vi.fn(),
    };
    const { rerender } = render(
      <ConfirmDialog {...props} destructive={false} />,
    );
    await userEvent.click(screen.getByRole("button", { name: "Start" }));
    expect(onConfirm).toHaveBeenCalledOnce();
    rerender(<ConfirmDialog {...props} error="No connection" />);
    expect(screen.getByRole("alert")).toHaveTextContent("No connection");
    rerender(<ConfirmDialog {...props} pending />);
    expect(screen.getByRole("button", { name: "Start" })).toBeDisabled();
  });
});

describe("Popover", () => {
  it("closes on Escape and on an outside click, not on other input", async () => {
    render(
      <>
        <Popover label="Columns" icon={<i />}>
          <button type="button">Inside</button>
        </Popover>
        <p>Outside</p>
      </>,
    );
    const trigger = screen.getByRole("button", { name: "Columns" });
    await userEvent.click(trigger);
    expect(trigger).toHaveAttribute("aria-expanded", "true");
    await userEvent.click(screen.getByRole("button", { name: "Inside" }));
    fireEvent.keyDown(document, { key: "a" });
    expect(screen.getByRole("group", { name: "Columns" })).toBeVisible();

    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("group")).toBeNull();
    expect(trigger).toHaveFocus();

    await userEvent.click(trigger);
    fireEvent.pointerDown(screen.getByText("Outside"));
    expect(screen.queryByRole("group")).toBeNull();
  });

  it("places a floating panel next to its button and closes on scroll", async () => {
    render(
      <Popover label="Actions" icon={<i />} floating size="sm">
        {(close) => (
          <button type="button" onClick={close}>
            Rename
          </button>
        )}
      </Popover>,
    );
    const trigger = screen.getByRole("button", { name: "Actions" });
    const place = (top: number) =>
      vi
        .spyOn(trigger, "getBoundingClientRect")
        .mockReturnValue(new DOMRect(100, top, 20, 20));

    place(10);
    await userEvent.click(trigger);
    expect(screen.getByRole("group")).toHaveStyle({
      top: "34px",
      right: `${window.innerWidth - 120}px`,
    });
    await userEvent.click(screen.getByRole("button", { name: "Rename" }));
    expect(screen.queryByRole("group")).toBeNull();

    // Near the end of the window it opens upwards; mirrored in RTL.
    place(window.innerHeight - 30);
    trigger.style.direction = "rtl";
    await userEvent.click(trigger);
    expect(screen.getByRole("group")).toHaveStyle({
      bottom: "34px",
      left: "100px",
    });
    fireEvent.scroll(document);
    expect(screen.queryByRole("group")).toBeNull();
  });
});
