import type { ComponentType } from "react";
import {
  BookOpen,
  Bookmark,
  Bot,
  Building2,
  CalendarSync,
  ChartNoAxesCombined,
  ClipboardCheck,
  Code2,
  Database,
  LayoutDashboard,
  MessageSquare,
  Plug,
  ServerCog,
  ShieldCheck,
  Sparkles,
  User,
  Users,
  type LucideProps,
} from "lucide-react";

import type { NavIconName } from "@/lib/navigation/icon-names";

const ICONS: Record<NavIconName, ComponentType<LucideProps>> = {
  chat: MessageSquare,
  connectors: Plug,
  library: BookOpen,
  savedAnswers: Bookmark,
  automations: CalendarSync,
  agentTasks: Bot,
  insights: ChartNoAxesCombined,
  quality: ClipboardCheck,
  profile: User,
  overview: LayoutDashboard,
  people: Users,
  sources: Database,
  ai: Sparkles,
  security: ShieldCheck,
  developers: Code2,
  organization: Building2,
  system: ServerCog,
};

export function NavIcon({ name }: { name: NavIconName }) {
  const Icon = ICONS[name];
  return (
    <Icon aria-hidden="true" className="h-4 w-4 shrink-0" strokeWidth={1.9} />
  );
}
