import type { Metadata, Viewport } from "next";

export const metadata: Metadata = {
  title: "PDM 車間看圖",
  manifest: "/manifest.webmanifest",
  appleWebApp: { capable: true, title: "PDM 車間", statusBarStyle: "default" },
  icons: { apple: "/shop-icon-192.png" },
};

export const viewport: Viewport = { themeColor: "#1f5fa8", width: "device-width", initialScale: 1 };

export default function ShopLayout({ children }: { children: React.ReactNode }) {
  return children;
}
