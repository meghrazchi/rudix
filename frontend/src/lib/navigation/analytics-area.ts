import type { AnalyticsFeatureArea } from "@/lib/analytics";
import type { NavItem } from "@/lib/navigation/definition";

/** Coarse product area reported with a page view. */
export function analyticsAreaOf(item: NavItem): AnalyticsFeatureArea {
  if (item.icon === "connectors") return "connectors";
  if (item.area === "admin" || item.group === "account") return "settings";
  switch (item.group) {
    case "chat":
    case "automations":
    case "agentTasks":
      return "chat";
    case "library":
    case "savedAnswers":
      return "documents";
    case "quality":
      return "evaluations";
    default:
      return "dashboard";
  }
}
