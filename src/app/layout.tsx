import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "NewsRadar — Multilingual Media Monitoring",
  description:
    "24/7 multilingual news ingestion, translation, summarization, and real-time alerting platform.",
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="en" className="dark">
      <body className="bg-[#070b14] text-slate-100 antialiased font-sans">
        {children}
      </body>
    </html>
  );
}
