"use client";

import { DownloadOutlined, EditOutlined, HistoryOutlined, PaperClipOutlined, PlusOutlined, ReloadOutlined, UploadOutlined } from "@ant-design/icons";
import {
  Alert,
  App,
  Button,
  Card,
  Col,
  Descriptions,
  Drawer,
  Empty,
  Form,
  Input,
  InputNumber,
  Modal,
  Progress,
  Radio,
  Row,
  Segmented,
  Select,
  Space,
  Switch,
  Table,
  Tabs,
  Tag,
  Timeline,
  Typography,
  Upload,
  type UploadFile,
} from "antd";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, authUrl, type GoLiveItem, type GoLiveOverview, type GoLiveResult, type GoLiveStage, type GoLiveStatus, type User } from "@/lib/api";
import { useCurrentUser } from "@/lib/session";

const STATUS_TAG: Record<GoLiveStatus, { color: string; label: string }> = {
  pass: { color: "green", label: "通過" },
  fail: { color: "red", label: "不通過" },
  na: { color: "default", label: "不適用" },
};

function ResultTag({ r }: { r: GoLiveResult | null }) {
  if (!r) return <Tag>未測</Tag>;
  const t = STATUS_TAG[r.status];
  return <Tag color={t.color}>{t.label}</Tag>;
}

const fmt = (s: string | null) => (s ? s.slice(0, 16).replace("T", " ") : "");

