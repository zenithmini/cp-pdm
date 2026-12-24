// P102：給客戶、廠商與掃碼使用者的頁面外框：墨黑頁首放公司商標，內容置中。

import BrandLogo from "./BrandLogo";

export default function PublicShell({ maxWidth, children }: { maxWidth: number; children: React.ReactNode }) {
  return (
    <div style={{ minHeight: "100vh", background: "var(--cp-mist)" }}>
      <div style={{ background: "var(--cp-ink)", borderBottom: "3px solid var(--cp-orange)" }}>
        <div style={{ maxWidth, margin: "0 auto", padding: "12px 16px" }}>
          <BrandLogo height={36} />
        </div>
      </div>
      <div style={{ maxWidth, margin: "0 auto", padding: 16 }}>{children}</div>
    </div>
  );
}
