"use client";

import { DeleteOutlined, PlusOutlined, ReloadOutlined, SaveOutlined, SyncOutlined } from "@ant-design/icons";
import {
  Alert,
  App,
  AutoComplete,
  Button,
  Card,
  Col,
  Form,
  Input,
  Popconfirm,
  Radio,
  Row,
  Space,
  Spin,
  Statistic,
  Switch,
  Table,
  Tag,
  Typography,
} from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { api, CAD_KINDS, CAD_STATUS, type CadJobBrief, type CadSettings, type CadStatus, type CadWorkerInfo } from "@/lib/api";
import { useCurrentUser } from "@/lib/session";

const fmt = (t: string | null) => (t ? dayjs(t).format("MM-DD HH:mm:ss") : "—");
const OFFLINE_MINUTES = 5;

const FIELD_OPTIONS = [
  { value: "title", label: "title（名稱）" },
  { value: "description", label: "description（說明）" },
  { value: "attr:材質", label: "attr:材質" },
  { value: "attr:表面處理", label: "attr:表面處理" },
  { value: "attr:設計者", label: "attr:設計者" },
  { value: "attr:重量", label: "attr:重量" },
];

function workerOnline(w: CadWorkerInfo) {
  return dayjs().diff(dayjs(w.last_seen), "minute") < OFFLINE_MINUTES;
}

