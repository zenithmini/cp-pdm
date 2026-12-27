"use client";

import { DeleteOutlined, InboxOutlined, PaperClipOutlined } from "@ant-design/icons";
import { App, Button, List, Popconfirm, Space, Typography, Upload } from "antd";
import dayjs from "dayjs";
import { useState } from "react";
import { api, apiForm, formatSize, type WorkTask } from "@/lib/api";

/** 工作附件（P108）：照片、報價單、會議紀錄。圖面請用「連結圖面」。 */
export default function TaskFiles({ t, onChanged }: { t: WorkTask; onChanged: (t: WorkTask) => void }) {
  const { message } = App.useApp();
  const [busy, setBusy] = useState(0);

  async function upload(file: File) {
    const form = new FormData();
    form.append("file", file);
    setBusy((n) => n + 1);
    try {
      onChanged(await apiForm<WorkTask>(`/api/tasks/${t.id}/files`, form));
    } catch (e) {
      message.error(`${file.name}：${(e as Error).message}`);
    } finally {
      setBusy((n) => n - 1);
    }
  }
  async function remove(id: number) {
    try {
      onChanged(await api<WorkTask>(`/api/tasks/files/${id}`, { method: "DELETE" }));
    } catch (e) {
      message.error((e as Error).message);
    }
  }
  const canAdd = t.can_report && t.status !== "cancelled";
  if (!canAdd && !t.files.length) return null;
  return (
    <div data-testid="task-files">
      <Typography.Title level={5}>
        附件
        {t.request && (
          <Typography.Text type="warning" style={{ fontSize: 13, fontWeight: 400, marginLeft: 8 }}>
            業務看得到，內部資料請不要放這裡
          </Typography.Text>
        )}
      </Typography.Title>
      {t.files.length > 0 && (
        <List size="small" bordered style={{ marginBottom: 8 }}>
          {t.files.map((f) => (
            <List.Item
              key={f.id}
              actions={
                f.can_delete
                  ? [
                      <Popconfirm key="x" title="刪除這個附件？" onConfirm={() => remove(f.id)}>
                        <Button type="text" size="small" aria-label={`刪除 ${f.name}`} icon={<DeleteOutlined />} />
                      </Popconfirm>,
                    ]
                  : undefined
              }
            >
              <Space size={8} wrap style={{ minWidth: 0 }}>
                <a href={`/api/tasks/files/${f.id}`} target={f.inline ? "_blank" : undefined} rel="noreferrer" style={{ wordBreak: "break-all" }}>
                  <PaperClipOutlined /> {f.name}
                </a>
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                  {[formatSize(f.size), f.by, dayjs(f.at).format("YYYY-MM-DD")].filter(Boolean).join("・")}
                </Typography.Text>
              </Space>
            </List.Item>
          ))}
        </List>
      )}
      {canAdd && (
        <Upload.Dragger
          multiple
          showUploadList={false}
          disabled={busy > 0}
          beforeUpload={(f) => {
            void upload(f as File);
            return false;
          }}
          data-testid="task-file-drop"
        >
          <Space>
            <InboxOutlined />
            {busy > 0 ? "上傳中…" : "拖放檔案到這裡，或點一下選擇"}
          </Space>
          <div>
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              單一檔案上限 50 MB。圖面請放文件庫，再用「連結圖面」
            </Typography.Text>
          </div>
        </Upload.Dragger>
      )}
    </div>
  );
}
