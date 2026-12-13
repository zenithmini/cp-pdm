"use client";

import { App, Button, Card, Input, Modal, Space, Switch, Tabs, Typography } from "antd";
import { useEffect, useState } from "react";
import { api, type FmeaSettings } from "@/lib/api";

const LABEL = { S: "嚴重度 S", O: "發生度 O", D: "偵測度 D" } as const;

/** 系統頁：DFMEA 設定與 S／O／D 評分基準（P40）。 */
export default function FmeaSettingsCard() {
  const { message } = App.useApp();
  const [cfg, setCfg] = useState<FmeaSettings | null>(null);
  const [saving, setSaving] = useState(false);
  const [editing, setEditing] = useState<FmeaSettings["criteria"] | null>(null);

  useEffect(() => {
    api<FmeaSettings>("/api/fmeas/settings")
      .then(setCfg)
      .catch((e) => message.error(e.message));
  }, [message]);

  async function save(patch: Partial<FmeaSettings>) {
    if (!cfg) return false;
    setSaving(true);
    try {
      setCfg(await api<FmeaSettings>("/api/fmeas/settings", { method: "PUT", json: { ...cfg, ...patch } }));
      message.success("已儲存 DFMEA 設定");
      return true;
    } catch (e) {
      message.error((e as Error).message);
      return false;
    } finally {
      setSaving(false);
    }
  }

  const toggle = (key: "require_action" | "submit_check", label: string, help: string) => (
    <Space align="start">
      <Switch aria-label={label} checked={!!cfg?.[key]} loading={!cfg || saving} onChange={(v) => save({ [key]: v })} />
      <div>
        <Typography.Text strong>{label}</Typography.Text>
        <div>
          <Typography.Text type="secondary">{help}</Typography.Text>
        </div>
      </div>
    </Space>
  );

  return (
    <Card title="DFMEA" data-testid="fmea-settings">
      <Space direction="vertical" size={12}>
        {toggle("require_action", "AP＝H 要有對策才能確認", "確認 DFMEA 時，每一項 H 都要有建議對策（進行中或已完成），或註明不採取的原因。")}
        {toggle("submit_check", "送審時檢查 H 項目對策", "送審文件的 DFMEA 有 H 項目沒有對策時不能送出。")}
        <Space>
          <Button onClick={() => cfg && setEditing(structuredClone(cfg.criteria))} disabled={!cfg} data-testid="fmea-criteria-edit">
            編輯評分基準
          </Button>
          <Typography.Text type="secondary">S、O、D 各 1～10 級的說明，填寫時滑過分數欄會顯示</Typography.Text>
        </Space>
      </Space>
      <Modal
        title="S／O／D 評分基準"
        open={!!editing}
        width={720}
        okText="儲存"
        confirmLoading={saving}
        onCancel={() => setEditing(null)}
        onOk={async () => {
          if (editing && (await save({ criteria: editing }))) setEditing(null);
        }}
        footer={(_, { OkBtn, CancelBtn }) => (
          <Space>
            <Button
              onClick={async () => {
                const d = await api<FmeaSettings>("/api/fmeas/settings", { method: "PUT", json: { require_action: cfg?.require_action, submit_check: cfg?.submit_check } });
                setCfg(d);
                setEditing(structuredClone(d.criteria));
                message.success("已回復預設評分基準");
              }}
            >
              回復預設
            </Button>
            <CancelBtn />
            <OkBtn />
          </Space>
        )}
      >
        {editing && (
          <Tabs
            items={(["S", "O", "D"] as const).map((k) => ({
              key: k,
              label: LABEL[k],
              children: (
                <Space direction="vertical" style={{ width: "100%" }}>
                  {[...editing[k].keys()].reverse().map((i) => (
                    <Input
                      key={i}
                      addonBefore={<span style={{ display: "inline-block", width: 18 }}>{i + 1}</span>}
                      value={editing[k][i]}
                      maxLength={200}
                      onChange={(e) => setEditing({ ...editing, [k]: editing[k].map((x, j) => (j === i ? e.target.value : x)) })}
                    />
                  ))}
                </Space>
              ),
            }))}
          />
        )}
      </Modal>
    </Card>
  );
}
