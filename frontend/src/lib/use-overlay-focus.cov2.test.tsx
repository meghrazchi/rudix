import { fireEvent, render, screen } from "@testing-library/react";
import { useRef, type ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { useOverlayFocus } from "@/lib/use-overlay-focus";

type HarnessProps = {
  isOpen?: boolean;
  onClose?: (() => void) | null;
  lockBodyScroll?: boolean;
  autofocusSelector?: string;
  children?: ReactNode;
};

function Harness({
  isOpen = true,
  onClose,
  lockBodyScroll,
  autofocusSelector,
  children,
}: HarnessProps) {
  const ref = useRef<HTMLDivElement>(null);
  useOverlayFocus({
    isOpen,
    containerRef: ref,
    onClose,
    lockBodyScroll,
    autofocusSelector,
  });
  return (
    <div ref={ref} data-testid="overlay">
      {children}
    </div>
  );
}

function Trigger(_props: { children: ReactNode }) {
  return <button>trigger</button>;
}

beforeEach(() => {
  vi.spyOn(window, "requestAnimationFrame").mockImplementation((cb) => {
    cb(0);
    return 1;
  });
  vi.spyOn(window, "cancelAnimationFrame").mockImplementation(() => {});
  document.body.style.overflow = "";
});
afterEach(() => {
  vi.restoreAllMocks();
  document.body.style.overflow = "";
});

describe("useOverlayFocus", () => {
  it("does nothing while closed", () => {
    render(
      <Harness isOpen={false}>
        <button>one</button>
      </Harness>,
    );
    expect(document.body.style.overflow).toBe("");
    expect(document.activeElement).toBe(document.body);
  });

  it("focuses the explicit autofocus target and locks body scroll", () => {
    render(
      <Harness>
        <button>one</button>
        <input data-overlay-autofocus="true" aria-label="auto" />
      </Harness>,
    );
    expect(screen.getByLabelText("auto")).toHaveFocus();
    expect(document.body.style.overflow).toBe("hidden");
    expect(screen.getByTestId("overlay")).toHaveAttribute("tabindex", "-1");
  });

  it("leaves the focus alone when someone is already inside the overlay", () => {
    let openFrame: FrameRequestCallback = () => {};
    vi.mocked(window.requestAnimationFrame).mockImplementation((cb) => {
      openFrame = cb;
      return 1;
    });
    render(
      <Harness>
        <button>one</button>
        <input aria-label="search" />
      </Harness>,
    );
    screen.getByLabelText("search").focus();
    openFrame(0);
    expect(screen.getByLabelText("search")).toHaveFocus();
  });

  it("focuses the first visible focusable element, skipping hidden and inert ones", () => {
    render(
      <Harness>
        <button disabled>disabled</button>
        <button style={{ display: "none" }}>gone</button>
        <button style={{ visibility: "hidden" }}>invisible</button>
        <button inert>inert</button>
        <button>visible</button>
      </Harness>,
    );
    expect(screen.getByRole("button", { name: "visible" })).toHaveFocus();
  });

  it("falls back to the container when nothing inside is focusable and preserves its tabindex", () => {
    function Custom() {
      const ref = useRef<HTMLDivElement>(null);
      useOverlayFocus({ isOpen: true, containerRef: ref });
      return (
        <div ref={ref} tabIndex={3} data-testid="custom">
          text
        </div>
      );
    }
    render(<Custom />);
    expect(screen.getByTestId("custom")).toHaveFocus();
    expect(screen.getByTestId("custom")).toHaveAttribute("tabindex", "3");
  });

  it("does not lock scroll when disabled and restores a previous overflow value", () => {
    document.body.style.overflow = "scroll";
    const { unmount } = render(
      <Harness lockBodyScroll={false}>
        <button>one</button>
      </Harness>,
    );
    expect(document.body.style.overflow).toBe("scroll");
    unmount();
    expect(document.body.style.overflow).toBe("scroll");

    const locked = render(
      <Harness>
        <button>one</button>
      </Harness>,
    );
    expect(document.body.style.overflow).toBe("hidden");
    locked.unmount();
    expect(document.body.style.overflow).toBe("scroll");
  });

  it("closes on Escape only when a close handler exists", () => {
    const onClose = vi.fn();
    const { rerender } = render(
      <Harness onClose={onClose}>
        <button>one</button>
      </Harness>,
    );
    const escape = fireEvent.keyDown(document, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
    expect(escape).toBe(false);

    rerender(
      <Harness onClose={null}>
        <button>one</button>
      </Harness>,
    );
    fireEvent.keyDown(document, { key: "Escape" });
    fireEvent.keyDown(document, { key: "a" });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("traps Tab inside the overlay in both directions", () => {
    render(
      <>
        <button>outside</button>
        <Harness>
          <button>first</button>
          <button>last</button>
        </Harness>
      </>,
    );
    const first = screen.getByRole("button", { name: "first" });
    const last = screen.getByRole("button", { name: "last" });

    last.focus();
    expect(fireEvent.keyDown(document, { key: "Tab" })).toBe(false);
    expect(first).toHaveFocus();

    first.focus();
    expect(fireEvent.keyDown(document, { key: "Tab", shiftKey: true })).toBe(
      false,
    );
    expect(last).toHaveFocus();

    first.focus();
    expect(fireEvent.keyDown(document, { key: "Tab" })).toBe(true);
    last.focus();
    expect(fireEvent.keyDown(document, { key: "Tab", shiftKey: true })).toBe(
      true,
    );
  });

  it("pulls focus back inside when it escaped the overlay", () => {
    render(
      <>
        <button>outside</button>
        <Harness>
          <button>first</button>
          <button>last</button>
        </Harness>
      </>,
    );
    screen.getByRole("button", { name: "outside" }).focus();
    expect(fireEvent.keyDown(document, { key: "Tab" })).toBe(false);
    expect(screen.getByRole("button", { name: "first" })).toHaveFocus();
  });

  it("keeps focus on the container when there is nothing focusable", () => {
    render(<Harness />);
    const overlay = screen.getByTestId("overlay");
    (document.activeElement as HTMLElement | null)?.blur();
    expect(fireEvent.keyDown(document, { key: "Tab" })).toBe(false);
    expect(overlay).toHaveFocus();
  });

  it("restores focus to the opener when it closes", () => {
    const { rerender } = render(
      <>
        <Trigger>x</Trigger>
        <Harness isOpen={false}>
          <button>inside</button>
        </Harness>
      </>,
    );
    const trigger = screen.getByRole("button", { name: "trigger" });
    trigger.focus();
    rerender(
      <>
        <Trigger>x</Trigger>
        <Harness isOpen>
          <button>inside</button>
        </Harness>
      </>,
    );
    expect(screen.getByRole("button", { name: "inside" })).toHaveFocus();
    rerender(
      <>
        <Trigger>x</Trigger>
        <Harness isOpen={false}>
          <button>inside</button>
        </Harness>
      </>,
    );
    expect(trigger).toHaveFocus();
  });

  it("does not restore focus to an opener that left the document", () => {
    const opener = document.createElement("button");
    document.body.appendChild(opener);
    opener.focus();
    const { unmount } = render(
      <Harness>
        <button>inside</button>
      </Harness>,
    );
    opener.remove();
    expect(() => unmount()).not.toThrow();
    expect(document.activeElement).not.toBe(opener);
  });

  it("ignores an unattached container ref", () => {
    function Detached() {
      const ref = useRef<HTMLDivElement>(null);
      useOverlayFocus({ isOpen: true, containerRef: ref });
      return <p>no ref</p>;
    }
    render(<Detached />);
    expect(document.body.style.overflow).toBe("");
  });

  it("treats a focused non-HTML element as being outside the overlay", () => {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("tabindex", "0");
    document.body.appendChild(svg);
    svg.focus();
    expect(document.activeElement).toBe(svg);

    render(
      <Harness>
        <button>first</button>
        <button>last</button>
      </Harness>,
    );
    svg.focus();
    expect(fireEvent.keyDown(document, { key: "Tab" })).toBe(false);
    expect(screen.getByRole("button", { name: "first" })).toHaveFocus();
    svg.remove();
  });

  it("uses a custom autofocus selector", () => {
    render(
      <Harness autofocusSelector="#pick">
        <button>one</button>
        <button id="pick">picked</button>
      </Harness>,
    );
    expect(screen.getByRole("button", { name: "picked" })).toHaveFocus();
  });
});
