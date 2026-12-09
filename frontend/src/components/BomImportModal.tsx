"use client";

import { UploadOutlined } from "@ant-design/icons";
import { Alert, App, Button, Modal, Radio, Space, Table, Tag, Typography, Upload } from "antd";
import type { UploadFile } from "antd";
import { useEffect, useState } from "react";
import { apiForm, BOM_KINDS, BOM_SUB_STATUS, type BomImportResult, type BomPreviewRow, type BomSubassemblyPlan } from "@/lib/api";

const subKey = (s: BomSubassemblyPlan) => `${s.path}|${s.number}`;
const selectable = (s: BomSubassemblyPlan) => (s.status === "new" || s.status === "diff") && !!s.document;

function PreviewTable({ rows, height }: { rows: BomPreviewRow[]; height?: number }) {
  const kindOf = (r: BomPreviewRow) => (r.document ? "document" : r.part ? "part" : "unresolved");
  return (
    <Table<BomPreviewRow>
      rowKey={(r) => `${r.find_no}-${r.number}-${r.name}`}
      size="small"
      pagination={false}
      scroll={height ? { y: height } : undefined}
      dataSource={rows}
      columns={[
        { title: "項次", dataIndex: "find_no", width: 60 },
        { title: "料號", dataIndex: "number", width: 160 },
        {
          title: "名稱",
          dataIndex: "name",
          render: (n, r) => (
            <span>
              {n}
              {r.is_assembly && (
                <Tag color="blue" style={{ marginLeft: 6 }}>
                  子組立
                </Tag>
              )}
            </span>
          ),
        },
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
  );
}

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
  const [selected, setSelected] = useState<string[]>([]);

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
    if (commit && result) {
      const ids = result.subassemblies.filter((x) => selected.includes(subKey(x)) && selectable(x)).map((x) => x.document!.id);
      form.append("subassemblies", JSON.stringify(ids));
    }
    setBusy(true);
    try {
      const path = mode === "excel" ? "bom/import-excel" : "bom/from-step";
      const r = await apiForm<BomImportResult>(`/api/documents/${docId}/${path}`, form);
      if (commit) {
        message.success(
          `已匯入 ${r.rows.length} 行 BOM${r.unresolved ? `，${r.unresolved} 行未對應` : ""}${
            r.written.length ? `；另外寫入 ${r.written.length} 個子組立的 BOM` : ""
          }`,
        );
        onDone();
      } else {
        setResult(r);
        setSelected(r.subassemblies.filter((x) => x.default_selected && selectable(x)).map(subKey));
      }
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const subs = result?.subassemblies ?? [];
  const nSelected = subs.filter((x) => selected.includes(subKey(x)) && selectable(x)).length;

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
            確認寫入{nSelected ? `（這份＋${nSelected} 個子組立）` : hasBom ? "（取代現有 BOM）" : ""}
          </Button>
        </Space>
      }
    >
      {mode === "excel" ? (
        <Typography.Paragraph type="secondary">
          支援 SolidWorks／Inventor 匯出的 BOM（.xlsx）。會自動找表頭：項次／ITEM NO.、料號／圖號／PART
          NUMBER、名稱／DESCRIPTION、數量／QTY.、單位、備註。 支援多階：依「階層／LEVEL」欄或項次 1.2.3 判斷，子組立的 BOM
          可以一起匯入；本系統匯出的多階 BOM 也能直接匯回。
        </Typography.Paragraph>
      ) : (
        <Typography.Paragraph type="secondary">
          讀取組立 STEP 的整棵產品結構：這份文件取頂層組立的直接子件，子組立的 BOM 可以一起寫入；同一子件出現幾次就是數量，料號從零件名稱開頭擷取。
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
              <Alert
                type="warning"
                showIcon
                message={`${result.unresolved} 行找不到對應的文件或外購件，會標成「未對應」，之後可以在 BOM 分頁手動對應。`}
              />
            )}
            <PreviewTable rows={result.rows} height={subs.length ? 240 : 360} />
            {subs.length > 0 && (
              <>
                <Typography.Title level={5} style={{ marginTop: 12, marginBottom: 0 }}>
                  子組立（{subs.length}）
                </Typography.Title>
                <Typography.Text type="secondary">
                  勾選的子組立會一起寫入 BOM（取代它們現有的 BOM）。沒有 BOM
                  的預設勾選；有差異的請確認後再勾；已發行或被別人簽出的不會修改。點左側箭頭看內容。
                </Typography.Text>
                {result.missing > 0 && (
                  <Alert
                    type="warning"
                    showIcon
                    message={`${result.missing} 個子組立在 PDM 找不到文件，它們的 BOM 這次不會匯入`}
                    description="先建立這些子組立的文件，再匯入一次即可補上它們的 BOM。"
                  />
                )}
                <Table<BomSubassemblyPlan>
                  rowKey={subKey}
                  size="small"
                  pagination={false}
                  dataSource={subs}
                  rowSelection={{
                    selectedRowKeys: selected,
                    onChange: (keys) => setSelected(keys as string[]),
                    getCheckboxProps: (x) => ({ disabled: !selectable(x), "aria-label": `寫入 ${x.number}` }),
                  }}
                  expandable={{ expandedRowRender: (x) => <PreviewTable rows={x.rows} /> }}
                  columns={[
                    { title: "項次", dataIndex: "path", width: 70, render: (p) => p || "—" },
                    { title: "料號", dataIndex: "number", width: 150 },
                    { title: "名稱", dataIndex: "name" },
                    {
                      title: "對應文件",
                      width: 200,
                      render: (_, x) => (x.document ? `${x.document.number} ${x.document.title}` : "—"),
                    },
                    {
                      title: "行數",
                      width: 130,
                      render: (_, x) => (
                        <span>
                          {x.rows.length}
                          {x.unresolved > 0 && <Typography.Text type="danger">（{x.unresolved} 未對應）</Typography.Text>}
                        </span>
                      ),
                    },
                    {
                      title: "狀態",
                      width: 220,
                      render: (_, x) => {
                        const st = BOM_SUB_STATUS[x.status];
                        const d = x.diff;
                        const diffText =
                          d && (x.status === "diff" || x.status === "locked") && (d.added || d.removed || d.changed)
                            ? `新增 ${d.added}、移除 ${d.removed}、數量改變 ${d.changed}`
                            : "";
                        return (
                          <Space direction="vertical" size={0}>
                            <Tag color={st.color}>{st.label}</Tag>
                            {x.reason && <Typography.Text type="secondary">{x.reason}</Typography.Text>}
                            {diffText && <Typography.Text type="secondary">{diffText}</Typography.Text>}
                          </Space>
                        );
                      },
                    },
                  ]}
                />
              </>
            )}
          </>
        )}
      </Space>
    </Modal>
  );
}
