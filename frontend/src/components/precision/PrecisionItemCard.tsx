"use client";

// P97：精度檢驗單的單一項目：依種類輸入（ISO 230-2 格子、多點讀值、溫升、剛性、單一值）、
// Excel 貼上、檔案匯入、覆寫容許值、選填項目標不適用。網頁與現場平板共用（tablet 放大字與按鈕）。

import { CheckCircleFilled, CloseCircleFilled, EditOutlined, UploadOutlined } from "@ant-design/icons";
import { App, Button, Input, InputNumber, Modal, Select, Space, Switch, Table, Tag, Typography, Upload } from "antd";
import { useEffect, useState } from "react";
import Iso230Chart from "@/components/precision/Iso230Chart";
import CompWizard from "@/components/indexcomp/CompWizard";
import { api, apiForm, type PrecisionIsoGrid, type PrecisionIsoResults, type PrecisionTest, type PrecisionTestItem } from "@/lib/api";

type Props = { test: PrecisionTest; item: PrecisionTestItem; editable: boolean; tablet?: boolean; canComp?: boolean; onChange: (t: PrecisionTest) => void };

export function JudgeBadge({ item, tablet }: { item: PrecisionTestItem; tablet?: boolean }) {
  const fs = tablet ? 18 : undefined;
  if (item.na) return <Tag style={{ fontSize: fs }}>不適用</Tag>;
  if (item.judge === "pass")
    return (
      <Tag color="green" icon={<CheckCircleFilled />} style={{ fontSize: fs }} data-testid="pt-judge">
        OK
      </Tag>
    );
  if (item.judge === "fail")
    return (
      <Tag color="red" icon={<CloseCircleFilled />} style={{ fontSize: fs }} data-testid="pt-judge">
        NG
      </Tag>
    );
  return <Tag style={{ fontSize: fs }}>未判定</Tag>;
}

