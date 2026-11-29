import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor } from "@testing-library/react";
import { renderToString } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const h = vi.hoisted(() => ({
  session: { userId: "u-1", organizationId: "o-1" } as {
    userId: string;
    organizationId: string;
  } | null,
  clients: [] as Array<{
    opts: {
      onEvent: (e: unknown) => void;
      onStatus: (s: string) => void;
      onResync: () => void;
    };
    start: ReturnType<typeof vi.fn>;
    stop: ReturnType<typeof vi.fn>;
    setVisible: ReturnType<typeof vi.fn>;
  }>,
  invalidators: [] as Array<{
    handle: ReturnType<typeof vi.fn>;
    resync: ReturnType<typeof vi.fn>;
    dispose: ReturnType<typeof vi.fn>;
  }>,
}));

vi.mock("@/lib/use-auth-session", () => ({
  useAuthSession: () => ({
    state: { status: "authenticated", session: h.session },
  }),
}));

vi.mock("@/lib/realtime/invalidation", () => ({
  RealtimeInvalidator: class {
    handle = vi.fn();
    resync = vi.fn();
    dispose = vi.fn();
    constructor() {
      h.invalidators.push(this);
    }
  },
}));

vi.mock("@/lib/realtime/stream-client", () => ({
  RealtimeStreamClient: class {
    start = vi.fn();
    stop = vi.fn();
    setVisible = vi.fn();
    opts: (typeof h.clients)[number]["opts"];
    constructor(opts: (typeof h.clients)[number]["opts"]) {
      this.opts = opts;
      h.clients.push(this);
    }
  },
}));

import {
  RealtimeProvider,
  setRealtimeStatus,
  useRealtime,
} from "@/lib/realtime/RealtimeProvider";

function Probe() {
  const { status, hidden, enabled } = useRealtime();
  return <span data-testid="probe">{`${status}|${hidden}|${enabled}`}</span>;
}

function setVisibility(state: "visible" | "hidden") {
  Object.defineProperty(document, "visibilityState", {
    configurable: true,
    get: () => state,
  });
  document.dispatchEvent(new Event("visibilitychange"));
}

function wrap() {
  const queryClient = new QueryClient();
  return render(
    <QueryClientProvider client={queryClient}>
      <RealtimeProvider>
        <Probe />
      </RealtimeProvider>
    </QueryClientProvider>,
  );
}

describe("RealtimeProvider wiring", () => {
  beforeEach(() => {
    h.clients.length = 0;
    h.invalidators.length = 0;
    h.session = { userId: "u-1", organizationId: "o-1" };
    vi.stubEnv("NEXT_PUBLIC_REALTIME_ENABLED", "true");
  });

  afterEach(() => {
    vi.unstubAllEnvs();
    setVisibility("visible");
    setRealtimeStatus("disabled");
  });

  it("routes stream callbacks to the invalidator and tracks visibility", async () => {
    const view = wrap();
    await waitFor(() => expect(h.clients).toHaveLength(1));
    const client = h.clients[0]!;
    const invalidator = h.invalidators[0]!;
    expect(client.start).toHaveBeenCalledTimes(1);
    expect(client.setVisible).toHaveBeenLastCalledWith(true);

    const event = { type: "documents.changed" };
    client.opts.onEvent(event);
    expect(invalidator.handle).toHaveBeenCalledWith(event);
    client.opts.onResync();
    expect(invalidator.resync).toHaveBeenCalledTimes(1);

    act(() => client.opts.onStatus("connected"));
    expect(screen.getByTestId("probe")).toHaveTextContent(
      "connected|false|true",
    );

    act(() => setVisibility("hidden"));
    expect(client.setVisible).toHaveBeenLastCalledWith(false);
    expect(screen.getByTestId("probe")).toHaveTextContent(
      "connected|true|true",
    );

    act(() => setVisibility("visible"));
    view.unmount();
    expect(client.stop).toHaveBeenCalledTimes(1);
    expect(invalidator.dispose).toHaveBeenCalledTimes(1);
  });

  it("starts with hidden=true when the tab is already hidden", async () => {
    setVisibility("hidden");
    wrap();
    expect(screen.getByTestId("probe")).toHaveTextContent(
      "connecting|true|true",
    );
    await waitFor(() => expect(h.clients).toHaveLength(1));
    expect(h.clients[0]!.setVisible).toHaveBeenLastCalledWith(false);
  });

  it("does not open a stream without a signed-in user", () => {
    h.session = null;
    wrap();
    expect(h.clients).toHaveLength(0);
    expect(screen.getByTestId("probe")).toHaveTextContent(
      "disabled|false|true",
    );
  });

  it("reports disabled and opens nothing when the flag is off", () => {
    vi.stubEnv("NEXT_PUBLIC_REALTIME_ENABLED", "false");
    setRealtimeStatus("connected");
    wrap();
    expect(h.clients).toHaveLength(0);
    expect(screen.getByTestId("probe")).toHaveTextContent(
      "disabled|false|false",
    );
  });

  it("renders the server snapshot during server rendering", () => {
    expect(renderToString(<Probe />)).toContain("disabled|false|");
  });
});
