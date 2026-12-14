"use client";

import { DeleteOutlined, DownloadOutlined, EditOutlined, ExperimentOutlined, PlusOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Checkbox, Col, Empty, Form, Input, InputNumber, Modal, Popconfirm, Radio, Row, Select, Space, Statistic, Switch, Table, Tabs, Tag, Typography } from "antd";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import { DfmProgress, fmtIndex, ProcessTags, RateBars, ReviewStatusTag, SeverityTag } from "@/components/DfmParts";
import {
  api,
  authUrl,
  DFM_CHECKS,
  DFM_PROCESSES,
  DFM_SEVERITY,
  DFM_SUBMIT_MODES,
  type DfaAnalysis,
  type DfmProcess,
  type DfmReview,
  type DfmRule,
  type DfmStats,
} from "@/lib/api";
import { useCurrentUser } from "@/lib/session";

const PROC_OPTS = Object.entries(DFM_PROCESSES).map(([value, label]) => ({ value, label }));
const MAT_CATS = ["碳鋼", "合金鋼", "不鏽鋼", "鋁合金", "銅合金", "鑄鐵", "塑膠", "其他"];
const docLink = (d: { id: number; full_number: string; title: string }) => (
  <Space direction="vertical" size={0}>
    <Link href={`/documents/${d.id}?tab=dfm`}>{d.full_number}</Link>
    <Typography.Text type="secondary" style={{ fontSize: 12 }}>
      {d.title}
    </Typography.Text>
  </Space>
);

function Reviews() {
  const { message } = App.useApp();
  const [rows, setRows] = useState<DfmReview[] | null>(null);
  const [status, setStatus] = useState("");
  const [process, setProcess] = useState<string | undefined>();
  const [hasNg, setHasNg] = useState(false);
  useEffect(() => {
    const sp = new URLSearchParams();
    if (status) sp.set("status", status);
    if (process) sp.set("process", process);
    if (hasNg) sp.set("has_ng", "true");
    setRows(null);
    api<{ items: DfmReview[] }>(`/api/dfm/reviews?${sp}`)
      .then((r) => setRows(r.items))
      .catch((e) => {
        message.error(e.message);
        setRows([]);
      });
  }, [status, process, hasNg, message]);
  return (
    <>
      <Space wrap style={{ marginBottom: 12 }}>
        <Radio.Group
          optionType="button"
          value={status}
          onChange={(e) => setStatus(e.target.value)}
          options={[
            { value: "", label: "全部" },
            { value: "draft", label: "填寫中" },
            { value: "completed", label: "已完成" },
            { value: "stale", label: "需重新檢查" },
          ]}
        />
        <Select allowClear placeholder="製程" style={{ width: 160 }} value={process} onChange={setProcess} options={PROC_OPTS} />
        <Checkbox checked={hasNg} onChange={(e) => setHasNg(e.target.checked)}>
          有不符合
        </Checkbox>
      </Space>
      <Table<DfmReview>
        rowKey="id"
        size="small"
        loading={rows === null}
        dataSource={rows ?? []}
        data-testid="dfm-review-list"
        locale={{ emptyText: "沒有 DFM 檢查。在文件頁「DFM／DFA」分頁開始檢查。" }}
        columns={[
          { title: "文件", width: 220, render: (_, r) => docLink(r.document) },
          { title: "版次", dataIndex: "version_label", width: 70 },
          { title: "製程", render: (_, r) => <ProcessTags processes={r.processes} /> },
          { title: "狀態", width: 170, render: (_, r) => <ReviewStatusTag status={r.status} stale={r.stale} /> },
          { title: "進度", width: 380, render: (_, r) => <DfmProgress counts={r.counts} width={100} /> },
          { title: "建立者", width: 90, render: (_, r) => r.created_by?.display_name },
        ]}
      />
    </>
  );
}

