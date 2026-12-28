import { ConnectorNewPage } from "@/components/connectors/ConnectorNewPage";

type Props = {
  params: Promise<{ providerKey: string }>;
  searchParams: Promise<{ connection?: string | string[] }>;
};

export default async function ConnectorNewRoutePage({
  params,
  searchParams,
}: Props) {
  const { providerKey } = await params;
  const { connection } = await searchParams;
  return (
    <ConnectorNewPage
      providerKey={decodeURIComponent(providerKey)}
      connectionId={typeof connection === "string" ? connection : undefined}
    />
  );
}
