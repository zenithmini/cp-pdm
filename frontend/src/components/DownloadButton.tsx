"use client";

import { DownOutlined, DownloadOutlined } from "@ant-design/icons";
import { Button, Dropdown, Space, Tooltip, type ButtonProps } from "antd";
import { fileUrl, renditionUrl, type RenditionKind } from "@/lib/api";
import { canEdit, useCurrentUser } from "@/lib/session";

/**
 * 下載按鈕（P13）：
 * - PDF：下載蓋浮水印的版本；工程師與管理員另有「下載原檔（無浮水印）」
 * - CAD 等其他原檔：工程師與管理員直接下載；檢視者改下載 CAD Worker 轉出的 PDF（有浮水印），沒有 PDF 時不能下載
 */
export default function DownloadButton({
  docId,
  version,
  children = "下載",
  size,
  type,
  icon = true,
}: {
  docId: number;
  version: { id: number; filename: string; renditions?: RenditionKind[] };
  children?: React.ReactNode;
  size?: ButtonProps["size"];
  type?: ButtonProps["type"];
  icon?: boolean;
}) {
  const user = useCurrentUser();
  const original = canEdit(user);
  const pdf = version.filename.toLowerCase().endsWith(".pdf");
  const ic = icon ? <DownloadOutlined /> : undefined;
  const stop = (e: React.MouseEvent) => e.stopPropagation();

  if (pdf) {
    if (!original)
      return (
        <Button size={size} type={type} icon={ic} href={fileUrl(docId, version.id, "download")} onClick={stop}>
          {children}
        </Button>
      );
    return (
      <Space.Compact size={size} onClick={stop}>
        <Button size={size} type={type} icon={ic} href={fileUrl(docId, version.id, "download")}>
          {children}
        </Button>
        <Dropdown
          menu={{
            items: [{ key: "original", label: <a href={fileUrl(docId, version.id, "original")}>下載原檔（無浮水印）</a> }],
          }}
        >
          <Button size={size} type={type} icon={<DownOutlined />} aria-label="更多下載方式" />
        </Dropdown>
      </Space.Compact>
    );
  }
  if (original)
    return (
      <Button size={size} type={type} icon={ic} href={fileUrl(docId, version.id, "download")} onClick={stop}>
        {children}
      </Button>
    );
  if (version.renditions?.includes("pdf"))
    return (
      <Tooltip title="CAD 原檔只開放工程師下載；這是轉出的 PDF（有浮水印）">
        <Button size={size} type={type} icon={ic} href={renditionUrl(docId, version.id, "pdf", true)} onClick={stop}>
          下載 PDF
        </Button>
      </Tooltip>
    );
  return (
    <Tooltip title="只有工程師與管理員可以下載原檔">
      <Button size={size} type={type} icon={ic} disabled>
        {children}
      </Button>
    </Tooltip>
  );
}