function DfaList() {
  const { message } = App.useApp();
  const [rows, setRows] = useState<DfaAnalysis[] | null>(null);
  useEffect(() => {
    api<{ items: DfaAnalysis[] }>("/api/dfa")
      .then((r) => setRows(r.items))
      .catch((e) => {
        message.error(e.message);
        setRows([]);
      });
  }, [message]);
  return (
    <Table<DfaAnalysis>
      rowKey="id"
      size="small"
      loading={rows === null}
      dataSource={rows ?? []}
      data-testid="dfa-list"
      locale={{ emptyText: "沒有 DFA 分析。在組立文件的「DFM／DFA」分頁從 BOM 建立。" }}
      columns={[
        { title: "組立", width: 220, render: (_, a) => docLink(a.document) },
        { title: "版次", dataIndex: "version_label", width: 70 },
        {
          title: "狀態",
          width: 150,
          render: (_, a) => <ReviewStatusTag status={a.status} />,
        },
        { title: "零件數", width: 80, align: "right", render: (_, a) => a.totals.parts },
        { title: "理論最少", width: 80, align: "right", render: (_, a) => a.totals.theoretical_min },
        { title: "可刪減", width: 80, align: "right", render: (_, a) => a.totals.removable },
        { title: "緊固件", width: 80, align: "right", render: (_, a) => a.totals.fasteners },
        { title: "組裝秒數", width: 90, align: "right", render: (_, a) => a.totals.seconds?.toFixed(1) },
        { title: "DFA 指標", width: 90, align: "right", render: (_, a) => <strong>{fmtIndex(a.totals.index)}</strong> },
        { title: "建立者", width: 90, render: (_, a) => a.created_by?.display_name },
      ]}
    />
  );
}

function Stats() {
  const { message } = App.useApp();
  const [s, setS] = useState<DfmStats | null>(null);
  useEffect(() => {
    api<DfmStats>("/api/dfm/stats")
      .then(setS)
      .catch((e) => message.error(e.message));
  }, [message]);
  if (!s) return null;
  return (
    <Space direction="vertical" size={20} style={{ width: "100%" }} data-testid="dfm-stats">
      <Space style={{ width: "100%", justifyContent: "space-between" }}>
        <Row gutter={32}>
          <Col>
            <Statistic title="DFM 檢查" value={s.reviews.total} suffix="份" />
          </Col>
          <Col>
            <Statistic title="填寫中" value={s.reviews.draft} suffix="份" />
          </Col>
          <Col>
            <Statistic title="已完成" value={s.reviews.completed} suffix="份" />
          </Col>
          <Col>
            <Statistic title="需重新檢查" value={s.reviews.stale} suffix="份" valueStyle={s.reviews.stale ? { color: "#d46b08" } : undefined} />
          </Col>
          <Col>
            <Statistic title="DFA 分析" value={s.dfa.length} suffix="個組立" />
          </Col>
        </Row>
        <Button icon={<DownloadOutlined />} href={authUrl("/api/dfm/stats.xlsx")} data-testid="dfm-stats-export">
          匯出 Excel
        </Button>
      </Space>
      <Row gutter={[24, 24]}>
        <Col xs={24} xl={14}>
          <Card size="small" title="常見缺失：各規則不符合率（前 15 項）">
            {s.rules.length ? (
              <RateBars
                testid="dfm-rule-bars"
                rows={s.rules.slice(0, 15).map((g) => ({
                  key: g.code,
                  label: (
                    <span>
                      <Typography.Text strong>{g.code}</Typography.Text> {g.title}
                    </span>
                  ),
                  tip: `${DFM_PROCESSES[g.process]}｜${DFM_SEVERITY[g.severity]?.label ?? ""}：判定 ${g.judged} 次，不符合 ${g.ng} 次（自動判定 ${g.auto_ng} 次），不適用 ${g.na} 次`,
                  rate: g.rate,
                  ng: g.ng,
                  judged: g.judged,
                }))}
              />
            ) : (
              <Empty description="還沒有判定紀錄" />
            )}
          </Card>
        </Col>
        <Col xs={24} xl={10}>
          <Card size="small" title="各製程不符合率">
            {s.processes.length ? (
              <RateBars
                testid="dfm-process-bars"
                rows={s.processes.map((g) => ({
                  key: g.process,
                  label: g.label,
                  tip: `${g.label}：${g.reviews} 份檢查，判定 ${g.judged} 項，不符合 ${g.ng} 項`,
                  rate: g.rate,
                  ng: g.ng,
                  judged: g.judged,
                }))}
              />
            ) : (
              <Empty description="還沒有判定紀錄" />
            )}
          </Card>
        </Col>
      </Row>
      <Card size="small" title="DFA 指標（每個組立最新一份，及歷次分析）">
        <Table
          rowKey="id"
          size="small"
          pagination={false}
          dataSource={s.dfa}
          data-testid="dfa-stats"
          locale={{ emptyText: "還沒有 DFA 分析" }}
          columns={[
            { title: "組立", width: 220, render: (_, a) => docLink(a.document) },
            { title: "零件數", width: 80, align: "right", render: (_, a) => a.totals.parts },
            { title: "理論最少", width: 80, align: "right", render: (_, a) => a.totals.theoretical_min },
            { title: "緊固件", width: 80, align: "right", render: (_, a) => a.totals.fasteners },
            { title: "組裝秒數", width: 90, align: "right", render: (_, a) => a.totals.seconds?.toFixed(1) },
            {
              title: "歷次指標",
              render: (_, a) => (
                <Space wrap size={4}>
                  {a.trend.map((t, i) => (
                    <span key={t.id}>
                      {i > 0 && <Typography.Text type="secondary">→ </Typography.Text>}
                      <Tag style={{ marginInlineEnd: 0 }}>
                        {t.version_label}：{fmtIndex(t.index)}
                      </Tag>
                    </span>
                  ))}
                </Space>
              ),
            },
          ]}
        />
      </Card>
    </Space>
  );
}

