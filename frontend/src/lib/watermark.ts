"use client";

import { useEffect, useState } from "react";
import { api, type WatermarkStatus } from "@/lib/api";

let cached: Promise<WatermarkStatus> | null = null;

/** 浮水印狀態文字與自己能不能下載原檔（P13） */
export function useWatermark(): WatermarkStatus | null {
  const [status, setStatus] = useState<WatermarkStatus | null>(null);
  useEffect(() => {
    cached ??= api<WatermarkStatus>("/api/watermark/status");
    cached.then(setStatus).catch(() => {
      cached = null;
    });
  }, []);
  return status;
}

export function resetWatermark() {
  cached = null;
}
