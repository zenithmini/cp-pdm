"use client";

import { DeleteOutlined, DownloadOutlined, EditOutlined, ExperimentOutlined, PlusOutlined, ReloadOutlined, WarningOutlined } from "@ant-design/icons";
import {
  Alert,
  App,
  Button,
  Card,
  Col,
  Empty,
  Form,
  Input,
  InputNumber,
  Modal,
  Popconfirm,
  Row,
  Select,
  Space,
  Statistic,
  Switch,
  Table,
  Tabs,
  Tag,
  Tooltip,
  Typography,
} from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useRef, useState } from "react";
import { AnnotationSummary, FindingTable } from "@/components/DocAnnotations";
import {
  ANNOTATION_STATUS,
  api,
  type AnnotationGroup,
  type AnnotationPending,
  type AnnotationStats,
  type AnnotationTestResult,
  type AnnotationUsage,
  type Doc,
  type DrawingRule,
  type DrawingRuleKind,
} from "@/lib/api";
import { useCurrentUser } from "@/lib/session";

const BAR = "#257de0";
const MODES = [
  { value: "off", label: "不檢查" },
  { value: "warn", label: "送審時提示" },
  { value: "block", label: "有錯誤不能送審" },
];
const KIND_HELP: Record<DrawingRuleKind, string> = {
  require: "圖面一定要出現的文字，例如一般公差註記",
  forbid: "圖面不能出現的文字，例如 ▽、Rmax、作廢的舊規範編號",
  allowed: "抽出的粗糙度、配合或螺紋必須在允許清單內",
  if_then: "出現 A 時一定也要出現 B，例如淬火 → HRC",
  tolerance_min: "± 公差小於門檻時提示，現場可能做不到",
  material_match: "圖面寫的材質代號要和料號主檔材質一致",
};
const VALUE_HINT: Record<string, string> = {
  roughness: "例如 Ra0.8、Ra1.6、Ra3.2",
  fit: "例如 H7、h6、g6（大小寫有別）",
  thread: "例如 M6、M8、M8×1（只寫 M8 代表粗牙）",
};

/** 單選文件（遠端搜尋）。 */
function DocSelect({
  value,
  onChange,
  docType,
  initial,
  placeholder,
  testid,
}: {
  value?: number | null;
  onChange?: (v: number | null) => void;
  docType?: string;
  initial?: { id: number; full_number: string; title: string } | null;
  placeholder?: string;
  testid?: string;
}) {
  const [options, setOptions] = useState<{ value: number; label: string }[]>(
    initial ? [{ value: initial.id, label: `${initial.full_number} ${initial.title}` }] : [],
  );
  const timer = useRef<ReturnType<typeof setTimeout>>();
  const search = (q: string) => {
    clearTimeout(timer.current);
    timer.current = setTimeout(async () => {
      const sp = new URLSearchParams({ limit: "30", include_obsolete: "false" });
      if (q) sp.set("q", q);
      if (docType) sp.set("doc_type", docType);
      const page = await api<{ items: Doc[] }>(`/api/documents?${sp}`);
      setOptions(page.items.map((d) => ({ value: d.id, label: `${d.doc_number ?? ""}${d.revision_in_number ? d.revision : ""} ${d.title}` })));
    }, 250);
  };
  return (
    <Select
      data-testid={testid}
      showSearch
      allowClear
      value={value ?? undefined}
      onChange={(v) => onChange?.(v ?? null)}
      onSearch={search}
      onDropdownVisibleChange={(o) => o && options.length <= 1 && search("")}
      filterOption={false}
      options={options}
      placeholder={placeholder}
      style={{ width: "100%" }}
    />
  );
}

function ruleContent(r: DrawingRule) {
  switch (r.kind) {
    case "require":
    case "forbid":
      return <Typography.Text code>{r.pattern}</Typography.Text>;
    case "if_then":
      return (
        <span>
          <Typography.Text code>{r.pattern}</Typography.Text> → <Typography.Text code>{r.pattern_b}</Typography.Text>
        </span>
      );
    case "allowed":
      return (
        <span>
          {r.category_label}：{r.values.join("、")}
        </span>
      );
    case "tolerance_min":
      return <span>± 公差 &lt; {r.threshold} mm</span>;
    case "material_match":
      return <span>圖面材質 = 料號材質</span>;
  }
}

