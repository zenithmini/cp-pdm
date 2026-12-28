"use client";

import { Alert } from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api, type MaintenanceNotice } from "@/lib/api";

/** 系統版本與停機公告（P89）：每分鐘查一次，有公告時每 15 秒。 */
export function useMaintenanceNotice(enabled: boolean) {
  const [data, setData] = useState<MaintenanceNotice | null>(null);
  useEffect(() => {
    if (!enabled) return;
    let alive = true;
    let timer: ReturnType<typeof setTimeout>;
    const tick = () =>
      api<MaintenanceNotice>("/api/system/notice")
        .then((d) => alive && setData(d))
        .catch(() => undefined)
        .finally(() => {
          if (alive) timer = setTimeout(tick, 15_000);
        });
    tick();
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [enabled]);
  return data;
}

/** 試用機（P111）：每一頁都顯示，避免和正式機搞混。who：目前登入的人與職務，試用時常切換帳號。 */
export function TrialBanner({ who }: { who?: string }) {
  return (
    <Alert
      type="info"
      banner
      showIcon
      message={
        <>
          <b>試用系統</b>：資料會清除，請勿輸入正式資料
          {who && <span style={{ marginInlineStart: 16 }}>目前帳號：{who}</span>}
          {who && (
            <Link href="/help?a=trial-guide" style={{ marginInlineStart: 16 }}>
              試用指南
            </Link>
          )}
        </>
      }
      data-testid="trial-banner"
    />
  );
}

export default function MaintenanceBanner({
  data,
}: {
  data: MaintenanceNotice | null;
}) {
  const n = data?.notice;
  if (!n) return null;
  const at = n.at ? dayjs(n.at) : null;
  const started = n.running || (at && !at.isAfter(dayjs()));
  const text = started
    ? `系統正在更新到 ${n.to_version}，約 ${n.estimate_minutes} 分鐘內可能暫時無法使用，請先存好手邊的工作。`
    : `系統將於 ${at!.format("HH:mm")} 更新到 ${n.to_version}，屆時約停機 ${n.estimate_minutes} 分鐘，請在之前存好手邊的工作並簽入文件。`;
  return (
    <Alert
      type="warning"
      showIcon
      banner
      message={text}
      data-testid="maintenance-banner"
    />
  );
}
