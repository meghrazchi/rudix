"use client";

import { useState } from "react";

import {
  Button,
  ChartFrame,
  DataTable,
  Drawer,
  StatTile,
  StatusBadge,
  Tabs,
  type TableColumn,
} from "@/components/ui";

type Person = { id: string; name: string; status: string; questions: number };

const PEOPLE: Person[] = [
  { id: "1", name: "Mia Keller", status: "Active", questions: 42 },
  { id: "2", name: "Ali Rahimi", status: "Active", questions: 17 },
  { id: "3", name: "Zoe Martin", status: "Invited", questions: 0 },
];

const COLUMNS: TableColumn<Person>[] = [
  {
    id: "name",
    header: "Name",
    cell: (person) => person.name,
    sortValue: (person) => person.name,
  },
  {
    id: "status",
    header: "Status",
    cell: (person) => (
      <StatusBadge
        tone={person.status === "Active" ? "success" : "neutral"}
        label={person.status}
      />
    ),
  },
  {
    id: "questions",
    header: "Questions",
    cell: (person) => person.questions,
    sortValue: (person) => person.questions,
    align: "end",
  },
];

const PAGE_SIZE = 2;

const CHART = {
  categoryLabel: "Day",
  series: [
    { key: "questions", label: "Questions" },
    { key: "people", label: "People" },
  ],
  rows: [
    { category: "Mon", values: { questions: 12, people: 4 } },
    { category: "Tue", values: { questions: 18, people: 6 } },
    { category: "Wed", values: { questions: 15, people: 6 } },
    { category: "Thu", values: { questions: 24, people: 9 } },
    { category: "Fri", values: { questions: 21, people: 8 } },
  ],
};

/** Example data (tiles, charts, table, tabs, drawer) of the gallery. */
export function GalleryData() {
  const [query, setQuery] = useState("");
  const [status, setStatus] = useState<string | null>(null);
  const [page, setPage] = useState(1);
  const [opened, setOpened] = useState<Person | null>(null);
  const rows = PEOPLE.filter(
    (person) =>
      person.name.toLowerCase().includes(query.toLowerCase()) &&
      (status === null || person.status === status),
  );
  const table = (
    <DataTable
      label="Members"
      columns={COLUMNS}
      rows={rows.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE)}
      rowId={(person) => person.id}
      rowLabel={(person) => person.name}
      onRowOpen={setOpened}
      search={{ value: query, onChange: setQuery, placeholder: "Find people" }}
      filters={[
        {
          id: "status",
          label: "Status",
          options: ["Active", "Invited"].map((value) => ({
            value,
            label: value,
          })),
          value: status,
          onChange: setStatus,
        },
      ]}
      bulkActions={(_ids, clear) => (
        <Button size="sm" onClick={clear}>
          Change role
        </Button>
      )}
      paging={{
        kind: "pages",
        page,
        pageSize: PAGE_SIZE,
        total: rows.length,
        onPageChange: setPage,
      }}
    />
  );
  return (
    <>
      <div className="grid gap-4 sm:grid-cols-3">
        <StatTile
          label="Questions asked"
          value="1,204"
          trend={[8, 12, 9, 14, 18]}
          change={{ label: "+12%", direction: "up", good: true }}
          href="/dev/components"
        />
        <StatTile
          label="Failed syncs"
          value="3"
          change={{ label: "+2", direction: "up", good: false }}
        />
        <StatTile
          label="Estimated cost"
          value={null}
          emptyHint="Appears after the first question."
        />
      </div>
      <div className="grid gap-4 lg:grid-cols-2">
        <ChartFrame
          {...CHART}
          title="Activity"
          kind="line"
          summary="Questions rose from 12 on Monday to 21 on Friday."
        />
        <ChartFrame
          {...CHART}
          title="Questions per day"
          kind="bar"
          series={CHART.series.slice(0, 1)}
          summary="Thursday was the busiest day with 24 questions."
        />
      </div>
      <Tabs
        label="People"
        tabs={[
          {
            id: "members",
            label: "Members",
            count: PEOPLE.length,
            content: table,
          },
          { id: "invites", label: "Invitations", content: "No invitations." },
        ]}
      />
      <Drawer
        open={opened !== null}
        onClose={() => setOpened(null)}
        title={opened?.name ?? ""}
        description="Details of one row"
      >
        The list stays in place behind this drawer.
      </Drawer>
    </>
  );
}
