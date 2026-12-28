import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { ContentInsightsPage } from "@/components/protect/ContentInsightsPage";
import { DetectorsPage } from "@/components/protect/DetectorsPage";
import { FindingsPage } from "@/components/protect/FindingsPage";
import { ScanPoliciesPage } from "@/components/protect/ScanPoliciesPage";
import {
  answer,
  apiError,
  findDialog,
  granted,
  renderProtect,
  sent,
  setUpProtectBackend,
} from "@/test/protect";

vi.mock("@/lib/api/request", async (original) => ({
  ...(await original<object>()),
  apiRequest: (await import("@/test/protect")).serve,
}));
vi.mock("@/lib/use-permissions", async () => {
  const { granted: names } = await import("@/test/protect");
  return {
    useEffectivePermissions: () => ({
      hasPermission: (name: string) => names.has(name),
    }),
  };
});

setUpProtectBackend();

const detector = (id: string, kind: string, extra: object = {}) => ({
  id,
  kind,
  name: `Detector ${id}`,
  config: {},
  enabled: true,
  blocks_answers: false,
  version: 2,
  ...extra,
});
const page = (items: unknown[], next_cursor: string | null = null) => ({
  items,
  next_cursor,
});

describe("content overview", () => {
  const RUN = {
    id: "r1",
    status: "running",
    documents_total: 10,
    documents_scanned: 3,
    documents_failed: 1,
  };
  const insights = (extra: object = {}) => ({
    documents_total: 20,
    documents_scanned: 18,
    documents_restricted: 2,
    documents_over_shared: 1,
    documents_failed: 5,
    oldest_scan_at: null,
    last_full_scan_at: "2026-12-01T10:00:00Z",
    active_rescan: null,
    by_detector: [
      { detector_id: "d1", name: "Cards", findings: 8, over_shared: 1 },
      { detector_id: "d2", name: "Names", findings: 0, over_shared: 0 },
    ],
    by_collection: [{ collection_id: "c1", name: "Sales", documents: 4 }],
    ...extra,
  });

  it("shows coverage and starts one scan per attempt", async () => {
    answer("GET /data-scan/insights", insights());
    answer("POST /data-scan/rescan", apiError(409, "rescan_running"));
    const user = userEvent.setup();
    renderProtect(<ContentInsightsPage />);
    expect(await screen.findByText(/Last full scan/)).toBeInTheDocument();
    const failed = screen.getByText("Could not be scanned").parentElement;
    expect(failed).toHaveTextContent(/5\s*in the last full scan/);
    expect(screen.getByText("Cards")).toBeInTheDocument();
    expect(screen.getByText("Sales")).toBeInTheDocument();
    const start = screen.getByRole("button", { name: /Scan all documents/ });
    await user.click(start);
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "A scan is already running.",
    );

    answer("POST /data-scan/rescan", RUN);
    answer("GET /data-scan/insights", insights({ active_rescan: RUN }));
    await user.click(start);
    expect(
      await screen.findByText("Scan running: 3 of 10"),
    ).toBeInTheDocument();
    const keys = sent("POST /data-scan/rescan").map(
      (call) => (call.headers as Record<string, string>)["Idempotency-Key"],
    );
    // The failed attempt is repeated with its own key.
    expect(keys[0]).toBeTruthy();
    expect(keys[1]).toBe(keys[0]);
  });

  it("is empty before the first scan, and read-only for a reader", async () => {
    granted.delete("ai_security:manage");
    answer(
      "GET /data-scan/insights",
      insights({
        last_full_scan_at: null,
        documents_failed: null,
        by_detector: [],
        by_collection: [],
      }),
    );
    renderProtect(<ContentInsightsPage />);
    expect(await screen.findByText(/no full scan yet/)).toBeInTheDocument();
    expect(screen.queryByText("Could not be scanned")).not.toBeInTheDocument();
    expect(screen.getAllByText("Nothing found")).toHaveLength(2);
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });
});

