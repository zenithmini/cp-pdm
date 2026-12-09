"use client";

import { UploadOutlined } from "@ant-design/icons";
import { Alert, App, Button, Modal, Radio, Space, Table, Tag, Typography, Upload } from "antd";
import type { UploadFile } from "antd";
import { useEffect, useState } from "react";
import { apiForm, BOM_KINDS, type BomImportResult, type BomPreviewRow } from "@/lib/api";

/** Excel／STEP 匯入 BOM：先預覽每行的對應結果，確認後才寫入。 */
export default function BomImportModal({
  docId,
  mode,
  ownFileIsStep,
  hasBom,
  open,
  onClose,
  onDone,
}: {
  docId: number;
  mode: "excel" | "step";
  ownFileIsStep: boolean;
  hasBom: boolean;
  open: boolean;
  onClose: () => void;
  onDone: () => void;
}) {
  const { message } = App.useApp();
  const [files, setFiles] = useState<UploadFile[]>([]);
  const [useOwn, setUseOwn] = useState(ownFileIsStep);
  const [result, setResult] = useState<BomImportResult | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (open) {
      setFiles([]);
      setResult(null);
      setUseOwn(mode === "step" && ownFileIsStep);
    }
  }, [open, mode, ownFileIsStep]);

  const file = files[0]?.originFileObj;
  const ready = mode === "step" && useOwn ? true : !!file;

  async function send(commit: boolean) {
    const form = new FormData();
    if (!(mode === "step" && useOwn) && file) form.append("file", file);
    form.append("commit", commit ? "true" : "false");
    setBusy(true);
    try {
      const path = mode === "excel" ? "bom/import-excel" : "bom/from-step";
      const r = await apiForm<BomImportResult>(`/api/documents/${docId}/${path}`, form);
      if (commit) {
        message.success(`已匯入 ${r.rows.length} 行 BOM${r.unresolved ? `，${r.unresolved} 行未對應` : ""}`);
        onDone();
      } else {
        setResult(r);
      }
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const kindOf = (r: BomPreviewRow) => (r.document ? "document" : r.part ? "part" : "unresolved");

  return (
    <Modal
      title={mode === "excel" ? "匯入 BOM Excel" : "從 STEP 產生 BOM"}
      open={open}
      onCancel={onClose}
      width={960}
      destroyOnHidden
      footer={
        <Space>
          <Button onClick={onClose}>取消</Button>
          <Button disabled={!ready} loading={busy && !result} onClick={() => send(false)}>
            預覽
          </Button>
          <Button type="primary" disabled={!result || result.rows.length === 0} loading={busy && !!result} onClick={() => send(true)}>
            確認寫入{hasBom ? "（取代現有 BOM）" : ""}
          </Button>
        </Space>
      }
    >
      {mode === "excel" ? (
        <Typography.Paragraph type="secondary">
          支援 SolidWorks／Inventor 匯出的 BOM（.xlsx）。會自動找表頭：項次／ITEM NO.、料號／圖號／PART NUMBER、名稱／DESCRIPTION、數量／QTY.、單位、備註。
          只匯入第一階，項次含「.」的子階行會略過。
        </Typography.Paragraph>
      ) : (
        <Typography.Paragraph type="secondary">
          讀取組立 STEP 的產品結構，取頂層組立的直接子件；同一子件出現幾次就是數量，料號從零件名稱開頭擷取。
        </Typography.Paragraph>
      )}
      <Space direction="vertical" style={{ width: "100%" }}>
        {mode === "step" && ownFileIsStep && (
          <Radio.Group
            value={useOwn}
            onChange={(e) => {
              setUseOwn(e.target.value);
              setResult(null);
            }}
          >
            <Radio value>使用這份文件的 STEP 檔</Radio>
            <Radio value={false}>另外上傳 STEP</Radio>
          </Radio.Group>
        )}
        {!(mode === "step" && useOwn) && (
          <Upload
            maxCount={1}
            fileList={files}
            accept={mode === "excel" ? ".xlsx" : ".step,.stp"}
            beforeUpload={() => false}
            onChange={({ fileList }) => {
              setFiles(fileList.slice(-1));
              setResult(null);
            }}
          >
            <Button icon={<UploadOutlined />}>選擇{mode === "excel" ? " Excel" : " STEP"} 檔</Button>
          </Upload>
        )}
        {result && (
          <>
            {result.top && <div>頂層組立：{result.top}</div>}
            {result.notes.map((n) => (
              <Alert key={n} type="info" showIcon message={n} />
            ))}
            {result.unresolved > 0 && (
              <Alert type="warning" showIcon message={`${result.unresolved} 行找不到對應的文件或外購件，會標成「未對應」，之後可以在 BOM 分頁手動對應。`} />
            )}
            <Table<BomPreviewRow>
              rowKey={(r, i) => `${i}-${r.number}`}
              size="small"
              pagination={false}
              scroll={{ y: 360 }}
              dataSource={result.rows}
              columns={[
                { title: "項次", dataIndex: "find_no", width: 60 },
                { title: "料號", dataIndex: "number", width: 160 },
                { title: "名稱", dataIndex: "name" },
                { title: "數量", dataIndex: "quantity", width: 70 },
                { title: "單位", dataIndex: "unit", width: 60 },
                {
                  title: "對應結果",
                  width: 260,
                  render: (_, r) => {
                    const k = kindOf(r);
                    const ref = r.document ?? r.part;
                    return (
                      <span>
                        <Tag color={BOM_KINDS[k].color}>{BOM_KINDS[k].label}</Tag>
                        {ref && `${ref.number} ${ref.title}`}
                      </span>
                    );
                  },
                },
              ]}
            />
          </>
        )}
      </Space>
    </Modal>
  );
}