function parseParams(text: string) {
  const out: Record<string, string> = {};
  for (const part of text.split(/[,，、\s]+/)) {
    const [k, v] = part.split(/[=:：]/);
    if (k && v !== undefined) out[k.trim()] = v.trim();
  }
  return out;
}

function RuleModal({ rule, open, onClose, onSaved }: { rule: DfmRule | null; open: boolean; onClose: () => void; onSaved: () => void }) {
  const { message } = App.useApp();
  const [form] = Form.useForm();
  const [saving, setSaving] = useState(false);
  const [testParams, setTestParams] = useState("");
  const [test, setTest] = useState<{ auto_result: string; auto_text: string } | null>(null);
  const check = Form.useWatch("check", form) as string | undefined;
  const runTest = async () => {
    try {
      const v = form.getFieldsValue();
      setTest(await api("/api/dfm/rules/test", { method: "POST", json: { ...v, params: parseParams(testParams) } }));
    } catch (e) {
      message.error((e as Error).message);
    }
  };
  return (
    <Modal
      title={rule ? `修改規則 ${rule.code}` : "新增 DFM 規則"}
      open={open}
      width={680}
      onCancel={onClose}
      confirmLoading={saving}
      destroyOnHidden
      okButtonProps={{ "data-testid": "dfm-rule-ok" } as never}
      onOk={async () => {
        const v = await form.validateFields();
        setSaving(true);
        try {
          const body = { ...v, standard_document_id: rule?.standard_document?.id ?? null };
          await api(rule ? `/api/dfm/rules/${rule.id}` : "/api/dfm/rules", { method: rule ? "PUT" : "POST", json: body });
          message.success("已儲存");
          onSaved();
        } catch (e) {
          message.error((e as Error).message);
        } finally {
          setSaving(false);
        }
      }}
    >
      <Form
        form={form}
        layout="vertical"
        preserve={false}
        key={rule?.id ?? "new"}
        initialValues={
          rule ?? { process: "machining", severity: "should", check: "", param: "", ref_param: "", value: null, material_category: "", clause: "", guidance: "" }
        }
      >
        <Row gutter={12}>
          <Col span={8}>
            <Form.Item name="process" label="製程" rules={[{ required: true }]}>
              <Select options={PROC_OPTS} />
            </Form.Item>
          </Col>
          <Col span={6}>
            <Form.Item name="code" label="代號" rules={[{ required: true, message: "請填代號" }]}>
              <Input maxLength={32} data-testid="dfm-rule-code" />
            </Form.Item>
          </Col>
          <Col span={10}>
            <Form.Item name="severity" label="嚴重度">
              <Radio.Group options={Object.entries(DFM_SEVERITY).map(([value, s]) => ({ value, label: s.label }))} />
            </Form.Item>
          </Col>
        </Row>
        <Form.Item name="title" label="檢查項目" rules={[{ required: true, message: "請填項目" }]}>
          <Input maxLength={200} data-testid="dfm-rule-title" />
        </Form.Item>
        <Form.Item name="guidance" label="說明與建議值">
          <Input.TextArea autoSize={{ minRows: 2, maxRows: 4 }} />
        </Form.Item>
        <Row gutter={12}>
          <Col span={10}>
            <Form.Item name="check" label="判定方式" tooltip="參數取自料號的零件族參數；料號沒有參數時改為人工判定">
              <Select options={Object.entries(DFM_CHECKS).map(([value, label]) => ({ value, label }))} data-testid="dfm-rule-check" />
            </Form.Item>
          </Col>
          <Col span={5}>
            <Form.Item name="param" label="參數">
              <Input disabled={!check} placeholder="T" />
            </Form.Item>
          </Col>
          <Col span={5}>
            <Form.Item name="ref_param" label="參考參數">
              <Input disabled={!check?.startsWith("param_ratio")} />
            </Form.Item>
          </Col>
          <Col span={4}>
            <Form.Item name="value" label="門檻">
              <InputNumber disabled={!check} style={{ width: "100%" }} />
            </Form.Item>
          </Col>
        </Row>
        <Row gutter={12}>
          <Col span={10}>
            <Form.Item name="material_category" label="只適用材質">
              <Select allowClear placeholder="全部材質" options={MAT_CATS.map((c) => ({ value: c, label: c }))} />
            </Form.Item>
          </Col>
          <Col span={14}>
            <Form.Item name="clause" label="公司規範條文">
              <Input placeholder={rule?.standard_document ? `規範 ${rule.standard_document.full_number}` : "例如：鈑金設計規範 4.2"} />
            </Form.Item>
          </Col>
        </Row>
        {check && (
          <Alert
            type="info"
            message={
              <Space direction="vertical" style={{ width: "100%" }}>
                <Space>
                  試跑：
                  <Input style={{ width: 260 }} placeholder="參數，例如 T=2, BR=1" value={testParams} onChange={(e) => setTestParams(e.target.value)} data-testid="dfm-rule-test-params" />
                  <Button icon={<ExperimentOutlined />} onClick={runTest} data-testid="dfm-rule-test">
                    試跑
                  </Button>
                </Space>
                {test && (
                  <span data-testid="dfm-rule-test-result">
                    {test.auto_result ? (
                      <Tag color={test.auto_result === "ok" ? "green" : "red"}>{test.auto_result === "ok" ? "符合" : "不符合"}</Tag>
                    ) : (
                      <Tag>人工判定</Tag>
                    )}
                    {test.auto_text}
                  </span>
                )}
              </Space>
            }
          />
        )}
      </Form>
    </Modal>
  );
}

