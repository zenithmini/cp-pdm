"use client";

import { DownloadOutlined, PaperClipOutlined, ReloadOutlined } from "@ant-design/icons";
import {
  App,
  Badge,
  Button,
  Card,
  Col,
  DatePicker,
  Descriptions,
  Drawer,
  Empty,
  Form,
  Image,
  Input,
  Row,
  Select,
  Space,
  Statistic,
  Table,
  Tabs,
  Tag,
  Timeline,
  Typography,
} from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import {
  api,
  apiForm,
  authUrl,
  FEEDBACK_KINDS,
  FEEDBACK_SEVERITIES,
  FEEDBACK_STATUSES,
  type FeedbackDetail,
  type FeedbackFile,
  type FeedbackRow,
  type FeedbackStats,
  type GoLiveOverview,
  type User,
} from "@/lib/api";
import { fileFromClipboard, PasteZone, type PendingFile, SEVERITY_COLORS, STATUS_COLORS } from "@/lib/feedback";
import { useCurrentUser } from "@/lib/session";

type Scope = "mine" | "assigned" | "all";

function fmt(d: string | null | undefined) {
  return d ? dayjs(d).format("YYYY-MM-DD HH:mm") : "－";
}

function Files({ files }: { files: FeedbackFile[] }) {
  const imgs = files.filter((f) => f.content_type.startsWith("image/"));
  const others = files.filter((f) => !f.content_type.startsWith("image/"));
  if (!files.length) return null;
  return (
    <Space direction="vertical" size={4}>
      <Image.PreviewGroup>
        <Space wrap>
          {imgs.map((f) => (
            <Space key={f.id} direction="vertical" size={0} style={{ alignItems: "center" }}>
              <Image
                src={authUrl(`/api/feedback/attachments/${f.id}`)}
                width={120}
                height={80}
                style={{ objectFit: "cover", border: "1px solid #f0f0f0" }}
                alt={f.name}
              />
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                {f.auto ? "自動截圖" : f.name.slice(0, 18)}
              </Typography.Text>
            </Space>
          ))}
        </Space>
      </Image.PreviewGroup>
      {others.map((f) => (
        <a key={f.id} href={authUrl(`/api/feedback/attachments/${f.id}`)} target="_blank" rel="noreferrer">
          <PaperClipOutlined /> {f.name}
        </a>
      ))}
    </Space>
  );
}