function IsoGrid({ grid, editable, tablet, onSave }: { grid: PrecisionIsoGrid; editable: boolean; tablet?: boolean; onSave: (g: PrecisionIsoGrid) => Promise<void> }) {
  const [g, setG] = useState(grid);
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    setG(grid);
    setDirty(false);
  }, [grid]);
  const runs = g.up[0]?.length ?? 0;
  const set = (k: "up" | "down", ti: number, ri: number, v: number | null) => {
    setG((o) => ({ ...o, [k]: o[k].map((row, i) => (i === ti ? row.map((c, j) => (j === ri ? v : c)) : row)) }));
    setDirty(true);
  };
  const cell = (k: "up" | "down", ti: number, ri: number) => (
    <InputNumber
      size={tablet ? "large" : "small"}
      value={g[k][ti][ri]}
      disabled={!editable}
      onChange={(v) => set(k, ti, ri, v === null || v === undefined ? null : Number(v))}
      style={{ width: tablet ? 90 : 70 }}
      data-testid={`pt-cell-${k}-${ti}-${ri}`}
    />
  );
  return (
    <div style={{ overflowX: "auto" }}>
      <table style={{ borderCollapse: "collapse", fontSize: tablet ? 17 : 13 }} data-testid="pt-iso-grid">
        <thead>
          <tr>
            <th style={{ padding: 4, textAlign: "left" }}>目標</th>
            {Array.from({ length: runs }, (_, j) => (
              <th key={`u${j}`} style={{ padding: 4 }}>
                正 {j + 1}
              </th>
            ))}
            {Array.from({ length: runs }, (_, j) => (
              <th key={`d${j}`} style={{ padding: 4 }}>
                反 {j + 1}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {g.targets.map((t, ti) => (
            <tr key={t}>
              <td style={{ padding: 4, fontWeight: 600 }}>{t}°</td>
              {Array.from({ length: runs }, (_, j) => (
                <td key={`u${j}`} style={{ padding: 2 }}>
                  {cell("up", ti, j)}
                </td>
              ))}
              {Array.from({ length: runs }, (_, j) => (
                <td key={`d${j}`} style={{ padding: 2 }}>
                  {cell("down", ti, j)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      {editable && (
        <Button
          type={dirty ? "primary" : "default"}
          disabled={!dirty}
          loading={busy}
          size={tablet ? "large" : "middle"}
          style={{ marginTop: 8 }}
          data-testid="pt-grid-save"
          onClick={async () => {
            setBusy(true);
            try {
              await onSave(g);
              setDirty(false);
            } finally {
              setBusy(false);
            }
          }}
        >
          儲存格子
        </Button>
      )}
    </div>
  );
}

const PASTE_HINT: Record<string, string> = {
  iso230: "從 Excel 複製：寬表（目標, 正1, 反1, 正2, 反2…）或長表（目標, 次數, 方向, 偏差）",
  readings: "從 Excel 複製一欄或一列讀值",
  temp: "每列：時間（分）, 感測器 1, 感測器 2…",
  stiffness: "每列：扭矩（N·m）, 角位移",
};

export default function PrecisionItemCard({ test, item, editable, tablet, canComp, onChange }: Props) {
  const { message } = App.useApp();
  const [paste, setPaste] = useState("");
  const [showPaste, setShowPaste] = useState(false);
  const [unit, setUnit] = useState<string>(item.params.unit ?? "arcsec");
  const [specOpen, setSpecOpen] = useState(false);
  const [compOpen, setCompOpen] = useState(false);
  const [spec, setSpec] = useState<Record<string, number | null>>({});
  const [reason, setReason] = useState("");
  const [value, setValue] = useState<number | null>(item.data.value ?? null);
  const [ambient, setAmbient] = useState<number | null>(item.data.ambient ?? null);
  useEffect(() => setValue(item.data.value ?? null), [item.data.value]);
  const fs = tablet ? 18 : 14;
  const url = `/api/precision-tests/${test.id}/items/${item.id}`;

  async function save(body: Record<string, unknown>) {
    try {
      const t = await api<PrecisionTest>(url, { method: "PUT", json: body });
      onChange(t);
      return true;
    } catch (e) {
      message.error((e as Error).message);
      return false;
    }
  }

  const r = item.results;
  const iso = item.kind === "iso230" && r && r.a !== undefined ? (r as PrecisionIsoResults) : null;
  const specKeys = item.kind === "iso230" ? (["spec_a", "spec_r", "spec_b"] as const) : (["spec_min", "spec_max"] as const);
  const specLabel: Record<string, string> = { spec_a: "A ≤", spec_r: "R ≤", spec_b: "B ≤", spec_min: "下限", spec_max: "上限" };

  return (
    <div
      data-testid="pt-item"
      data-name={item.name}
      style={{ padding: tablet ? 16 : 12, borderTop: "1px solid #f0f0f0", background: item.judge === "fail" && !item.na ? "#fff7f7" : undefined }}
    >
      <div style={{ display: "flex", gap: 8, alignItems: "baseline", flexWrap: "wrap" }}>
        <span style={{ fontSize: tablet ? 21 : 15, fontWeight: 600 }}>
          {item.seq}. {item.name}
        </span>
        {!item.required && <Tag>選填</Tag>}
        <JudgeBadge item={item} tablet={tablet} />
        <span style={{ fontSize: fs, color: "#595959" }}>
          容許值 {item.spec_text}
          {item.overridden && (
            <Tag color={item.loosened.length ? "orange" : "blue"} style={{ marginLeft: 6 }} data-testid="pt-overridden">
              {item.loosened.length ? "已放寬" : "已覆寫"}：{item.override_reason}
            </Tag>
          )}
        </span>
        {item.measured_text && (
          <span style={{ fontSize: fs, fontWeight: 600 }} data-testid="pt-measured">
            實測 {item.measured_text}
          </span>
        )}
        <span style={{ flex: 1 }} />
        {editable && !tablet && (
          <Button
            size="small"
            icon={<EditOutlined />}
            data-testid="pt-spec-edit"
            onClick={() => {
              setSpec(Object.fromEntries(specKeys.map((k) => [k, item[k]])));
              setReason(item.override_reason);
              setSpecOpen(true);
            }}
          >
            覆寫容許值
          </Button>
        )}
        {editable && !item.required && (
          <Space>
            <span style={{ fontSize: fs }}>不適用</span>
            <Switch checked={item.na} onChange={(v) => save({ na: v })} data-testid="pt-na" />
          </Space>
        )}
      </div>
      <div style={{ fontSize: tablet ? 16 : 12, color: "#8c8c8c", margin: "2px 0 6px" }}>
        {item.standard && `${item.standard}・`}
        {item.method}
      </div>

      {!item.na && (
        <>
          {item.kind === "iso230" && item.data.grid && (
            <IsoGrid grid={item.data.grid} editable={editable} tablet={tablet} onSave={async (g) => void (await save({ data: { grid: g, source: "tablet" } }))} />
          )}
          {item.kind === "value" && (
            <Space>
              <InputNumber
                size={tablet ? "large" : "middle"}
                value={value}
                disabled={!editable}
                onChange={(v) => setValue(v === null || v === undefined ? null : Number(v))}
                addonAfter={item.unit}
                style={{ width: tablet ? 240 : 180 }}
                data-testid="pt-value"
              />
              {editable && (
                <Button size={tablet ? "large" : "middle"} type="primary" disabled={value === (item.data.value ?? null)} onClick={() => save({ data: { value } })} data-testid="pt-value-save">
                  儲存
                </Button>
              )}
            </Space>
          )}
          {item.kind === "readings" && (
            <div style={{ fontSize: fs }}>
              讀值（{item.data.values?.length ?? 0}
              {item.params.points ? ` / ${item.params.points}` : ""} 點）：{(item.data.values ?? []).join("、") || "—"}
              {r?.short ? <Tag color="orange" style={{ marginLeft: 6 }}>還差 {r.short} 點</Tag> : null}
            </div>
          )}
          {item.kind === "temp" && (
            <div style={{ fontSize: fs }}>
              <Space wrap>
                <span>環境溫度</span>
                <InputNumber size={tablet ? "large" : "small"} value={ambient} disabled={!editable} onChange={(v) => setAmbient(v === null || v === undefined ? null : Number(v))} addonAfter="°C" />
                {editable && (
                  <Button size={tablet ? "large" : "small"} disabled={ambient === (item.data.ambient ?? null)} onClick={() => save({ data: { rows: item.data.rows ?? [], ambient } })}>
                    儲存
                  </Button>
                )}
                <span>已記錄 {item.data.rows?.length ?? 0} 筆</span>
              </Space>
              {r?.sensors && (
                <Table
                  size="small"
                  style={{ marginTop: 6, maxWidth: 560 }}
                  pagination={false}
                  rowKey="name"
                  dataSource={r.sensors}
                  columns={[
                    { title: "感測器", dataIndex: "name" },
                    { title: "溫升", dataIndex: "rise", render: (v: number) => `${v} °C` },
                    { title: "最高", dataIndex: "max", render: (v: number) => `${v} °C` },
                    { title: `最後 ${item.params.window ?? 30} 分鐘變化`, dataIndex: "drift", render: (v: number | null, s) => (v === null ? "時間不足" : <span style={{ color: s.stable ? undefined : "#cf1322" }}>{v} °C</span>) },
                  ]}
                />
              )}
            </div>
          )}
          {item.kind === "stiffness" && (
            <div style={{ fontSize: fs }}>
              {(item.data.pairs ?? []).map((p) => `${p[0]} N·m → ${p[1]} ${item.params.disp_unit ?? "arcmin"}`).join("；") || "—"}
              {r?.r2 !== undefined && <Typography.Text type="secondary">（R² {r.r2}）</Typography.Text>}
              {r?.error && <Tag color="orange">{r.error}</Tag>}
            </div>
          )}

          {editable && item.kind !== "value" && (
            <Space wrap style={{ marginTop: 8 }}>
              <Button size={tablet ? "large" : "small"} onClick={() => setShowPaste((v) => !v)} data-testid="pt-paste-toggle">
                從 Excel 貼上
              </Button>
              {item.kind === "iso230" && !tablet && (
                <>
                  <Select size="small" value={unit} onChange={setUnit} style={{ width: 100 }} options={[{ value: "arcsec", label: "角秒" }, { value: "deg", label: "度" }, { value: "mdeg", label: "毫度" }]} />
                  <Upload
                    accept=".csv,.txt,.tsv"
                    showUploadList={false}
                    beforeUpload={(f) => {
                      const fd = new FormData();
                      fd.append("file", f);
                      apiForm<PrecisionTest>(`${url}/import?unit=${unit}`, fd)
                        .then((t) => {
                          onChange(t);
                          message.success("已匯入");
                        })
                        .catch((e) => message.error((e as Error).message));
                      return false;
                    }}
                  >
                    <Button size="small" icon={<UploadOutlined />} data-testid="pt-import">
                      匯入雷射干涉儀檔案
                    </Button>
                  </Upload>
                </>
              )}
            </Space>
          )}
          {showPaste && editable && (
            <div style={{ marginTop: 8 }}>
              <Input.TextArea rows={tablet ? 6 : 4} value={paste} onChange={(e) => setPaste(e.target.value)} placeholder={PASTE_HINT[item.kind]} data-testid="pt-paste" style={{ fontSize: fs }} />
              <Button
                type="primary"
                size={tablet ? "large" : "small"}
                style={{ marginTop: 6 }}
                disabled={!paste.trim()}
                data-testid="pt-paste-apply"
                onClick={async () => {
                  const body = item.kind === "iso230" ? { text: paste, unit, source: "paste" } : item.kind === "temp" ? { text: paste, ambient } : { text: paste };
                  if (await save({ data: body })) {
                    setPaste("");
                    setShowPaste(false);
                  }
                }}
              >
                套用（取代目前資料）
              </Button>
            </div>
          )}
          {item.kind === "iso230" && r && r.a === undefined && r.total ? (
            <div style={{ fontSize: fs, color: "#8c8c8c", marginTop: 4 }}>
              已填 {r.filled}/{r.total} 格，填滿後自動計算 A、R、B
            </div>
          ) : null}
          {iso && (
            <div style={{ marginTop: 8 }}>
              <Space size="large" wrap style={{ fontSize: fs }} data-testid="pt-iso-results">
                {(["a", "r", "b"] as const).map((k) => (
                  <span key={k} style={{ color: iso.checks[k] === "fail" ? "#cf1322" : undefined }}>
                    {k.toUpperCase()} = <b>{iso[k]}</b>
                    {item.unit}
                    {k !== "b" && `（↑${iso[`${k}_up` as "a_up"]}／↓${iso[`${k}_down` as "a_down"]}）`}
                  </span>
                ))}
                <span>E = {iso.e}</span>
                <span>M = {iso.m}</span>
              </Space>
              {!tablet && <Iso230Chart r={iso} specA={item.spec_a} unit={item.unit || "″"} />}
              {!tablet && canComp && (
                <Button style={{ marginTop: 4 }} onClick={() => setCompOpen(true)} data-testid="pt-comp">
                  產生分度補償
                </Button>
              )}
              {compOpen && <CompWizard open={compOpen} testId={test.id} itemId={item.id} onClose={() => setCompOpen(false)} />}
            </div>
          )}
        </>
      )}

      <Modal
        title={`覆寫容許值：${item.name}`}
        open={specOpen}
        onCancel={() => setSpecOpen(false)}
        okText="儲存"
        okButtonProps={{ "data-testid": "pt-spec-ok" } as never}
        onOk={async () => {
          if (await save({ ...spec, override_reason: reason })) setSpecOpen(false);
        }}
      >
        <Typography.Paragraph type="secondary">
          機種範本：
          {specKeys.map((k) => `${specLabel[k]} ${item.template_spec[k] ?? "—"}`).join("、")}。放寬的項目在核准時要由品保確認。
        </Typography.Paragraph>
        <Space direction="vertical" style={{ width: "100%" }}>
          {specKeys.map((k) => (
            <Space key={k}>
              <span style={{ width: 50, display: "inline-block" }}>{specLabel[k]}</span>
              <InputNumber value={spec[k]} onChange={(v) => setSpec((o) => ({ ...o, [k]: v === null || v === undefined ? null : Number(v) }))} addonAfter={item.unit} data-testid={`pt-${k}`} />
            </Space>
          ))}
          <Input placeholder="覆寫原因（例：客戶規格）" value={reason} onChange={(e) => setReason(e.target.value)} data-testid="pt-override-reason" />
        </Space>
      </Modal>
    </div>
  );
}