function Rules() {
  const { message } = App.useApp();
  const user = useCurrentUser();
  const admin = user?.role === "admin";
  const [rows, setRows] = useState<DfmRule[] | null>(null);
  const [process, setProcess] = useState<DfmProcess | undefined>();
  const [editing, setEditing] = useState<DfmRule | null | undefined>(undefined);
  const [mode, setMode] = useState<string>("off");
  const load = useCallback(() => {
    api<{ items: DfmRule[] }>(`/api/dfm/rules${process ? `?process=${process}` : ""}`)
      .then((r) => setRows(r.items))
      .catch((e) => message.error(e.message));
  }, [process, message]);
  useEffect(load, [load]);
  useEffect(() => {
    api<{ submit_check: string }>("/api/dfm/settings").then((c) => setMode(c.submit_check));
  }, []);
  const act = async (fn: () => Promise<unknown>, ok: string) => {
    try {
      await fn();
      message.success(ok);
      load();
    } catch (e) {
      message.error((e as Error).message);
    }
  };
  return (
    <Space direction="vertical" size={12} style={{ width: "100%" }}>
      <Card size="small" title="送審檢查">
        <Space wrap>
          <Radio.Group
            value={mode}
            disabled={!admin}
            onChange={(e) =>
              act(async () => {
                const c = await api<{ submit_check: string }>("/api/dfm/settings", { method: "PUT", json: { submit_check: e.target.value } });
                setMode(c.submit_check);
              }, "已更新送審設定")
            }
            options={Object.entries(DFM_SUBMIT_MODES).map(([value, label]) => ({ value, label }))}
            data-testid="dfm-submit-mode"
          />
          <Typography.Text type="secondary">只檢查已建立 DFM 檢查的文件；沒有建立的不擋。</Typography.Text>
        </Space>
      </Card>
      <Space style={{ width: "100%", justifyContent: "space-between" }}>
        <Space>
          <Select allowClear placeholder="全部製程" style={{ width: 180 }} value={process} onChange={setProcess} options={PROC_OPTS} />
          <Typography.Text type="secondary">共 {rows?.length ?? 0} 條</Typography.Text>
        </Space>
        <Space>
          <Button icon={<DownloadOutlined />} href={authUrl("/api/dfm/rules.xlsx")}>
            匯出 Excel
          </Button>
          {admin && (
            <Button type="primary" icon={<PlusOutlined />} onClick={() => setEditing(null)} data-testid="dfm-rule-new">
              新增規則
            </Button>
          )}
        </Space>
      </Space>
      <Table<DfmRule>
        rowKey="id"
        size="small"
        loading={rows === null}
        dataSource={rows ?? []}
        pagination={{ pageSize: 50 }}
        data-testid="dfm-rules"
        columns={[
          { title: "製程", width: 120, render: (_, r) => DFM_PROCESSES[r.process] },
          { title: "代號", dataIndex: "code", width: 70 },
          {
            title: "檢查項目",
            render: (_, r) => (
              <Space direction="vertical" size={0}>
                <span>
                  {r.title} <SeverityTag severity={r.severity} />
                  {r.material_category && <Tag style={{ marginInlineStart: 4 }}>只適用 {r.material_category}</Tag>}
                </span>
                {r.guidance && (
                  <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                    {r.guidance}
                  </Typography.Text>
                )}
              </Space>
            ),
          },
          {
            title: "自動判定",
            width: 190,
            render: (_, r) =>
              r.check ? (
                <Tag color="blue">
                  {r.param}
                  {r.check.startsWith("param_ratio") ? ` ÷ ${r.ref_param}` : ""} {r.check.endsWith("min") ? "≥" : "≤"} {r.value}
                </Tag>
              ) : (
                <Typography.Text type="secondary">人工判定</Typography.Text>
              ),
          },
          { title: "使用", dataIndex: "used", width: 60, align: "right" },
          {
            title: "啟用",
            width: 70,
            render: (_, r) => (
              <Switch
                size="small"
                checked={r.is_active}
                disabled={!admin}
                onChange={(v) =>
                  act(
                    () =>
                      api(`/api/dfm/rules/${r.id}`, {
                        method: "PUT",
                        json: { ...r, standard_document_id: r.standard_document?.id ?? null, is_active: v },
                      }),
                    v ? "已啟用" : "已停用",
                  )
                }
              />
            ),
          },
          ...(admin
            ? [
                {
                  title: "",
                  width: 90,
                  render: (_: unknown, r: DfmRule) => (
                    <Space size={0}>
                      <Button type="text" size="small" icon={<EditOutlined />} onClick={() => setEditing(r)} data-testid={`dfm-rule-edit-${r.code}`} />
                      <Popconfirm
                        title={r.used ? "已被使用過，改為停用？" : "刪除這條規則？"}
                        onConfirm={() =>
                          act(
                            () => api(`/api/dfm/rules/${r.id}`, { method: "DELETE" }),
                            r.used ? "已停用" : "已刪除",
                          )
                        }
                      >
                        <Button type="text" size="small" danger icon={<DeleteOutlined />} />
                      </Popconfirm>
                    </Space>
                  ),
                },
              ]
            : []),
        ]}
      />
      <RuleModal
        rule={editing ?? null}
        open={editing !== undefined}
        onClose={() => setEditing(undefined)}
        onSaved={() => {
          setEditing(undefined);
          load();
        }}
      />
    </Space>
  );
}

