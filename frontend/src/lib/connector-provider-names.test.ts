import { describe, expect, it } from "vitest";

import { connectorProviderName } from "@/lib/connector-provider-names";

describe("connectorProviderName", () => {
  it.each([
    ["github", "GitHub"],
    ["hubspot", "HubSpot"],
    ["servicenow", "ServiceNow"],
    ["microsoft-teams", "Microsoft Teams"],
    ["google_drive", "Google Drive"],
  ])("shows %s as %s", (key, name) => {
    expect(connectorProviderName(key)).toBe(name);
  });

  it("makes an unknown key readable", () => {
    expect(connectorProviderName("azure_blob-storage")).toBe(
      "Azure Blob Storage",
    );
  });
});
