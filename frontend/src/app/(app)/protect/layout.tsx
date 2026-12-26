import { ProtectShell } from "@/components/protect/ProtectShell";

export default function ProtectLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return <ProtectShell>{children}</ProtectShell>;
}
