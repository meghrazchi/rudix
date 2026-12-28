import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { notFound } from "next/navigation";

import ComponentsPage from "@/app/(app)/dev/components/page";
import { ComponentGallery } from "@/components/dev/ComponentGallery";

describe("/dev/components", () => {
  afterEach(() => vi.unstubAllEnvs());

  it("exists in development builds only", async () => {
    vi.mocked(notFound).mockImplementation(() => {
      throw new Error("404");
    });
    await expect(ComponentsPage()).rejects.toThrow("404");
    vi.stubEnv("NODE_ENV", "development");
    expect((await ComponentsPage()).type).toBe(ComponentGallery);
  });

  it("shows working examples", async () => {
    render(<ComponentGallery />);
    await userEvent.click(screen.getByRole("button", { name: "Open dialog" }));
    await userEvent.click(screen.getByRole("button", { name: "Done" }));
    await userEvent.click(screen.getByRole("button", { name: "Delete" }));
    expect(
      screen.getByRole("dialog", { name: "Delete collection" }),
    ).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));

    for (const name of ["Name", "Questions"]) {
      await userEvent.click(screen.getByRole("button", { name }));
    }
    await userEvent.click(screen.getByRole("button", { name: /next/i }));
    expect(screen.getByText("Zoe Martin")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /previous/i }));
    await userEvent.click(screen.getByRole("button", { name: "Mia Keller" }));
    await userEvent.click(screen.getByRole("button", { name: "Close" }));
    await userEvent.selectOptions(
      screen.getByRole("combobox", { name: "Status" }),
      "Invited",
    );
    await userEvent.click(
      screen.getByRole("checkbox", { name: "Select Zoe Martin" }),
    );
    await userEvent.click(screen.getByRole("button", { name: "Change role" }));
    expect(screen.queryByText("Mia Keller")).toBeNull();
  });
});
