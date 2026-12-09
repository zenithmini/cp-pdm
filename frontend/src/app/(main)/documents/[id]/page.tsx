"use client";

import {
  ArrowLeftOutlined,
  CloudUploadOutlined,
  DownloadOutlined,
  EditOutlined,
  EyeOutlined,
  LockOutlined,
  RollbackOutlined,
  UnlockOutlined,
} from "@ant-design/icons";
import { Alert, App, Button, Card, Descriptions, Popconfirm, Space, Spin, Table, Tabs, Tag, Typography } from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import CheckinModal from "@/components/CheckinModal";
import EditDocumentModal from "@/components/EditDocumentModal";
import FileViewer from "@/components/FileViewer";
import {
  ACTIONS,
  api,
  DOC_STATES,
  DOC_TYPES,
  fileUrl,
  formatSize,
  type AuditEntry,
  type Category,
  type Doc,
  type Project,
  type Version,
} from "@/lib/api";
import { canEdit, useCurrentUser } from "@/lib/session";

const fmt = (t: string) => dayjs(t).format("YYYY-MM-DD HH:mm");

export default function DocumentPage() {
  const { id } = useParams<{ id: string }>();
  const user = useCurrentUser();
  const { message } = App.useApp();
  const [doc, setDoc] = useState<Doc | null>(null);
  const [versions, setVersions] = useState<Version[]>([]);
  const [history, setHistory] = useState<AuditEntry[]>([]);
  const [previewId, setPreviewId] = useState<number | null>(null);
  const [tab, setTab] = useState("preview");
  const [checkinOpen, setCheckinOpen] = useState(false);
  const [editOpen, setEditOpen] = useState(false);
  const [projects, setProjects] = useState<Project[]>([]);
  const [categories, setCategories] = useState<Category[]>([]);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    const [d, vs, h] = await Promise.all([
      api<Doc>(`/api/documents/${id}`),
      api<Version[]>(`/api/documents/${id}/versions`),
      api<AuditEntry[]>(`/api/documents/${id}/history`),
    ]);
    setDoc(d);
    setVersions(vs);
    setHistory(h);
  }, [id]);

  useEffect(() => {
    load().catch((e) => message.error(e.message));
    api<Project[]>("/api/projects").then(setProjects);
    api<Category[]>("/api/categories").then(setCategories);
  }, [load, message]);

  async function act(path: string, success: string, json?: unknown) {
    setBusy(true);
    try {
      await api(`/api/documents/${id}/${path}`, { method: "POST", json: json ?? {} });
      message.success(success);
      await load();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  if (!doc) return <Spin />;

  const latest = doc.latest_version!;
  const preview = versions.find((v) => v.id === previewId) ?? latest;
  const editable = canEdit(user) && doc.state === "in_work";
  const mine = doc.checkout?.user.id === user.id;
  const lockedByOther = !!doc.checkout && !mine;

  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Link href="/documents">
        <ArrowLeftOutlined /> 回文件庫
      </Link>

      <Card
        title={
          <Space>
            <span>{doc.doc_number}</span>
            <span>{doc.title}</span>
            <Tag>{latest.label}</Tag>
            <Tag color={DOC_STATES[doc.state].color}>{DOC_STATES[doc.state].label}</Tag>
          </Space>
        }
        extra={
          <Space wrap>
            {editable && !doc.checkout && (
              <Button icon={<LockOutlined />} loading={busy} onClick={() => act("checkout", "已簽出，現在只有你能簽入新版")}>
                簽出
              </Button>
            )}
            {editable && mine && (
              <>
                <Button type="primary" icon={<CloudUploadOutlined />} onClick={() => setCheckinOpen(true)}>
                  簽入新版
                </Button>
                <Popconfirm title="取消簽出？未簽入的修改不會保存在系統中。" onConfirm={() => act("undo-checkout", "已取消簽出")}>
                  <Button icon={<UnlockOutlined />}>取消簽出</Button>
                </Popconfirm>
              </>
            )}
            {lockedByOther && user.role === "admin" && (
              <Popconfirm title={`強制解除 ${doc.checkout!.user.display_name} 的簽出？`} onConfirm={() => act("undo-checkout", "已強制解鎖")}>
                <Button danger icon={<UnlockOutlined />}>
                  強制解鎖
                </Button>
              </Popconfirm>
            )}
            {editable && !lockedByOther && (
              <Button icon={<EditOutlined />} onClick={() => setEditOpen(true)}>
                編輯資料
              </Button>
            )}
            <Button icon={<DownloadOutlined />} href={fileUrl(doc.id, latest.id, "download")}>
              下載最新版
            </Button>
          </Space>
        }
      >
        {doc.checkout && (
          <Alert
            style={{ marginBottom: 16 }}
            type={mine ? "warning" : "error"}
            showIcon
            message={`${mine ? "你" : doc.checkout.user.display_name} 於 ${fmt(doc.checkout.checked_out_at)} 簽出這份文件${doc.checkout.note ? `：${doc.checkout.note}` : ""}`}
          />
        )}
        <Descriptions column={{ xs: 1, md: 2, xl: 3 }} size="small">
          <Descriptions.Item label="類型">{DOC_TYPES[doc.doc_type]}</Descriptions.Item>
          <Descriptions.Item label="專案">{doc.project ? `${doc.project.code} ${doc.project.name}` : "—"}</Descriptions.Item>
          <Descriptions.Item label="分類">{doc.category?.name ?? "—"}</Descriptions.Item>
          <Descriptions.Item label="檔案">{latest.filename}</Descriptions.Item>
          <Descriptions.Item label="大小">{formatSize(latest.size)}</Descriptions.Item>
          <Descriptions.Item label="建立">
            {doc.created_by.display_name}・{fmt(doc.created_at)}
          </Descriptions.Item>
          {doc.description && (
            <Descriptions.Item label="說明" span={3}>
              {doc.description}
            </Descriptions.Item>
          )}
          {Object.entries(doc.attributes).map(([k, v]) => (
            <Descriptions.Item key={k} label={k}>
              {v}
            </Descriptions.Item>
          ))}
        </Descriptions>
      </Card>

      <Card>
        <Tabs
          activeKey={tab}
          onChange={setTab}
          items={[
            {
              key: "preview",
              label: `預覽（${preview.label}）`,
              children: <FileViewer key={preview.id} docId={doc.id} version={preview} />,
            },
            {
              key: "versions",
              label: `版本歷史（${versions.length}）`,
              children: (
                <Table<Version>
                  rowKey="id"
                  size="small"
                  pagination={false}
                  dataSource={versions}
                  columns={[
                    {
                      title: "版本",
                      dataIndex: "label",
                      width: 80,
                      render: (v, r) => (r.id === latest.id ? <Tag color="blue">{v} 最新</Tag> : v),
                    },
                    { title: "檔名", dataIndex: "filename" },
                    { title: "大小", dataIndex: "size", width: 100, render: formatSize },
                    {
                      title: "說明",
                      dataIndex: "comment",
                      render: (c, r) => (
                        <>
                          {c}
                          {r.restored_from_id && <Tag style={{ marginLeft: 8 }}>還原</Tag>}
                        </>
                      ),
                    },
                    { title: "建立者", width: 110, render: (_, r) => r.created_by.display_name },
                    { title: "時間", dataIndex: "created_at", width: 140, render: fmt },
                    {
                      title: "",
                      width: 230,
                      render: (_, r) => (
                        <Space size={0}>
                          <Button
                            type="link"
                            size="small"
                            icon={<EyeOutlined />}
                            onClick={() => {
                              setPreviewId(r.id);
                              setTab("preview");
                            }}
                          >
                            預覽
                          </Button>
                          <Button type="link" size="small" icon={<DownloadOutlined />} href={fileUrl(doc.id, r.id, "download")}>
                            下載
                          </Button>
                          {editable && !lockedByOther && r.id !== latest.id && (
                            <Popconfirm
                              title={`以 ${r.label} 的內容建立新版本？`}
                              description="不會刪除任何歷史版本"
                              onConfirm={() => act(`versions/${r.id}/restore`, `已還原 ${r.label}`)}
                            >
                              <Button type="link" size="small" icon={<RollbackOutlined />}>
                                還原
                              </Button>
                            </Popconfirm>
                          )}
                        </Space>
                      ),
                    },
                  ]}
                />
              ),
            },
            {
              key: "history",
              label: "稽核紀錄",
              children: (
                <Table<AuditEntry>
                  rowKey="id"
                  size="small"
                  dataSource={history}
                  pagination={{ pageSize: 20 }}
                  columns={[
                    { title: "時間", dataIndex: "created_at", width: 160, render: fmt },
                    { title: "使用者", width: 120, render: (_, r) => r.user?.display_name ?? "—" },
                    { title: "動作", dataIndex: "action", width: 100, render: (a) => ACTIONS[a] ?? a },
                    {
                      title: "內容",
                      render: (_, r) => (
                        <Typography.Text type="secondary">
                          {Object.entries(r.detail)
                            .map(([k, v]) => `${k}: ${Array.isArray(v) ? v.join(", ") : v}`)
                            .join("　")}
                        </Typography.Text>
                      ),
                    },
                  ]}
                />
              ),
            },
          ]}
        />
      </Card>

      <CheckinModal
        doc={doc}
        open={checkinOpen}
        onClose={() => setCheckinOpen(false)}
        onDone={async () => {
          setCheckinOpen(false);
          setPreviewId(null);
          await load();
        }}
      />
      {editOpen && (
        <EditDocumentModal
          doc={doc}
          open
          projects={projects}
          categories={categories}
          onClose={() => setEditOpen(false)}
          onSaved={async () => {
            setEditOpen(false);
            await load();
          }}
        />
      )}
    </Space>
  );
}
