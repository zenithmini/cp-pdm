"use client";

import { useState } from "react";
import { fileUrl } from "@/lib/api";

/** 料號縮圖：沒有縮圖或載入失敗時顯示「自製件／外購件」底色方塊。 */
export default function ReuseThumb({
  c,
  size = 44,
}: {
  c: { kind: "item" | "part"; document_id: number | null; version_id: number | null; has_thumbnail: boolean };
  size?: number;
}) {
  const [failed, setFailed] = useState(false);
  if (c.has_thumbnail && c.document_id && c.version_id && !failed) {
    return (
      // eslint-disable-next-line @next/next/no-img-element
      <img
        src={fileUrl(c.document_id, c.version_id, "thumbnail")}
        alt=""
        width={size}
        height={size}
        style={{ objectFit: "contain", flex: "none" }}
        onError={() => setFailed(true)}
      />
    );
  }
  return (
    <div
      style={{ width: size, height: size, flex: "none", background: "#f5f5f5", borderRadius: 4, display: "grid", placeItems: "center", fontSize: 11, color: "#8c8c8c" }}
    >
      {c.kind === "item" ? "自製件" : "外購件"}
    </div>
  );
}
