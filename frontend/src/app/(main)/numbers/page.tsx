"use client";

import { EditOutlined, PlusOutlined } from "@ant-design/icons";
import { App, Button, Card, Form, InputNumber, Space, Spin, Switch, Table, Tabs, Tag, Typography } from "antd";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import NumberReserveForm from "@/components/NumberReserveForm";
import NumberRuleModal from "@/components/NumberRuleModal";
import NumberTable from "@/components/NumberTable";
import { api, DOC_TYPES, SEGMENT_TYPES, type NumberingSettings, type NumberRule } from "@/lib/api";
import { canEdit, useCurrentUser } from "@/lib/session";

function RulesTab({ rules, onChanged }: { rules: NumberRule[]; onChanged: () => void }) {
  const [editing, setEditing] = useState<NumberRule | null>(null);
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button type="primary" icon={<PlusOutlined />} style={{ marginBottom: 12 }} onClick={() => { setEditing(null); setOpen(true); }}>
        新增規則
      </Button>
      <Table<NumberRule>
        rowKey="id"
        size="small"
        pagination={false}
        dataSource={rules}
        expandable={{
          expandedRowRender: (r) =>
            r.counters.length ? (
              <Space wrap>
                {r.counters.map((c) => (
                  <Tag key={c.key}>
                    {c.key} → 下一號 <b>{c.next}</b>
                  </Tag>
                ))}
              </Space>
            ) : (
              <Typography.Text type="secondary">還沒有發出號碼</Typography.Text>
            ),
        }}
        columns={[
          { title: "名稱", render: (_, r) => <b>{r.name}</b> },
          {
            title: "分段",
            render: (_, r) =>
              r.segments.map((s, i) => (
                <Tag key={i}>{s.type === "text" ? s.value : s.type === "select" ? `${s.label}` : s.type === "seq" ? `流水號 ${s.width} 位` : s.type === "input" ? `${s.label} ${s.length} 碼` : SEGMENT_TYPES[s.type]}</Tag>
              )),
          },
          { title: "範例", width: 140, render: (_, r) => <Typography.Text code>{r.example}</Typography.Text> },
          { title: "適用類型", width: 160, render: (_, r) => (r.doc_types.length ? r.doc_types.map((t) => DOC_TYPES[t]).join("、") : "全部") },
          { title: "已發出", width: 80, dataIndex: "issued" },
          { title: "狀態", width: 80, render: (_, r) => (r.is_active ? <Tag color="green">啟用</Tag> : <Tag>停用</Tag>) },
          {
            title: "",
            width: 80,
            render: (_, r) => (
              <Button type="link" size="small" icon={<EditOutlined />} onClick={() => { setEditing(r); setOpen(true); }}>
                編輯
              </Button>
            ),
          },
        ]}
      />
      <NumberRuleModal
        rule={editing}
        open={open}
        onClose={() => setOpen(false)}
        onSaved={() => {
          setOpen(false);
          onChanged();
        }}
      />
    </>
  );
}

function SettingsTab() {
  const { message } = App.useApp();
  const [form] = Form.useForm<NumberingSettings>();
  const [loaded, setLoaded] = useState(false);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    api<NumberingSettings>("/api/numbering/settings")
      .then((s) => {
        form.setFieldsValue(s);
        setLoaded(true);
      })
      .catch((e) => message.error(e.message));
  }, [form, message]);
  async function save() {
    setBusy(true);
    try {
      form.setFieldsValue(await api<NumberingSettings>("/api/numbering/settings", { method: "PUT", json: form.getFieldsValue() }));
      message.success("已儲存設定");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  if (!loaded) return <Spin />;
  return (
    <Form form={form} layout="vertical" style={{ maxWidth: 560 }}>
      <Form.Item
        name="require_reservation"
        label="新圖面與 3D 必須先申請圖號"
        valuePropName="checked"
        extra="開啟後，工程師上傳圖面或 3D 時只能用自己預約的號碼（同號已使用的其他類型仍可上傳）；管理員與 NAS 舊圖匯入不受限制。關閉時，手動輸入的號碼會自動登記為已使用。"
      >
        <Switch aria-label="必須先申請" />
      </Form.Item>
      <Form.Item name="reserve_days" label="預約期限（天）" extra="預約人在到期前可以自己延長一次同樣天數">
        <InputNumber min={1} max={3650} />
      </Form.Item>
      <Form.Item name="remind_days_before" label="到期前幾天提醒（0＝不提醒）" extra="過期時也會通知預約人與管理員；過期不會自動作廢，號碼仍保留給原預約人，由管理員延長、轉給別人或釋出">
        <InputNumber min={0} max={365} />
      </Form.Item>
      <Button type="primary" onClick={save} loading={busy}>
        儲存
      </Button>
    </Form>
  );
}

function NumbersPage() {
  const user = useCurrentUser();
  const admin = user.role === "admin";
  const search = useSearchParams();
  const router = useRouter();
  const [tab, setTab] = useState(search.get("tab") ?? (canEdit(user) ? "reserve" : "list"));
  const [rules, setRules] = useState<NumberRule[]>([]);
  const [refresh, setRefresh] = useState(0);
  const { message } = App.useApp();

  const loadRules = useCallback(() => {
    api<NumberRule[]>("/api/number-rules").then(setRules).catch((e) => message.error(e.message));
  }, [message]);
  useEffect(loadRules, [loadRules]);

  const items = [
    ...(canEdit(user)
      ? [{ key: "reserve", label: "申請", children: <NumberReserveForm rules={rules.filter((r) => r.is_active)} onReserved={() => { setRefresh((x) => x + 1); loadRules(); }} /> }]
      : []),
    {
      key: "list",
      label: "號碼清單",
      children: (
        <NumberTable rules={rules} refreshKey={refresh} initialMine={search.get("mine") === "1"} initialExpired={search.get("expired") === "1"} />
      ),
    },
    ...(admin
      ? [
          { key: "rules", label: "編碼規則", children: <RulesTab rules={rules} onChanged={loadRules} /> },
          { key: "settings", label: "設定", children: <SettingsTab /> },
        ]
      : []),
  ];

  return (
    <Card title="圖號申請">
      <Tabs
        activeKey={tab}
        onChange={(k) => {
          setTab(k);
          router.replace(`/numbers?tab=${k}`);
        }}
        items={items}
        destroyOnHidden={false}
      />
    </Card>
  );
}

export default function Page() {
  return (
    <Suspense fallback={<Spin />}>
      <NumbersPage />
    </Suspense>
  );
}
