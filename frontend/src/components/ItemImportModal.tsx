"use client";

import { UploadOutlined } from "@ant-design/icons";
import { Alert, App, Button, Modal, Space, Table, Tag, Typography, Upload } from "antd";
import { useState } from "react";
import { apiForm, type ItemImport, type ItemImportRow } from "@/lib/api";

const ACTIONS: Record<ItemImportRow["action"], { label: string; color: string }> = {
  create: { label: "新增", color: "blue" },
  update: { label: "更新", color: "gold" },
  unchanged: { label: "相同", color: "default" },
  error: { label: "錯誤", color: "red" },
};
const FIELD_LABEL: Record<string, string> = {
  name: "品名",
  spec: "規格",
  material: "材質",
  unit: "單位",
  category: "類別",
  weight: "重量",
  note: "備註",
  params: "零件族／參數",
};

export default function ItemImportModal({ open, onClose, onDone }: { open: boolean; onClose: () => void; onDone: () => void }) {
  const { message } = App.useApp();
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<ItemImport | null>(null);
  const [busy, setBusy] = useState(false);

  async function send(f: File, commit: boolean) {
    const fd = new FormData();
    fd.append("file", f);
    fd.append("commit", commit ? "true" : "false");
    setBusy(true);
    try {
      const r = await apiForm<ItemImport>("/api/items/import-excel", fd);
      if (commit && r.committed) {
        message.success(`已新增 ${r.committed.created} 筆、更新 ${r.committed.updated} 筆`);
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
      title="匯入料號（Excel）"
      open={open}
      onCancel={close}
      width={1000}
      okText={writable ? `寫入 ${writable} 筆` : "寫入"}
      okButtonProps={{ disabled: !file || !writable, loading: busy }}
      onOk={() => file && send(file, true)}
    >
      <Space direction="vertical" style={{ width: "100%" }}>
        <Typography.Text type="secondary">
          第一列（或前 30 列內）要有表頭：料號，以及品名、規格、材質、單位、類別、重量、備註中的任何欄位。依料號更新既有料號；還沒有料號、但已有這個圖號的圖面或
          3D 的會新增（草稿或使用中，依圖面是否發行）。空白的品名與單位不會覆蓋。「零件族」填代碼或名稱、「參數」寫成 D=20;L=150。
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
          <Button icon={<UploadOutlined />} loading={busy && !preview}>
            選擇 Excel 檔
          </Button>
          {file && <Typography.Text style={{ marginLeft: 8 }}>{file.name}</Typography.Text>}
        </Upload>
        {preview && (
          <>
            <Space>
              {(Object.keys(ACTIONS) as ItemImportRow["action"][]).map((a) => (
                <Tag key={a} color={ACTIONS[a].color}>
                  {ACTIONS[a].label} {preview.counts[a]}
                </Tag>
              ))}
            </Space>
            {preview.counts.error > 0 && <Alert type="warning" showIcon message="有錯誤的列不會匯入，可以修正 Excel 後重新選擇檔案。" />}
            <Table<ItemImportRow>
              size="small"
              rowKey="row"
              dataSource={preview.rows}
              pagination={{ pageSize: 10, hideOnSinglePage: true }}
              scroll={{ x: 960 }}
              columns={[
                { title: "列", dataIndex: "row", width: 50 },
                { title: "動作", dataIndex: "action", width: 70, render: (a: ItemImportRow["action"]) => <Tag color={ACTIONS[a].color}>{ACTIONS[a].label}</Tag> },
                { title: "料號", dataIndex: "number", width: 120 },
                { title: "品名", dataIndex: "name", width: 140 },
                { title: "規格", dataIndex: "spec", width: 120 },
                { title: "材質", dataIndex: "material", width: 90 },
                { title: "單位", dataIndex: "unit", width: 60 },
                { title: "重量", dataIndex: "weight", width: 70 },
                {
                  title: "零件族／參數",
                  width: 170,
                  render: (_: unknown, r: ItemImportRow) => (r.family ? `${r.family}：${r.params || "—"}` : ""),
                },
                {
                  title: "變更／錯誤",
                  width: 240,
                  render: (_, r) =>
                    r.errors.length ? (
                      <Typography.Text type="danger">{r.errors.join("；")}</Typography.Text>
                    ) : r.changes.length && r.action === "update" ? (
                      `改 ${r.changes.map((c) => FIELD_LABEL[c] ?? c).join("、")}`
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
