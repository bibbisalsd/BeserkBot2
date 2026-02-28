import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "BESERK - BrainXArk Licensing",
  description:
    "Official BrainXArk licensing, checkout, and protected download portal.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
