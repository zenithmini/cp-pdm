"use client";

import { ArrowDownOutlined, ArrowUpOutlined, CopyOutlined, DeleteOutlined, PlusOutlined, ToolOutlined } from "@ant-design/icons";
import { Button, Input, InputNumber, Space, Table, Tooltip, Typography } from "antd";
import { ApTag, FmeaActionTag } from "@/components/FmeaTags";
import { fmeaAP, type FmeaRow, type FmeaSettings } from "@/lib/api";

export type FmeaDraft = FmeaRow & { key: string };

let seq = 0;
export const newKey = () => `n${++seq}`;
export const toDrafts = (rows: FmeaRow[]): FmeaDraft[] => rows.map((r) => ({ ...r, key: r.id ? `r${r.id}` : newKey() }));
export const blankRow = (): FmeaDraft => ({
  key: newKey(),
  item: "",
  failure_mode: "",
  effect: "",
  severity: null,
  cause: "",
  prevention: "",
  occurrence: null,
  detection_ctrl: "",
  detection: null,
  action: "",
  owner: null,
  due_date: null,
  action_status: "",
  document: null,
});
export const fromDrafts = (rows: FmeaDraft[]) =>
  rows.map((r) => ({
    id: r.id ?? null,
    item: r.item,
    failure_mode: r.failure_mode,
    effect: r.effect,
    severity: r.severity,
    cause: r.cause,
    prevention: r.prevention,
    occurrence: r.occurrence,
    detection_ctrl: r.detection_ctrl,
    detection: r.detection,
    action: r.action,
    owner_id: r.owner?.id ?? null,
    due_date: r.due_date,
    action_status: r.action_status,
    document_id: r.document?.id ?? null,
  }));

const AREA = { minRows: 1, maxRows: 5 };

function ScoreInput({
  value,
  onChange,
  criteria,
  label,
  testid,
}: {
  value: number | null;
  onChange: (v: number | null) => void;
  criteria?: string[];
  label: string;
  testid: string;
}) {
  return (
    <Tooltip
      placement="top"
      title={
        criteria ? (
          <div style={{ maxWidth: 320 }}>
            <strong>{label}</strong>
            {value ? <div>目前 {value}：{criteria[value - 1]}</div> : null}
            <ol reversed style={{ margin: "4px 0 0", paddingLeft: 22, fontSize: 12 }}>
              {[...criteria].reverse().map((c, i) => (
                <li key={i}>{c}</li>
              ))}
            </ol>
          </div>
        ) : (
          label
        )
      }
    >
      <InputNumber size="small" min={1} max={10} precision={0} value={value} onChange={(v) => onChange(v ?? null)} style={{ width: 52 }} data-testid={testid} />
    </Tooltip>
  );
}

