"use client";

import { App, Button, Card, Checkbox, Col, Empty, Form, Radio, Row, Select, Space, Statistic, Switch, Table, Tabs, Tag, Typography } from "antd";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { api, STD_STATUS, type PartClass, type StdCleanupRow, type StdConfig, type StdStats, type StdStatsRow } from "@/lib/api";
import { useCurrentUser } from "@/lib/session";

const PROBLEMS = ["沒有分類", "規格欄空白", "規格與品名或型號不一致", "品名或型號不符命名規則", "標準狀態需更新"];
const fmtV = (v: unknown) => (v === null || v === undefined || v === "" ? "—" : String(v));

function CleanupTab() {
  const { message } = App.useApp();
  const [rows, setRows] = useState<StdCleanupRow[] | null>(null);
  const [classes, setClasses] = useState<PartClass[]>([]);
  const [cls, setCls] = useState<number | undefined>();
  const [problem, setProblem] = useState<string | undefined>();
  const [picked, setPicked] = useState<number[]>([]);
  const [rename, setRename] = useState(true);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    const qs = new URLSearchParams();
    if (cls) qs.set("part_class_id", String(cls));
    if (problem) qs.set("problem", problem);
    const r = await api<{ items: StdCleanupRow[] }>(`/api/std-parts/cleanup?${qs}`);
    setRows(r.items);
    setPicked(r.items.filter((x) => !x.conflicts.length).map((x) => x.part_id));
  }, [cls, problem]);
  useEffect(() => {
    load().catch((e) => message.error(e.message));
  }, [load, message]);
  useEffect(() => {
    api<PartClass[]>("/api/part-classes").then(setClasses);
  }, []);

  const apply = async () => {
    setBusy(true);
    try {
      const r = await api<{ updated: number }>("/api/std-parts/cleanup/apply", {
        method: "POST",
        json: { items: picked.map((part_id) => ({ part_id, rename })) },
      });
      message.success(`已更新 ${r.updated} 筆外購件`);
      load();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <Typography.Paragraph type="secondary">
        從品名與型號解析規格（例如 6205-2RS、M8x20-12.9、TC30x47x7、P20），列出沒有分類、規格空白、規格與文字不一致、不符命名規則的外購件。
        勾選後套用：補分類與空白的規格，可選擇同時依命名規則改品名與型號；規格與文字不一致的只標示，不會自動改，請到外購件頁確認。
      </Typography.Paragraph>
      <Space wrap style={{ marginBottom: 12 }}>
        <Select
          allowClear
          placeholder="全部分類"
          style={{ width: 180 }}
          value={cls}
          onChange={setCls}
          options={classes.map((c) => ({ value: c.id, label: c.name }))}
        />
        <Select
          allowClear
          placeholder="全部問題"
          style={{ width: 220 }}
          value={problem}
          onChange={setProblem}
          options={PROBLEMS.map((p) => ({ value: p, label: p }))}
          data-testid="std-problem"
        />
        <Checkbox checked={rename} onChange={(e) => setRename(e.target.checked)} data-testid="std-rename">
          同時依命名規則改品名與型號
        </Checkbox>
        <Button type="primary" disabled={!picked.length} loading={busy} onClick={apply} data-testid="std-apply">
          套用勾選的 {picked.length} 筆
        </Button>
      </Space>
      <Table<StdCleanupRow>
        rowKey="part_id"
        size="small"
        loading={rows === null}
        dataSource={rows ?? []}
        pagination={{ pageSize: 50, hideOnSinglePage: true }}
        rowSelection={{ selectedRowKeys: picked, onChange: (k) => setPicked(k as number[]) }}
        data-testid="std-cleanup"
        locale={{ emptyText: <Empty description="沒有需要清理的外購件" /> }}
        columns={[
          {
            title: "料號",
            width: 130,
            render: (_, r) => (
              <Link href={`/parts/${r.part_id}`} data-testid={`std-row-${r.part_number}`}>
                {r.part_number}
              </Link>
            ),
          },
          {
            title: "品名／型號",
            width: 220,
            render: (_, r) => (
              <div>
                <div>{r.name}</div>
                {r.model_no && <Typography.Text type="secondary">{r.model_no}</Typography.Text>}
              </div>
            ),
          },
          {
            title: "分類",
            width: 130,
            render: (_, r) => (r.class_suggest ? <Tag color="blue">→ {r.class_suggest.name}</Tag> : r.class_now?.name),
          },
          {
            title: "建議",
            render: (_, r) => (
              <Space direction="vertical" size={2}>
                {r.changes.length > 0 && (
                  <span>
                    補規格：
                    {r.changes.map((c) => (
                      <Tag key={c.key}>
                        {c.label} {fmtV(c.new)}
                      </Tag>
                    ))}
                  </span>
                )}
                {r.conflicts.map((c) => (
                  <Typography.Text type="danger" key={c.key}>
                    {c.label}：規格 {fmtV(c.spec)}，文字是 {fmtV(c.text)}
                  </Typography.Text>
                ))}
                {r.name_suggest && <span>品名 → {r.name_suggest}</span>}
                {r.model_suggest && <span>型號 → {r.model_suggest}</span>}
                {r.issues.map((i) => (
                  <Typography.Text type="warning" key={i}>
                    {i}
                  </Typography.Text>
                ))}
              </Space>
            ),
          },
          {
            title: "標準狀態",
            width: 150,
            render: (_, r) => (
              <Space size={2}>
                <Tag color={STD_STATUS[r.std_now].color}>{STD_STATUS[r.std_now].label}</Tag>
                {r.std_after !== r.std_now && (
                  <>
                    →<Tag color={STD_STATUS[r.std_after].color}>{STD_STATUS[r.std_after].label}</Tag>
                  </>
                )}
              </Space>
            ),
          },
        ]}
      />
    </>
  );
}

