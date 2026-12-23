"use client";

import { DeleteOutlined, PlusOutlined } from "@ant-design/icons";
import { AutoComplete, Button, Checkbox, Input, InputNumber, Select, Space, Table, Typography } from "antd";
import type { TorqueTable, WiBomItem, WiBomLine, WiFastener, WiStep } from "@/lib/api";

/** 規格正規化：「m8x1.0」「M8X1」「M8×1」都是「M8×1」（和後端 norm_size 相同） */
export function normSize(size: string): string {
  const s = size.trim().toUpperCase().replace(/\s+/g, "").replace(/[X*]/g, "×");
  const [a, b] = s.split("×", 2);
  if (b === undefined) return s;
  const n = Number(b);
  return `${a}×${Number.isFinite(n) && b !== "" ? String(n) : b}`;
}

export function lookupTorque(t: TorqueTable | null, size: string, grade: string): number | null {
  if (!t) return null;
  const s = normSize(size);
  for (const key of [s, s.split("×")[0]]) {
    const r = t.rows.find((x) => normSize(x.size) === key);
    if (r && r.values[grade] != null) return r.values[grade];
  }
  return null;
}

/** 本步零件（從 BOM 勾選並填數量）與螺絲鎖付（規格＋等級自動帶入扭力） */
export default function StepParts({
  step,
  bom,
  torque,
  onChange,
}: {
  step: WiStep;
  bom: WiBomLine[];
  torque: TorqueTable | null;
  onChange: (patch: Partial<WiStep>) => void;
}) {
  const items = step.bom_items;
  const setItem = (i: number, patch: Partial<WiBomItem>) => onChange({ bom_items: items.map((x, j) => (j === i ? { ...x, ...patch } : x)) });
  const fs = step.fasteners;
  const setF = (i: number, patch: Partial<WiFastener>) =>
    onChange({
      fasteners: fs.map((x, j) => {
        if (j !== i) return x;
        const n = { ...x, ...patch };
        // 規格或等級改了就重新查表（自己填過的扭力不覆蓋，除非查得到新值）
        if ("size" in patch || "grade" in patch) n.torque = lookupTorque(torque, n.size, n.grade) ?? (patch.torque ?? x.torque);
        return n;
      }),
    });
  const used = new Set(items.map((x) => x.line_id));
  return (
    <div style={{ display: "flex", gap: 16, flexWrap: "wrap", marginTop: 8 }} data-testid="wi-step-parts">
      <div style={{ flex: 1, minWidth: 320 }}>
        <Typography.Text strong style={{ fontSize: 12 }}>
          本步零件
        </Typography.Text>
        {items.map((x, i) => (
          <Space key={`${x.line_id}-${i}`} style={{ display: "flex", marginTop: 4 }}>
            <Typography.Text style={{ width: 260 }} ellipsis>
              {x.find_no ? `${x.find_no}　` : ""}
              {x.number} {x.name}
            </Typography.Text>
            <InputNumber size="small" min={0.001} style={{ width: 80 }} value={x.qty} onChange={(v) => setItem(i, { qty: v ?? 1 })} addonAfter={x.unit} />
            <Button size="small" type="text" danger icon={<DeleteOutlined />} onClick={() => onChange({ bom_items: items.filter((_, j) => j !== i) })} aria-label="移除零件" />
          </Space>
        ))}
        <Select
          size="small"
          style={{ width: 340, marginTop: 4 }}
          placeholder={bom.length ? "從 BOM 加零件" : "這份文件沒有 BOM（可用下方文字欄）"}
          disabled={!bom.length}
          value={null}
          showSearch
          optionFilterProp="label"
          data-testid="wi-bom-pick"
          onChange={(id) => {
            const l = bom.find((b) => b.line_id === id);
            if (l)
              onChange({
                bom_items: [
                  ...items,
                  { line_id: l.line_id, find_no: l.find_no, number: l.number, name: l.name, qty: Math.max(l.qty - l.used, 0) || l.qty, unit: l.unit, document_id: l.document_id },
                ],
              });
          }}
          options={bom.map((l) => ({
            value: l.line_id,
            label: `${l.find_no ? l.find_no + " " : ""}${l.number} ${l.name} × ${l.qty}`,
            disabled: used.has(l.line_id),
          }))}
        />
        <Input size="small" style={{ marginTop: 4 }} placeholder="其他零件（文字，例：密封膠、墊片）" value={step.parts} onChange={(e) => onChange({ parts: e.target.value })} />
      </div>
      <div style={{ flex: 1, minWidth: 420 }}>
        <Space>
          <Typography.Text strong style={{ fontSize: 12 }}>
            螺絲鎖付
          </Typography.Text>
          <Checkbox checked={!!step.torque_checks} onChange={(e) => onChange({ torque_checks: e.target.checked })} data-testid="wi-torque-checks">
            儲存時產生扭力檢查項
          </Checkbox>
        </Space>
        {fs.length > 0 && (
          <Table<WiFastener>
            size="small"
            pagination={false}
            rowKey={(_, i) => String(i)}
            dataSource={fs}
            columns={[
              {
                title: "規格",
                width: 100,
                render: (_, f, i) => (
                  <AutoComplete
                    size="small"
                    style={{ width: 90 }}
                    value={f.size}
                    options={(torque?.rows ?? []).map((r) => ({ value: r.size }))}
                    filterOption={(inp, o) => String(o?.value).startsWith(inp.toUpperCase())}
                    onChange={(v) => setF(i, { size: v.toUpperCase() })}
                    data-testid="wi-f-size"
                  />
                ),
              },
              {
                title: "等級",
                width: 96,
                render: (_, f, i) => (
                  <Select size="small" style={{ width: 88 }} value={f.grade || undefined} onChange={(v) => setF(i, { grade: v })}
                    options={(torque?.grades ?? []).map((g) => ({ value: g, label: g }))} data-testid="wi-f-grade" />
                ),
              },
              { title: "數量", width: 70, render: (_, f, i) => <InputNumber size="small" min={1} max={999} style={{ width: 60 }} value={f.qty} onChange={(v) => setF(i, { qty: v ?? 1 })} /> },
              {
                title: "扭力 N·m",
                width: 96,
                render: (_, f, i) => (
                  <InputNumber size="small" min={0} style={{ width: 86 }} value={f.torque} status={f.torque == null && f.size ? "warning" : undefined}
                    onChange={(v) => setF(i, { torque: v ?? null })} data-testid="wi-f-torque" />
                ),
              },
              { title: "備註", render: (_, f, i) => <Input size="small" placeholder="塗螺絲膠、對角分兩次…" value={f.note} onChange={(e) => setF(i, { note: e.target.value })} /> },
              {
                title: "",
                width: 36,
                render: (_, _f, i) => (
                  <Button size="small" type="text" danger icon={<DeleteOutlined />} onClick={() => onChange({ fasteners: fs.filter((_, j) => j !== i) })} aria-label="刪除螺絲" />
                ),
              },
            ]}
          />
        )}
        <Button
          size="small"
          type="dashed"
          icon={<PlusOutlined />}
          style={{ marginTop: 4 }}
          data-testid="wi-add-fastener"
          onClick={() => onChange({ fasteners: [...fs, { size: "", grade: torque?.grades[0] ?? "", qty: 1, torque: null, note: "" }] })}
        >
          加螺絲
        </Button>
      </div>
    </div>
  );
}
