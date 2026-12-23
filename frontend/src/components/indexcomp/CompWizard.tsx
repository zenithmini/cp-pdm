"use client";

// P98：從 P97 的 ISO 230-2 項目產生分度補償：設定、預覽（曲線、預估 A／R／B、補償表、四種控制器輸出）、建立補償工作。

import { Alert, App, Checkbox, Col, Descriptions, Input, InputNumber, Modal, Row, Select, Space, Table, Tabs, Tag, Typography } from "antd";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import CompChart, { biMean } from "@/components/indexcomp/CompChart";
import { api, COMP_CONTROLLERS, type CompController, type CompJob, type CompPreview, type CompSettings } from "@/lib/api";

type Raw = Partial<CompSettings>;

export function CompFiles({ files, check }: { files: { name: string; text: string }[]; check: { ok: boolean; message: string } }) {
  return (
    <div>
      <Alert type={check.ok ? "success" : "error"} showIcon message={check.message} style={{ marginBottom: 8 }} data-testid="cj-check" />
      {files.map((f) => (
        <div key={f.name} style={{ marginBottom: 8 }}>
          <Typography.Text strong>{f.name}</Typography.Text>
          <pre style={{ maxHeight: 220, overflow: "auto", background: "#fafafa", border: "1px solid #f0f0f0", padding: 8, fontSize: 12, margin: "4px 0 0" }}>{f.text}</pre>
        </div>
      ))}
    </div>
  );
}

