"use client";

import { DownloadOutlined, UploadOutlined } from "@ant-design/icons";
import { Alert, App, Button, Modal, Space, Table, Tag, Typography, Upload } from "antd";
import { useState } from "react";
import { apiForm, DOC_TYPES, type DeliverableImport, type DeliverableImportRow } from "@/lib/api";

const ACTIONS: Record<DeliverableImportRow["action"], { label: string; color: string }> = {
  create: { label: "新增", color: "blue" },
  update: { label: "更新", color: "gold" },
  error: { label: "錯誤", color: "red" },
};

/** Excel 匯入交付清單：先預覽每列的動作與錯誤，確認後才寫入（有錯誤的列略過）。 */
export default function DeliverableImportModal({
  projectId,
  open,
  onClose,
  onDone,
}: {
  projectId: number;
  open: boolean;
  onClose: () => void;
  onDone: () => void;
}) {
  const { message } = App.useApp();
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<DeliverableImport | null>(null);
  const [busy, setBusy] = useState(false);

  const url = `/api/projects/${projectId}/deliverables/import-excel`;

  async function run(f: File, commit: boolean) {
    const fd = new FormData();
    fd.append("file", f);
    fd.append("commit", String(commit));
    setBusy(true);
    try {
      const r = await apiForm<DeliverableImport>(url, fd);
      if (commit && r.committed) {
        const c = r.committed;
        message.success(`已匯入：新增 ${c.created} 項、更新 ${c.updated} 項${c.skipped ? `，略過 ${c.skipped} 列有錯誤的資料` : ""}`);
        close();
        onDone();
      } else {
        setPreview(r);
      }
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

  const ok = preview ? preview.counts.create + preview.counts.update : 0;

  return (
    <Modal
      title="從 Excel 匯入交付清單"
      open={open}
      width={980}
      onCancel={close}
      footer={
        <Space>
          <Button onClick={close}>取消</Button>
          <Button type="primary" disabled={!file || !preview || ok === 0} loading={busy} onClick={() => file && run(file, true)}>
            確認匯入 {ok > 0 ? `${ok} 項` : ""}
          </Button>
        </Space>
      }
    >
      <Space direction="vertical" style={{ width: "100%" }}>
        <Typography.Paragraph type="secondary" style={{ marginBottom: 0 }}>
          第一個工作表需要表頭列，可用欄位：階段、編號（圖號）、名稱、類型、負責人（帳號或顯示名稱）、預定日期、備註。
          同專案已有相同編號與類型的項目會更新，其他新增。
        </Typography.Paragraph>
        <Space>
          <Upload
            accept=".xlsx"
            maxCount={1}
            showUploadList={false}
            beforeUpload={(f) => {
              setFile(f);
              setPreview(null);
              run(f, false);
              return false;
            }}
          >
            <Button icon={<UploadOutlined />} loading={busy && !preview}>
              選擇 Excel 檔
            </Button>
          </Upload>
          <Button icon={<DownloadOutlined />} href="/api/deliverables/template.xlsx">
            下載範本
          </Button>
          {file && <Typography.Text>{file.name}</Typography.Text>}
        </Space>
        {preview && (
          <>
            <Space>
              <Tag color="blue">新增 {preview.counts.create}</Tag>
              <Tag color="gold">更新 {preview.counts.update}</Tag>
              <Tag color="red">錯誤 {preview.counts.error}</Tag>
            </Space>
            {preview.counts.error > 0 && <Alert type="warning" showIcon message="有錯誤的列不會匯入，可以修正 Excel 後重新選擇檔案。" />}
            <Table<DeliverableImportRow>
              size="small"
              rowKey="row"
              dataSource={preview.rows}
              pagination={{ pageSize: 10, hideOnSinglePage: true }}
              scroll={{ x: 1100 }}
              columns={[
                { title: "列", dataIndex: "row", width: 50 },
                {
                  title: "動作",
                  dataIndex: "action",
                  width: 70,
                  render: (a: DeliverableImportRow["action"]) => <Tag color={ACTIONS[a].color}>{ACTIONS[a].label}</Tag>,
                },
                { title: "階段", dataIndex: "milestone", width: 90 },
                { title: "編號", dataIndex: "doc_number", width: 130 },
                { title: "名稱", dataIndex: "title", width: 150 },
                { title: "類型", dataIndex: "doc_type", width: 90, render: (t) => (t ? DOC_TYPES[t as keyof typeof DOC_TYPES] : "") },
                { title: "負責人", dataIndex: "owner", width: 90 },
                { title: "開始日期", dataIndex: "start_date", width: 100 },
                { title: "預定日期", dataIndex: "due_date", width: 100 },
                {
                  title: "錯誤",
                  dataIndex: "errors",
                  width: 220,
                  render: (e: string[]) => (e.length ? <Typography.Text type="danger">{e.join("；")}</Typography.Text> : null),
                },
              ]}
            />
          </>
        )}
      </Space>
    </Modal>
  );
}
