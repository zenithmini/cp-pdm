"use client";

import { DeleteOutlined, PlusOutlined } from "@ant-design/icons";
import { App, Button, Card, Input, InputNumber, Popconfirm, Radio, Space, Table, Typography } from "antd";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api, type AssemblySettings, type TorqueTable } from "@/lib/api";

/** P95：鎖緊扭力表（作業指導書螺絲鎖付自動帶入）；品保確認公司實際值後在這裡修改 */
function TorqueEditor({ value, onChange }: { value: TorqueTable; onChange: (t: TorqueTable) => void }) {
  const { message } = App.useApp();
  const [grade, setGrade] = useState("");
  const [k, setK] = useState(value.basis?.k ?? 0.17);
  const [ratio, setRatio] = useState(value.basis?.ratio ?? 0.7);
  async function recompute() {
    try {
      const t = await api<TorqueTable>(`/api/assembly/torque/compute?k=${k}&ratio=${ratio}`);
      onChange({ ...t, tol: value.tol });
      message.info("已重新計算，按「儲存」後生效");
    } catch (e) {
      message.error((e as Error).message);
    }
  }
  const setVal = (i: number, g: string, v: number | null) =>
    onChange({
      ...value,
      rows: value.rows.map((r, j) => {
        if (j !== i) return r;
        const values = { ...r.values };
        if (v == null) delete values[g];
        else values[g] = v;
        return { ...r, values };
      }),
    });
  return (
    <Space direction="vertical" style={{ width: "100%" }} data-testid="torque-table">
      <Typography.Text type="secondary">
        預設值依 JIS B 1083 計算：T＝K·d·F<sub>f</sub>，標準鎖緊力 F<sub>f</sub>＝0.7·σy·As（強度等級 ISO 898-1／JIS B 1051，不鏽鋼 ISO 3506／JIS B 1054 只到 M24），單位 N·m。
        含粗牙 M3～M30 與常用細牙（JIS B 0205）；沒列的細牙用粗牙值，查不到的需在指導書上自己填。請品保依公司實際使用的螺絲與潤滑條件確認，不鏽鋼要注意防咬死的潤滑條件。
      </Typography.Text>
      <Space wrap>
        <InputNumber addonBefore="扭力係數 K" min={0.08} max={0.4} step={0.01} value={k} onChange={(v) => setK(v ?? 0.17)} data-testid="torque-k" />
        <InputNumber addonBefore="鎖緊力比例" min={0.3} max={0.9} step={0.05} value={ratio} onChange={(v) => setRatio(v ?? 0.7)} />
        <Popconfirm title={`用 K＝${k}、鎖緊力比例 ${ratio} 重新計算整張表？（手動改過的數值會被取代，儲存後才生效）`} onConfirm={recompute}>
          <Button data-testid="torque-recompute">依 JIS B 1083 重新計算</Button>
        </Popconfirm>
        <Typography.Text type="secondary">黑皮或鍍鋅塗油約 0.17，無潤滑約 0.2</Typography.Text>
      </Space>
      <Space wrap>
        <InputNumber addonBefore="扭力檢查項公差 ±" addonAfter="%" min={1} max={50} value={value.tol} onChange={(v) => onChange({ ...value, tol: v ?? 10 })} />
        <Space.Compact>
          <Input placeholder="新增等級或材質（例：A2-50）" value={grade} onChange={(e) => setGrade(e.target.value)} style={{ width: 220 }} />
          <Button
            icon={<PlusOutlined />}
            disabled={!grade.trim() || value.grades.includes(grade.trim())}
            onClick={() => {
              onChange({ ...value, grades: [...value.grades, grade.trim()] });
              setGrade("");
            }}
          >
            加等級
          </Button>
        </Space.Compact>
      </Space>
      <Table
        size="small"
        pagination={false}
        rowKey={(_, i) => String(i)}
        dataSource={value.rows}
        scroll={{ y: 360 }}
        columns={[
          {
            title: "規格",
            width: 110,
            render: (_, r, i) => (
              <Input size="small" value={r.size} onChange={(e) => onChange({ ...value, rows: value.rows.map((x, j) => (j === i ? { ...x, size: e.target.value.toUpperCase().replace(/X/g, "×") } : x)) })} />
            ),
          },
          ...value.grades.map((g) => ({
            title: (
              <Space size={2}>
                {g}
                <Button size="small" type="text" danger icon={<DeleteOutlined />} aria-label={`刪除等級 ${g}`}
                  onClick={() => onChange({ ...value, grades: value.grades.filter((x) => x !== g) })} />
              </Space>
            ),
            render: (_: unknown, r: TorqueTable["rows"][number], i: number) => (
              <InputNumber size="small" min={0} style={{ width: 90 }} value={r.values[g] ?? null} onChange={(v) => setVal(i, g, v)} />
            ),
          })),
          {
            title: "",
            width: 40,
            render: (_, _r, i) => (
              <Button size="small" type="text" danger icon={<DeleteOutlined />} aria-label="刪除規格" onClick={() => onChange({ ...value, rows: value.rows.filter((_, j) => j !== i) })} />
            ),
          },
        ]}
      />
      <Button size="small" type="dashed" icon={<PlusOutlined />} onClick={() => onChange({ ...value, rows: [...value.rows, { size: "", values: {} }] })}>
        加規格
      </Button>
    </Space>
  );
}

