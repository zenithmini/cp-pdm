"use client";

// P101：機種潤滑點：油品、加注量與方式、換油週期（月數與運轉時數擇先到、首次換油時數）、回廠檢查項目與選填。

import { DeleteOutlined, PlusOutlined } from "@ant-design/icons";
import { App, Button, Card, Checkbox, Col, Input, InputNumber, Row, Select, Space, Typography } from "antd";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useState } from "react";
import { api, LUBE_CHECKS, LUBE_METAL, LUBE_METHODS, LUBE_PARTS, LUBE_UNITS, type LubeCheckKey, type LubeOil, type LubePoint, type LubeSpecData, type LubeSpecOut } from "@/lib/api";
import { canEdit, useCurrentUser } from "@/lib/session";

const opts = (m: Record<string, string>) => Object.entries(m).map(([value, label]) => ({ value, label }));

export default function LubeSpecPage() {
  const { modelId } = useParams<{ modelId: string }>();
  const { message } = App.useApp();
  const user = useCurrentUser();
  const [d, setD] = useState<LubeSpecOut | null>(null);
  const [s, setS] = useState<LubeSpecData | null>(null);
  const [tpl, setTpl] = useState<LubePoint | null>(null);
  const [oils, setOils] = useState<LubeOil[]>([]);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    api<LubeSpecOut>(`/api/lube/specs/${modelId}`).then((x) => (setD(x), setS(x.spec)));
    api<{ default_point: LubePoint }>("/api/lube/meta").then((x) => setTpl(x.default_point));
    api<{ items: LubeOil[] }>("/api/lube/oils?active=true").then((x) => setOils(x.items));
  }, [modelId]);
  if (!d) return <Card loading />;
  const editable = canEdit(user);
  const upd = (i: number, p: Partial<LubePoint>) => setS((o) => (o ? { ...o, points: o.points.map((c, k) => (k === i ? { ...c, ...p } : c)) } : o));
  const updChk = (i: number, k: LubeCheckKey, p: Record<string, unknown>) =>
    setS((o) => (o ? { ...o, points: o.points.map((c, j) => (j === i ? { ...c, checks: { ...c.checks, [k]: { ...c.checks[k], ...p } } } : c)) } : o));

  function add() {
    if (!s || !tpl) return;
    const n = s.points.length + 1;
    let key = `p${n}`;
    while (s.points.some((c) => c.key === key)) key += "x";
    setS({ ...s, points: [...s.points, { ...structuredClone(tpl), key, name: `潤滑點 ${n}`, part: "other", oil_id: oils[0]?.id ?? null }] });
  }

  async function save() {
    setBusy(true);
    try {
      const x = await api<LubeSpecOut>(`/api/lube/specs/${modelId}`, { method: "PUT", json: s });
      setD(x);
      setS(x.spec);
      message.success(`已儲存（第 ${x.spec?.rev} 版）`);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card
      title={`潤滑點：${d.model.doc_number} ${d.model.title}`}
      data-testid="lb-spec"
      extra={
        <Space wrap>
          <Link href="/lube/oils">油品主檔</Link>
          <Link href={`/lube?model_id=${modelId}`}>統計</Link>
          {editable && !s && (
            <Button onClick={() => api<LubeSpecData>(`/api/lube/specs/${modelId}/defaults`).then(setS)} data-testid="lb-spec-defaults">
              載入預設值
            </Button>
          )}
          {editable && s && (
            <>
              <Button icon={<PlusOutlined />} onClick={add} data-testid="lb-spec-add">
                加一個潤滑點
              </Button>
              <Button type="primary" loading={busy} onClick={save} data-testid="lb-spec-save">
                儲存
              </Button>
            </>
          )}
        </Space>
      }
    >
      <Typography.Paragraph type="secondary">
        換油週期依「時間與運轉時數擇先到」計算；首次換油（磨合）時數只用在出貨後第一次換油。運轉時數以服務工單或換油時填的讀值外推，沒有讀值時用下面的每日運轉時數。
        {d.updated_by && `（${d.updated_by} ${d.updated_at?.slice(0, 10)} 更新，第 ${d.spec?.rev} 版）`}
      </Typography.Paragraph>
      {!s ? (
        <Typography.Text type="secondary">這個機種還沒有設定潤滑點{oils.length ? "" : "；請先到油品主檔建立油品"}</Typography.Text>
      ) : (
        <>
          <Space style={{ marginBottom: 12 }} wrap>
            <InputNumber disabled={!editable} addonBefore="每日運轉時數" addonAfter="h" min={1} max={24} value={s.hours_per_day} onChange={(v) => setS({ ...s, hours_per_day: Number(v ?? 16) })} data-testid="lb-spec-hpd" />
            <Input disabled={!editable} placeholder="備註" value={s.note} onChange={(e) => setS({ ...s, note: e.target.value })} style={{ width: 360 }} />
          </Space>
          {s.points.map((p, i) => (
            <Card
              key={p.key}
              size="small"
              style={{ marginBottom: 12 }}
              data-testid="lb-spec-point"
              title={
                <Space wrap>
                  <Input disabled={!editable} value={p.name} onChange={(e) => upd(i, { name: e.target.value })} style={{ width: 160 }} data-testid="lb-spec-name" />
                  <Select disabled={!editable} value={p.part} onChange={(v) => upd(i, { part: v })} options={opts(LUBE_PARTS)} style={{ width: 120 }} data-testid="lb-spec-part" />
                  <Typography.Text type="secondary">代號 {p.key}</Typography.Text>
                </Space>
              }
              extra={
                editable &&
                s.points.length > 1 && <Button size="small" danger icon={<DeleteOutlined />} onClick={() => setS({ ...s, points: s.points.filter((_, k) => k !== i) })} />
              }
            >
              <Row gutter={[12, 8]}>
                <Col xs={24} md={10}>
                  <Select
                    disabled={!editable}
                    value={p.oil_id ?? undefined}
                    onChange={(v) => upd(i, { oil_id: v })}
                    placeholder="油品"
                    showSearch
                    optionFilterProp="label"
                    options={oils.map((o) => ({ value: o.id, label: o.label }))}
                    style={{ width: "100%" }}
                    data-testid="lb-spec-oil"
                  />
                </Col>
                <Col xs={24} md={14}>
                  <Space wrap>
                    <Select disabled={!editable} value={p.method} onChange={(v) => upd(i, { method: v })} options={opts(LUBE_METHODS)} style={{ width: 120 }} />
                    <InputNumber disabled={!editable} min={0} addonBefore="加注量" value={p.qty} onChange={(v) => upd(i, { qty: v === null ? null : Number(v) })} style={{ width: 170 }} data-testid="lb-spec-qty" />
                    <Select disabled={!editable} value={p.unit} onChange={(v) => upd(i, { unit: v })} options={LUBE_UNITS.map((u) => ({ value: u, label: u }))} style={{ width: 80 }} data-testid="lb-spec-unit" />
                    <Input disabled={!editable} placeholder="油位要求" value={p.level} onChange={(e) => upd(i, { level: e.target.value })} style={{ width: 150 }} />
                  </Space>
                </Col>
                <Col span={24}>
                  <Space wrap>
                    <span>換油週期</span>
                    <InputNumber disabled={!editable} min={1} max={120} addonAfter="個月" value={p.months} onChange={(v) => upd(i, { months: v === null ? null : Number(v) })} style={{ width: 140 }} data-testid="lb-spec-months" />
                    <span>或</span>
                    <InputNumber disabled={!editable} min={1} addonAfter="h" value={p.hours} onChange={(v) => upd(i, { hours: v === null ? null : Number(v) })} style={{ width: 140 }} data-testid="lb-spec-hours" />
                    <InputNumber disabled={!editable} min={1} addonBefore="首次換油" addonAfter="h" placeholder="選填" value={p.break_in} onChange={(v) => upd(i, { break_in: v === null ? null : Number(v) })} style={{ width: 210 }} data-testid="lb-spec-breakin" />
                    <Checkbox disabled={!editable} checked={p.fill_required} onChange={(e) => upd(i, { fill_required: e.target.checked })}>
                      出貨必須加注
                    </Checkbox>
                  </Space>
                </Col>
                <Col span={24}>
                  <Typography.Text strong>回廠檢查項目</Typography.Text>
                  <Row gutter={[12, 4]}>
                    {(Object.keys(LUBE_CHECKS) as LubeCheckKey[]).map((k) => {
                      const c = p.checks[k];
                      return (
                        <Col xs={24} md={12} key={k}>
                          <Space wrap>
                            <Checkbox disabled={!editable} checked={c.enabled} onChange={(e) => updChk(i, k, { enabled: e.target.checked, ...(e.target.checked ? {} : { required: false }) })} data-testid={`lb-chk-${k}-enabled`}>
                              {LUBE_CHECKS[k]}
                            </Checkbox>
                            <Checkbox disabled={!editable || !c.enabled} checked={c.required} onChange={(e) => updChk(i, k, { required: e.target.checked })} data-testid={`lb-chk-${k}-required`}>
                              必填
                            </Checkbox>
                            {k === "contamination" && c.enabled && (
                              <>
                                <Input disabled={!editable} addonBefore="清淨度上限" value={c.iso_max} onChange={(e) => updChk(i, k, { iso_max: e.target.value })} style={{ width: 200 }} />
                                <Select disabled={!editable} value={c.metal_max} onChange={(v) => updChk(i, k, { metal_max: v })} options={opts(LUBE_METAL).map((o) => ({ ...o, label: `金屬粉上限：${o.label}` }))} style={{ width: 160 }} />
                              </>
                            )}
                            {k === "viscosity" && c.enabled && (
                              <InputNumber disabled={!editable} min={1} addonBefore="變化上限 ±" addonAfter="%" value={c.change_max} onChange={(v) => updChk(i, k, { change_max: Number(v ?? 10) })} style={{ width: 200 }} />
                            )}
                          </Space>
                        </Col>
                      );
                    })}
                  </Row>
                </Col>
              </Row>
            </Card>
          ))}
        </>
      )}
    </Card>
  );
}