describe("findings", () => {
  const LIST = "GET /data-scan/findings";
  const finding = (id: string, extra: object = {}) => ({
    id,
    document_id: `doc-${id}`,
    document_name: `File ${id}.pdf`,
    document_restricted_from_ai: false,
    detector_id: "d1",
    detector_name: "Cards",
    match_count: 3,
    confidence: "high",
    locations: [],
    status: "open",
    over_shared: false,
    last_seen_at: "2026-12-01T10:00:00Z",
    ...extra,
  });
  const places = (count: number) =>
    Array.from({ length: count }, (_, index) => ({
      page: index + 1,
      chunk_index: null,
      count: 1,
    }));

  it("shows places and badges, and no action on a remediated finding", async () => {
    answer("GET /content-detectors", { items: [detector("d1", "regex")] });
    answer(
      LIST,
      page([
        finding("a", {
          locations: places(7),
          over_shared: true,
          document_restricted_from_ai: true,
        }),
        finding("b", {
          document_name: null,
          status: "remediated",
          locations: [
            { page: null, chunk_index: 4, count: 1 },
            { page: null, chunk_index: null, count: 1 },
          ],
        }),
      ]),
    );
    renderProtect(<FindingsPage />);
    expect(await screen.findByText("File a.pdf")).toHaveAttribute(
      "href",
      "/documents/doc-a",
    );
    expect(screen.getByText(/page 5 and more: 2/)).toBeInTheDocument();
    expect(screen.getByText("passage 5, passage 1")).toBeInTheDocument();
    expect(screen.getByText("A document you may not open")).toBeInTheDocument();
    expect(screen.getByText("Shared widely")).toBeInTheDocument();
    expect(screen.getByText("Kept from the AI")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Accept" })).toHaveLength(1);
  });

  it("accepts and reopens, and shows why it failed", async () => {
    answer("GET /content-detectors", { items: [] });
    answer(LIST, page([finding("a"), finding("b", { status: "accepted" })]));
    answer("PATCH /data-scan/findings/a", finding("a", { status: "accepted" }));
    answer("PATCH /data-scan/findings/b", apiError(409, "finding_remediated"));
    const user = userEvent.setup();
    renderProtect(<FindingsPage />);
    await user.click(await screen.findByRole("button", { name: "Accept" }));
    await waitFor(() => expect(sent(LIST).length).toBeGreaterThan(1));
    expect(sent("PATCH /data-scan/findings/a")[0].json).toEqual({
      status: "accepted",
    });
    await user.click(screen.getByRole("button", { name: "Reopen" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Someone else changed this",
    );
    expect(sent("PATCH /data-scan/findings/b")[0].json).toEqual({
      status: "open",
    });
  });

  it("filters, and tells when nothing is left", async () => {
    granted.delete("ai_security:manage");
    answer("GET /content-detectors", { items: [detector("d1", "regex")] });
    answer(LIST, page([finding("a")]));
    const user = userEvent.setup();
    renderProtect(<FindingsPage />);
    expect(await screen.findByText("File a.pdf")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Accept" }),
    ).not.toBeInTheDocument();
    answer(LIST, page([]));
    await screen.findByRole("option", { name: "Detector: Detector d1" });
    await user.selectOptions(screen.getByLabelText("Detector"), "d1");
    await user.selectOptions(screen.getByLabelText("Confidence"), "high");
    await user.selectOptions(screen.getByLabelText("Status"), "");
    await user.selectOptions(screen.getByLabelText("Sharing"), "widely");
    await waitFor(() =>
      expect(sent(LIST).at(-1)?.query).toMatchObject({
        detector_id: "d1",
        confidence: "high",
        over_shared: true,
        status: undefined,
      }),
    );
    expect(await screen.findByText("Nothing matches")).toBeInTheDocument();
    await user.selectOptions(screen.getByLabelText("Sharing"), "");
    await waitFor(() =>
      expect(sent(LIST).at(-1)?.query?.over_shared).toBeUndefined(),
    );
  });
});

describe("detectors", () => {
  const LIST = "GET /content-detectors";
  const open = async (name: string) => {
    await userEvent.click(await screen.findByRole("button", { name }));
    return findDialog();
  };

  it("lists detectors for a reader without actions", async () => {
    granted.delete("ai_security:manage");
    answer(LIST, {
      items: [
        detector("t", "topic", { blocks_answers: true }),
        detector("p", "builtin_pii", { enabled: false }),
      ],
    });
    const { unmount } = renderProtect(<DetectorsPage />);
    expect(await screen.findByText("Detector t")).toBeInTheDocument();
    expect(
      screen.getByText("Keep this topic out of answers"),
    ).toBeInTheDocument();
    expect(screen.getByText("Off")).toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
    unmount();
    answer(LIST, { items: [] });
    renderProtect(<DetectorsPage />);
    expect(await screen.findByText("No detectors yet")).toBeInTheDocument();
  });

  it("creates a pattern, keywords, and a topic", async () => {
    answer(LIST, { items: [] });
    answer("POST /content-detectors", detector("n", "regex"));
    const user = userEvent.setup();
    renderProtect(<DetectorsPage />);

    let dialog = await open("New detector");
    const field = (label: string | RegExp) =>
      within(dialog).getByLabelText(label);
    const save = async () =>
      user.click(within(dialog).getByRole("button", { name: "Save" }));
    await save();
    expect(await within(dialog).findAllByText("Required")).toHaveLength(2);
    await user.type(field("Name"), "Contracts");
    await user.type(field("Pattern (regular expression)"), "CN-\\d+");
    await user.type(field("Examples it must find"), "CN-1\nCN-22");
    await user.type(field("Examples it must not find"), "CN");
    await user.click(field("Ignore upper and lower case"));
    await save();
    await waitFor(() =>
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument(),
    );
    expect(sent("POST /content-detectors")[0].json).toEqual({
      kind: "regex",
      name: "Contracts",
      enabled: true,
      blocks_answers: false,
      config: {
        pattern: "CN-\\d+",
        ignore_case: true,
        positive_examples: ["CN-1", "CN-22"],
        negative_examples: ["CN"],
      },
    });

    dialog = await open("New detector");
    await user.selectOptions(field("Kind"), "keywords");
    await user.type(field("Name"), "Code names");
    await user.type(field("Terms"), "a");
    await save();
    expect(
      await within(dialog).findByText("One entry is too short or too long"),
    ).toBeInTheDocument();
    await user.type(field("Terms"), "pollo\nzeus");
    await user.click(field("Detector is on"));
    await save();
    await waitFor(() =>
      expect(sent("POST /content-detectors")[1]?.json).toEqual({
        kind: "keywords",
        name: "Code names",
        enabled: false,
        blocks_answers: false,
        config: { terms: ["apollo", "zeus"], min_count: 1, within_words: null },
      }),
    );
    await waitFor(() =>
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument(),
    );

    dialog = await open("New detector");
    await user.selectOptions(field("Kind"), "topic");
    await user.type(field("Name"), "Mergers");
    await user.type(field("Description"), "Plans to buy or sell a company.");
    const examples = ["one", "two", "three"].map(
      (word) => `We plan to buy company ${word}`,
    );
    await user.type(field("Example passages"), examples.join("\n"));
    await user.click(field("Keep this topic out of answers"));
    await save();
    await waitFor(() =>
      expect(sent("POST /content-detectors")[2]?.json).toEqual({
        kind: "topic",
        name: "Mergers",
        enabled: true,
        blocks_answers: true,
        config: { description: "Plans to buy or sell a company.", examples },
      }),
    );
  });

  it("edits what is stored and keeps the version", async () => {
    answer(LIST, {
      items: [
        detector("k", "keywords", {
          config: { terms: ["alpha", "beta"], min_count: 2, within_words: 10 },
        }),
        detector("p", "builtin_pii"),
      ],
    });
    answer("PUT /content-detectors/k", detector("k", "keywords"));
    answer("PUT /content-detectors/p", apiError(409, "detector_changed"));
    const user = userEvent.setup();
    renderProtect(<DetectorsPage />);
    let dialog = await open("Detector k");
    expect(within(dialog).queryByLabelText("Kind")).not.toBeInTheDocument();
    expect(within(dialog).getByLabelText("Terms")).toHaveValue("alpha\nbeta");
    await user.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(sent("PUT /content-detectors/k")[0]?.json).toEqual({
        name: "Detector k",
        enabled: true,
        blocks_answers: false,
        version: 2,
        config: { terms: ["alpha", "beta"], min_count: 2, within_words: 10 },
      }),
    );
    await waitFor(() =>
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument(),
    );

    dialog = await open("Detector p");
    await user.click(within(dialog).getByRole("button", { name: "Save" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      "Someone else changed this",
    );
    expect(sent("PUT /content-detectors/p")[0].json).toMatchObject({
      config: {},
    });
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("tests a detector on a text", async () => {
    answer(LIST, {
      items: [detector("k", "keywords"), detector("t", "topic")],
    });
    const user = userEvent.setup();
    const result = (extra: object) => ({
      matched: false,
      count: 0,
      confidence: null,
      categories: {},
      error: null,
      ...extra,
    });
    const TEST = "POST /content-detectors/k/test";
    renderProtect(<DetectorsPage />);
    let dialog = await open("Test Detector k");
    const run = within(dialog).getByRole("button", { name: "Test" });
    expect(run).toBeDisabled();
    expect(
      within(dialog).getByText("The text is checked once and not stored."),
    ).toBeInTheDocument();
    await user.type(within(dialog).getByLabelText("Text to check"), "Hello");
    answer(TEST, result({}));
    await user.click(run);
    expect(
      await within(dialog).findByText("Nothing found"),
    ).toBeInTheDocument();
    expect(sent(TEST)[0].json).toEqual({ text: "Hello" });

    answer(TEST, result({ matched: true, count: 1 }));
    await user.click(run);
    expect(await within(dialog).findByText("Matches: 1")).toBeInTheDocument();
    answer(
      TEST,
      result({
        matched: true,
        count: 3,
        confidence: "high",
        categories: { iban: 2, passport: 1 },
      }),
    );
    await user.click(run);
    expect(
      await within(dialog).findByText("Matches: 3, High confidence"),
    ).toBeInTheDocument();
    expect(within(dialog).getByText("IBAN: 2")).toBeInTheDocument();
    // A category of a newer backend keeps its own name.
    expect(within(dialog).getByText("passport: 1")).toBeInTheDocument();
    answer(TEST, result({ error: "timeout" }));
    await user.click(run);
    expect(
      await within(dialog).findByText(/check did not finish/),
    ).toBeInTheDocument();
    answer(TEST, apiError(429));
    await user.click(run);
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      "Too many requests",
    );
    await user.click(within(dialog).getByRole("button", { name: "Close" }));

    dialog = await open("Test Detector t");
    expect(within(dialog).getByText(/This costs tokens/)).toBeInTheDocument();
  });
});

describe("scan policies", () => {
  const LIST = "GET /data-scan/policies";
  const policy = (id: string, extra: object = {}) => ({
    id,
    name: `Rule ${id}`,
    enabled: true,
    detector_ids: ["d1"],
    scope: "all",
    collection_ids: [],
    source_ids: [],
    action: "warn",
    min_findings: 2,
    min_confidence: "high",
    version: 4,
    ...extra,
  });
  const collection = (id: string) => ({ collection_id: id, name: `Col ${id}` });
  const backend = () => {
    answer("GET /content-detectors", {
      items: [detector("d1", "regex"), detector("d2", "regex")],
    });
    answer("GET /collections", {
      items: [collection("c1"), collection("c2")],
      total: 2,
      limit: 50,
      offset: 0,
    });
  };

  it("lists policies, and says when they are not in force", async () => {
    granted.delete("ai_security:manage");
    answer(LIST, { enforced: false, items: [policy("a", { enabled: false })] });
    const { unmount } = renderProtect(<ScanPoliciesPage />);
    expect(await screen.findByText("Rule a")).toBeInTheDocument();
    expect(screen.getByText(/Scan policies are off/)).toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
    unmount();
    answer(LIST, { enforced: true, items: [] });
    renderProtect(<ScanPoliciesPage />);
    expect(await screen.findByText("No policies yet")).toBeInTheDocument();
    expect(screen.queryByText(/Scan policies are off/)).not.toBeInTheDocument();
  });

  it("creates a policy for chosen collections", async () => {
    backend();
    answer(LIST, { enforced: true, items: [] });
    answer("POST /data-scan/policies", policy("n"));
    const user = userEvent.setup();
    renderProtect(<ScanPoliciesPage />);
    await user.click(await screen.findByRole("button", { name: "New policy" }));
    const dialog = await findDialog();
    const save = within(dialog).getByRole("button", { name: "Save" });
    expect(
      within(dialog).queryByRole("option", { name: /connector/ }),
    ).not.toBeInTheDocument();
    const first = await within(dialog).findByLabelText("Detector d1");
    // Before the first try, a choice does not show errors.
    await user.selectOptions(
      within(dialog).getByLabelText("Documents"),
      "collections",
    );
    await user.click(first);
    await user.click(first);
    await user.click(save);
    expect(
      await within(dialog).findAllByText("Choose at least one"),
    ).toHaveLength(2);
    await user.click(first);
    await user.click(within(dialog).getByLabelText("Detector d2"));
    await user.click(first);
    await user.click(await within(dialog).findByLabelText("Col c1"));
    await user.click(within(dialog).getByLabelText("Col c2"));
    await user.click(within(dialog).getByLabelText("Col c1"));
    expect(within(dialog).getByText("Chosen: 1")).toBeInTheDocument();
    await user.type(within(dialog).getByLabelText("Search collections"), "x");
    await user.selectOptions(
      within(dialog).getByLabelText("Action"),
      "restrict_from_ai",
    );
    expect(
      within(dialog).getByText(/People can still open the document/),
    ).toBeInTheDocument();
    await user.type(within(dialog).getByLabelText("Name"), "Sales data");
    await user.click(save);
    await waitFor(() =>
      expect(sent("POST /data-scan/policies")[0]?.json).toEqual({
        name: "Sales data",
        enabled: true,
        detector_ids: ["d2"],
        scope: "collections",
        collection_ids: ["c2"],
        source_ids: [],
        action: "restrict_from_ai",
        min_findings: 1,
        min_confidence: "medium",
      }),
    );
    await waitFor(() =>
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument(),
    );
  });

  it("keeps the connector sources of a policy and shows a refusal", async () => {
    backend();
    answer(LIST, {
      enforced: true,
      items: [
        policy("a", {
          scope: "connector_sources",
          source_ids: ["s1"],
          min_confidence: "low",
        }),
        policy("b"),
      ],
    });
    answer("PUT /data-scan/policies/a", apiError(422));
    answer("PUT /data-scan/policies/b", policy("b"));
    const user = userEvent.setup();
    renderProtect(<ScanPoliciesPage />);
    await user.click(await screen.findByRole("button", { name: "Rule a" }));
    let dialog = await findDialog();
    expect(within(dialog).getByLabelText("Documents")).toHaveValue(
      "connector_sources",
    );
    await user.click(within(dialog).getByRole("button", { name: "Save" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      "was not accepted",
    );
    expect(sent("PUT /data-scan/policies/a")[0].json).toMatchObject({
      source_ids: ["s1"],
      min_confidence: "medium",
      min_findings: 2,
      version: 4,
    });
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));

    await user.click(screen.getByRole("button", { name: "Rule b" }));
    dialog = await findDialog();
    await user.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(sent("PUT /data-scan/policies/b")[0]?.json).toMatchObject({
        min_confidence: "high",
      }),
    );
  });
});
