import { QueryClientProvider } from "@tanstack/react-query";
import { NextIntlClientProvider } from "next-intl";
import { renderToString } from "react-dom/server";
import { expect, it, vi } from "vitest";

import { useProfileForm } from "@/components/user/profile/use-profile-form";
import { PROFILE_UI_STORAGE_KEY } from "@/lib/schemas/settings";
import { createTestQueryClient } from "@/test/render";

vi.mock("next/navigation", async (original) => ({
  ...(await original<object>()),
  useRouter: () => ({ refresh: vi.fn() }),
}));

function TimeZone() {
  const { personal } = useProfileForm(vi.fn());
  return <p>{`zone:${personal.getValues("timezone")}`}</p>;
}

// The server cannot read the browser storage; the first render must match it.
it("starts without the values of this browser on the server", () => {
  window.localStorage.setItem(
    PROFILE_UI_STORAGE_KEY,
    JSON.stringify({ timezone: "Asia/Tokyo" }),
  );
  const html = renderToString(
    <QueryClientProvider client={createTestQueryClient()}>
      <NextIntlClientProvider locale="en" messages={{}}>
        <TimeZone />
      </NextIntlClientProvider>
    </QueryClientProvider>,
  );
  expect(html).toBe("<p>zone:</p>");
});
