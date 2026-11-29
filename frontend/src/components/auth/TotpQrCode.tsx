"use client";

import { QRCodeSVG } from "qrcode.react";

/** The otpauth:// URI as a QR code; imported with React.lazy only while enrolling. */
export default function TotpQrCode({
  uri,
  label,
}: {
  uri: string;
  label: string;
}) {
  return (
    <QRCodeSVG
      value={uri}
      size={176}
      level="M"
      marginSize={2}
      role="img"
      aria-label={label}
      className="rounded-lg bg-white"
    />
  );
}