/** CAD Worker 管理：佇列、Worker 狀態、失敗工作、屬性對照與 BOM 政策 */
export default function CadWorkerPage() {
  const user = useCurrentUser();
  const { message } = App.useApp();
  const [status, setStatus] = useState<CadStatus | null>(null);
  const [form] = Form.useForm<CadSettings>();
  const [saving, setSaving] = useState(false);
  const [busy, setBusy] = useState<number | "requeue" | null>(null);

  const load = useCallback(() => api<CadStatus>("/api/cad/status").then(setStatus), []);

  useEffect(() => {
    if (user.role !== "admin") return;
    load().catch((e) => message.error(e.message));
    api<CadSettings>("/api/cad/settings")
      .then((s) => form.setFieldsValue(s))
      .catch((e) => message.error(e.message));
    const t = setInterval(() => load().catch(() => undefined), 10000);
    return () => clearInterval(t);
  }, [user.role, load, form, message]);

  if (user.role !== "admin") return <Alert type="error" message="只有管理員可以管理 CAD Worker" />;
  if (!status) return <Spin />;

  async function retry(job: CadJobBrief) {
    setBusy(job.id);
    try {
      await api(`/api/cad/jobs/${job.id}/retry`, { method: "POST" });
      message.success(`已重新排入 ${job.number}`);
      await load();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  async function requeue() {
    setBusy("requeue");
    try {
      const r = await api<{ queued: number }>("/api/cad/requeue", { method: "POST" });
      message.success(r.queued ? `已排入 ${r.queued} 件` : "沒有需要回補的圖檔");
      await load();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(null);
    }
  }

  async function save() {
    const v = await form.validateFields();
    setSaving(true);
    try {
      const out = await api<CadSettings>("/api/cad/settings", {
        method: "PUT",
        json: { ...v, property_map: (v.property_map ?? []).filter((m) => m?.property && m?.field) },
      });
      form.setFieldsValue(out);
      message.success("已儲存");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  const online = status.workers.filter(workerOnline);
  const waiting = status.counts.pending + status.counts.running;

  const jobColumns = [
    {
      title: "文件",
      render: (_: unknown, j: CadJobBrief) => (
        <Link href={`/documents/${j.document_id}`}>
          {j.number} {j.title}
        </Link>
      ),
    },
    { title: "檔名", dataIndex: "filename" },
    { title: "種類", dataIndex: "kind", width: 140, render: (k: string) => CAD_KINDS[k] ?? k },
    { title: "Worker", dataIndex: "worker_name", width: 120 },
    { title: "次數", dataIndex: "attempts", width: 60 },
  ];

  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      {status.workers.length === 0 ? (
        <Alert
          type="warning"
          showIcon
          message="還沒有任何 CAD Worker 連線"
          description={
            <>
              SolidWorks／DWG 原檔會排隊等待轉檔。請在 Windows 主機依 cad-worker/install.md 安裝 Worker，並在{" "}
              <Link href="/api-keys">API 金鑰</Link> 建立「CAD Worker」用途的金鑰。
            </>
          }
        />
      ) : (
        online.length === 0 && (
          <Alert
            type="error"
            showIcon
            message={`所有 CAD Worker 超過 ${OFFLINE_MINUTES} 分鐘沒有回應`}
            description="請確認 Windows 主機已開機、Worker 帳號已登入、排程工作正在執行。"
          />
        )
      )}

      <Row gutter={16}>
        {(["pending", "running", "done", "failed"] as const).map((s) => (
          <Col span={6} key={s}>
            <Card size="small">
              <Statistic title={CAD_STATUS[s].label} value={status.counts[s]} valueStyle={s === "failed" && status.counts[s] ? { color: "#cf1322" } : undefined} />
            </Card>
          </Col>
        ))}
      </Row>

      <Card
        title="Worker"
        extra={
          <Space>
            <Popconfirm
              title="把所有還沒有預覽的 SolidWorks／DWG 原檔排入轉檔？"
              description="每份文件的最新版本各一件；已轉好或排隊中的會略過"
              onConfirm={requeue}
            >
              <Button icon={<SyncOutlined />} loading={busy === "requeue"}>
                回補既有圖檔
              </Button>
            </Popconfirm>
            <Button icon={<ReloadOutlined />} onClick={() => load()} aria-label="重新整理" />
          </Space>
        }
      >
        <Table<CadWorkerInfo>
          rowKey="name"
          size="small"
          pagination={false}
          dataSource={status.workers}
          locale={{ emptyText: "沒有 Worker" }}
          columns={[
            { title: "名稱", dataIndex: "name" },
            {
              title: "狀態",
              width: 90,
              render: (_, w) => (workerOnline(w) ? <Tag color="green">連線中</Tag> : <Tag color="red">離線</Tag>),
            },
            { title: "最後心跳", dataIndex: "last_seen", width: 140, render: fmt },
            { title: "版本", dataIndex: "version", width: 90 },
            {
              title: "處理種類",
              dataIndex: "kinds",
              render: (kinds?: string[]) => (kinds?.length ? kinds.map((k) => <Tag key={k}>{CAD_KINDS[k] ?? k}</Tag>) : "全部"),
            },
          ]}
        />
        {waiting > 0 && (
          <Typography.Text type="secondary">
            佇列中 {status.counts.pending} 件、處理中 {status.counts.running} 件
          </Typography.Text>
        )}
      </Card>

      {status.running.length > 0 && (
        <Card title="處理中">
          <Table<CadJobBrief>
            rowKey="id"
            size="small"
            pagination={false}
            dataSource={status.running}
            columns={[...jobColumns, { title: "開始", dataIndex: "started_at", width: 130, render: fmt }]}
          />
        </Card>
      )}

      <Card title={`失敗的工作（${status.failed.length}）`}>
        <Table<CadJobBrief>
          rowKey="id"
          size="small"
          pagination={{ pageSize: 20, hideOnSinglePage: true }}
          dataSource={status.failed}
          locale={{ emptyText: "沒有失敗的工作" }}
          columns={[
            ...jobColumns,
            { title: "原因", dataIndex: "error", render: (e: string) => <Typography.Text type="danger">{e}</Typography.Text> },
            { title: "時間", dataIndex: "finished_at", width: 130, render: fmt },
            {
              title: "",
              width: 90,
              render: (_, j) => (
                <Button size="small" icon={<ReloadOutlined />} loading={busy === j.id} onClick={() => retry(j)}>
                  重試
                </Button>
              ),
            },
          ]}
        />
      </Card>

      <Card
        title="設定"
        extra={
          <Button type="primary" icon={<SaveOutlined />} loading={saving} onClick={save}>
            儲存
          </Button>
        }
      >
        <Form form={form} layout="vertical">
          <Form.Item
            name="bom_policy"
            label="組立 BOM 回寫"
            extra="已發行且有 BOM 的版本一律不覆寫。"
          >
            <Radio.Group
              options={[
                { value: "overwrite", label: "以 CAD 為準（每次簽入組立檔都覆寫 BOM）" },
                { value: "if_empty", label: "只在 BOM 空白時寫入（保留手動修改）" },
              ]}
            />
          </Form.Item>
          <Form.Item
            name="auto_apply_empty"
            label="屬性自動套用到空白欄位"
            valuePropName="checked"
            extra="開啟時，CAD 屬性對應的 PDM 欄位若是空白就直接填入；已有值且不同的，列為「待確認的資料建議」讓使用者決定。"
          >
            <Switch />
          </Form.Item>
          <Typography.Title level={5}>屬性對照</Typography.Title>
          <Typography.Paragraph type="secondary">
            SolidWorks 自訂屬性（檔案與組態屬性，名稱不分大小寫）對應到 PDM 欄位。PDM 欄位填 title（名稱）、description（說明），或 attr:屬性名稱
            （文件的自訂屬性）。同一個 PDM 欄位有多個來源時，以排在前面且有值的為準。
          </Typography.Paragraph>
          <Form.List name="property_map">
            {(fields, { add, remove }) => (
              <>
                {fields.map((f) => (
                  <Space key={f.key} align="baseline" style={{ display: "flex" }}>
                    <Form.Item name={[f.name, "property"]} rules={[{ required: true, message: "請輸入屬性名稱" }]}>
                      <Input placeholder="SolidWorks 屬性，例如 材質" style={{ width: 240 }} />
                    </Form.Item>
                    <span>→</span>
                    <Form.Item
                      name={[f.name, "field"]}
                      rules={[
                        { required: true, message: "請選擇欄位" },
                        { pattern: /^(title|description|attr:.+)$/, message: "title、description 或 attr:名稱" },
                      ]}
                    >
                      <AutoComplete options={FIELD_OPTIONS} placeholder="PDM 欄位" style={{ width: 240 }} />
                    </Form.Item>
                    <Button type="text" danger icon={<DeleteOutlined />} onClick={() => remove(f.name)} aria-label="刪除" />
                  </Space>
                ))}
                <Button icon={<PlusOutlined />} onClick={() => add({ property: "", field: "" })}>
                  新增對照
                </Button>
              </>
            )}
          </Form.List>
        </Form>
      </Card>
    </Space>
  );
}