/** 填寫結果：通過、不通過、不適用，附註與截圖。 */
function RecordModal({ item, onClose, onDone }: { item: GoLiveItem | null; onClose: () => void; onDone: () => void }) {
  const { message } = App.useApp();
  const [form] = Form.useForm();
  const [files, setFiles] = useState<UploadFile[]>([]);
  const [saving, setSaving] = useState(false);
  const status = Form.useWatch("status", form);
  useEffect(() => {
    if (item) {
      form.resetFields();
      setFiles([]);
    }
  }, [item, form]);
  if (!item) return null;
  const save = async () => {
    const v = await form.validateFields().catch(() => null);
    if (!v) return;
    const fd = new FormData();
    fd.append("status", v.status);
    fd.append("note", v.note ?? "");
    const f = files[0]?.originFileObj;
    if (f) fd.append("file", f);
    setSaving(true);
    try {
      await api(`/api/go-live/items/${item.id}/results`, { method: "POST", body: fd });
      message.success("已記錄結果");
      onDone();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  };
  return (
    <Modal
      title={`驗收結果：${item.title}`}
      open
      onOk={save}
      onCancel={onClose}
      okText="記錄"
      confirmLoading={saving}
      destroyOnHidden
      okButtonProps={{ "data-testid": "golive-result-ok" } as never}
    >
      <Descriptions size="small" column={1} bordered style={{ marginBottom: 16 }}>
        <Descriptions.Item label="操作步驟">{item.steps || "—"}</Descriptions.Item>
        <Descriptions.Item label="預期結果">{item.expected || "—"}</Descriptions.Item>
      </Descriptions>
      <Form form={form} layout="vertical" preserve={false} initialValues={{ status: "pass" }}>
        <Form.Item name="status" label="結果">
          <Radio.Group
            data-testid="golive-status"
            options={[
              { value: "pass", label: "通過" },
              { value: "fail", label: "不通過" },
              { value: "na", label: "不適用" },
            ]}
          />
        </Form.Item>
        <Form.Item
          name="note"
          label="說明"
          rules={[{ required: status === "fail" || status === "na", whitespace: true, message: "不通過或不適用時請寫說明" }]}
          extra={status === "fail" ? "寫下看到的現象與重現步驟，管理員會據此處理" : undefined}
        >
          <Input.TextArea rows={3} maxLength={4000} data-testid="golive-note" />
        </Form.Item>
        <Form.Item label="截圖或附件（選填，圖片或 PDF，10 MB 以內）">
          <Upload
            accept="image/png,image/jpeg,image/gif,image/webp,application/pdf"
            maxCount={1}
            fileList={files}
            beforeUpload={() => false}
            onChange={({ fileList }) => setFiles(fileList)}
          >
            <Button icon={<UploadOutlined />} data-testid="golive-upload">
              選擇檔案
            </Button>
          </Upload>
        </Form.Item>
      </Form>
    </Modal>
  );
}

/** 管理員新增或編輯項目、指派負責人。 */
function EditModal({
  item,
  ov,
  users,
  onClose,
  onDone,
}: {
  item: GoLiveItem | "new" | null;
  ov: GoLiveOverview;
  users: User[];
  onClose: () => void;
  onDone: () => void;
}) {
  const { message } = App.useApp();
  const [form] = Form.useForm();
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    if (!item) return;
    form.resetFields();
    form.setFieldsValue(
      item === "new"
        ? { stage: "pilot", module: "", title: "", steps: "", expected: "", required: true, system: "", assignee_id: null, active: true }
        : { ...item, assignee_id: item.assignee?.id ?? null },
    );
  }, [item, form]);
  if (!item) return null;
  const isAuto = item !== "new" && item.kind === "auto";
  const save = async () => {
    const v = await form.validateFields().catch(() => null);
    if (!v) return;
    setSaving(true);
    try {
      if (item === "new") await api("/api/go-live/items", { method: "POST", json: v });
      else await api(`/api/go-live/items/${item.id}`, { method: "PUT", json: v });
      message.success("已儲存");
      onDone();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  };
  const modules = Array.from(new Set(ov.items.map((i) => i.module).filter(Boolean)));
  return (
    <Modal
      title={item === "new" ? "新增驗收項目" : `編輯：${item.title}`}
      open
      onOk={save}
      onCancel={onClose}
      okText="儲存"
      confirmLoading={saving}
      destroyOnHidden
      width={640}
      okButtonProps={{ "data-testid": "golive-edit-ok" } as never}
    >
      <Form form={form} layout="vertical" preserve={false}>
        <Form.Item name="title" label="項目" rules={[{ required: true, whitespace: true, message: "請填項目名稱" }]}>
          <Input maxLength={200} disabled={isAuto} />
        </Form.Item>
        <Space.Compact block>
          <Form.Item name="stage" label="階段" style={{ width: "34%" }}>
            <Select options={Object.entries(ov.stage_labels).map(([value, label]) => ({ value, label }))} disabled={isAuto} />
          </Form.Item>
          <Form.Item name="module" label="模組" style={{ width: "33%" }}>
            <Select
              showSearch
              allowClear
              options={modules.map((m) => ({ value: m, label: m }))}
              onSearch={(t) => t && form.setFieldValue("module", t)}
            />
          </Form.Item>
          <Form.Item name="system" label="外部系統" style={{ width: "33%" }}>
            <Select options={[{ value: "", label: "無" }, ...Object.entries(ov.system_labels).map(([value, label]) => ({ value, label }))]} />
          </Form.Item>
        </Space.Compact>
        <Form.Item name="steps" label="操作步驟">
          <Input.TextArea rows={2} maxLength={4000} />
        </Form.Item>
        <Form.Item name="expected" label="預期結果">
          <Input.TextArea rows={2} maxLength={4000} />
        </Form.Item>
        <Space size={24} align="start">
          <Form.Item name="assignee_id" label="負責人" style={{ width: 240 }}>
            <Select
              allowClear
              showSearch
              optionFilterProp="label"
              data-testid="golive-edit-assignee"
              options={users.filter((u) => u.is_active).map((u) => ({ value: u.id, label: `${u.display_name}（${u.username}）` }))}
            />
          </Form.Item>
          <Form.Item name="required" label="必要項目" valuePropName="checked">
            <Switch />
          </Form.Item>
          <Form.Item name="active" label="啟用" valuePropName="checked">
            <Switch />
          </Form.Item>
          <Form.Item name="sort" label="順序">
            <InputNumber style={{ width: 90 }} />
          </Form.Item>
        </Space>
      </Form>
    </Modal>
  );
}

