"use client";

import { ConnectorSetupPage } from "@/components/connectors/ConnectorSetupPage";

type Props = {
  providerKey: string;
  connectionId?: string;
};

export function ConnectorNewPage({ providerKey, connectionId }: Props) {
  return (
    <ConnectorSetupPage providerKey={providerKey} connectionId={connectionId} />
  );
}
