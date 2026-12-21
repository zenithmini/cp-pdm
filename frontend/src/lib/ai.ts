"use client";

import { useEffect, useState } from "react";
import { api, type AiFeature, type AiStatus } from "./api";

let cached: Promise<AiStatus> | null = null;
const EVENT = "pdm:ai-status-changed";

/** 一般使用者看得到的 AI 狀態（各功能是關閉、手動模式或 API）。enabled=false 時不載入（例如尚未登入）。 */
export function useAiStatus(enabled = true): AiStatus | null {
  const [status, setStatus] = useState<AiStatus | null>(null);
  const [version, setVersion] = useState(0);
  useEffect(() => {
    const bump = () => setVersion((v) => v + 1);
    window.addEventListener(EVENT, bump);
    return () => window.removeEventListener(EVENT, bump);
  }, []);
  useEffect(() => {
    if (!enabled) return;
    cached ??= api<AiStatus>("/api/ai/status");
    cached.then(setStatus).catch(() => {
      cached = null;
    });
  }, [enabled, version]);
  return status;
}

/** 管理員修改設定後呼叫：所有使用 useAiStatus 的元件重新載入。 */
export function resetAiStatus() {
  cached = null;
  window.dispatchEvent(new Event(EVENT));
}

export function aiEnabled(status: AiStatus | null, feature: AiFeature) {
  return !!status && !!status.features[feature] && status.features[feature].mode !== "off";
}

export function aiModeText(status: AiStatus | null, feature: AiFeature) {
  if (!status) return "";
  const f = status.features[feature];
  return f.mode === "manual" ? "手動模式" : f.mode === "api" ? f.label : "未開啟";
}
