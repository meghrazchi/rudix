type AccessBadgeType =
  | "owner"
  | "admin"
  | "assigned"
  | "collection-granted"
  | "connector-acl"
  | "inherited"
  | "read-only"
  | "denied";

type AccessBadgeProps = {
  type: AccessBadgeType;
  label?: string;
};

const BADGE_STYLES: Record<
  AccessBadgeType,
  { className: string; defaultLabel: string }
> = {
  owner: {
    className: "bg-app-accent-soft text-app-accent border-app-border",
    defaultLabel: "Owner",
  },
  admin: {
    className: "bg-app-accent-soft text-app-accent border-app-border",
    defaultLabel: "Admin",
  },
  assigned: {
    className: "bg-app-success-soft text-app-success border-app-success",
    defaultLabel: "Assigned",
  },
  "collection-granted": {
    className: "bg-app-accent-soft text-app-accent border-app-border",
    defaultLabel: "Collection",
  },
  "connector-acl": {
    className: "bg-cyan-100 text-cyan-800 border-cyan-200",
    defaultLabel: "Connector ACL",
  },
  inherited: {
    className: "bg-app-muted text-app-ink border-app-border",
    defaultLabel: "Inherited",
  },
  "read-only": {
    className: "bg-app-warning-soft text-app-warning border-app-warning",
    defaultLabel: "Read only",
  },
  denied: {
    className: "bg-app-danger-soft text-app-danger border-app-danger",
    defaultLabel: "No access",
  },
};

export function AccessBadge({ type, label }: AccessBadgeProps) {
  const { className, defaultLabel } = BADGE_STYLES[type];
  return (
    <span
      className={`inline-flex items-center rounded border px-1.5 py-0.5 text-[10px] font-semibold tracking-wide uppercase ${className}`}
      aria-label={`Access: ${label ?? defaultLabel}`}
    >
      {label ?? defaultLabel}
    </span>
  );
}

type PermissionDeniedBadgeProps = {
  reason?: string;
};

// Compact inline badge for permission-denied states inside tables, lists, etc.
export function PermissionDeniedBadge({ reason }: PermissionDeniedBadgeProps) {
  return <AccessBadge type="denied" label={reason ?? "No access"} />;
}

type ReadOnlyBadgeProps = {
  label?: string;
};

export function ReadOnlyBadge({ label }: ReadOnlyBadgeProps) {
  return <AccessBadge type="read-only" label={label} />;
}