function HistoryDrawer({ itemId, onClose }: { itemId: number | null; onClose: () => void }) {
  const [item, setItem] = useState<GoLiveItem | null>(null);
  useEffect(() => {
    setItem(null);
    if (itemId) api<GoLiveItem>(`/api/go-live/items/${itemId}`).then(setItem).catch(() => undefined);
  }, [itemId]);
  return (
    <Drawer title={item?.title ?? "驗收紀錄"} open={itemId !== null} onClose={onClose} width={520} data-testid="golive-history">
      {item && (
        <>
          <Descriptions size="small" column={1} bordered style={{ marginBottom: 16 }}>
            <Descriptions.Item label="模組">{item.module}</Descriptions.Item>
            <Descriptions.Item label="操作步驟">{item.steps || "—"}</Descriptions.Item>
            <Descriptions.Item label="預期結果">{item.expected || "—"}</Descriptions.Item>
            <Descriptions.Item label="負責人">{item.assignee?.name ?? "—"}</Descriptions.Item>
          </Descriptions>
          {item.history?.length ? (
            <Timeline
              items={item.history.map((r) => ({
                color: r.status === "pass" ? "green" : r.status === "fail" ? "red" : "gray",
                children: (
                  <>
                    <Space size={4}>
                      <ResultTag r={r} />
                      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                        {fmt(r.created_at)}　{r.tester?.name}
                        {r.source === "auto" ? "（自動檢查）" : r.source === "import" ? "（舊圖匯入精靈）" : r.source === "accounts" ? "（帳號權限檢查）" : r.source === "maintenance" ? "（例行維護）" : r.source === "rollout" ? "（全面上線）" : ""}
                      </Typography.Text>
                    </Space>
                    {r.note && <div style={{ whiteSpace: "pre-wrap", marginTop: 4 }}>{r.note}</div>}
                    {r.attachment && (
                      <a href={authUrl(`/api/go-live/results/${r.id}/attachment`)} target="_blank" rel="noreferrer">
                        <PaperClipOutlined /> {r.attachment.name}
                      </a>
                    )}
                  </>
                ),
              }))}
            />
          ) : (
            <Empty description="還沒有結果" />
          )}
        </>
      )}
    </Drawer>
  );
}