function TestResult({ r }: { r: AnnotationTestResult }) {
  const st = ANNOTATION_STATUS[r.status];
  return (
    <div data-testid="test-result" style={{ marginTop: 12 }}>
      <Space style={{ marginBottom: 8 }}>
        <Tag color={st.color}>{st.label}</Tag>
        <Typography.Text type="secondary">
          {r.document ? `${r.document.full_number} ${r.document.title}・` : ""}命中 {r.findings.length} 項
        </Typography.Text>
      </Space>
      {r.findings.length > 0 && <FindingTable findings={r.findings} />}
      <div style={{ marginTop: 8 }}>
        <AnnotationSummary a={r.annotations} />
      </div>
    </div>
  );
}

function RuleModal({ open, rule, onClose, onSaved }: { open: boolean; rule: DrawingRule | null; onClose: () => void; onSaved: () => void }) {
  const { message } = App.useApp();
  const [form] = Form.useForm();
  const kind = Form.useWatch("kind", form) as DrawingRuleKind | undefined;
  const category = Form.useWatch("category", form) as string | undefined;
  const [saving, setSaving] = useState(false);
  const [testText, setTestText] = useState("");
  const [result, setResult] = useState<AnnotationTestResult | null>(null);

  useEffect(() => {
    if (open) {
      setResult(null);
      setTestText("");
    }
  }, [open]);

  function body(v: Record<string, unknown>) {
    return { ...v, values: v.values ?? [], standard_document_id: v.standard_document_id ?? null };
  }

  async function save() {
    const v = await form.validateFields();
    setSaving(true);
    try {
      await api(rule ? `/api/drawing-standards/rules/${rule.id}` : "/api/drawing-standards/rules", {
        method: rule ? "PUT" : "POST",
        json: body(v),
      });
      message.success(rule ? "已修改規則" : "已新增規則");
      onSaved();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  async function test() {
    const v = form.getFieldsValue();
    try {
      setResult(await api<AnnotationTestResult>("/api/drawing-standards/test", { method: "POST", json: { rule: body(v), text: testText } }));
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  return (
    <Modal
      title={rule ? `修改規則 ${rule.code}` : "新增標註規則"}
      open={open}
      onOk={save}
      okText="儲存"
      confirmLoading={saving}
      okButtonProps={{ "data-testid": "rule-save" } as never}
      onCancel={onClose}
      width={760}
      destroyOnHidden
    >
      <Form
        form={form}
        layout="vertical"
        preserve={false}
        initialValues={
          rule ?? { kind: "allowed", category: "roughness", level: "warning", active: true, values: [] }
        }
      >
        <Row gutter={12}>
          <Col span={8}>
            <Form.Item name="code" label="代碼" rules={[{ required: true, message: "請填寫代碼" }]}>
              <Input placeholder="例如 RA_STD" maxLength={40} data-testid="rule-code" />
            </Form.Item>
          </Col>
          <Col span={16}>
            <Form.Item name="name" label="名稱" rules={[{ required: true, message: "請填寫名稱" }]}>
              <Input maxLength={200} data-testid="rule-name" />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item name="kind" label="種類" extra={kind ? KIND_HELP[kind] : undefined}>
              <Select
                data-testid="rule-kind"
                options={(Object.keys(KIND_HELP) as DrawingRuleKind[]).map((k) => ({
                  value: k,
                  label: { require: "必須出現", forbid: "不能出現", allowed: "允許清單", if_then: "出現 A 須有 B", tolerance_min: "公差下限", material_match: "材質一致" }[k],
                }))}
              />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item name="level" label="等級">
              <Select
                options={[
                  { value: "error", label: "錯誤（可設定擋下送審）" },
                  { value: "warning", label: "提示" },
                ]}
              />
            </Form.Item>
          </Col>
          {kind === "allowed" && (
            <>
              <Col span={8}>
                <Form.Item name="category" label="標註類別">
                  <Select
                    data-testid="rule-category"
                    options={[
                      { value: "roughness", label: "表面粗糙度" },
                      { value: "fit", label: "配合公差" },
                      { value: "thread", label: "螺紋" },
                    ]}
                  />
                </Form.Item>
              </Col>
              <Col span={16}>
                <Form.Item name="values" label="允許的值" extra={category ? VALUE_HINT[category] : undefined} rules={[{ required: true, message: "請填寫允許的值" }]}>
                  <Select mode="tags" tokenSeparators={[",", "、", " "]} open={false} data-testid="rule-values" />
                </Form.Item>
              </Col>
            </>
          )}
          {(kind === "require" || kind === "forbid" || kind === "if_then") && (
            <Col span={kind === "if_then" ? 12 : 24}>
              <Form.Item
                name="pattern"
                label={kind === "if_then" ? "A：出現這些文字時" : "比對文字（正規表示式，用 | 分隔多個）"}
                rules={[{ required: true, message: "請填寫" }]}
              >
                <Input placeholder={kind === "forbid" ? "▽|Rmax" : kind === "if_then" ? "淬火|滲碳|氮化" : "ISO\\s*2768|JIS\\s*B\\s*0405"} data-testid="rule-pattern" />
              </Form.Item>
            </Col>
          )}
          {kind === "if_then" && (
            <Col span={12}>
              <Form.Item name="pattern_b" label="B：就要也出現" rules={[{ required: true, message: "請填寫" }]}>
                <Input placeholder="HRC|HV" />
              </Form.Item>
            </Col>
          )}
          {kind === "tolerance_min" && (
            <Col span={12}>
              <Form.Item name="threshold" label="公差下限（mm）" rules={[{ required: true, message: "請填寫" }]}>
                <InputNumber min={0.0001} step={0.001} style={{ width: "100%" }} />
              </Form.Item>
            </Col>
          )}
          <Col span={24}>
            <Form.Item name="message" label="說明（顯示給設計者）">
              <Input maxLength={500} />
            </Form.Item>
          </Col>
          <Col span={14}>
            <Form.Item name="standard_document_id" label="依據規範文件">
              <DocSelect docType="standard" initial={rule?.standard ?? null} placeholder="搜尋設計規範" testid="rule-standard" />
            </Form.Item>
          </Col>
          <Col span={10}>
            <Form.Item name="clause" label="條文">
              <Input maxLength={500} placeholder="例如 4.2 表面粗糙度" data-testid="rule-clause" />
            </Form.Item>
          </Col>
          <Col span={8}>
            <Form.Item name="seq" label="排序">
              <InputNumber style={{ width: "100%" }} />
            </Form.Item>
          </Col>
          <Col span={8}>
            <Form.Item name="active" label="啟用" valuePropName="checked">
              <Switch />
            </Form.Item>
          </Col>
        </Row>
      </Form>
      <Card size="small" title="試跑這條規則" style={{ marginTop: 4 }}>
        <Input.TextArea
          rows={3}
          value={testText}
          onChange={(e) => setTestText(e.target.value)}
          placeholder="貼上一段圖面文字，例如：Ø20H7 Ra2.5 未註公差依 ISO 2768-m"
          data-testid="rule-test-text"
        />
        <Button style={{ marginTop: 8 }} icon={<ExperimentOutlined />} onClick={test} data-testid="rule-test">
          試跑
        </Button>
        {result && <TestResult r={result} />}
      </Card>
    </Modal>
  );
}

function RulesTab() {
  const { message } = App.useApp();
  const user = useCurrentUser();
  const isAdmin = user.role === "admin";
  const [rules, setRules] = useState<DrawingRule[]>([]);
  const [mode, setMode] = useState("warn");
  const [editing, setEditing] = useState<DrawingRule | null>(null);
  const [open, setOpen] = useState(false);
  const [testText, setTestText] = useState("");
  const [testDoc, setTestDoc] = useState<number | null>(null);
  const [result, setResult] = useState<AnnotationTestResult | null>(null);

  const load = useCallback(async () => {
    const r = await api<{ rules: DrawingRule[]; mode: string }>("/api/drawing-standards/rules");
    setRules(r.rules);
    setMode(r.mode);
  }, []);
  useEffect(() => {
    load().catch(() => undefined);
  }, [load]);

  async function patch(r: DrawingRule, data: Partial<DrawingRule>) {
    try {
      await api(`/api/drawing-standards/rules/${r.id}`, { method: "PUT", json: data });
      await load();
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  async function saveMode(m: string) {
    try {
      await api("/api/drawing-standards/settings", { method: "PUT", json: { mode: m } });
      setMode(m);
      message.success("已修改送審設定");
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  async function recheckAll() {
    try {
      const r = await api<{ scheduled: number }>("/api/drawing-standards/recheck-all", { method: "POST" });
      message.success(r.scheduled ? `已排入 ${r.scheduled} 張圖面重新檢查` : "所有圖面的檢查結果都是最新的");
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  async function runAll() {
    try {
      setResult(
        await api<AnnotationTestResult>("/api/drawing-standards/test", {
          method: "POST",
          json: testDoc ? { document_id: testDoc } : { text: testText },
        }),
      );
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  return (
    <>
      <Space wrap style={{ marginBottom: 12, width: "100%", justifyContent: "space-between" }}>
        <Space wrap>
          <span>送審時：</span>
          <Select value={mode} options={MODES} onChange={saveMode} disabled={!isAdmin} style={{ width: 170 }} data-testid="std-mode" />
        </Space>
        {isAdmin && (
          <Space>
            <Button icon={<ReloadOutlined />} onClick={recheckAll} data-testid="std-recheck-all">
              重新檢查全部圖面
            </Button>
            <Button
              type="primary"
              icon={<PlusOutlined />}
              onClick={() => {
                setEditing(null);
                setOpen(true);
              }}
              data-testid="rule-add"
            >
              新增規則
            </Button>
          </Space>
        )}
      </Space>
      <Table<DrawingRule>
        rowKey="id"
        size="small"
        pagination={false}
        dataSource={rules}
        data-testid="rules-table"
        columns={[
          { title: "代碼", dataIndex: "code", width: 110 },
          { title: "名稱", dataIndex: "name", width: 150 },
          { title: "種類", dataIndex: "kind_label", width: 110 },
          { title: "內容", render: (_, r) => ruleContent(r) },
          {
            title: "等級",
            width: 70,
            render: (_, r) => <Tag color={r.level === "error" ? "red" : "orange"}>{r.level === "error" ? "錯誤" : "提示"}</Tag>,
          },
          {
            title: "依據",
            width: 180,
            render: (_, r) =>
              r.standard || r.clause ? (
                <Space direction="vertical" size={0}>
                  {r.standard && <Link href={`/documents/${r.standard.id}`}>{r.standard.full_number || r.standard.title}</Link>}
                  {r.clause && <Typography.Text type="secondary" style={{ fontSize: 12 }}>{r.clause}</Typography.Text>}
                </Space>
              ) : (
                "—"
              ),
          },
          {
            title: "啟用",
            width: 70,
            render: (_, r) => <Switch size="small" checked={r.active} disabled={!isAdmin} onChange={(v) => patch(r, { active: v })} />,
          },
          ...(isAdmin
            ? [
                {
                  title: "",
                  width: 90,
                  render: (_: unknown, r: DrawingRule) => (
                    <Space>
                      <Button
                        size="small"
                        type="text"
                        icon={<EditOutlined />}
                        onClick={() => {
                          setEditing(r);
                          setOpen(true);
                        }}
                        data-testid={`rule-edit-${r.code}`}
                      />
                      <Popconfirm
                        title={`刪除規則 ${r.code}？`}
                        onConfirm={async () => {
                          await api(`/api/drawing-standards/rules/${r.id}`, { method: "DELETE" });
                          await load();
                        }}
                      >
                        <Button size="small" type="text" danger icon={<DeleteOutlined />} />
                      </Popconfirm>
                    </Space>
                  ),
                },
              ]
            : []),
        ]}
      />
      <Card size="small" title="用全部啟用的規則試跑" style={{ marginTop: 16 }}>
        <Row gutter={12}>
          <Col xs={24} md={14}>
            <Input.TextArea
              rows={3}
              value={testText}
              onChange={(e) => setTestText(e.target.value)}
              placeholder="貼上一段圖面文字"
              disabled={!!testDoc}
              data-testid="std-test-text"
            />
          </Col>
          <Col xs={24} md={10}>
            <DocSelect value={testDoc} onChange={setTestDoc} docType="drawing_2d" placeholder="或選一張 2D 圖面" testid="std-test-doc" />
            <Button style={{ marginTop: 8 }} icon={<ExperimentOutlined />} onClick={runAll} data-testid="std-test">
              試跑
            </Button>
          </Col>
        </Row>
        {result && <TestResult r={result} />}
      </Card>
      <RuleModal
        open={open}
        rule={editing}
        onClose={() => setOpen(false)}
        onSaved={() => {
          setOpen(false);
          load();
        }}
      />
    </>
  );
}

/** 水平長條：單一色系，非允許值另外加圖示與文字標記。 */
function UsageBars({ rows, testid }: { rows: AnnotationUsage[]; testid: string }) {
  if (!rows.length) return <Empty description="還沒有資料" image={Empty.PRESENTED_IMAGE_SIMPLE} />;
  const max = Math.max(...rows.map((r) => r.count));
  return (
    <div data-testid={testid} role="table">
      {rows.slice(0, 20).map((r) => (
        <Tooltip
          key={r.value}
          title={
            <div>
              <div>
                {r.value}：{r.count} 張圖面{r.allowed === false ? "（不在允許清單）" : ""}
              </div>
              {r.documents.slice(0, 8).map((d) => (
                <div key={d.id}>
                  {d.full_number} {d.title}
                </div>
              ))}
              {r.documents.length > 8 && <div>…</div>}
            </div>
          }
        >
          <div role="row" style={{ display: "flex", alignItems: "center", gap: 8, padding: "3px 0" }}>
            <div role="cell" style={{ width: 70, textAlign: "right", fontVariantNumeric: "tabular-nums" }}>
              {r.value}
            </div>
            <div style={{ flex: 1, display: "flex", alignItems: "center", gap: 6 }}>
              <div
                style={{
                  height: 12,
                  width: `${Math.max(2, (r.count / max) * 100)}%`,
                  background: BAR,
                  borderRadius: "0 4px 4px 0",
                }}
              />
              <span role="cell" style={{ fontVariantNumeric: "tabular-nums", color: "rgba(0,0,0,0.65)" }}>
                {r.count}
              </span>
              {r.allowed === false && (
                <Typography.Text type="secondary" style={{ fontSize: 12, whiteSpace: "nowrap" }} data-testid={`${testid}-bad-${r.value}`}>
                  <WarningOutlined style={{ color: "#d4380d" }} /> 不在允許清單
                </Typography.Text>
              )}
            </div>
          </div>
        </Tooltip>
      ))}
      {rows.length > 20 && <Typography.Text type="secondary">另有 {rows.length - 20} 種</Typography.Text>}
    </div>
  );
}

function GroupTable({ rows, title }: { rows: AnnotationGroup[]; title: string }) {
  return (
    <Table<AnnotationGroup>
      rowKey="name"
      size="small"
      pagination={{ pageSize: 10, hideOnSinglePage: true }}
      dataSource={rows}
      columns={[
        { title, dataIndex: "name" },
        { title: "圖面", dataIndex: "drawings", width: 70, align: "right" },
        { title: "錯誤", dataIndex: "errors", width: 70, align: "right" },
        { title: "提示", dataIndex: "warnings", width: 70, align: "right" },
        { title: "已放行", dataIndex: "waived", width: 80, align: "right" },
      ]}
    />
  );
}

function StatsTab() {
  const [s, setS] = useState<AnnotationStats | null>(null);
  useEffect(() => {
    api<AnnotationStats>("/api/drawing-standards/stats").then(setS).catch(() => setS(null));
  }, []);
  if (!s) return null;
  const cov = s.checked ? Math.round((s.general_tol.with / s.checked) * 100) : 0;
  return (
    <div data-testid="std-stats">
      <Space style={{ width: "100%", justifyContent: "space-between", marginBottom: 12 }} wrap>
        <Typography.Text type="secondary">範圍：所有未作廢 2D 圖面的最新版（數字是用到的圖面張數）</Typography.Text>
        <Button icon={<DownloadOutlined />} href="/api/drawing-standards/stats.xlsx">
          匯出 Excel
        </Button>
      </Space>
      <Row gutter={16} style={{ marginBottom: 16 }}>
        <Col xs={12} md={6}>
          <Statistic title="2D 圖面" value={s.drawings} />
        </Col>
        <Col xs={12} md={6}>
          <Statistic title="已檢查" value={s.checked} />
        </Col>
        <Col xs={12} md={6}>
          <Statistic title="一般公差註記覆蓋率" value={cov} suffix="%" />
        </Col>
        <Col xs={12} md={6}>
          <Statistic title="未註一般公差" value={s.general_tol.without} suffix="張" />
        </Col>
      </Row>
      <Row gutter={16}>
        <Col xs={24} lg={12}>
          <Card size="small" title="表面粗糙度使用張數" style={{ marginBottom: 16 }}>
            <UsageBars rows={s.roughness} testid="bars-roughness" />
          </Card>
        </Col>
        <Col xs={24} lg={12}>
          <Card size="small" title="配合公差使用張數" style={{ marginBottom: 16 }}>
            <UsageBars rows={s.fit} testid="bars-fit" />
          </Card>
        </Col>
        <Col xs={24} lg={12}>
          <Card size="small" title="各規則違反張數" style={{ marginBottom: 16 }}>
            <Table
              rowKey="code"
              size="small"
              pagination={false}
              dataSource={s.rules}
              columns={[
                { title: "規則", render: (_, r) => `${r.code} ${r.name}` },
                {
                  title: "等級",
                  width: 70,
                  render: (_, r) => <Tag color={r.level === "error" ? "red" : "orange"}>{r.level === "error" ? "錯誤" : "提示"}</Tag>,
                },
                { title: "圖面", dataIndex: "count", width: 70, align: "right" },
                { title: "已放行", dataIndex: "waived", width: 80, align: "right" },
              ]}
            />
          </Card>
          <Card size="small" title="一般公差註記" style={{ marginBottom: 16 }}>
            <Space size={[4, 4]} wrap>
              {s.general_tol.values.map((v) => (
                <Tag key={v.value}>
                  {v.value}：{v.count}
                </Tag>
              ))}
              <Tag icon={<WarningOutlined />}>未註明：{s.general_tol.without}</Tag>
            </Space>
          </Card>
        </Col>
        <Col xs={24} lg={12}>
          <Card size="small" title="依設計者" style={{ marginBottom: 16 }}>
            <GroupTable rows={s.by_designer} title="設計者" />
          </Card>
          <Card size="small" title="依專案" style={{ marginBottom: 16 }}>
            <GroupTable rows={s.by_project} title="專案" />
          </Card>
        </Col>
      </Row>
    </div>
  );
}

function PendingTab() {
  const [rows, setRows] = useState<AnnotationPending[] | null>(null);
  useEffect(() => {
    api<AnnotationPending[]>("/api/drawing-standards/pending").then(setRows).catch(() => setRows([]));
  }, []);
  return (
    <Table<AnnotationPending>
      rowKey="id"
      size="small"
      loading={rows === null}
      dataSource={rows ?? []}
      data-testid="std-pending"
      locale={{ emptyText: "沒有標註錯誤、尚未放行的圖面" }}
      columns={[
        {
          title: "圖號",
          width: 160,
          render: (_, r) => <Link href={`/documents/${r.id}?tab=annotations`}>{r.full_number}</Link>,
        },
        { title: "名稱", dataIndex: "title", width: 160 },
        { title: "版", dataIndex: "version_label", width: 60 },
        { title: "設計者", dataIndex: "designer", width: 100 },
        { title: "專案", dataIndex: "project", width: 140 },
        {
          title: "錯誤",
          render: (_, r) => (
            <ul style={{ margin: 0, paddingLeft: 18 }}>
              {r.errors.slice(0, 4).map((m, i) => (
                <li key={i}>{m}</li>
              ))}
              {r.errors.length > 4 && <li>等 {r.errors.length} 項</li>}
            </ul>
          ),
        },
        { title: "檢查時間", width: 110, render: (_, r) => dayjs(r.checked_at).format("MM-DD HH:mm") },
      ]}
    />
  );
}

function DrawingStandardsPage() {
  const search = useSearchParams();
  const router = useRouter();
  const tab = search.get("tab") || "rules";
  return (
    <Card title="圖面標註規範">
      <Typography.Paragraph type="secondary">
        把公司製圖規範寫成可執行的規則：2D 圖面上傳或簽入後，系統從 PDF 文字層（或 OCR）抽出一般公差、表面粗糙度、配合公差、± 公差、熱處理與硬度、螺紋和材質，依規則檢查，送審時提示或擋下。
      </Typography.Paragraph>
      <Alert
        style={{ marginBottom: 12 }}
        type="info"
        showIcon
        message="只讀得到文字：粗糙度三角形、幾何公差框等圖形符號不會被辨識；掃描圖面的結果受 OCR 畫質影響。"
      />
      <Tabs
        activeKey={tab}
        onChange={(k) => router.replace(`/drawing-standards?tab=${k}`)}
        items={[
          { key: "rules", label: "規則", children: tab === "rules" ? <RulesTab /> : null },
          { key: "stats", label: "統計", children: tab === "stats" ? <StatsTab /> : null },
          { key: "pending", label: "待處理", children: tab === "pending" ? <PendingTab /> : null },
        ]}
      />
    </Card>
  );
}

export default function Page() {
  return (
    <Suspense>
      <DrawingStandardsPage />
    </Suspense>
  );
}
