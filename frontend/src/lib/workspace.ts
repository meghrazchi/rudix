import type { AppRole } from "@/lib/auth-session";

export function orgInitials(name: string): string {
  const trimmed = name.trim();
  if (!trimmed) return "W";
  const words = trimmed.split(/\s+/).filter(Boolean);
  if (words.length === 1) {
    return words[0]!.slice(0, 2).toUpperCase();
  }
  return `${words[0]!.charAt(0)}${words[1]!.charAt(0)}`.toUpperCase();
}

export function orgPlanLabel(plan: string | null | undefined): string | null {
  if (!plan) return null;
  const normalized = plan.trim().toLowerCase();
  const LABELS: Record<string, string> = {
    free: "Free",
    starter: "Starter",
    pro: "Pro",
    professional: "Pro",
    enterprise: "Enterprise",
    trial: "Trial",
    business: "Business",
  };
  return LABELS[normalized] ?? plan.trim();
}

export function roleDisplayLabel(role: AppRole): string {
  const LABELS: Record<AppRole, string> = {
    owner: "Owner",
    admin: "Admin",
    member: "Member",
    viewer: "Viewer",
    reviewer: "Reviewer",
    developer: "Developer",
    security_admin: "Security Admin",
    billing_admin: "Billing Admin",
  };
  return LABELS[role] ?? role;
}

export function buildSwitchWorkspaceUrl(currentPath: string): string {
  const params = new URLSearchParams({ reason: "workspace_switch" });
  const safePath =
    currentPath.startsWith("/") && !currentPath.startsWith("/login")
      ? currentPath
      : "/";
  if (safePath !== "/") {
    params.set("next", safePath);
  }
  return `/login?${params.toString()}`;
}
