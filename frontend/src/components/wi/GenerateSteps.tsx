"use client";

import { ArrowDownOutlined, ArrowUpOutlined, ThunderboltOutlined } from "@ant-design/icons";
import { Alert, App, Button, Checkbox, Modal, Progress, Radio, Segmented, Space, Table, Tag, Typography } from "antd";
import dynamic from "next/dynamic";
import { useEffect, useMemo, useState } from "react";
import type { WiBomItem, WiBomLine, WiModel, WiStep } from "@/lib/api";
import type { PartUnit, Viewer3D } from "@/lib/viewer3d";
import { blankStep, frames, uploadShot } from "./shared";

const ModelViewer = dynamic(() => import("@/components/ModelViewer"), { ssr: false });

type Source = "model" | "bom";
type Order = "up" | "down" | "tree";
interface Row {
  id: string;
  title: string;
  /** 3D：零件路徑；BOM：沒有 */
  path?: string;
  center?: number[];
  line?: WiBomLine;
  merge: boolean;
}

const norm = (x: string) => x.replace(/\s+/g, "").toLowerCase();

/** 3D 零件名稱對到 BOM 行：名稱或圖號相同，或互相包含 */
export function matchLine(title: string, lines: WiBomLine[]): WiBomLine | undefined {
  const t = norm(title);
  if (!t) return undefined;
  return (
    lines.find((l) => norm(l.name) === t || norm(l.number) === t) ??
    lines.find((l) => (l.name && t.includes(norm(l.name))) || (l.number && t.includes(norm(l.number))) || (l.name && norm(l.name).includes(t)))
  );
}

function toItem(l: WiBomLine, qty: number): WiBomItem {
  return { line_id: l.line_id, find_no: l.find_no, number: l.number, name: l.name, qty, unit: l.unit, document_id: l.document_id };
}

