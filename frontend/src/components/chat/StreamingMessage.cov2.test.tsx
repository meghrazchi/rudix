import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.hoisted(() => {
  process.env.NEXT_PUBLIC_CHAT_WEBSOCKET_ENABLED = "true";
  process.env.NEXT_PUBLIC_CHAT_STREAMING_ENABLED = "true";
});

import { ActivityTimeline } from "@/components/chat/ActivityTimeline";
import { StreamingMessage } from "@/components/chat/StreamingMessage";
import { createStreamingTextStore } from "@/lib/chat/streaming-text-store";
import type { ActivityTimelineStep } from "@/lib/chat-websocket";

function step(
  over: Partial<ActivityTimelineStep> & { stepKey: string },
): ActivityTimelineStep {
  return {
    sequence: 1,
    state: "success",
    label: over.stepKey,
    detail: null,
    durationMs: null,
    ...over,
  };
}

describe("StreamingMessage with websocket and streaming flags", () => {
  it("renders the activity timeline and the streaming placeholder before tokens", () => {
    render(
      <ul>
        <StreamingMessage
          pendingQuestion="What changed?"
          stream={{
            textStore: createStreamingTextStore(),
            timelineSteps: [step({ stepKey: "searching", label: "Searching" })],
            phaseLabel: "",
          }}
        />
      </ul>,
    );
    expect(screen.getByText("What changed?")).toBeInTheDocument();
    expect(screen.getByRole("status", { name: /./ })).toBeInTheDocument();
    expect(screen.getByText("Searching")).toBeInTheDocument();
    expect(screen.getByText("Streaming response...")).toBeInTheDocument();
  });
});

describe("ActivityTimeline step states", () => {
  it("styles pending steps muted and running steps as active", () => {
    render(
      <ActivityTimeline
        steps={[
          step({ stepKey: "a", label: "Queued", state: "pending" }),
          step({ stepKey: "b", label: "Working", state: "running" }),
        ]}
      />,
    );
    expect(screen.getByText("Queued")).toHaveClass("text-app-ink-subtle");
    expect(screen.getByText("Working")).toHaveClass("text-app-ink");
    expect(screen.getByText("radio_button_unchecked")).not.toHaveAttribute(
      "style",
    );
    expect(screen.getByText("pending")).toHaveAttribute(
      "style",
      expect.stringContaining("FILL"),
    );
  });
});
