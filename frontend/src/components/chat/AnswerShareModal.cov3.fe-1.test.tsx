import { act, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AnswerShareModal } from "@/components/chat/AnswerShareModal";
import {
  createAnswerShare,
  listAnswerShares,
  revokeAnswerShare,
  type AnswerShareListResponse,
  type AnswerShareResponse,
} from "@/lib/api/answer-shares";
import { normalizeApiError } from "@/lib/api/errors";
import { listTeamMembers } from "@/lib/api/team";
import { renderWithProviders } from "@/test/render";

vi.mock("@/lib/api/team", async (original) => ({
  ...(await original<object>()),
  listTeamMembers: vi.fn(),
}));
vi.mock("@/lib/api/answer-shares", () => ({
  createAnswerShare: vi.fn(),
  listAnswerShares: vi.fn(),
  revokeAnswerShare: vi.fn(),
}));

const mockedCreate = vi.mocked(createAnswerShare);
const mockedList = vi.mocked(listAnswerShares);
const mockedRevoke = vi.mocked(revokeAnswerShare);

function share(
  overrides: Partial<AnswerShareResponse> = {},
): AnswerShareResponse {
  return {
    share_id: "share-1",
    message_id: "msg-1",
    token: "tok-1",
    access_mode: "org_only",
    allowed_user_ids: [],
    has_password: false,
    created_at: "2026-06-15T10:00:00Z",
    expires_at: null,
    is_revoked: false,
    shared_by_user_id: "user-1",
    ...overrides,
  };
}

function list(items: AnswerShareResponse[]): AnswerShareListResponse {
  return { items, total: items.length };
}

function renderModal() {
  const onClose = vi.fn();
  renderWithProviders(<AnswerShareModal messageId="msg-1" onClose={onClose} />);
  return onClose;
}