/** 依 3D 組立樹或 BOM 一鍵產生步驟草稿 */
export default function GenerateSteps({
  open,
  wiId,
  model,
  bom,
  hasSteps,
  onClose,
  onApply,
}: {
  open: boolean;
  wiId: number;
  model: WiModel | null;
  bom: WiBomLine[];
  hasSteps: boolean;
  onClose: () => void;
  onApply: (steps: WiStep[], mode: "replace" | "append", modelVersionId: number | null) => void;
}) {
  const { message } = App.useApp();
  const [source, setSource] = useState<Source>(model ? "model" : "bom");
  const [level, setLevel] = useState<"top" | "all">("top");
  const [order, setOrder] = useState<Order>("up");
  const [viewer, setViewer] = useState<Viewer3D | null>(null);
  const [units, setUnits] = useState<PartUnit[]>([]);
  const [rows, setRows] = useState<Row[]>([]);
  const [mode, setMode] = useState<"replace" | "append">(hasSteps ? "append" : "replace");
  const [progress, setProgress] = useState<number | null>(null);

  useEffect(() => {
    if (viewer && source === "model") setUnits(viewer.units(level));
  }, [viewer, level, source]);

  useEffect(() => {
    if (source === "bom") {
      setRows(bom.map((l) => ({ id: `b${l.line_id}`, title: l.name || l.number, line: l, merge: false })));
      return;
    }
    const list = units.map((u, i) => ({ u, i }));
    // 由下而上：依外框中心 Z（轉台模型通常 Z 朝上），接近實際裝配順序
    if (order !== "tree") list.sort((a, b) => (order === "up" ? 1 : -1) * (a.u.center[2] - b.u.center[2]) || a.i - b.i);
    setRows(list.map(({ u }) => ({ id: u.path, title: u.title, path: u.path, center: u.center, line: matchLine(u.title, bom), merge: false })));
  }, [source, units, order, bom]);

  const groups = useMemo(() => {
    const out: Row[][] = [];
    rows.forEach((r, i) => (r.merge && i > 0 && out.length ? out[out.length - 1].push(r) : out.push([r])));
    return out;
  }, [rows]);

  const move = (i: number, d: -1 | 1) => {
    const a = [...rows];
    [a[i], a[i + d]] = [a[i + d], a[i]];
    setRows(a);
  };

  async function generate() {
    if (!groups.length) return;
    if (groups.length > 100) {
      message.error("步驟最多 100 個，請改用「第一層」或勾選合併");
      return;
    }
    const steps: WiStep[] = [];
    try {
      setProgress(0);
      if (source === "model" && viewer) viewer.view("iso", false);
      const cam = source === "model" && viewer ? viewer.getView() : null;
      for (let i = 0; i < groups.length; i++) {
        const g = groups[i];
        const names = [...new Set(g.map((r) => r.title))];
        const step = blankStep(i + 1);
        step.title = `安裝${names.join("、")}`.slice(0, 200);
        // BOM 零件：同一行合計數量（3D 依實例數，BOM 依行數量）
        const items = new Map<number, WiBomItem>();
        for (const r of g) {
          if (!r.line) continue;
          const q = source === "bom" ? r.line.qty : 1;
          const it = items.get(r.line.line_id ?? -1);
          if (it) it.qty += q;
          else items.set(r.line.line_id ?? -1, toItem(r.line, q));
        }
        step.bom_items = [...items.values()];
        if (source === "model" && viewer && cam) {
          const later = groups.slice(i + 1).flat().map((r) => r.path!);
          const view = { ...cam, hidden: later, highlight: g.map((r) => r.path!), explode: { f: 0, level: "top" as const }, section: null };
          viewer.applyState(view, false);
          viewer.highlight(null);
          await frames(3);
          Object.assign(step, await uploadShot(wiId, viewer.screenshot()));
          step.view3d = view;
        }
        steps.push(step);
        setProgress(Math.round(((i + 1) / groups.length) * 100));
      }
      onApply(steps, mode, source === "model" && model ? model.version.id : null);
      onClose();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setProgress(null);
    }
  }

  return (
    <Modal
      open={open}
      onCancel={onClose}
      width={1080}
      title="自動產生步驟"
      destroyOnClose
      footer={
        <Space>
          <Radio.Group value={mode} onChange={(e) => setMode(e.target.value)} data-testid="wi-gen-mode">
            <Radio value="replace">取代全部步驟</Radio>
            <Radio value="append">接在現有步驟後面</Radio>
          </Radio.Group>
          <Button onClick={onClose}>取消</Button>
          <Button type="primary" icon={<ThunderboltOutlined />} loading={progress !== null} disabled={!groups.length} onClick={generate} id="wi-gen-ok">
            產生 {groups.length} 個步驟
          </Button>
        </Space>
      }
    >
      <Space direction="vertical" style={{ width: "100%" }} data-testid="wi-generate">
        <Space wrap>
          <Segmented
            value={source}
            onChange={(v) => setSource(v as Source)}
            data-testid="wi-gen-source"
            options={[
              { value: "model", label: "3D 組立樹", disabled: !model },
              { value: "bom", label: "BOM 第一階" },
            ]}
          />
          {source === "model" && (
            <>
              <Segmented
                value={level}
                onChange={(v) => setLevel(v as "top" | "all")}
                options={[
                  { value: "top", label: "每個子組立一步" },
                  { value: "all", label: "每個零件一步" },
                ]}
              />
              <Segmented
                value={order}
                onChange={(v) => setOrder(v as Order)}
                data-testid="wi-gen-order"
                options={[
                  { value: "up", label: "由下而上" },
                  { value: "down", label: "由上而下" },
                  { value: "tree", label: "組立樹順序" },
                ]}
              />
            </>
          )}
        </Space>
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          {source === "model"
            ? "由下而上依零件中心高度（Z）排序，接近底座 → 軸承 → 凸輪 → 轉盤的裝配順序；可以調整順序、勾「合併」把零件併到上一步。每一步會存 3D 畫面（之前步驟的零件顯示、本步零件藍色）並自動截圖。"
            : "每個 BOM 項目一步，零件與數量自動帶入；可以調整順序或合併。"}
          {!model && " 這份文件沒有可 3D 檢視的模型，只能從 BOM 產生。"}
        </Typography.Text>
        {source === "bom" && !bom.length && <Alert type="info" showIcon message="這份文件沒有 BOM" />}
        <div style={{ display: "flex", gap: 12 }}>
          <Table<Row>
            style={{ flex: 1, minWidth: 0 }}
            rowKey="id"
            size="small"
            pagination={false}
            scroll={{ y: 360 }}
            dataSource={rows}
            data-testid="wi-gen-rows"
            columns={[
              { title: "#", width: 44, render: (_, _r, i) => i + 1 },
              {
                title: "零件",
                render: (_, r) => (
                  <span data-testid="wi-gen-row">
                    {r.title}
                    {r.line ? (
                      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                        　{r.line.find_no} {r.line.number}
                      </Typography.Text>
                    ) : source === "model" && bom.length ? (
                      <Tag style={{ marginLeft: 6 }}>BOM 對不到</Tag>
                    ) : null}
                  </span>
                ),
              },
              {
                title: "合併到上一步",
                width: 110,
                render: (_, r, i) => (
                  <Checkbox disabled={i === 0} checked={r.merge} onChange={(e) => setRows(rows.map((x) => (x.id === r.id ? { ...x, merge: e.target.checked } : x)))} />
                ),
              },
              {
                title: "",
                width: 80,
                render: (_, _r, i) => (
                  <Space size={2}>
                    <Button size="small" type="text" icon={<ArrowUpOutlined />} disabled={i === 0} onClick={() => move(i, -1)} aria-label="上移" />
                    <Button size="small" type="text" icon={<ArrowDownOutlined />} disabled={i === rows.length - 1} onClick={() => move(i, 1)} aria-label="下移" />
                  </Space>
                ),
              },
            ]}
          />
          {source === "model" && model && (
            <div style={{ width: 420 }}>
              <ModelViewer url={model.url} ext={model.ext} fallback={model.fallback} height={400} onReady={setViewer} />
            </div>
          )}
        </div>
        {progress !== null && <Progress percent={progress} size="small" />}
      </Space>
    </Modal>
  );
}
