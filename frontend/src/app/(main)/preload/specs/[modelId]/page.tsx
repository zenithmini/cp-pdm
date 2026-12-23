"use client";

// P99：機種的預壓規格：偏心套與凸輪幾何、量測位置數、各項目容許值與選填。

import { App, Button, Card, Checkbox, Col, Descriptions, Input, InputNumber, Row, Select, Space, Table, Typography } from "antd";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useState } from "react";
import { api, PRELOAD_ITEMS, type PreloadItemKey, type PreloadSpecData, type PreloadSpecOut } from "@/lib/api";
import { canEdit, useCurrentUser } from "@/lib/session";

const GEO: { key: keyof PreloadSpecData["geometry"]; label: string; unit: string; help: string }[] = [
  { key: "R", label: "轉盤滾子節圓半徑 R", unit: "mm", help: "背隙角度與中心距換算用" },
  { key: "alpha", label: "壓力角 α", unit: "°", help: "滾子與凸輪肋面接觸的壓力角" },
  { key: "ecc", label: "偏心套偏心量 e", unit: "mm", help: "中心距 a(φ)＝e·cos φ" },
  { key: "scale_deg", label: "偏心套刻度每格", unit: "°", help: "建議值換算成格數" },
  { key: "indicator_r", label: "量錶半徑 r", unit: "mm", help: "量錶觸頭到轉盤中心的距離" },
  { key: "axial_coef", label: "凸輪軸向係數（選填）", unit: "″/mm", help: "凸輪軸向移動 1 mm 的背隙變化" },
  { key: "target_ratio", label: "目標背隙比例", unit: "× 上限", help: "建議時以背隙上限的這個比例為目標" },
];
const LIM: Record<string, string> = { min: "下限", max: "上限", spread: "各位置差上限" };

