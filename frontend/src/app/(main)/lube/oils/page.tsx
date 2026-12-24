"use client";

// P101：油品主檔：潤滑油、齒輪油、油脂、油壓油；ISO VG／NLGI、基油、黏度、廠牌型號與替代品。

import { PlusOutlined } from "@ant-design/icons";
import { App, Button, Card, Checkbox, Col, Form, Input, InputNumber, Modal, Row, Select, Space, Table, Tag, Typography } from "antd";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { api, LUBE_BASES, LUBE_CATEGORIES, LUBE_NLGI, type LubeOil } from "@/lib/api";
import { canEdit, useCurrentUser } from "@/lib/session";

type Calc = { id: number; number: string; title: string; vg: number | null; nu40: number | null; nu100: number | null };
const EMPTY: Partial<LubeOil> = { code: "", name: "", category: "gear", base: "mineral", nlgi: "", vg: null, nu40: null, nu100: null, maker: "", model: "", alternates: [], active: true, note: "" };

export default function LubeOilsPage() {
  const { message } = App.useApp();
  const user = useCurrentUser();
  const [rows, setRows] = useState<LubeOil[] | null>(null);
  const [edit, setEdit] = useState<Partial<LubeOil> | null>(null);
  const [calcs, setCalcs] = useState<Calc[]>([]);
  const [busy, setBusy] = useState(false);
  const load = useCallback(() => api<{ items: LubeOil[] }>("/api/lube/oils").then((r) => setRows(r.items)), []);
  useEffect(() => {
    load();
    api<{ items: Calc[] }>("/api/lube/calcs").then((r) => setCalcs(r.items)).catch(() => setCalcs([]));
  }, [load]);
  const set = (p: Partial<LubeOil>) => setEdit((o) => (o ? { ...o, ...p } : o));
  const grease = edit?.category === "grease";

  async function save() {
    if (!edit) return;
    setBusy(true);
    try {
      await api<LubeOil>(edit.id ? `/api/lube/oils/${edit.id}` : "/api/lube/oils", { method: edit.id ? "PUT" : "POST", json: edit });
      message.success("已儲存油品");
      setEdit(null);
      load();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card
      title="油品主檔"
      data-testid="lb-oils"
      extra={
        <Space>
          <Link href="/lube">潤滑與油品</Link>
          {canEdit(user) && (
            <Button type="primary" icon={<PlusOutlined />} onClick={() => setEdit({ ...EMPTY })} data-testid="lb-oil-add">
              新增油品
            </Button>
          )}
        </Space>
      }
    >
      <Typography.Paragraph type="secondary">機種潤滑點只能指定主檔裡的油品。替代品會印在給客戶的潤滑保養表上；加注時用替代品要寫原因。</Typography.Paragraph>
      <Table<LubeOil>
        rowKey="id"
        size="small"
        loading={rows === null}
        dataSource={rows ?? []}
        pagination={false}
        columns={[
          { title: "代號", dataIndex: "code", render: (v, o) => (canEdit(user) ? <a onClick={() => setEdit({ ...o })}>{v}</a> : v) },
          { title: "名稱", dataIndex: "name" },
          { title: "種類", dataIndex: "category_label" },
          { title: "等級", render: (_, o) => (o.vg ? `ISO VG ${o.vg}` : "") + (o.nlgi ? ` NLGI ${o.nlgi}` : "") },
          { title: "基油", dataIndex: "base_label" },
          { title: "黏度 40／100 °C", render: (_, o) => `${o.nu40 ?? "—"}／${o.nu100 ?? "—"}` },
          { title: "廠牌型號", render: (_, o) => `${o.maker} ${o.model}`.trim() || "—" },
          { title: "替代品", render: (_, o) => o.alternate_names.join("、") || "—" },
          { title: "狀態", render: (_, o) => (o.active ? <Tag color="success">使用中</Tag> : <Tag>停用</Tag>) },
        ]}
      />
      <Modal title={edit?.id ? `編輯油品 ${edit.code}` : "新增油品"} open={!!edit} onCancel={() => setEdit(null)} onOk={save} okButtonProps={{ loading: busy, "data-testid": "lb-oil-save" } as never} width={720} destroyOnHidden>
        {edit && (
          <Form layout="vertical">
            <Row gutter={12}>
              <Col span={8}>
                <Form.Item label="代號" required>
                  <Input value={edit.code} onChange={(e) => set({ code: e.target.value })} data-testid="lb-oil-code" />
                </Form.Item>
              </Col>
              <Col span={16}>
                <Form.Item label="名稱" required>
                  <Input value={edit.name} onChange={(e) => set({ name: e.target.value })} data-testid="lb-oil-name" />
                </Form.Item>
              </Col>
              <Col span={8}>
                <Form.Item label="種類">
                  <Select value={edit.category} onChange={(v) => set({ category: v })} options={Object.entries(LUBE_CATEGORIES).map(([value, label]) => ({ value, label }))} data-testid="lb-oil-cat" />
                </Form.Item>
              </Col>
              <Col span={8}>
                <Form.Item label="基油">
                  <Select value={edit.base} onChange={(v) => set({ base: v })} options={Object.entries(LUBE_BASES).map(([value, label]) => ({ value, label }))} />
                </Form.Item>
              </Col>
              <Col span={8}>
                {grease ? (
                  <Form.Item label="NLGI 稠度" required>
                    <Select value={edit.nlgi || undefined} onChange={(v) => set({ nlgi: v })} options={LUBE_NLGI.map((v) => ({ value: v, label: v }))} data-testid="lb-oil-nlgi" />
                  </Form.Item>
                ) : (
                  <Form.Item label="ISO VG" required>
                    <InputNumber min={1} value={edit.vg} onChange={(v) => set({ vg: v === null ? null : Number(v) })} style={{ width: "100%" }} data-testid="lb-oil-vg" />
                  </Form.Item>
                )}
              </Col>
              <Col span={8}>
                <Form.Item label="40 °C 黏度（mm²/s）" help={grease ? "油脂填基油黏度" : "空白時用 VG 標稱值"}>
                  <InputNumber min={0} value={edit.nu40} onChange={(v) => set({ nu40: v === null ? null : Number(v) })} style={{ width: "100%" }} data-testid="lb-oil-nu40" />
                </Form.Item>
              </Col>
              <Col span={8}>
                <Form.Item label="100 °C 黏度（mm²/s）">
                  <InputNumber min={0} value={edit.nu100} onChange={(v) => set({ nu100: v === null ? null : Number(v) })} style={{ width: "100%" }} />
                </Form.Item>
              </Col>
              <Col span={8}>
                <Form.Item label="從潤滑選定計算帶入">
                  <Select
                    allowClear
                    placeholder={calcs.length ? "選計算書" : "沒有計算書"}
                    disabled={!calcs.length}
                    onChange={(id) => {
                      const c = calcs.find((x) => x.id === id);
                      if (c) set({ vg: c.vg, nu40: c.nu40, nu100: c.nu100 });
                    }}
                    options={calcs.map((c) => ({ value: c.id, label: `${c.number} ${c.title}（VG ${c.vg ?? "—"}）` }))}
                    data-testid="lb-oil-calc"
                  />
                </Form.Item>
              </Col>
              <Col span={12}>
                <Form.Item label="廠牌">
                  <Input value={edit.maker} onChange={(e) => set({ maker: e.target.value })} data-testid="lb-oil-maker" />
                </Form.Item>
              </Col>
              <Col span={12}>
                <Form.Item label="型號">
                  <Input value={edit.model} onChange={(e) => set({ model: e.target.value })} data-testid="lb-oil-model" />
                </Form.Item>
              </Col>
              <Col span={24}>
                <Form.Item label="替代品">
                  <Select
                    mode="multiple"
                    value={edit.alternates}
                    onChange={(v) => set({ alternates: v })}
                    options={(rows ?? []).filter((o) => o.id !== edit.id).map((o) => ({ value: o.id, label: o.label }))}
                    data-testid="lb-oil-alts"
                  />
                </Form.Item>
              </Col>
              <Col span={18}>
                <Form.Item label="備註">
                  <Input value={edit.note} onChange={(e) => set({ note: e.target.value })} />
                </Form.Item>
              </Col>
              <Col span={6}>
                <Form.Item label=" ">
                  <Checkbox checked={edit.active} onChange={(e) => set({ active: e.target.checked })}>
                    使用中
                  </Checkbox>
                </Form.Item>
              </Col>
            </Row>
          </Form>
        )}
      </Modal>
    </Card>
  );
}
