"use client";

import { App, Card, Space, Switch, Typography } from "antd";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";

/** 系統頁：審查意見（紅線標註）設定。 */
export default function MarkupSettingsCard() {
  const { message } = App.useApp();
  const [block, setBlock] = useState<boolean | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    api<{ block_approval: boolean }>("/api/system/markup-settings")
      .then((c) => setBlock(c.block_approval))
      .catch((e) => message.error(e.message));
  }, [message]);

  async function change(v: boolean) {
    setSaving(true);
    try {
      const c = await api<{ block_approval: boolean }>("/api/system/markup-settings", { method: "PUT", json: { block_approval: v } });
      setBlock(c.block_approval);
      message.success(v ? "已設定：有未結案意見時不能核准" : "已設定：有未結案意見時只提醒");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <Card title="審查意見（紅線標註）" data-testid="markup-settings">
      <Space align="start">
        <Switch aria-label="未結案時擋住核准" checked={!!block} loading={block === null || saving} onChange={change} />
        <div>
          <Typography.Text strong>審核單還有未結案的標註意見時，不能核准</Typography.Text>
          <div>
            <Typography.Text type="secondary">
              {block === false
                ? "目前：只提醒。審查人核准時會看到未結案意見數，但仍可核准。"
                : "目前：擋住核准。審查人要先把意見結案（或不採納），或改為退回。退回不受影響。"}
            </Typography.Text>
          </div>
        </div>
      </Space>
    </Card>
  );
}