export default function CompWizard({ open, testId, itemId, onClose }: { open: boolean; testId: number; itemId: number; onClose: () => void }) {
  const { message } = App.useApp();
  const router = useRouter();
  const [ctrl, setCtrl] = useState<CompController>("fanuc");
  const [raw, setRaw] = useState<Raw>({});
  const [pv, setPv] = useState<CompPreview | null>(null);
  const [err, setErr] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [tab, setTab] = useState<CompController>("fanuc");

  useEffect(() => {
    if (!open) return;
    const h = setTimeout(() => {
      api<CompPreview>("/api/index-comp/preview", { method: "POST", json: { test_id: testId, item_id: itemId, controller: ctrl, settings: raw } })
        .then((p) => {
          setPv(p);
          setErr("");
          if (!raw.interval && p.current && p.current.controller in COMP_CONTROLLERS && p.current.controller !== ctrl && !pv) {
            setCtrl(p.current.controller as CompController);
            setTab(p.current.controller as CompController);
          }
        })
        .catch((e) => setErr(e.message));
    }, 300);
    return () => clearTimeout(h);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, testId, itemId, ctrl, raw]);

  const s = pv?.settings;
  const set = (patch: Raw) => setRaw((o) => ({ ...(s ?? {}), ...o, ...patch }));
  const r = pv?.result;
  const cv = r?.controllers[ctrl];
  const unitSec = (s?.unit_deg ?? 0.001) * 3600;

  return (
    <Modal
      title="產生分度補償"
      open={open}
      onCancel={onClose}
      width={1100}
      okText="建立補償工作"
      okButtonProps={{ disabled: !pv || !pv.outputs[ctrl].check.ok, loading: busy, "data-testid": "cj-create" } as never}
      onOk={async () => {
        setBusy(true);
        try {
          const j = await api<CompJob>("/api/index-comp", { method: "POST", json: { test_id: testId, item_id: itemId, controller: ctrl, settings: raw, note } });
          router.push(`/index-comp/${j.id}`);
        } catch (e) {
          message.error((e as Error).message);
          setBusy(false);
        }
      }}
      destroyOnHidden
    >
      <Typography.Paragraph type="secondary">
        螺距補償＝−（正向平均＋反向平均）÷2，以參考點歸零；反向間隙補償＝各點反向差的平均。補償點不在量測點上時用線性內插，旋轉軸 360° 接回 0°。
      </Typography.Paragraph>
      <Space wrap style={{ marginBottom: 12 }} data-testid="cj-settings">
        <span>控制器</span>
        <Select value={ctrl} style={{ width: 170 }} onChange={(v) => (setCtrl(v), setTab(v))} options={Object.entries(COMP_CONTROLLERS).map(([value, label]) => ({ value, label }))} data-testid="cj-controller" />
        <span>軸</span>
        <Input style={{ width: 80 }} value={s?.axes[ctrl] ?? ""} onChange={(e) => set({ axes: { ...(s?.axes ?? ({} as CompSettings["axes"])), [ctrl]: e.target.value } })} data-testid="cj-axis" />
        <InputNumber addonBefore="補償間隔" addonAfter="°" min={0.1} max={180} value={s?.interval} onChange={(v) => v && set({ interval: Number(v) })} style={{ width: 200 }} data-testid="cj-interval" />
        <InputNumber addonBefore="參考點" addonAfter="°" value={s?.ref_angle} onChange={(v) => v !== null && set({ ref_angle: Number(v) })} style={{ width: 170 }} />
        <Select
          value={s?.unit_deg}
          style={{ width: 190 }}
          onChange={(v) => set({ unit_deg: v })}
          options={[0.001, 0.0001, 0.00001].map((u) => ({ value: u, label: `檢出單位 ${u}°（${(u * 3600).toFixed(3)}″）` }))}
        />
        {ctrl === "fanuc" && (
          <>
            <Select value={s?.fanuc_limit} style={{ width: 170 }} onChange={(v) => set({ fanuc_limit: v })} options={[7, 127, 32767].map((v) => ({ value: v, label: `每點增量上限 ±${v}` }))} />
            <InputNumber addonBefore="起始補償點" min={0} max={1023} value={s?.fanuc_start} onChange={(v) => v !== null && set({ fanuc_start: Number(v) })} style={{ width: 170 }} />
          </>
        )}
        {ctrl === "mitsubishi" && (
          <>
            <InputNumber addonBefore="#4000 組" min={0} max={9} value={s?.mit_group} onChange={(v) => v !== null && set({ mit_group: Number(v) })} style={{ width: 150 }} />
            <InputNumber addonBefore="資料起始" min={1} value={s?.mit_start} onChange={(v) => v !== null && set({ mit_start: Number(v) })} style={{ width: 150 }} />
          </>
        )}
        {ctrl === "heidenhain" && (
          <InputNumber addonBefore="MP710 軸序" min={0} max={8} value={s?.hh_mp_index} onChange={(v) => v !== null && set({ hh_mp_index: Number(v) })} style={{ width: 160 }} />
        )}
        <Checkbox checked={s?.backlash ?? true} onChange={(e) => set({ backlash: e.target.checked })}>
          含反向間隙補償
        </Checkbox>
        <Checkbox checked={s?.stack ?? false} onChange={(e) => set({ stack: e.target.checked })} data-testid="cj-stack">
          疊加機台目前的補償（量測時補償已啟用）
        </Checkbox>
      </Space>
      {err && <Alert type="error" showIcon message={err} style={{ marginBottom: 8 }} />}
      {pv && r && cv && (
        <>
          <Row gutter={16}>
            <Col span={14}>
              <CompChart
                title="雙向平均偏差：補償前與預估"
                series={[
                  { label: "補償前", targets: r.targets, values: biMean(r.before) },
                  { label: "預估", targets: r.targets, values: biMean(r.predicted) },
                ]}
              />
            </Col>
            <Col span={10}>
              <Descriptions size="small" column={1} bordered data-testid="cj-predict">
                {(["a", "r", "b"] as const).map((k) => (
                  <Descriptions.Item key={k} label={`${k.toUpperCase()}（″）${pv.spec[k] !== null ? `　容許 ${pv.spec[k]}` : ""}`}>
                    {r.before[k]} → <b>{r.predicted[k]}</b>
                  </Descriptions.Item>
                ))}
                <Descriptions.Item label="反向間隙">
                  {r.backlash ? `量測 ${r.backlash.measured}″ → 補償 ${cv.backlash}（${ctrl === "fanuc" || ctrl === "mitsubishi" ? "檢出單位" : "°"}）` : "不補償"}
                </Descriptions.Item>
                {ctrl === "fanuc" && <Descriptions.Item label="FANUC 倍率 3623">{cv.mag}</Descriptions.Item>}
                <Descriptions.Item label="機台目前參數">
                  {pv.current ? `第 ${pv.current.version} 版（${COMP_CONTROLLERS[pv.current.controller as CompController] ?? pv.current.controller}）` : "尚無參數版本"}
                  {r.stacked && <Tag color="blue" style={{ marginLeft: 6 }}>已疊加</Tag>}
                </Descriptions.Item>
              </Descriptions>
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                預估已含捨入（1 個檢出單位＝{unitSec.toFixed(3)}″）。單向重複精度（分散）不會因補償變好。
              </Typography.Text>
            </Col>
          </Row>
          {r.warnings.map((w) => (
            <Alert key={w} type="warning" showIcon message={w} style={{ marginTop: 6 }} data-testid="cj-warning" />
          ))}
          <Tabs
            style={{ marginTop: 8 }}
            activeKey={tab}
            onChange={(k) => setTab(k as CompController)}
            items={[
              ...(Object.keys(COMP_CONTROLLERS) as CompController[]).map((k) => ({
                key: k,
                label: (
                  <span data-testid={`cj-tab-${k}`}>
                    {COMP_CONTROLLERS[k]}
                    {k === ctrl && <Tag color="blue" style={{ marginLeft: 4 }}>寫入</Tag>}
                  </span>
                ),
                children: <CompFiles files={pv.outputs[k].files} check={pv.outputs[k].check} />,
              })),
            ]}
          />
          <Table
            size="small"
            rowKey="pos"
            pagination={false}
            scroll={{ y: 200 }}
            dataSource={r.points.map((p, i) => ({ ...p, value: cv.values[i] }))}
            columns={[
              { title: "角度", dataIndex: "pos", render: (v: number) => `${v}°` },
              { title: "本次修正（″）", dataIndex: "correction" },
              { title: "現有補償（″）", dataIndex: "existing" },
              { title: "合計（″）", dataIndex: "total" },
              { title: `${COMP_CONTROLLERS[ctrl]} 數值${ctrl === "fanuc" ? "（增量）" : ""}`, dataIndex: "value" },
            ]}
          />
          <Input.TextArea rows={2} placeholder="說明（選填）" value={note} onChange={(e) => setNote(e.target.value)} style={{ marginTop: 8 }} />
        </>
      )}
    </Modal>
  );
}
