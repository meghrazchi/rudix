import Link from "next/link";

import { entityHref } from "./graph-format";

/** Name of an entity that opens its page. */
export function EntityLink({
  entityId,
  name,
}: {
  entityId: string;
  name?: string | null;
}) {
  return (
    <Link
      href={entityHref(entityId)}
      dir="auto"
      title={entityId}
      className="app-focus text-app-ink rounded font-medium break-words hover:underline"
    >
      {name ?? entityId}
    </Link>
  );
}