/** 系統頁：組裝紀錄出貨檢查設定（P75）。 */
export default function AssemblySettingsCard() {
  const { message } = App.useApp();
  const [cfg, setCfgState] = useState<AssemblySettings | null>(null);
  const [torque, setTorque] = useState<TorqueTable | null>(null);
  const [saving, setSaving] = useState(false);
  /** 伺服器回來的設定：扭力表一起更新；只改出貨檢查時不動扭力表的編輯內容 */
  const loaded = (c: AssemblySettings) => {
    setCfgState(c);
    setTorque(c.torque ?? null);
  };
  const setCfg = setCfgState;

  useEffect(() => {
    api<AssemblySettings>("/api/assembly/settings")
      .then(loaded)
      .catch((e) => message.error(e.message));
  }, [message]);

  async function save() {
    if (!cfg) return;
    setSaving(true);
    try {
      loaded(await api<AssemblySettings>("/api/assembly/settings", { method: "PUT", json: { ...cfg, torque: torque ?? undefined } }));
      message.success("已儲存組裝紀錄設定");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <Card title="組裝紀錄出貨檢查與扭力表" data-testid="assembly-settings" extra={<Link href="/assembly">作業指導書／組裝紀錄</Link>}>
      <Space direction="vertical" size={12}>
        <Typography.Text type="secondary">
          機台改成「已出貨」時，檢查 BOM 裡有發行作業指導書的文件是否都已完成組裝紀錄（特採放行也算完成）。
        </Typography.Text>
        <Radio.Group
          value={cfg?.ship_check}
          disabled={!cfg}
          onChange={(e) => cfg && setCfg({ ...cfg, ship_check: e.target.value })}
          options={[
            { value: "off", label: "關閉" },
            { value: "warn", label: "提醒（可出貨，顯示缺少的紀錄）" },
            { value: "block", label: "擋下（未完成不能改成已出貨）" },
          ]}
        />
        <Typography.Title level={5} style={{ margin: "8px 0 0" }}>
          鎖緊扭力表
        </Typography.Title>
        {torque && <TorqueEditor key={`${torque.basis?.k}-${torque.basis?.ratio}`} value={torque} onChange={setTorque} />}
        <Space>
          <Button type="primary" loading={saving} disabled={!cfg} onClick={save} data-testid="assembly-settings-save">
            儲存
          </Button>
          <Popconfirm
            title="扭力表還原成系統預設值？"
            onConfirm={async () => {
              try {
                loaded(await api<AssemblySettings>("/api/assembly/settings", { method: "PUT", json: { ship_check: cfg?.ship_check ?? "warn", torque: "default" } }));
                message.success("已還原預設扭力表");
              } catch (e) {
                message.error((e as Error).message);
              }
            }}
          >
            <Button disabled={!cfg}>扭力表還原預設</Button>
          </Popconfirm>
        </Space>
      </Space>
    </Card>
  );
}
