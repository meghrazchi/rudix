import type { Metadata } from "next";

// Account pages hold one-time links: keep them out of search results and do
// not list them in config/static-public-routes.json.
export const ACCOUNT_PAGE_METADATA: Metadata = {
  robots: { index: false, follow: false },
};
