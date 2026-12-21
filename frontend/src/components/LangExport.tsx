"use client";

import { DownloadOutlined } from "@ant-design/icons";
import { Button, Dropdown } from "antd";
import type { ReactNode } from "react";

/** P84：匯出語言選項；q 加在網址後面 */
export const LANG_EXPORTS = [
  { key: "zh-TW", label: "中文", q: "lang=zh-TW" },
  { key: "en", label: "English", q: "lang=en" },
  { key: "en-bi", label: "English＋中文（雙語）", q: "lang=en&bilingual=true" },
  { key: "zh-CN", label: "简体中文", q: "lang=zh-CN" },
  { key: "zh-CN-bi", label: "简体＋繁體（雙語）", q: "lang=zh-CN&bilingual=true" },
];

export function withLang(url: string, q: string) {
  return q ? `${url}${url.includes("?") ? "&" : "?"}${q}` : url;
}

/** 下拉選單的項目：每種語言一個下載連結 */
export function langItems(url: string, testid?: string, follow?: string) {
  const opts = follow ? [{ key: "follow", label: follow, q: "" }, ...LANG_EXPORTS] : LANG_EXPORTS;
  return opts.map((o) => ({
    key: o.key,
    label: (
      <a href={withLang(url, o.q)} data-testid={testid ? `${testid}-${o.key}` : undefined}>
        {o.label}
      </a>
    ),
  }));
}

export default function LangExportButton({
  url,
  children = "匯出 Excel",
  testid,
  follow,
  icon = <DownloadOutlined />,
}: {
  url: string;
  children?: ReactNode;
  testid?: string;
  follow?: string;
  icon?: ReactNode;
}) {
  return (
    <Dropdown menu={{ items: langItems(url, testid, follow) }}>
      <Button icon={icon} data-testid={testid}>
        {children}
      </Button>
    </Dropdown>
  );
}
