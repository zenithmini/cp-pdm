"use client";

import { UploadOutlined } from "@ant-design/icons";
import { Alert, App, Button, Modal, Space, Table, Tag, Typography, Upload } from "antd";
import { useState } from "react";
import { apiForm, type ReqImport, type ReqImportAction, type ReqImportRow } from "@/lib/api";

const ACTIONS: Record<ReqImportAction, { label: string; color: string }> = {
  create: { label: "新增", color: "blue" },
  update: { label: "更新", color: "gold" },
  unchanged: { label: "相同", color: "default" },
  locked: { label: "已核定，不覆寫", color: "purple" },
  error: { label: "錯誤", color: "red" },
};

/** 從 Excel 匯入需求：先預覽再寫入；匯入的需求是草稿，同條號已核定的只列差異。 */
export default function RequirementImportModal({
  open,
  projectId,
  onClose,
  onDone,
}: {
  open: boolean;
  projectId: number;
  onClose: () => void;
  onDone: () => void;
}) {
  const { message } = App.useApp();
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<ReqImport | null>(null);
  const [busy, setBusy] = useState(false);

  async function send(f: File, commit: boolean) {
    const fd = new FormData();
    fd.append("project_id", String(projectId));
    fd.append("file", f);
    fd.append("commit", commit ? "true" : "false");
    setBusy(true);
    try {
      const r = await apiForm<ReqImport>("/api/requirements/import-excel", fd);
      if (commit && r.committed) {
        message.success(`已新增 ${r.committed.created} 條、更新 ${r.committed.updated} 條需求`);
        close();
        onDone();
      } else setPreview(r);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  function close() {
    setFile(null);
    setPreview(null);
    onClose();
  }

  const writable = preview ? preview.counts.create + preview.counts.update : 0;
  return (
    <Modal
      title="匯入需求（Excel）"
      open={open}
      onCancel={close}
      width={960}
      okText={writable ? `寫入 ${writable} 條` : "寫入"}
      okButtonProps={{ disabled: !file || !writable, loading: busy, "data-testid": "req-import-ok" } as never}
      onOk={() => file && send(file, true)}
    >
      <Space direction="vertical" style={{ width: "100%" }}>
        <Typography.Text type="secondary">
          前 20 列內要有表頭：標題，以及條號、類別、優先度（必須／應該／希望）、判定（≥、≤、範圍、=、文字）、目標、下限、上限、單位、來源、說明。
          判定空白時：有上下限視為範圍，沒有數值視為文字敘述。依條號比對同專案的需求：草稿會更新，已核定的只列出差異，請到需求頁修改並寫修改說明。
        </Typography.Text>
        <Upload
          accept=".xlsx"
          maxCount={1}
          showUploadList={false}
          beforeUpload={(f) => {
            setFile(f);
            send(f, false);
            return false;
          }}
        >
          <Button icon={<UploadOutlined />} loading={busy && !preview} data-testid="req-import-file">
            選擇 Excel 檔
          </Button>
          {file && <Typography.Text style={{ marginLeft: 8 }}>{file.name}</Typography.Text>}
        </Upload>
        {preview && (
          <>
            <Space wrap>
              {(Object.keys(ACTIONS) as ReqImportAction[]).map((a) => (
                <Tag key={a} color={ACTIONS[a].color}>
                  {ACTIONS[a].label} {preview.counts[a]}
                </Tag>
              ))}
            </Space>
            {preview.counts.error > 0 && <Alert type="warning" showIcon message="有錯誤的列不會匯入，可以修正 Excel 後重新選擇檔案。" />}
            <Table<ReqImportRow>
              size="small"
              rowKey="row"
              dataSource={preview.rows}
              pagination={{ pageSize: 10, hideOnSinglePage: true }}
              tableLayout="fixed"
              data-testid="req-import-preview"
              columns={[
                { title: "列", dataIndex: "row", width: 50 },
                {
                  title: "動作",
                  dataIndex: "action",
                  width: 130,
                  render: (a: ReqImportAction) => <Tag color={ACTIONS[a].color}>{ACTIONS[a].label}</Tag>,
                },
                { title: "條號", dataIndex: "code", width: 80 },
                { title: "標題", dataIndex: "title", ellipsis: true },
                { title: "目標", dataIndex: "target_text", width: 140 },
                {
                  title: "變更／錯誤",
                  width: 260,
                  render: (_, r) =>
                    r.errors.length ? (
                      <Typography.Text type="danger">{r.errors.join("；")}</Typography.Text>
                    ) : r.changes.length && (r.action === "update" || r.action === "locked") ? (
                      `${r.number ?? ""} 改 ${r.changes.join("、")}`
                    ) : null,
                },
              ]}
            />
          </>
        )}
      </Space>
    </Modal>
  );
}
