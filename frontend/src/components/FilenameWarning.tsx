"use client";

import { Alert } from "antd";
import { useEffect, useState } from "react";
import { api, type DocType } from "@/lib/api";

/** 檔名的圖號或版次和文件不同時提醒（只提醒，不擋上傳）。 */
export default function FilenameWarning({ filename, number, docType, hint }: { filename?: string; number?: string; docType: DocType; hint: string }) {
  const [message, setMessage] = useState("");
  useEffect(() => {
    setMessage("");
    if (!filename || !number?.trim()) return;
    let stale = false;
    const t = setTimeout(() => {
      const sp = new URLSearchParams({ filename, number: number.trim(), doc_type: docType });
      api<{ message: string }>(`/api/numbers/filename-check?${sp}`)
        .then((r) => !stale && setMessage(r.message))
        .catch(() => undefined);
    }, 300);
    return () => {
      stale = true;
      clearTimeout(t);
    };
  }, [filename, number, docType]);
  if (!message) return null;
  return <Alert type="warning" showIcon style={{ marginBottom: 16 }} message={message} description={hint} data-testid="filename-warning" />;
}