function Detail({
  id,
  onClose,
  onChanged,
  users,
  items,
}: {
  id: number;
  onClose: () => void;
  onChanged: () => void;
  users: User[];
  items: { id: number; title: string; code: string }[];
}) {
  const { message, modal } = App.useApp();
  const [d, setD] = useState<FeedbackDetail | null>(null);
  const [reply, setReply] = useState("");
  const [files, setFiles] = useState<PendingFile[]>([]);
  const [busy, setBusy] = useState(false);
  const [dupOptions, setDupOptions] = useState<FeedbackRow[]>([]);
  const [form] = Form.useForm();
  const status = Form.useWatch("status", form);

  const load = useCallback(() => {
    api<FeedbackDetail>(`/api/feedback/${id}`)
      .then((x) => {
        setD(x);
        form.setFieldsValue({
          status: x.status,
          severity: x.severity,
          kind: x.kind,
          assignee_id: x.assignee?.id ?? null,
          due_on: x.due_on ? dayjs(x.due_on) : null,
          go_live_item_id: x.go_live_item?.id ?? null,
          duplicate_of_id: x.duplicate_of?.id ?? null,
          resolution: x.resolution,
        });
      })
      .catch((e) => message.error(e.message));
  }, [id, form, message]);
  useEffect(load, [load]);
  useEffect(() => {
    if (d?.can_admin)
      api<{ items: FeedbackRow[] }>("/api/feedback?scope=all&size=200")
        .then((r) => setDupOptions(r.items.filter((x) => x.id !== id)))
        .catch(() => undefined);
  }, [d?.can_admin, id]);

  if (!d) return <Card loading bordered={false} />;

  const save = async () => {
    const v = form.getFieldsValue();
    const body: Record<string, unknown> = { status: v.status, resolution: v.resolution ?? "" };
    if (d.can_admin) {
      Object.assign(body, {
        severity: v.severity,
        kind: v.kind,
        assignee_id: v.assignee_id ?? null,
        due_on: v.due_on ? dayjs(v.due_on).format("YYYY-MM-DD") : null,
        go_live_item_id: v.go_live_item_id ?? null,
      });
      if (v.status === "duplicate") body.duplicate_of_id = v.duplicate_of_id ?? null;
    }
    setBusy(true);
    try {
      setD(await api<FeedbackDetail>(`/api/feedback/${id}`, { method: "PUT", json: body }));
      message.success("已更新");
      onChanged();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const send = async () => {
    const fd = new FormData();
    fd.append("body", reply);
    files.forEach((f) => fd.append("files", f.file, f.file.name));
    setBusy(true);
    try {
      setD(await apiForm<FeedbackDetail>(`/api/feedback/${id}/comments`, fd));
      setReply("");
      files.forEach((f) => URL.revokeObjectURL(f.url));
      setFiles([]);
      onChanged();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const reopen = () => {
    let reason = "";
    modal.confirm({
      title: "重新開啟回報",
      content: <Input.TextArea rows={3} placeholder="請說明哪裡還沒解決" onChange={(e) => (reason = e.target.value)} />,
      okText: "重新開啟",
      onOk: async () => {
        try {
          setD(await api<FeedbackDetail>(`/api/feedback/${id}/reopen`, { method: "POST", json: { reason } }));
          onChanged();
        } catch (e) {
          message.error((e as Error).message);
          throw e;
        }
      },
    });
  };

  return (
    <Drawer
      open
      width={720}
      onClose={onClose}
      title={
        <Space>
          {d.number}
          <Tag color={SEVERITY_COLORS[d.severity]}>{d.severity_label}</Tag>
          <Tag color={STATUS_COLORS[d.status]}>{d.status_label}</Tag>
        </Space>
      }
      extra={
        d.can_reopen && (
          <Button onClick={reopen} icon={<ReloadOutlined />}>
            重新開啟
          </Button>
        )
      }
    >
      <Typography.Title level={5} style={{ marginTop: 0 }}>
        {d.title}
      </Typography.Title>
      <Descriptions size="small" column={2} bordered style={{ marginBottom: 16 }}>
        <Descriptions.Item label="分類">{d.kind_label}</Descriptions.Item>
        <Descriptions.Item label="回報人">{d.reporter?.name ?? "－"}</Descriptions.Item>
        <Descriptions.Item label="負責人">{d.assignee?.name ?? "未指派"}</Descriptions.Item>
        <Descriptions.Item label="期限">
          {d.due_on ? <Typography.Text type={d.overdue ? "danger" : undefined}>{d.due_on}{d.overdue && "（逾期）"}</Typography.Text> : "－"}
        </Descriptions.Item>
        <Descriptions.Item label="頁面" span={2}>
          {d.page_url ? <Link href={d.page_url}>{d.page_title || d.page_url}</Link> : "－"}
        </Descriptions.Item>
        {d.go_live_item && (
          <Descriptions.Item label="驗收項目" span={2}>
            <Link href="/go-live">{d.go_live_item.title}</Link>
          </Descriptions.Item>
        )}
        {d.duplicate_of && (
          <Descriptions.Item label="重複於" span={2}>
            <Link href={`/feedback?id=${d.duplicate_of.id}`}>
              {d.duplicate_of.number} {d.duplicate_of.title}
            </Link>
          </Descriptions.Item>
        )}
        <Descriptions.Item label="建立">{fmt(d.created_at)}</Descriptions.Item>
        <Descriptions.Item label="解決">{fmt(d.resolved_at)}</Descriptions.Item>
      </Descriptions>
      {d.body && <Typography.Paragraph style={{ whiteSpace: "pre-wrap" }}>{d.body}</Typography.Paragraph>}
      {d.steps && (
        <>
          <Typography.Text strong>重現步驟</Typography.Text>
          <Typography.Paragraph style={{ whiteSpace: "pre-wrap" }}>{d.steps}</Typography.Paragraph>
        </>
      )}
      <Files files={d.files} />
      {d.resolution && d.status !== "new" && d.status !== "accepted" && (
        <Card size="small" title="處理說明" style={{ marginTop: 12 }}>
          <Typography.Paragraph style={{ whiteSpace: "pre-wrap", marginBottom: 0 }}>{d.resolution}</Typography.Paragraph>
        </Card>
      )}
      <Typography.Paragraph type="secondary" style={{ fontSize: 12, marginTop: 8 }}>
        {d.client_info}
      </Typography.Paragraph>

      {d.can_handle && (
        <Card size="small" title="處理" style={{ marginBottom: 16 }}>
          <Form form={form} layout="vertical">
            <Row gutter={12}>
              <Col span={8}>
                <Form.Item name="status" label="狀態">
                  <Select
                    options={Object.entries(FEEDBACK_STATUSES)
                      .filter(([k]) => d.can_admin || k !== "duplicate")
                      .map(([value, label]) => ({ value, label }))}
                  />
                </Form.Item>
              </Col>
              {d.can_admin && (
                <>
                  <Col span={8}>
                    <Form.Item name="severity" label="嚴重度">
                      <Select options={Object.entries(FEEDBACK_SEVERITIES).map(([value, label]) => ({ value, label }))} />
                    </Form.Item>
                  </Col>
                  <Col span={8}>
                    <Form.Item name="kind" label="分類">
                      <Select options={Object.entries(FEEDBACK_KINDS).map(([value, label]) => ({ value, label }))} />
                    </Form.Item>
                  </Col>
                  <Col span={8}>
                    <Form.Item name="assignee_id" label="負責人">
                      <Select
                        allowClear
                        showSearch
                        optionFilterProp="label"
                        options={users.filter((u) => u.is_active).map((u) => ({ value: u.id, label: u.display_name }))}
                      />
                    </Form.Item>
                  </Col>
                  <Col span={8}>
                    <Form.Item name="due_on" label="期限">
                      <DatePicker style={{ width: "100%" }} />
                    </Form.Item>
                  </Col>
                  <Col span={8}>
                    <Form.Item name="go_live_item_id" label="關聯驗收項目">
                      <Select
                        allowClear
                        showSearch
                        optionFilterProp="label"
                        options={items.map((i) => ({ value: i.id, label: i.title }))}
                      />
                    </Form.Item>
                  </Col>
                  {status === "duplicate" && (
                    <Col span={24}>
                      <Form.Item name="duplicate_of_id" label="與哪一筆重複">
                        <Select
                          showSearch
                          optionFilterProp="label"
                          options={dupOptions.map((x) => ({ value: x.id, label: `${x.number} ${x.title}` }))}
                        />
                      </Form.Item>
                    </Col>
                  )}
                </>
              )}
              <Col span={24}>
                <Form.Item name="resolution" label="處理說明（結案時會通知回報人）">
                  <Input.TextArea rows={2} />
                </Form.Item>
              </Col>
            </Row>
            <Button type="primary" loading={busy} onClick={save}>
              儲存
            </Button>
          </Form>
        </Card>
      )}

      <Typography.Title level={5}>回覆</Typography.Title>
      {d.comments.length ? (
        <Timeline
          items={d.comments.map((c) => ({
            color: c.system ? "gray" : "blue",
            children: (
              <div>
                <Typography.Text strong={!c.system} type={c.system ? "secondary" : undefined}>
                  {c.author?.name ?? "系統"}
                </Typography.Text>
                <Typography.Text type="secondary" style={{ marginLeft: 8, fontSize: 12 }}>
                  {fmt(c.created_at)}
                </Typography.Text>
                <Typography.Paragraph
                  type={c.system ? "secondary" : undefined}
                  style={{ whiteSpace: "pre-wrap", marginBottom: 4 }}
                >
                  {c.body}
                </Typography.Paragraph>
                <Files files={c.files} />
              </div>
            ),
          }))}
        />
      ) : (
        <Typography.Paragraph type="secondary">還沒有回覆</Typography.Paragraph>
      )}
      <PasteZone onFiles={(fs) => setFiles((cur) => [...cur, ...fs])} onError={(m) => message.warning(m)}>
        <Input.TextArea
          rows={3}
          value={reply}
          onChange={(e) => setReply(e.target.value)}
          placeholder={d.can_handle ? "回覆回報人（可 Ctrl+V 貼圖）" : "補充說明（可 Ctrl+V 貼圖）"}
        />
        {files.length > 0 && (
          <Space wrap style={{ marginTop: 8 }}>
            {files.map((f, i) => (
              <Tag
                key={f.url}
                closable
                onClose={() => {
                  URL.revokeObjectURL(f.url);
                  setFiles((cur) => cur.filter((_, j) => j !== i));
                }}
              >
                {f.file.name}
              </Tag>
            ))}
          </Space>
        )}
        <Space style={{ marginTop: 8 }}>
          <Button type="primary" loading={busy} onClick={send}>
            送出回覆
          </Button>
          <label style={{ color: "var(--cp-accent)", cursor: "pointer" }}>
            <PaperClipOutlined /> 附檔
            <input
              type="file"
              multiple
              accept="image/png,image/jpeg,image/gif,image/webp,application/pdf"
              style={{ display: "none" }}
              onChange={(e) => {
                const fs = Array.from(e.target.files ?? []).map(fileFromClipboard);
                setFiles((cur) => [...cur, ...fs]);
                e.target.value = "";
              }}
            />
          </label>
        </Space>
      </PasteZone>
    </Drawer>
  );
}

export default function FeedbackPage() {
  const user = useCurrentUser();
  const isAdmin = user.role === "admin";
  const { message } = App.useApp();
  const router = useRouter();
  const params = useSearchParams();
  const todo = params.get("todo") === "1";
  const [scope, setScope] = useState<Scope>(
    (params.get("scope") as Scope) || (todo ? (isAdmin ? "all" : "assigned") : isAdmin ? "all" : "mine"),
  );
  const [status, setStatus] = useState<string>(params.get("status") ?? (todo ? "open" : ""));
  const [severity, setSeverity] = useState<string>("");
  const [kind, setKind] = useState<string>("");
  const [overdue, setOverdue] = useState(params.get("overdue") === "1");
  const [item, setItem] = useState<number | null>(params.get("item") ? Number(params.get("item")) : null);
  const [q, setQ] = useState("");
  const [rows, setRows] = useState<FeedbackRow[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [stats, setStats] = useState<FeedbackStats | null>(null);
  const [users, setUsers] = useState<User[]>([]);
  const [items, setItems] = useState<{ id: number; title: string; code: string }[]>([]);
  const openId = params.get("id") ? Number(params.get("id")) : null;

  const load = useCallback(() => {
    const sp = new URLSearchParams({ scope, size: "200" });
    if (status) sp.set("status", status);
    if (severity) sp.set("severity", severity);
    if (kind) sp.set("kind", kind);
    if (overdue) sp.set("overdue", "true");
    if (item) sp.set("item_id", String(item));
    if (q.trim()) sp.set("q", q.trim());
    setLoading(true);
    api<{ total: number; items: FeedbackRow[] }>(`/api/feedback?${sp}`)
      .then((r) => {
        setRows(r.items);
        setTotal(r.total);
      })
      .catch((e) => message.error(e.message))
      .finally(() => setLoading(false));
    if (isAdmin) api<FeedbackStats>("/api/feedback/stats").then(setStats).catch(() => undefined);
  }, [scope, status, severity, kind, overdue, item, q, isAdmin, message]);
  useEffect(load, [load]);
  useEffect(() => {
    if (!isAdmin) return;
    api<User[]>("/api/users").then(setUsers).catch(() => undefined);
    api<GoLiveOverview>("/api/go-live")
      .then((o) => setItems(o.items.filter((i) => i.active).map((i) => ({ id: i.id, title: i.title, code: i.code }))))
      .catch(() => undefined);
  }, [isAdmin]);

  const openDetail = (id: number | null) => {
    const sp = new URLSearchParams(params.toString());
    if (id) sp.set("id", String(id));
    else sp.delete("id");
    router.replace(`/feedback${sp.toString() ? `?${sp}` : ""}`);
  };

  const scopes = [
    ...(isAdmin ? [{ key: "all", label: "全部" }] : []),
    { key: "mine", label: "我的回報" },
    { key: "assigned", label: "指派給我" },
  ];

  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Space style={{ width: "100%", justifyContent: "space-between" }}>
        <Typography.Title level={4} style={{ margin: 0 }}>
          意見回報
        </Typography.Title>
        {isAdmin && (
          <Button icon={<DownloadOutlined />} href={authUrl("/api/feedback/report.xlsx")}>
            匯出每週檢討 Excel
          </Button>
        )}
      </Space>
      <Typography.Paragraph type="secondary" style={{ margin: 0 }}>
        試點期間的問題與建議：任何頁面右下角按「意見回報」即可回報（會自動附上目前畫面）。嚴重 2 個工作天、一般 7 天內處理；
        有嚴重回報未結案時，上線驗收的試點階段不會判定可進入下一階段。
      </Typography.Paragraph>
      {isAdmin && stats && (
        <Row gutter={12}>
          {[
            { title: "未結案", value: stats.open, onClick: () => setStatus("open") },
            { title: "嚴重未結案", value: stats.critical_open, danger: stats.critical_open > 0, onClick: () => { setStatus("open"); setSeverity("critical"); } },
            { title: "逾期", value: stats.overdue, danger: stats.overdue > 0, onClick: () => setOverdue(true) },
            { title: "未指派", value: stats.unassigned },
            { title: "本週新增", value: stats.week_new },
            { title: "本週解決", value: stats.week_resolved },
            { title: "平均處理天數", value: stats.avg_days ?? "－" },
          ].map((s) => (
            <Col key={s.title} flex="1">
              <Card size="small" hoverable={!!s.onClick} onClick={s.onClick}>
                <Statistic title={s.title} value={s.value} valueStyle={s.danger ? { color: "#cf1322" } : undefined} />
              </Card>
            </Col>
          ))}
        </Row>
      )}
      <Card size="small">
        <Tabs activeKey={scope} onChange={(k) => setScope(k as Scope)} items={scopes} size="small" />
        <Space wrap style={{ marginBottom: 12 }}>
          <Select
            style={{ width: 130 }}
            value={status}
            onChange={setStatus}
            options={[
              { value: "", label: "全部狀態" },
              { value: "open", label: "未結案" },
              { value: "closed", label: "已結案" },
              ...Object.entries(FEEDBACK_STATUSES).map(([value, label]) => ({ value, label })),
            ]}
          />
          <Select
            style={{ width: 120 }}
            value={severity}
            onChange={setSeverity}
            options={[{ value: "", label: "全部嚴重度" }, ...Object.entries(FEEDBACK_SEVERITIES).map(([value, label]) => ({ value, label }))]}
          />
          <Select
            style={{ width: 110 }}
            value={kind}
            onChange={setKind}
            options={[{ value: "", label: "全部分類" }, ...Object.entries(FEEDBACK_KINDS).map(([value, label]) => ({ value, label }))]}
          />
          <Button type={overdue ? "primary" : "default"} danger={overdue} onClick={() => setOverdue(!overdue)}>
            只看逾期
          </Button>
          {item && (
            <Tag closable onClose={() => setItem(null)}>
              驗收項目：{items.find((i) => i.id === item)?.title ?? item}
            </Tag>
          )}
          <Input.Search allowClear placeholder="編號、標題、內容、頁面" onSearch={setQ} style={{ width: 240 }} />
          <Typography.Text type="secondary">共 {total} 筆</Typography.Text>
        </Space>
        <Table<FeedbackRow>
          rowKey="id"
          size="small"
          loading={loading}
          dataSource={rows}
          pagination={{ pageSize: 50, hideOnSinglePage: true }}
          locale={{ emptyText: <Empty description="沒有回報" /> }}
          onRow={(r) => ({ onClick: () => openDetail(r.id), style: { cursor: "pointer" } })}
          columns={[
            {
              title: "編號",
              dataIndex: "number",
              width: 90,
              render: (v, r) => (r.unread ? <Badge dot>{v}</Badge> : v),
            },
            {
              title: "標題",
              dataIndex: "title",
              render: (v, r) => (
                <Space size={4}>
                  <Tag>{r.kind_label}</Tag>
                  {v}
                  {r.attachments > 0 && <PaperClipOutlined style={{ color: "#999" }} />}
                </Space>
              ),
            },
            {
              title: "嚴重度",
              dataIndex: "severity",
              width: 80,
              render: (v, r) => <Tag color={SEVERITY_COLORS[v]}>{r.severity_label}</Tag>,
            },
            {
              title: "狀態",
              dataIndex: "status",
              width: 90,
              render: (v, r) => <Tag color={STATUS_COLORS[v]}>{r.status_label}</Tag>,
            },
            { title: "負責人", dataIndex: ["assignee", "name"], width: 90, render: (v) => v ?? "－" },
            {
              title: "期限",
              dataIndex: "due_on",
              width: 110,
              render: (v, r) => (v ? <Typography.Text type={r.overdue ? "danger" : undefined}>{v}{r.overdue && " 逾期"}</Typography.Text> : "－"),
            },
            { title: "頁面", dataIndex: "page_title", width: 160, ellipsis: true, render: (v, r) => v || r.page_url || "－" },
            { title: "回報人", dataIndex: ["reporter", "name"], width: 90, render: (v) => v ?? "－" },
            { title: "時間", dataIndex: "created_at", width: 140, render: (v) => fmt(v) },
          ]}
        />
      </Card>
      {openId && (
        <Detail
          key={openId}
          id={openId}
          onClose={() => {
            openDetail(null);
            load();
          }}
          onChanged={load}
          users={users}
          items={items}
        />
      )}
    </Space>
  );
}
