"use client";

import { useQuery } from "@tanstack/react-query";
import {
  listMCPAuditEvents,
  type MCPAuditEvent,
  type MCPStatusResponse,
  type MCPToolInfo,
} from "@/lib/api/mcp";
import { getApiErrorMessage } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query";

export function MCPToolsCard({ tools }: { tools: MCPToolInfo[] }) {
  const active = tools.filter((t) => !t.deprecated_alias);
  const deprecated = tools.filter((t) => t.deprecated_alias);

  return (
    <section className="border-app-border bg-app-surface rounded-lg border p-5">
      <h2 className="text-app-ink mb-4 text-base font-semibold">
        Available tools
        <span className="text-app-ink-muted ms-2 text-sm font-normal">
          ({active.length} active
          {deprecated.length > 0 ? `, ${deprecated.length} legacy` : ""})
        </span>
      </h2>
      {tools.length === 0 ? (
        <p className="text-app-ink-muted text-sm">
          MCP is disabled or no tools are registered.
        </p>
      ) : (
        <div className="space-y-2">
          {active.map((tool) => (
            <div
              key={tool.public_name}
              className="border-app-border rounded-lg border p-3"
            >
              <div className="flex items-center gap-2">
                <code className="bg-app-subtle text-app-accent rounded px-2 py-0.5 text-[13px] font-medium">
                  {tool.public_name}
                </code>
                <span className="text-app-ink-muted text-[13px]">
                  requires: {tool.capability}
                </span>
              </div>
              <p className="text-app-ink-muted mt-1 text-[13px]">
                {tool.description}
              </p>
            </div>
          ))}
          {deprecated.length > 0 && (
            <details className="mt-2">
              <summary className="text-app-ink-muted cursor-pointer text-[13px]">
                Show {deprecated.length} legacy aliases
              </summary>
              <div className="mt-2 space-y-2">
                {deprecated.map((tool) => (
                  <div
                    key={tool.public_name}
                    className="border-app-border bg-app-surface rounded-lg border p-3 opacity-70"
                  >
                    <div className="flex items-center gap-2">
                      <code className="bg-app-subtle text-app-ink-muted rounded px-2 py-0.5 text-[13px]">
                        {tool.public_name}
                      </code>
                      <span className="text-app-warning text-[13px]">
                        deprecated alias
                      </span>
                    </div>
                  </div>
                ))}
              </div>
            </details>
          )}
        </div>
      )}
    </section>
  );
}

export function AuditEventRow({ event }: { event: MCPAuditEvent }) {
  return (
    <div className="border-app-border bg-app-surface rounded-lg border p-4">
      <div className="flex flex-wrap items-center gap-2">
        <code className="bg-app-subtle text-app-ink rounded px-2 py-0.5 text-[13px]">
          {event.action}
        </code>
        {event.resource_type && (
          <span className="text-app-ink-muted text-[13px]">
            {event.resource_type}
          </span>
        )}
        <span className="text-app-ink-muted ms-auto text-[13px]">
          {new Date(event.created_at).toLocaleString()}
        </span>
      </div>
      {Object.keys(event.metadata).length > 0 && (
        <details className="mt-2">
          <summary className="text-app-ink-muted cursor-pointer text-[13px]">
            Metadata
          </summary>
          <pre className="bg-app-subtle text-app-ink mt-1 overflow-x-auto rounded p-2 text-[13px]">
            {JSON.stringify(event.metadata, null, 2)}
          </pre>
        </details>
      )}
    </div>
  );
}

export function AuditEventsPanel() {
  const eventsQuery = useQuery({
    queryKey: queryKeys.admin.mcpAuditEvents(),
    queryFn: () => listMCPAuditEvents({ limit: 50 }),
  });

  const events = eventsQuery.data?.items ?? [];

  return (
    <section className="border-app-border bg-app-surface rounded-lg border p-5">
      <h2 className="text-app-ink mb-4 text-base font-semibold">
        Recent MCP audit events
      </h2>
      {eventsQuery.isLoading && (
        <p className="text-app-ink-muted text-sm">Loading…</p>
      )}
      {eventsQuery.isError && (
        <p className="text-app-danger text-sm">
          {getApiErrorMessage(eventsQuery.error)}
        </p>
      )}
      {!eventsQuery.isLoading && events.length === 0 && (
        <p className="text-app-ink-muted text-sm">
          No MCP events recorded yet.
        </p>
      )}
      <div className="space-y-2">
        {events.map((event) => (
          <AuditEventRow key={event.id} event={event} />
        ))}
      </div>
    </section>
  );
}

export function SetupInstructions({ status }: { status: MCPStatusResponse }) {
  const endpoint = `http://<host>:${status.http_port}${status.http_path}`;
  return (
    <section className="border-app-border bg-app-surface rounded-lg border p-5">
      <h2 className="text-app-ink mb-3 text-base font-semibold">
        Setup instructions
      </h2>
      <p className="text-app-ink-muted mb-3 text-sm">
        Connect an MCP client (e.g. Claude Desktop, Cursor, or any MCP SDK
        client) using the streamable HTTP transport:
      </p>
      <pre className="bg-app-subtle text-app-ink mb-3 overflow-x-auto rounded-lg p-4 text-[13px]">
        {JSON.stringify(
          {
            mcpServers: {
              rudix: {
                url: endpoint,
                headers: {
                  Authorization: "Bearer <your-rudix-api-key>",
                },
              },
            },
          },
          null,
          2,
        )}
      </pre>
      <ul className="text-app-ink-muted list-inside list-disc space-y-1 text-sm">
        <li>
          Create a Rudix API key at{" "}
          <span className="text-app-ink font-medium">Admin → API keys</span>.
        </li>
        <li>
          The MCP server must be running as a separate process (
          <code className="text-[13px]">python -m app.mcp.main</code>).
        </li>
        <li>
          Raw document text is never exposed unless the org policy explicitly
          allows it.
        </li>
      </ul>
    </section>
  );
}