/** DFMEA 表格：編輯中可直接改各欄；對策在 Drawer 裡更新。 */
export default function FmeaEditor({
  rows,
  editable,
  settings,
  onChange,
  onAction,
}: {
  rows: FmeaDraft[];
  editable: boolean;
  settings: FmeaSettings | null;
  onChange: (rows: FmeaDraft[]) => void;
  onAction: (r: FmeaDraft) => void;
}) {
  const set = (i: number, patch: Partial<FmeaDraft>) => onChange(rows.map((r, j) => (j === i ? { ...r, ...patch } : r)));
  const move = (i: number, d: number) => {
    const next = [...rows];
    [next[i], next[i + d]] = [next[i + d], next[i]];
    onChange(next);
  };
  const text = (k: "item" | "failure_mode" | "effect" | "cause" | "prevention" | "detection_ctrl", placeholder: string) => ({
    render: (_: unknown, r: FmeaDraft, i: number) =>
      editable ? (
        <Input.TextArea size="small" autoSize={AREA} value={r[k]} placeholder={placeholder} onChange={(e) => set(i, { [k]: e.target.value })} data-testid={`fmea-${k}-${i}`} />
      ) : (
        <span style={{ whiteSpace: "pre-wrap" }}>{r[k]}</span>
      ),
  });
  const score = (k: "severity" | "occurrence" | "detection", c: "S" | "O" | "D", label: string) => ({
    width: 64,
    align: "center" as const,
    render: (_: unknown, r: FmeaDraft, i: number) =>
      editable ? (
        <ScoreInput value={r[k]} onChange={(v) => set(i, { [k]: v })} criteria={settings?.criteria[c]} label={label} testid={`fmea-${c}-${i}`} />
      ) : (
        <Tooltip title={r[k] && settings ? settings.criteria[c][r[k]! - 1] : undefined}>{r[k] ?? "—"}</Tooltip>
      ),
  });

  return (
    <>
      <Table<FmeaDraft>
        rowKey="key"
        size="small"
        bordered
        pagination={false}
        dataSource={rows}
        tableLayout="fixed"
        scroll={{ x: 1760 }}
        data-testid="fmea-table"
        locale={{ emptyText: "還沒有失效模式" }}
        onRow={(r) => {
          const ap = fmeaAP(r.severity, r.occurrence, r.detection);
          return { style: ap === "H" && !(r.has_action ?? false) && !r.action ? { background: "#fffafa" } : undefined };
        }}
        columns={[
          { title: "項目／功能", width: 170, fixed: "left", ...text("item", "例：傳動軸：傳遞扭矩") },
          { title: "失效模式", width: 160, ...text("failure_mode", "例：疲勞斷裂") },
          { title: "失效影響", width: 150, ...text("effect", "例：輸送機停機") },
          { title: "S", ...score("severity", "S", "嚴重度 S") },
          { title: "失效原因", width: 160, ...text("cause", "例：鍵槽應力集中") },
          { title: "現行預防管制", width: 150, ...text("prevention", "例：依 JIS 鍵槽尺寸") },
          { title: "O", ...score("occurrence", "O", "發生度 O") },
          { title: "現行偵測管制", width: 150, ...text("detection_ctrl", "例：試作耐久測試") },
          { title: "D", ...score("detection", "D", "偵測度 D") },
          {
            title: "AP",
            width: 70,
            align: "center",
            render: (_, r, i) => <ApTag ap={fmeaAP(r.severity, r.occurrence, r.detection)} testid={`fmea-ap-${i}`} />,
          },
          {
            title: "RPN",
            width: 60,
            align: "right",
            render: (_, r) => (r.severity && r.occurrence && r.detection ? r.severity * r.occurrence * r.detection : "—"),
          },
          {
            title: "建議對策",
            width: 220,
            render: (_, r, i) => (
              <Space direction="vertical" size={2} style={{ width: "100%" }}>
                {r.action ? <span style={{ whiteSpace: "pre-wrap" }}>{r.action}</span> : <Typography.Text type="secondary">未填</Typography.Text>}
                {r.new_ap && (
                  <span style={{ fontSize: 12 }}>
                    對策後 <ApTag ap={r.new_ap} />
                  </span>
                )}
                <Button size="small" icon={<ToolOutlined />} disabled={!r.id || r.can_act === false} onClick={() => onAction(r)} data-testid={`fmea-action-${i}`}>
                  對策
                </Button>
              </Space>
            ),
          },
          {
            title: "負責人／期限",
            width: 170,
            render: (_, r) =>
              r.action_status ? (
                <Space direction="vertical" size={2}>
                  <FmeaActionTag status={r.action_status} overdue={r.overdue_days} />
                  <span style={{ fontSize: 12 }}>
                    {r.owner?.display_name ?? "—"} {r.due_date ?? ""}
                  </span>
                </Space>
              ) : null,
          },
          ...(editable
            ? [
                {
                  title: "",
                  width: 120,
                  render: (_: unknown, r: FmeaDraft, i: number) => (
                    <Space size={2} wrap>
                      <Button size="small" type="text" icon={<ArrowUpOutlined />} disabled={i === 0} onClick={() => move(i, -1)} aria-label="上移" />
                      <Button size="small" type="text" icon={<ArrowDownOutlined />} disabled={i === rows.length - 1} onClick={() => move(i, 1)} aria-label="下移" />
                      <Button
                        size="small"
                        type="text"
                        icon={<CopyOutlined />}
                        onClick={() => {
                          const c: FmeaDraft = { ...r, id: undefined, key: newKey(), action_status: "", owner: null, due_date: null, new_ap: "" };
                          onChange([...rows.slice(0, i + 1), c, ...rows.slice(i + 1)]);
                        }}
                        aria-label="複製列"
                      />
                      <Button size="small" type="text" danger icon={<DeleteOutlined />} onClick={() => onChange(rows.filter((_, j) => j !== i))} aria-label="刪除列" />
                    </Space>
                  ),
                },
              ]
            : []),
        ]}
      />
      {editable && (
        <Button type="dashed" block icon={<PlusOutlined />} style={{ marginTop: 8 }} onClick={() => onChange([...rows, blankRow()])} data-testid="fmea-add-row">
          新增失效模式
        </Button>
      )}
    </>
  );
}