beforeEach(() => {
  vi.mocked(listTeamMembers).mockReset();
  vi.mocked(listTeamMembers).mockRejectedValue(new Error("not allowed"));
  mockedCreate.mockReset();
  mockedList.mockReset();
  mockedRevoke.mockReset();
  mockedList.mockResolvedValue(list([]));
  mockedCreate.mockResolvedValue(share());
  mockedRevoke.mockResolvedValue(undefined);
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("AnswerShareModal payloads and links", () => {
  it("sends user ids, password and expiry, then clears the password", async () => {
    renderModal();

    fireEvent.change(screen.getByLabelText("Access"), {
      target: { value: "specific_users" },
    });
    fireEvent.change(screen.getByLabelText(/User IDs/), {
      target: { value: " user-a, user-b\n user-c ," },
    });
    fireEvent.click(screen.getByRole("checkbox"));
    const password = screen.getByLabelText(/Enter link password/);
    fireEvent.change(password, { target: { value: "s3cret" } });
    fireEvent.change(screen.getByLabelText("Expires"), {
      target: { value: "24h" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Generate link" }));

    await waitFor(() => expect(password).toHaveValue(""));
    expect(mockedCreate).toHaveBeenCalledWith("msg-1", {
      access_mode: "specific_users",
      allowed_user_ids: ["user-a", "user-b", "user-c"],
      password: "s3cret",
      expires_in_hours: 24,
    });
    await waitFor(() => expect(mockedList).toHaveBeenCalledTimes(2));
  });

  it("picks people by name where the list of members is open", async () => {
    vi.mocked(listTeamMembers).mockResolvedValue({
      items: [
        { user_id: "u-ada", name: "Ada" },
        { user_id: "u-max", name: "Max" },
      ],
    } as never);
    renderModal();
    fireEvent.change(screen.getByLabelText("Access"), {
      target: { value: "specific_users" },
    });
    const create = screen.getByRole("button", { name: "Generate link" });
    expect(create).toBeDisabled();
    fireEvent.click(await screen.findByRole("checkbox", { name: "Ada" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "Max" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "Ada" }));
    fireEvent.click(create);
    await waitFor(() =>
      expect(mockedCreate).toHaveBeenCalledWith(
        "msg-1",
        expect.objectContaining({ allowed_user_ids: ["u-max"] }),
      ),
    );
  });

  it("sends an organization link without password or expiry", async () => {
    renderModal();

    fireEvent.change(screen.getByLabelText("Access"), {
      target: { value: "specific_users" },
    });
    fireEvent.change(screen.getByLabelText("Access"), {
      target: { value: "org_only" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Generate link" }));

    await waitFor(() => expect(mockedCreate).toHaveBeenCalledTimes(1));
    expect(mockedCreate).toHaveBeenCalledWith("msg-1", {
      access_mode: "org_only",
      allowed_user_ids: [],
      password: null,
      expires_in_hours: undefined,
    });
  });

  it("shows list and create errors", async () => {
    mockedList.mockRejectedValue(
      normalizeApiError({ status: 404, payload: {} }),
    );
    mockedCreate.mockRejectedValue(
      normalizeApiError({ status: 429, payload: {} }),
    );
    renderModal();

    expect(
      await screen.findByText(/The requested resource was not found\./),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Generate link" }));
    expect(
      await screen.findByText(/Too many requests were sent\./),
    ).toBeInTheDocument();
  });

  it("disables the button while a link is being created", async () => {
    mockedCreate.mockImplementation(
      () => new Promise<AnswerShareResponse>(() => {}),
    );
    renderModal();

    fireEvent.click(screen.getByRole("button", { name: "Generate link" }));

    expect(
      await screen.findByRole("button", { name: "Creating..." }),
    ).toBeDisabled();
  });

  it("describes each link's access, protection and expiry, and revokes", async () => {
    vi.spyOn(Date.prototype, "toLocaleString").mockImplementation(() => {
      throw new RangeError("bad locale");
    });
    mockedList.mockResolvedValue(
      list([
        share(),
        share({
          share_id: "share-2",
          token: "tok-2",
          access_mode: "specific_users",
          has_password: true,
          expires_at: "raw-expiry",
        }),
      ]),
    );
    renderModal();

    expect(
      await screen.findByText("Organization · Expires: Never"),
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        "Specific users · Password protected · Expires: raw-expiry",
      ),
    ).toBeInTheDocument();

    fireEvent.click(screen.getAllByRole("button", { name: "Revoke link" })[1]);

    await waitFor(() => expect(mockedList).toHaveBeenCalledTimes(2));
    expect(mockedRevoke).toHaveBeenCalledWith("msg-1", "share-2");
  });

  it("marks a copied link for two seconds", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText },
    });
    mockedList.mockResolvedValue(list([share()]));
    renderModal();
    const copy = await screen.findByRole("button", { name: "Copy link" });

    vi.useFakeTimers();
    await act(async () => {
      fireEvent.click(copy);
    });
    expect(copy).toHaveAccessibleName("Copied");
    expect(writeText).toHaveBeenCalledWith(
      `${window.location.origin}/chat/answer-shared/tok-1`,
    );
    act(() => {
      vi.advanceTimersByTime(2000);
    });
    expect(copy).toHaveAccessibleName("Copy link");
  });

  it("ignores an unavailable clipboard", async () => {
    const writeText = vi.fn().mockRejectedValue(new Error("denied"));
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText },
    });
    mockedList.mockResolvedValue(list([share()]));
    renderModal();
    const copy = await screen.findByRole("button", { name: "Copy link" });

    await act(async () => {
      fireEvent.click(copy);
    });

    expect(writeText).toHaveBeenCalledTimes(1);
    expect(copy).toHaveAccessibleName("Copy link");
  });

  it("closes on a backdrop click but not on a click inside", () => {
    const onClose = renderModal();

    fireEvent.click(screen.getByText("Access"));
    fireEvent.keyDown(document, { key: "Tab" });
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId("overlay-backdrop"));
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});
