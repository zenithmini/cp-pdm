"use client";

import { DisconnectOutlined, DownloadOutlined, EyeOutlined, LinkOutlined, UploadOutlined } from "@ant-design/icons";
import { App, Button, Empty, Form, Modal, Popconfirm, Select, Space, Table, Tag, Upload } from "antd";
import type { UploadFile } from "antd";
import Link from "next/link";
import { useState } from "react";
import FileViewer from "@/components/FileViewer";
import { api, DOC_STATES, fileUrl, PART_DOC_ROLES, type Doc, type Part, type PartDocRole } from "@/lib/api";

interface Props {
  part: Part;
  editable: boolean;
  onChange: (p: Part) => void;
}

/** 外購件的規格書、3D 模型等相關文件：上傳、連結既有文件、預覽、解除關聯 */
export default function PartDocuments({ part, editable, onChange }: Props) {
  const { message } = App.useApp();
  const [preview, setPreview] = useState<Doc | null>(null);
  const [mode, setMode] = useState<"upload" | "link" | null>(null);
  const [files, setFiles] = useState<UploadFile[]>([]);
  const [options, setOptions] = useState<Doc[]>([]);
  const [saving, setSaving] = useState(false);
  const [form] = Form.useForm();

  async function submit() {
    const v = await form.validateFields();
    setSaving(true);
    try {
      let saved: Part;
      if (mode === "upload") {
        const file = files[0]?.originFileObj;
        if (!file) {
          message.warning("請選擇檔案");
          return;
        }
        const body = new FormData();
        body.append("file", file);
        body.append("role", v.role);
        saved = await api<Part>(`/api/parts/${part.id}/documents`, { method: "POST", body });
      } else {
        saved = await api<Part>(`/api/parts/${part.id}/documents/link`, {
          method: "POST",
          json: { document_id: v.document_id, role: v.role },
        });
      }
      message.success("已加入");
      setMode(null);
      setFiles([]);
      onChange(saved);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  async function searchDocs(q: string) {
    const res = await api<{ items: Doc[] }>(`/api/documents?limit=20&q=${encodeURIComponent(q)}`);
    setOptions(res.items);
  }

  async function unlink(docId: number) {
    try {
      onChange(await api<Part>(`/api/parts/${part.id}/documents/${docId}`, { method: "DELETE" }));
      message.success("已移除關聯（文件仍保留在文件庫）");
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  const rows = part.documents.map((d) => ({ ...d, key: d.document.id }));

  return (
    <>
      {editable && (
        <Space style={{ marginBottom: 12 }}>
          <Button
            icon={<UploadOutlined />}
            onClick={() => {
              form.setFieldsValue({ role: "datasheet" });
              setMode("upload");
            }}
          >
            上傳規格書／3D 模型
          </Button>
          <Button
            icon={<LinkOutlined />}
            onClick={() => {
              form.setFieldsValue({ role: "datasheet", document_id: undefined });
              searchDocs("");
              setMode("link");
            }}
          >
            連結既有文件
          </Button>
        </Space>
      )}
      {rows.length === 0 ? (
        <Empty description="還沒有相關文件" />
      ) : (
        <Table
          size="small"
          pagination={false}
          dataSource={rows}
          columns={[
            { title: "用途", width: 100, render: (_, r) => <Tag>{PART_DOC_ROLES[r.role as PartDocRole]}</Tag> },
            {
              title: "文件",
              render: (_, r) => (
                <Link href={`/documents/${r.document.id}`}>
                  {r.document.doc_number} {r.document.title}
                </Link>
              ),
            },
            { title: "檔名", render: (_, r) => r.document.latest_version?.filename },
            { title: "版本", width: 70, render: (_, r) => r.document.latest_version?.label },
            {
              title: "狀態",
              width: 90,
              render: (_, r) => <Tag color={DOC_STATES[r.document.state].color}>{DOC_STATES[r.document.state].label}</Tag>,
            },
            {
              title: "",
              width: 240,
              render: (_, r) => {
                const v = r.document.latest_version!;
                return (
                  <Space size={0}>
                    <Button type="link" size="small" icon={<EyeOutlined />} onClick={() => setPreview(r.document)}>
                      預覽
                    </Button>
                    <Button type="link" size="small" icon={<DownloadOutlined />} href={fileUrl(r.document.id, v.id, "download")}>
                      下載
                    </Button>
                    {editable && (
                      <Popconfirm title="移除這份文件與外購件的關聯？文件本身會保留。" onConfirm={() => unlink(r.document.id)}>
                        <Button type="link" size="small" danger icon={<DisconnectOutlined />}>
                          移除
                        </Button>
                      </Popconfirm>
                    )}
                  </Space>
                );
              },
            },
          ]}
        />
      )}

      <Modal
        title={preview ? `${preview.doc_number} ${preview.title}（${preview.latest_version?.label}）` : ""}
        open={!!preview}
        onCancel={() => setPreview(null)}
        footer={null}
        width={1000}
        destroyOnHidden
      >
        {preview?.latest_version && <FileViewer docId={preview.id} version={preview.latest_version} />}
      </Modal>

      <Modal
        title={mode === "upload" ? "上傳文件" : "連結既有文件"}
        open={!!mode}
        onCancel={() => setMode(null)}
        onOk={submit}
        confirmLoading={saving}
        forceRender
      >
        <Form form={form} layout="vertical">
          <Form.Item name="role" label="用途" rules={[{ required: true }]}>
            <Select options={Object.entries(PART_DOC_ROLES).map(([value, label]) => ({ value, label }))} />
          </Form.Item>
          {mode === "upload" ? (
            <Form.Item label="檔案" required>
              <Upload.Dragger
                fileList={files}
                maxCount={1}
                beforeUpload={(f) => {
                  setFiles([{ uid: f.uid, name: f.name, originFileObj: f } as UploadFile]);
                  return false;
                }}
                onRemove={() => setFiles([])}
              >
                <p>點擊或拖曳檔案到這裡</p>
                <p style={{ color: "#888" }}>會在文件庫建立一份新文件（A.1），並掛到這個外購件</p>
              </Upload.Dragger>
            </Form.Item>
          ) : (
            <Form.Item name="document_id" label="文件" rules={[{ required: true, message: "請選擇文件" }]}>
              <Select
                showSearch
                filterOption={false}
                onSearch={searchDocs}
                placeholder="輸入文件編號或名稱搜尋"
                options={options.map((d) => ({ value: d.id, label: `${d.doc_number} ${d.title}` }))}
              />
            </Form.Item>
          )}
        </Form>
      </Modal>
    </>
  );
}
