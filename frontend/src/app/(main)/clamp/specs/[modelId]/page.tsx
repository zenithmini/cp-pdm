"use client";

// P100：機種的夾緊器規格：每組夾緊器的種類、設計扭矩（可從夾緊計算帶入）、量錶半徑，以及各量測項目的容許值與選填。

import { DeleteOutlined, PlusOutlined } from "@ant-design/icons";
import { App, Button, Card, Checkbox, Col, Input, InputNumber, Row, Select, Space, Table, Typography } from "antd";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useState } from "react";
import { api, CLAMP_ITEMS, CLAMP_LIMITS, CLAMP_TYPES, type ClampItemKey, type Clamper, type ClampSpecOut, type ClampType } from "@/lib/api";
import { canEdit, useCurrentUser } from "@/lib/session";

type Spec = { clampers: Clamper[]; note: string; rev?: number };
type Calc = { id: number; number: string; title: string; tool: string; torque: number | null };

export default function ClampSpecPage() {
  const { modelId } = useParams<{ modelId: string }>();
  const { message } = App.useApp();
  const user = useCurrentUser();
  const [d, setD] = useState<ClampSpecOut | null>(null);
  const [s, setS] = useState<Spec | null>(null);
  const [tpl, setTpl] = useState<Clamper | null>(null);
  const [calcs, setCalcs] = useState<Calc[]>([]);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    api<ClampSpecOut>(`/api/clamp/specs/${modelId}`).then((x) => (setD(x), setS(x.spec)));
    api<{ default_clamper: Clamper }>("/api/clamp/meta").then((x) => setTpl(x.default_clamper));
    api<{ items: Calc[] }>(`/api/clamp/specs/${modelId}/calcs`).then((x) => setCalcs(x.items)).catch(() => setCalcs([]));
  }, [modelId]);
  if (!d) return <Card loading />;
  const editable = canEdit(user);
  const upd = (i: number, p: Partial<Clamper>) => setS((o) => (o ? { ...o, clampers: o.clampers.map((c, k) => (k === i ? { ...c, ...p } : c)) } : o));
  const updItem = (i: number, k: ClampItemKey, p: Record<string, unknown>) =>
    setS((o) => (o ? { ...o, clampers: o.clampers.map((c, j) => (j === i ? { ...c, items: { ...c.items, [k]: { ...c.items[k], ...p } } } : c)) } : o));

  function add() {
    if (!s || !tpl) return;
    const n = s.clampers.length + 1;
    let key = `c${n}`;
    while (s.clampers.some((c) => c.key === key)) key += "x";
    setS({ ...s, clampers: [...s.clampers, { ...structuredClone(tpl), key, name: `夾緊器 ${n}` }] });
  }

  return (
    <Card
      title={`夾緊器規格：${d.model.doc_number} ${d.model.title}`}
      data-testid="cl-spec"
      extra={
        <Space>
          <Link href={`/clamp?model_id=${modelId}`}>統計</Link>
          {editable && !s && (
            <Button onClick={() => api<Spec>(`/api/clamp/specs/${modelId}/defaults`).then(setS)} data-testid="cl-spec-defaults">
              載入預設值
            </Button>
          )}
          {editable && s && (
            <>
              <Button icon={<PlusOutlined />} onClick={add} data-testid="cl-spec-add">
                加一組夾緊器
              </Button>
              <Button
                type="primary"
                loading={busy}
                data-testid="cl-spec-save"
                onClick={async () => {
                  setBusy(true);
                  try {
                    const x = await api<ClampSpecOut>(`/api/clamp/specs/${modelId}`, { method: "PUT", json: s });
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
            </>
          )}
        </Space>
      }
    >
      {!s ? (
        <Typography.Paragraph type="secondary">這個機種還沒有夾緊器規格。{editable ? "按「載入預設值」後依機種修改，可以加多組夾緊器（例如 A 軸夾緊、C 軸剎車）。" : ""}</Typography.Paragraph>
      ) : (
        <Space direction="vertical" style={{ width: "100%" }} size="middle">
          {s.clampers.map((c, i) => (
            <Card
              key={i}
              size="small"
              type="inner"
              title={`第 ${i + 1} 組：${c.name}`}
              data-testid="cl-spec-clamper"
              extra={
                editable &&
                s.clampers.length > 1 && (
                  <Button size="small" danger icon={<DeleteOutlined />} onClick={() => setS({ ...s, clampers: s.clampers.filter((_, k) => k !== i) })}>
                    移除
                  </Button>
                )
              }
            >
              <Row gutter={[12, 8]}>
                <Col xs={24} md={8} lg={5}>
                  <div>名稱</div>
                  <Input disabled={!editable} value={c.name} onChange={(e) => upd(i, { name: e.target.value })} data-testid="cl-spec-name" />
                </Col>
                <Col xs={12} md={4} lg={2}>
                  <div>代號</div>
                  <Input disabled={!editable} value={c.key} onChange={(e) => upd(i, { key: e.target.value })} />
                </Col>
                <Col xs={12} md={4} lg={2}>
                  <div>軸</div>
                  <Input disabled={!editable} value={c.axis} onChange={(e) => upd(i, { axis: e.target.value })} />
                </Col>
                <Col xs={24} md={8} lg={5}>
                  <div>種類</div>
                  <Select
                    disabled={!editable}
                    style={{ width: "100%" }}
                    value={c.type}
                    options={Object.entries(CLAMP_TYPES).map(([value, label]) => ({ value, label }))}
                    onChange={(v: ClampType) => {
                      upd(i, { type: v });
                      if (v === "electromagnetic") updItem(i, "leak", { enabled: false, required: false });
                    }}
                    data-testid="cl-spec-type"
                  />
                </Col>
                <Col xs={12} md={6} lg={4}>
                  <div>設計夾緊扭矩</div>
                  <InputNumber disabled={!editable} addonAfter="N·m" value={c.design_torque} onChange={(v) => upd(i, { design_torque: v === null ? null : Number(v), calc: null })} style={{ width: "100%" }} data-testid="cl-spec-torque" />
                  {c.calc && <Typography.Text type="secondary" style={{ fontSize: 12 }}>由計算 {c.calc.number} 帶入</Typography.Text>}
                </Col>
                <Col xs={12} md={6} lg={3}>
                  <div>額定供給壓力</div>
                  <InputNumber disabled={!editable || c.type === "electromagnetic"} addonAfter="MPa" value={c.pressure} onChange={(v) => upd(i, { pressure: v === null ? null : Number(v) })} style={{ width: "100%" }} />
                </Col>
                <Col xs={12} md={6} lg={3}>
                  <div>量錶半徑</div>
                  <InputNumber disabled={!editable} addonAfter="mm" value={c.indicator_r} onChange={(v) => upd(i, { indicator_r: Number(v) || 0 })} style={{ width: "100%" }} />
                </Col>
              </Row>
              {calcs.length > 0 && editable && (
                <Space style={{ marginTop: 8 }}>
                  <span>從夾緊計算帶入設計扭矩：</span>
                  <Select
                    style={{ width: 340 }}
                    placeholder="選擇計算"
                    value={null}
                    options={calcs.map((x) => ({ value: x.id, label: `${x.number} ${x.title}（${x.torque ?? "—"} N·m）` }))}
                    onChange={async (id) => {
                      try {
                        upd(i, await api<Partial<Clamper>>(`/api/clamp/specs/${modelId}/from-calc/${id}`, { method: "POST" }));
                      } catch (e) {
                        message.error((e as Error).message);
                      }
                    }}
                  />
                </Space>
              )}
              <Table
                size="small"
                rowKey="k"
                pagination={false}
                style={{ marginTop: 8 }}
                dataSource={(Object.keys(CLAMP_ITEMS) as ClampItemKey[]).map((k) => ({ k }))}
                columns={[
                  { title: "項目", width: 150, render: (_, r) => CLAMP_ITEMS[r.k] },
                  {
                    title: "量測",
                    width: 60,
                    render: (_, r) => (
                      <Checkbox
                        disabled={!editable || (r.k === "leak" && c.type === "electromagnetic")}
                        checked={c.items[r.k].enabled}
                        onChange={(e) => updItem(i, r.k, { enabled: e.target.checked, ...(e.target.checked ? {} : { required: false }) })}
                      />
                    ),
                  },
                  {
                    title: "必填",
                    width: 60,
                    render: (_, r) => (
                      <Checkbox disabled={!editable || !c.items[r.k].enabled} checked={c.items[r.k].required} onChange={(e) => updItem(i, r.k, { required: e.target.checked })} />
                    ),
                  },
                  {
                    title: "容許值",
                    render: (_, r) => (
                      <Space wrap>
                        {Object.entries(CLAMP_LIMITS[r.k]).map(([lk, [label, unit]]) => (
                          <InputNumber
                            key={lk}
                            size="small"
                            disabled={!editable || !c.items[r.k].enabled}
                            addonBefore={label}
                            addonAfter={unit || undefined}
                            placeholder={r.k === "holding" && lk === "min" ? "＝設計扭矩" : undefined}
                            value={(c.items[r.k][lk] as number | null) ?? null}
                            onChange={(v) => updItem(i, r.k, { [lk]: v === null ? null : Number(v) })}
                            style={{ width: 230 }}
                            data-testid={`cl-lim-${r.k}-${lk}`}
                          />
                        ))}
                      </Space>
                    ),
                  },
                ]}
              />
            </Card>
          ))}
          <Input.TextArea disabled={!editable} rows={2} placeholder="說明（例：扭矩加載治具、量錶位置）" value={s.note} onChange={(e) => setS({ ...s, note: e.target.value })} />
          {d.updated_by && (
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              第 {s.rev} 版，{d.updated_by} {d.updated_at?.slice(0, 10)}
            </Typography.Text>
          )}
        </Space>
      )}
    </Card>
  );
}
