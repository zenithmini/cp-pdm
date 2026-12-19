"use client";

import type { ReactNode } from "react";

export interface PendingFile {
  file: File;
  url: string;
}

const TYPES = ["image/png", "image/jpeg", "image/gif", "image/webp", "application/pdf"];

export function fileFromClipboard(file: File): PendingFile {
  return { file, url: URL.createObjectURL(file) };
}

/** 包住一塊區域：在裡面按 Ctrl+V 貼上的圖片會加入附件（文字照常貼進輸入框） */
export function PasteZone({
  children,
  onFiles,
  onError,
}: {
  children: ReactNode;
  onFiles: (files: PendingFile[]) => void;
  onError?: (msg: string) => void;
}) {
  return (
    <div
      onPaste={(e) => {
        const items = Array.from(e.clipboardData?.files ?? []);
        if (!items.length) return;
        e.preventDefault();
        const ok = items.filter((f) => TYPES.includes(f.type));
        if (ok.length < items.length) onError?.("只能貼上圖片或 PDF");
        const stamp = new Date().toISOString().slice(11, 19).replace(/:/g, "");
        onFiles(
          ok.map((f, i) => {
            const named = f.name && f.name !== "image.png" ? f : new File([f], `貼上-${stamp}-${i + 1}.png`, { type: f.type });
            return fileFromClipboard(named);
          }),
        );
      }}
    >
      {children}
    </div>
  );
}

export const SEVERITY_COLORS: Record<string, string> = { critical: "red", normal: "orange", minor: "default" };
export const STATUS_COLORS: Record<string, string> = {
  new: "blue",
  accepted: "processing",
  resolved: "success",
  wontfix: "default",
  duplicate: "default",
};