export default function PreloadSpecPage() {
  const { modelId } = useParams<{ modelId: string }>();
  const { message } = App.useApp();
  const user = useCurrentUser();
  const [d, setD] = useState<PreloadSpecOut | null>(null);
  const [s, setS] = useState<PreloadSpecData | null>(null);
  const [calcs, setCalcs] = useState<{ id: number; number: string; title: string; R: number | null; alpha: number | null }[]>([]);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    api<PreloadSpecOut>(`/api/preload/specs/${modelId}`).then((x) => {
      setD(x);
      setS(x.spec);
    });
    api<{ items: typeof calcs }>(`/api/preload/specs/${modelId}/calcs`).then((x) => setCalcs(x.items)).catch(() => setCalcs([]));
  }, [modelId]);
  if (!d) return <Card loading />;
  const editable = canEdit(user);
  const theory = s ? ((2 * Math.tan((s.geometry.alpha * Math.PI) / 180)) / s.geometry.R) * 206264.8 : null;

  return (
    <Card
      title={`預壓規格：${d.model.doc_number} ${d.model.title}`}
      data-testid="pl-spec"
      extra={
        <Space>
          <Link href={`/preload?model_id=${modelId}`}>統計</Link>
          {editable && !s && (
            <Button onClick={() => api<PreloadSpecData>(`/api/preload/specs/${modelId}/defaults`).then(setS)} data-testid="pl-spec-defaults">
              載入預設值
            </Button>
          )}
          {editable && s && (
            <Button
              type="primary"
              loading={busy}
              data-testid="pl-spec-save"
              onClick={async () => {
                setBusy(true);
                try {
                  const x = await api<PreloadSpecOut>(`/api/preload/specs/${modelId}`, { method: "PUT", json: s });
                  setD(x);
                  setS(x.spec);
                  message.success(`已儲存（第 ${x.spec?.rev} 版）`);
                } catch (e) {
                  message.error((e as Error).message);
                } finally {
                  setBusy(false);
                }
              }}
            >
              儲存
            </Button>
          )}
        </Space>
      }
    >
      {!s ? (
        <Typography.Paragraph type="secondary">這個機種還沒有預壓規格。{editable ? "按「載入預設值」後依機種修改。" : ""}</Typography.Paragraph>
      ) : (
        <>
          <Typography.Title level={5}>幾何與偏心套</Typography.Title>
          {calcs.length > 0 && editable && (
            <Space style={{ marginBottom: 8 }}>
              <span>從扭轉剛性計算帶入 R 與 α：</span>
              <Select
                style={{ width: 320 }}
                placeholder="選擇計算"
                options={calcs.map((c) => ({ value: c.id, label: `${c.number} ${c.title}（R ${c.R ?? "—"}、α ${c.alpha ?? "—"}）` }))}
                onChange={async (id) => {
                  try {
                    const x = await api<{ geometry: Partial<PreloadSpecData["geometry"]> }>(`/api/preload/specs/${modelId}/from-calc/${id}`, { method: "POST" });
                    setS({ ...s, geometry: { ...s.geometry, ...x.geometry } });
                  } catch (e) {
                    message.error((e as Error).message);
                  }
                }}
              />
            </Space>
          )}
          <Row gutter={[16, 8]}>
            {GEO.map((g) => (
              <Col xs={24} md={12} lg={8} key={g.key}>
                <div>{g.label}</div>
                <InputNumber
                  disabled={!editable}
                  addonAfter={g.unit}
                  value={s.geometry[g.key]}
                  onChange={(v) => setS({ ...s, geometry: { ...s.geometry, [g.key]: v === null ? null : Number(v) } })}
                  style={{ width: "100%" }}
                  data-testid={`pl-geo-${g.key}`}
                />
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                  {g.help}
                </Typography.Text>
              </Col>
            ))}
            <Col xs={24} md={12} lg={8}>
              <div>量測位置數（轉盤一圈等分）</div>
              <InputNumber disabled={!editable} min={2} max={36} value={s.positions} onChange={(v) => v && setS({ ...s, positions: Number(v) })} style={{ width: "100%" }} />
            </Col>
          </Row>
          <Descriptions size="small" style={{ marginTop: 12 }} column={{ xs: 1, md: 2 }} bordered>
            <Descriptions.Item label="理論係數（中心距每 1 µm 的背隙變化）">{theory ? `${(theory / 1000).toFixed(2)}″` : "—"}</Descriptions.Item>
            <Descriptions.Item label="同機種歷史回歸">
              {d.history?.backlash
                ? `${(d.history.backlash.per_mm / 1000).toFixed(2)}″／µm（${d.history.backlash.n} 組，R² ${d.history.backlash.r2}${d.history.backlash.used ? "，建議時採用" : "，相關性不足，不採用"}）`
                : `${d.history?.n_backlash ?? 0} 組資料，滿 6 組後開始回歸`}
            </Descriptions.Item>
          </Descriptions>
          <Typography.Title level={5} style={{ marginTop: 16 }}>
            量測項目與容許值
          </Typography.Title>
          <Table
            size="small"
            rowKey="k"
            pagination={false}
            dataSource={(Object.keys(PRELOAD_ITEMS) as PreloadItemKey[]).map((k) => ({ k }))}
            columns={[
              { title: "項目", render: (_, r) => `${PRELOAD_ITEMS[r.k].label}（${PRELOAD_ITEMS[r.k].unit}）` },
              {
                title: "量測",
                render: (_, r) => (
                  <Checkbox disabled={!editable} checked={s.items[r.k].enabled} onChange={(e) => setS({ ...s, items: { ...s.items, [r.k]: { ...s.items[r.k], enabled: e.target.checked } } })} />
                ),
              },
              {
                title: "必填",
                render: (_, r) => (
                  <Checkbox
                    disabled={!editable || !s.items[r.k].enabled}
                    checked={s.items[r.k].required}
                    onChange={(e) => setS({ ...s, items: { ...s.items, [r.k]: { ...s.items[r.k], required: e.target.checked } } })}
                  />
                ),
              },
              {
                title: "容許值",
                render: (_, r) => (
                  <Space wrap>
                    {PRELOAD_ITEMS[r.k].limits.map((lk) => (
                      <InputNumber
                        key={lk}
                        size="small"
                        disabled={!editable || !s.items[r.k].enabled}
                        addonBefore={LIM[lk]}
                        value={s.items[r.k][lk] ?? null}
                        onChange={(v) => setS({ ...s, items: { ...s.items, [r.k]: { ...s.items[r.k], [lk]: v === null ? null : Number(v) } } })}
                        style={{ width: 170 }}
                        data-testid={`pl-lim-${r.k}-${lk}`}
                      />
                    ))}
                  </Space>
                ),
              },
            ]}
          />
          <Input.TextArea disabled={!editable} rows={2} placeholder="說明（例：偏心套 0° 的定義與轉向）" value={s.note} onChange={(e) => setS({ ...s, note: e.target.value })} style={{ marginTop: 12 }} />
          {d.updated_by && (
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              第 {s.rev} 版，{d.updated_by} {d.updated_at?.slice(0, 10)}
            </Typography.Text>
          )}
        </>
      )}
    </Card>
  );
}
