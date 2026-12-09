"use client";

import {
  ArrowLeftOutlined,
  BranchesOutlined,
  CheckCircleOutlined,
  CloudUploadOutlined,
  DownloadOutlined,
  StopOutlined,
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
  const released = doc.latest_released_version;
  const isAdmin = user.role === "admin";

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
            {isAdmin && doc.state === "in_work" && !doc.checkout && (
              <Popconfirm
                title={`發行 ${latest.label} 為正式 ${latest.revision} 版？`}
                description="發行後唯讀，要修改必須開新版次"
                onConfirm={() => act("release", `已發行 ${latest.revision} 版`)}
              >
                <Button type="primary" icon={<CheckCircleOutlined />}>
                  發行
                </Button>
              </Popconfirm>
            )}
            {canEdit(user) && doc.state === "released" && (
              <Popconfirm
                title="開新版次？"
                description={`會以 ${released?.revision} 版內容建立新版次，狀態回到工作中`}
                onConfirm={() => act("revise", "已開新版次")}
              >
                <Button icon={<BranchesOutlined />}>開新版次</Button>
              </Popconfirm>
            )}
            {released && released.id !== latest.id && (
              <Button icon={<DownloadOutlined />} href={fileUrl(doc.id, released.id, "download")}>
                下載發行版（{released.revision}）
              </Button>
            )}
            <Button icon={<DownloadOutlined />} href={fileUrl(doc.id, latest.id, "download")}>
              下載最新版
            </Button>
            {isAdmin && doc.state !== "obsolete" && !doc.checkout && (
              <Popconfirm title="作廢這份文件？" description="保留所有歷史，但不能再修改或開新版次" onConfirm={() => act("obsolete", "已作廢")}>
                <Button danger icon={<StopOutlined />}>
                  作廢
                </Button>
              </Popconfirm>
            )}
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
          <Descriptions.Item label="最新發行版">
            {released ? `${released.revision}（${released.label}）・${released.released_by?.display_name ?? ""} ${fmt(released.released_at!)}` : "尚未發行"}
          </Descriptions.Item>
          {doc.parts.length > 0 && (
            <Descriptions.Item label="使用的外購件" span={2}>
              <Space wrap size={4}>
                {doc.parts.map((p) => (
                  <Link key={p.id} href={`/parts/${p.id}`}>
                    <Tag>
                      {p.part_number} {p.name}
                    </Tag>
                  </Link>
                ))}
              </Space>
            </Descriptions.Item>
          )}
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
                      width: 150,
                      render: (v, r) => (
                        <Space size={4}>
                          {r.id === latest.id ? <Tag color="blue">{v} 最新</Tag> : v}
                          {r.released_at && <Tag color="green">發行</Tag>}
                        </Space>
                      ),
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