function StatsTab() {
  const [s, setS] = useState<StdStats | null>(null);
  useEffect(() => {
    api<StdStats>("/api/std-parts/stats").then(setS);
  }, []);
  if (!s) return <Card loading bordered={false} />;
  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Row gutter={16}>
        <Col span={6}>
          <Statistic title="使用中的外購件" value={s.total.all} />
        </Col>
        <Col span={6}>
          <Statistic title="標準" value={s.total.standard} />
        </Col>
        <Col span={6}>
          <Statistic title="非標準" value={s.total.nonstandard} />
        </Col>
        <Col span={6}>
          <Statistic title="標準率（已檢查）" value={s.total.rate ?? "—"} suffix={s.total.rate != null ? "%" : undefined} />
        </Col>
      </Row>
      <Table<StdStatsRow>
        rowKey={(r) => r.class_id ?? 0}
        size="small"
        pagination={false}
        dataSource={s.classes}
        data-testid="std-stats"
        columns={[
          {
            title: "分類",
            render: (_, r) => (
              <Space size={4}>
                {r.class_name}
                {!r.has_std && r.class_id && <Tag>未設標準</Tag>}
              </Space>
            ),
          },
          { title: "總數", dataIndex: "total", width: 80, align: "right" },
          { title: "標準", dataIndex: "standard", width: 80, align: "right" },
          { title: "非標準", dataIndex: "nonstandard", width: 80, align: "right" },
          { title: "未檢查", dataIndex: "unchecked", width: 80, align: "right" },
          {
            title: "標準率",
            width: 200,
            render: (_, r) =>
              r.rate == null ? (
                "—"
              ) : (
                <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                  <div style={{ flex: 1, height: 8, background: "#f1f3f5", borderRadius: 4 }}>
                    <div style={{ width: `${r.rate}%`, height: 8, background: "#2f9e44", borderRadius: "0 4px 4px 0" }} />
                  </div>
                  <span style={{ width: 48, textAlign: "right" }}>{r.rate}%</span>
                </div>
              ),
          },
        ]}
      />
      <Card size="small" title={`非標準件與原因（${s.nonstandard.length}）`}>
        <Table
          rowKey="part_id"
          size="small"
          pagination={{ pageSize: 20, hideOnSinglePage: true }}
          dataSource={s.nonstandard}
          columns={[
            { title: "料號", width: 140, render: (_, r) => <Link href={`/parts/${r.part_id}`}>{r.part_number}</Link> },
            { title: "品名", dataIndex: "name" },
            { title: "分類", dataIndex: "class_name", width: 140 },
            { title: "原因", dataIndex: "reason" },
          ]}
        />
      </Card>
    </Space>
  );
}

function ConfigTab({ admin }: { admin: boolean }) {
  const { message } = App.useApp();
  const [form] = Form.useForm<StdConfig>();
  useEffect(() => {
    api<StdConfig>("/api/std-parts/config").then((c) => form.setFieldsValue(c));
  }, [form]);
  const save = async () => {
    try {
      await api("/api/std-parts/config", { method: "PUT", json: form.getFieldsValue() });
      message.success("已儲存");
    } catch (e) {
      message.error((e as Error).message);
    }
  };
  return (
    <Form form={form} layout="vertical" style={{ maxWidth: 640 }} disabled={!admin}>
      <Form.Item name="on_nonstandard" label="新增或修改外購件時，規格不在標準系列或尺寸組合">
        <Radio.Group data-testid="std-mode">
          <Space direction="vertical">
            <Radio value="warn">提醒並要求填寫非標準原因（建議）</Radio>
            <Radio value="block">只有管理員可以建立非標準件</Radio>
          </Space>
        </Radio.Group>
      </Form.Item>
      <Form.Item name="require_reason" label="非標準件必須填原因" valuePropName="checked">
        <Switch />
      </Form.Item>
      <Typography.Paragraph type="secondary">
        標準系列、尺寸組合與命名規則在「外購件分類」設定；沒有設定任何標準的分類與沒有分類的外購件不檢查。
      </Typography.Paragraph>
      {admin && (
        <Button type="primary" onClick={save} data-testid="std-config-save">
          儲存
        </Button>
      )}
    </Form>
  );
}

export default function StdPartsPage() {
  const me = useCurrentUser();
  const admin = me.role === "admin";
  return (
    <Card title="標準件規格化" extra={admin && <Link href="/part-classes">外購件分類（標準系列與命名規則）</Link>}>
      <Tabs
        destroyOnHidden
        items={[
          ...(admin ? [{ key: "cleanup", label: "規格清理", children: <CleanupTab /> }] : []),
          { key: "stats", label: "標準率統計", children: <StatsTab /> },
          { key: "config", label: "設定", children: <ConfigTab admin={admin} /> },
        ]}
      />
    </Card>
  );
}
