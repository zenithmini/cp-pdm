"use client";

import { UploadOutlined } from "@ant-design/icons";
import { Alert, App, Button, Modal, Space, Table, Tag, Typography, Upload } from "antd";
import { useState } from "react";
import { apiForm, type MachineImport, type MachineImportRow } from "@/lib/api";

const ACTIONS: Record<MachineImportRow["action"], { label: string; color: string }> = {
  create: { label: "新增", color: "blue" },
  update: { label: "更新", color: "gold" },
  error: { label: "錯誤", color: "red" },
};

/** 從 Excel 匯入機台：先預覽再寫入；已出貨的機台寫入時自動凍結組態。 */
export default function MachineImportModal({ open, onClose, onDone }: { open: boolean; onClose: () => void; onDone: () => void }) {
  const { message } = App.useApp();
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<MachineImport | null>(null);
  const [busy, setBusy] = useState(false);

  async function send(f: File, commit: boolean) {
    const fd = new FormData();
    fd.append("file", f);
    fd.append("commit", commit ? "true" : "false");
    setBusy(true);
    try {
      const r = await apiForm<MachineImport>("/api/machines/import", fd);
      if (commit && r.committed) {
        const c = r.committed;
        message.success(`已新增 ${c.created} 台、更新 ${c.updated} 台，凍結 ${c.frozen} 台的組態`);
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
      title="匯入機台（Excel）"
      open={open}
      onCancel={close}
      width={860}
      okText={writable ? `寫入 ${writable} 台` : "寫入"}
      okButtonProps={{ disabled: !file || !writable, loading: busy, "data-testid": "machine-import-ok" } as never}
      onOk={() => file && send(file, true)}
    >
      <Space direction="vertical" style={{ width: "100%" }}>
        <Typography.Text type="secondary">
          前 20 列內要有表頭：序號、機種圖號，以及客戶、訂單、地點、組裝日、出貨日、狀態（組裝中／已出貨／已報廢）、專案、備註、選配（例如 MOTOR=M15;GUARD=SIDE）。
          已登記的序號會更新資料；狀態空白時，有出貨日視為已出貨。已出貨的機台依出貨日當時的發行版凍結組態。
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
          <Button icon={<UploadOutlined />} loading={busy && !preview} data-testid="machine-import-file">
            選擇 Excel 檔
          </Button>
          {file && <Typography.Text style={{ marginLeft: 8 }}>{file.name}</Typography.Text>}
        </Upload>
        {preview && (
          <>
            <Space wrap>
              {(Object.keys(ACTIONS) as MachineImportRow["action"][]).map((a) => (
                <Tag key={a} color={ACTIONS[a].color}>
                  {ACTIONS[a].label} {preview.counts[a]}
                </Tag>
              ))}
            </Space>
            {preview.counts.error > 0 && <Alert type="warning" showIcon message="有錯誤的列不會匯入，可以修正 Excel 後重新選擇檔案。" />}
            <Table<MachineImportRow>
              size="small"
              rowKey="row"
              dataSource={preview.rows}
              pagination={{ pageSize: 10, hideOnSinglePage: true }}
              data-testid="machine-import-preview"
              columns={[
                { title: "列", dataIndex: "row", width: 50 },
                {
                  title: "動作",
                  dataIndex: "action",
                  width: 80,
                  render: (a: MachineImportRow["action"]) => <Tag color={ACTIONS[a].color}>{ACTIONS[a].label}</Tag>,
                },
                { title: "序號", dataIndex: "serial", width: 130 },
                { title: "機種", dataIndex: "model", width: 140 },
                { title: "狀態", dataIndex: "status", width: 90 },
                { title: "選配", dataIndex: "options", width: 160, render: (v?: string | null) => v || "" },
                {
                  title: "說明",
                  render: (_, r) =>
                    r.errors.length ? (
                      <Typography.Text type="danger">{r.errors.join("；")}</Typography.Text>
                    ) : r.freeze ? (
                      <Typography.Text type="secondary">寫入後凍結組態</Typography.Text>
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