function GoLivePage() {
  const { message } = App.useApp();
  const search = useSearchParams();
  const user = useCurrentUser();
  const isAdmin = user?.role === "admin";
  const myId = user?.id;
  const onlyMine = search.get("mine") === "1";
  const opened = useRef(false);
  const [ov, setOv] = useState<GoLiveOverview | null>(null);
  const [stage, setStage] = useState<GoLiveStage>("deploy");
  const [filter, setFilter] = useState<string>(onlyMine ? "mine" : "all");
  const [module, setModule] = useState<string | null>(null);
  const [record, setRecord] = useState<GoLiveItem | null>(null);
  const [edit, setEdit] = useState<GoLiveItem | "new" | null>(null);
  const [hist, setHist] = useState<number | null>(null);
  const [users, setUsers] = useState<User[]>([]);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    api<GoLiveOverview>("/api/go-live")
      .then((o) => {
        setOv(o);
        if (opened.current) return;
        opened.current = true;
        // 第一次進頁面：從首頁「上線驗收待測」來的停在有自己待測項目的階段，其他停在第一個還沒通過的階段
        const mine = onlyMine && o.items.find((i) => i.active && !i.latest && i.assignee?.id === myId);
        setStage(mine ? mine.stage : ((o.stages.find((s) => !s.ready && s.total)?.key ?? "deploy") as GoLiveStage));
      })
      .catch((e) => message.error(e.message));
  }, [message, onlyMine, myId]);
  useEffect(load, [load]);
  useEffect(() => {
    if (isAdmin) api<User[]>("/api/users").then(setUsers).catch(() => undefined);
  }, [isAdmin]);

  const rows = useMemo(() => {
    if (!ov) return [];
    return ov.items.filter(
      (i) =>
        i.stage === stage &&
        (isAdmin || i.active) &&
        (!module || i.module === module) &&
        (filter === "all" ||
          (filter === "mine" && i.assignee?.id === user?.id) ||
          (filter === "pending" && !i.latest && i.active) ||
          (filter === "fail" && i.latest?.status === "fail")),
    );
  }, [ov, stage, module, filter, isAdmin, user]);

  if (!ov || !user) return <Card loading />;

  const loadDefaults = async () => {
    setBusy(true);
    try {
      const r = await api<{ added: number }>("/api/go-live/defaults", { method: "POST" });
      message.success(r.added ? `已載入 ${r.added} 個預設項目` : "預設項目都已存在");
      load();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const canRecord = (i: GoLiveItem) => isAdmin || i.assignee?.id === user.id;
  const modules = Array.from(new Set(ov.items.filter((i) => i.stage === stage).map((i) => i.module)));

  return (
    <Card
      title="上線驗收"
      extra={
        <Space wrap>
          <Button icon={<DownloadOutlined />} href={authUrl("/api/go-live/report.xlsx")} data-testid="golive-export" disabled={!ov.items.length}>
            匯出驗收報告
          </Button>
          {isAdmin && (
            <>
              <Button icon={<ReloadOutlined />} onClick={loadDefaults} loading={busy} data-testid="golive-defaults">
                載入預設項目
              </Button>
              <Button icon={<PlusOutlined />} onClick={() => setEdit("new")} data-testid="golive-new" disabled={!ov.items.length}>
                新增項目
              </Button>
            </>
          )}
        </Space>
      }
    >
      <Typography.Paragraph type="secondary">
        分三個階段驗收：部署驗證（IT）→ 試點（機構課 3～5 人、一個機種、2～4 週）→ 全面上線前。每個階段的必要項目都「通過」或「不適用」才進入下一階段。標示「自動檢查」的項目由部署主機執行
        <Typography.Text code>deploy/verify.sh</Typography.Text> 回寫；其他項目由負責人實際操作後填寫結果與截圖。
      </Typography.Paragraph>

      {!ov.items.length ? (
        <Empty description="還沒有驗收項目">
          {isAdmin ? (
            <Button type="primary" onClick={loadDefaults} loading={busy}>
              載入預設項目
            </Button>
          ) : (
            "請管理員載入驗收項目"
          )}
        </Empty>
      ) : (
        <>
          <Row gutter={[16, 16]} style={{ marginBottom: 16 }}>
            {ov.stages.map((s) => {
              const done = s.pass + s.na;
              return (
                <Col key={s.key} xs={24} md={8}>
                  <Card
                    size="small"
                    hoverable
                    onClick={() => setStage(s.key)}
                    style={s.key === stage ? { borderColor: "var(--cp-accent)" } : undefined}
                    data-testid={`golive-stage-${s.key}`}
                  >
                    <Space direction="vertical" size={4} style={{ width: "100%" }}>
                      <Space style={{ justifyContent: "space-between", width: "100%" }}>
                        <Typography.Text strong>{s.label}</Typography.Text>
                        {s.ready ? (
                          <Tag color="green" data-testid={`golive-ready-${s.key}`}>
                            可進入下一階段
                          </Tag>
                        ) : (
                          <Tag color={s.fail || s.critical_feedback ? "red" : "default"} data-testid={`golive-ready-${s.key}`}>
                            {[s.blocking ? `${s.blocking} 項必要未通過` : "", s.critical_feedback ? `${s.critical_feedback} 件嚴重回報未結案` : ""]
                              .filter(Boolean)
                              .join("・") || (s.required ? "" : "尚無必要項目")}
                          </Tag>
                        )}
                      </Space>
                      <Progress
                        percent={s.total ? Math.round(((done + s.fail) / s.total) * 100) : 0}
                        success={{ percent: s.total ? Math.round((done / s.total) * 100) : 0 }}
                        strokeColor="#ff4d4f"
                        size="small"
                        format={() => `${done}/${s.total}`}
                      />
                      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                        通過 {s.pass}・不適用 {s.na}・不通過 {s.fail}・未測 {s.pending}
                      </Typography.Text>
                    </Space>
                  </Card>
                </Col>
              );
            })}
          </Row>

          {ov.critical_feedback > 0 && (
            <Alert
              type="warning"
              showIcon
              style={{ marginBottom: 16 }}
              data-testid="golive-critical-feedback"
              message={`${ov.critical_feedback} 件嚴重意見回報未結案，試點階段暫不能進入下一階段`}
              action={
                <Link href="/feedback?scope=all&status=open">
                  <Button size="small">前往意見回報</Button>
                </Link>
              }
            />
          )}

          {ov.failing.length > 0 && (
            <Alert
              type="error"
              showIcon
              style={{ marginBottom: 16 }}
              data-testid="golive-failing"
              message={`${ov.failing.length} 項不通過`}
              description={
                <ul style={{ margin: 0, paddingLeft: 18 }}>
                  {ov.failing.map((f) => (
                    <li key={f.id}>
                      <a onClick={() => setHist(f.id)}>
                        {ov.stage_labels[f.stage].split("（")[0]}｜{f.module}｜{f.title}
                      </a>
                      {f.note && <Typography.Text type="secondary">：{f.note.slice(0, 80)}</Typography.Text>}
                    </li>
                  ))}
                </ul>
              }
            />
          )}

          <Tabs
            activeKey={stage}
            onChange={(k) => {
              setStage(k as GoLiveStage);
              setModule(null);
            }}
            items={ov.stages.map((s) => ({ key: s.key, label: `${s.label}（${s.total}）` }))}
            tabBarExtraContent={
              <Space wrap>
                <Select
                  allowClear
                  placeholder="模組"
                  style={{ width: 130 }}
                  value={module}
                  onChange={setModule}
                  options={modules.map((m) => ({ value: m, label: m }))}
                />
                <Segmented
                  value={filter}
                  onChange={(v) => setFilter(String(v))}
                  data-testid="golive-filter"
                  options={[
                    { value: "all", label: "全部" },
                    { value: "mine", label: `我負責的${ov.mine_pending ? `（${ov.mine_pending}）` : ""}` },
                    { value: "pending", label: "未測" },
                    { value: "fail", label: "不通過" },
                  ]}
                />
              </Space>
            }
          />
          <Table<GoLiveItem>
            rowKey="id"
            size="small"
            pagination={false}
            dataSource={rows}
            data-testid="golive-table"
            tableLayout="fixed"
            scroll={{ x: 960 }}
            onRow={(r) => ({ "data-testid": `golive-row-${r.code}`, style: r.active ? undefined : { opacity: 0.5 } }) as never}
            locale={{ emptyText: <Empty description="沒有符合的項目" /> }}
            columns={[
              { title: "模組", dataIndex: "module", width: 90 },
              {
                title: "項目",
                render: (_, r) => (
                  <>
                    <Space size={4} wrap>
                      <Typography.Text strong={r.required}>{r.title}</Typography.Text>
                      {!r.required && <Tag>選擇性</Tag>}
                      {r.kind === "auto" && <Tag color="blue">自動檢查</Tag>}
                      {!r.active && <Tag>已停用</Tag>}
                      {r.feedback_open > 0 && (
                        <Link href={`/feedback?scope=all&status=open&item=${r.id}`} onClick={(e) => e.stopPropagation()}>
                          <Tag color="volcano">{r.feedback_open} 筆未結案回報</Tag>
                        </Link>
                      )}
                    </Space>
                    <div style={{ fontSize: 12, color: "rgba(0,0,0,0.55)" }}>預期：{r.expected}</div>
                  </>
                ),
              },
              {
                title: "外部系統",
                width: 110,
                render: (_, r) =>
                  r.system ? (
                    <Tag color={r.system_configured ? "geekblue" : "orange"}>
                      {r.system_label}
                      {r.system_configured ? "" : "・未設定"}
                    </Tag>
                  ) : null,
              },
              { title: "負責人", width: 100, render: (_, r) => r.assignee?.name ?? <Typography.Text type="secondary">—</Typography.Text> },
              {
                title: "結果",
                width: 250,
                render: (_, r) => (
                  <>
                    <Space size={4}>
                      <span data-testid={`golive-status-${r.code}`}>
                        <ResultTag r={r.latest} />
                      </span>
                      {r.latest && (
                        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                          {fmt(r.latest.created_at)} {r.latest.tester?.name}
                        </Typography.Text>
                      )}
                    </Space>
                    {r.latest?.note && (
                      <Typography.Text type="secondary" style={{ fontSize: 12, display: "block" }} ellipsis={{ tooltip: r.latest.note }}>
                        {r.latest.attachment && <PaperClipOutlined />} {r.latest.note}
                      </Typography.Text>
                    )}
                  </>
                ),
              },
              {
                title: "",
                width: 150,
                render: (_, r) => (
                  <Space size={0}>
                    {canRecord(r) && r.active && (
                      <Button size="small" type="link" onClick={() => setRecord(r)} data-testid={`golive-record-${r.code}`}>
                        填結果
                      </Button>
                    )}
                    <Button size="small" type="text" icon={<HistoryOutlined />} onClick={() => setHist(r.id)} aria-label="紀錄" />
                    {isAdmin && (
                      <Button size="small" type="text" icon={<EditOutlined />} onClick={() => setEdit(r)} data-testid={`golive-edit-${r.code}`} aria-label="編輯" />
                    )}
                  </Space>
                ),
              },
            ]}
          />
        </>
      )}
      <RecordModal
        item={record}
        onClose={() => setRecord(null)}
        onDone={() => {
          setRecord(null);
          load();
        }}
      />
      <EditModal
        item={edit}
        ov={ov}
        users={users}
        onClose={() => setEdit(null)}
        onDone={() => {
          setEdit(null);
          load();
        }}
      />
      <HistoryDrawer itemId={hist} onClose={() => setHist(null)} />
    </Card>
  );
}

export default function Page() {
  return (
    <Suspense fallback={<Card loading />}>
      <GoLivePage />
    </Suspense>
  );
}
