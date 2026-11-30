import type { Metadata } from "next";
import { GeistMono } from "geist/font/mono";
import { GeistSans } from "geist/font/sans";
import { AppShell } from "@/components/shell/AppShell";
import "./globals.css";

const DESCRIPTION =
  "A live digital twin of a warehouse. When something breaks, NEXUS rehearses every candidate fix in a forked copy of the twin and only executes the plan that wins. Try the 2-minute guided demo.";

export const metadata: Metadata = {
  metadataBase: new URL("https://nexus-twin-psi.vercel.app"),
  title: "NEXUS: a digital twin that rehearses decisions before they happen",
  description: DESCRIPTION,
  openGraph: {
    title: "NEXUS: a digital twin that rehearses decisions before they happen",
    description: DESCRIPTION,
    url: "https://nexus-twin-psi.vercel.app",
    siteName: "NEXUS",
    type: "website",
    images: [{ url: "/og.png", width: 1200, height: 630, alt: "The NEXUS control room: a 3D warehouse twin with live KPIs and a simulated decision" }],
  },
  twitter: {
    card: "summary_large_image",
    title: "NEXUS: a digital twin that rehearses decisions before they happen",
    description: DESCRIPTION,
    images: ["/og.png"],
  },
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en" className={`${GeistSans.variable} ${GeistMono.variable} h-full`}>
      <body className="h-full antialiased">
        <AppShell>{children}</AppShell>
      </body>
    </html>
  );
}