function DfmPage() {
  const search = useSearchParams();
  const [tab, setTab] = useState(search.get("tab") ?? "reviews");
  return (
    <Card title="DFM／DFA 設計檢查">
      <Typography.Paragraph type="secondary">
        DFM：依製程（鈑金、機加、車削、焊接、鑄造、塑膠射出）套用檢查規則，能從料號參數判定的項目自動判，其餘逐項確認；不符合的項目要寫改善或說明。
        DFA：依組立 BOM 逐個子件評估必要性與取放、裝入難度，算出理論最少零件數、估計組裝時間與 DFA 指標，列出可合併或可刪除的候選。
      </Typography.Paragraph>
      <Tabs
        activeKey={tab}
        onChange={setTab}
        items={[
          { key: "reviews", label: "DFM 檢查", children: tab === "reviews" ? <Reviews /> : null },
          { key: "dfa", label: "DFA 分析", children: tab === "dfa" ? <DfaList /> : null },
          { key: "stats", label: "統計", children: tab === "stats" ? <Stats /> : null },
          { key: "rules", label: "規則與設定", children: tab === "rules" ? <Rules /> : null },
        ]}
      />
    </Card>
  );
}

export default function Page() {
  return (
    <Suspense>
      <DfmPage />
    </Suspense>
  );
}
