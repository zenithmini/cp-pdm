"use client";

import { DeleteOutlined, PlusOutlined } from "@ant-design/icons";
import { App, Button, Card, Input, InputNumber, Popconfirm, Radio, Space, Table, Typography } from "antd";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api, type AssemblySettings, type TorqueTable } from "@/lib/api";

/** P95：鎖緊扭力表（作業指導書螺絲鎖付自動帶入）；品保確認公司實際值後在這裡修改 */
function TorqueEditor({ value, onChange }: { value: TorqueTable; onChange: (t: TorqueTable) => void }) {
  const [grade, setGrade] = useState("");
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
        預設值依 VDI 2230（摩擦係數 0.12、降伏利用率 90%）的常用表，單位 N·m；請品保依公司實際使用的螺絲與潤滑條件確認。查不到的規格（細牙沒有另列時用粗牙值）需在指導書上自己填。
      </Typography.Text>
      <Space wrap>
        <InputNumber addonBefore="扭力檢查項公差 ±" addonAfter="%" min={1} max={50} value={value.tol} onChange={(v) => onChange({ ...value, tol: v ?? 10 })} />
        <Space.Compact>
          <Input placeholder="新增等級或材質（例：A2-70）" value={grade} onChange={(e) => setGrade(e.target.value)} style={{ width: 220 }} />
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
              <Input size="small" value={r.size} onChange={(e) => onChange({ ...value, rows: value.rows.map((x, j) => (j === i ? { ...x, size: e.target.value.toUpperCase() } : x)) })} />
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
        {torque && <TorqueEditor value={torque} onChange={setTorque} />}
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
