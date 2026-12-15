import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Recruit · Interview workbench",
  description: "Private interview planning, approvals and scheduling recovery.",
  icons: {
    icon: "/favicon.svg",
    shortcut: "/favicon.svg",
  },
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en">
      <body className="antialiased">{children}</body>
    </html>
  );
}
