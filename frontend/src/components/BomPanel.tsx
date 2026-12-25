"use client";

import {
  DownloadOutlined,
  EditOutlined,
  FileExcelOutlined,
  FileZipOutlined,
  LinkOutlined,
  ReloadOutlined,
  ShareAltOutlined,
} from "@ant-design/icons";
import { Alert, App, Button, Dropdown, Empty, Modal, Segmented, Space, Spin, Table, Tag, Tooltip, Typography } from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { langItems } from "@/components/LangExport";
import BomEditor, { nodeToRow, rowToLine } from "@/components/BomEditor";
import BomImportModal from "@/components/BomImportModal";
import BomCompare from "@/components/BomCompare";
import BomRollup from "@/components/BomRollup";
import ItemPicker from "@/components/ItemPicker";
import LifecycleTag from "@/components/LifecycleTag";
import PreferenceTag from "@/components/PreferenceTag";
import { canEdit as canEditUser, useCurrentUser } from "@/lib/session";
import { api, authUrl, BOM_KINDS, BOM_SOURCES, DOC_TYPES, type BomNode, type BomSearchItem, type BomTree } from "@/lib/api";

type Row = Omit<BomNode, "children"> & { key: string; children?: Row[] };

function toRows(nodes: BomNode[], prefix = ""): Row[] {
  return nodes.map((n, i) => {
    const key = `${prefix}${i}`;
    return { ...n, key, children: n.children.length ? toRows(n.children, `${key}.`) : undefined };
  });
}

/** 文件明細頁的 BOM 分頁：多階樹狀表格、編輯、匯入、匯出、打包下載。 */
export default function BomPanel({
  docId,
  editable,
  ownFileIsStep,
  versionId,
  initialView,
  compareLeft,
  compareRight,
}: {
  docId: number;
  editable: boolean;
  ownFileIsStep: boolean;
  versionId?: number;
  initialView?: string | null;
  compareLeft?: number;
  compareRight?: number;
}) {
  const { message } = App.useApp();
  const user = useCurrentUser();
  const [tree, setTree] = useState<BomTree | null>(null);
  const [editing, setEditing] = useState(false);
  const [importMode, setImportMode] = useState<"excel" | "step" | null>(null);
  const [mapping, setMapping] = useState<BomNode | null>(null);
  const [mapItem, setMapItem] = useState<BomSearchItem | null>(null);
  const [expanded, setExpanded] = useState<React.Key[]>([]);
  const [view, setView] = useState<"structure" | "rollup" | "compare">(
    initialView === "compare" || initialView === "rollup" ? initialView : "structure",
  );

  const load = useCallback(async () => {
    const sp = new URLSearchParams({ levels: "0" });
    if (versionId) sp.set("version_id", String(versionId));
    const t = await api<BomTree>(`/api/documents/${docId}/bom?${sp}`);
    setTree(t);
  }, [docId, versionId]);

  useEffect(() => {
    load().catch((e) => message.error(e.message));
  }, [load, message]);

  if (!tree) return <Spin />;
  const canEdit = editable && tree.editable;
  const rows = toRows(tree.lines);
  const allKeys: string[] = [];
  const collect = (rs: Row[]) =>
    rs.forEach((r) => {
      if (r.children) {
        allKeys.push(r.key);
        collect(r.children);
      }
    });
  collect(rows);

  async function saveMapping() {
    if (!tree || !mapping || !mapItem) return;
    const lines = tree.lines.map((n) => {
      const r = nodeToRow(n);
      if (n.line_id === mapping.line_id) r.item = mapItem;
      return rowToLine(r);
    });
    try {
      const t = await api<BomTree>(`/api/documents/${docId}/bom`, { method: "PUT", json: { lines } });
      message.success(`已對應到 ${mapItem.number}`);
      setMapping(null);
      setMapItem(null);
      setTree(t);
      await load();
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  const exportUrl = (mode: string) =>
    authUrl(`/api/documents/${docId}/bom/export?mode=${mode}${versionId ? `&version_id=${versionId}` : ""}`);

  return (
    <Space direction="vertical" size={12} style={{ width: "100%" }}>
      <Space wrap style={{ justifyContent: "space-between", width: "100%" }}>
        <Space wrap>
          {canEdit && (
            <>
              <Button type="primary" icon={<EditOutlined />} onClick={() => setEditing(true)}>
                編輯 BOM
              </Button>
              <Button icon={<FileExcelOutlined />} onClick={() => setImportMode("excel")}>
                匯入 Excel
              </Button>
              <Button icon={<ShareAltOutlined />} onClick={() => setImportMode("step")}>
                從 STEP 產生
              </Button>
            </>
          )}
          <Dropdown
            menu={{
              items: [
                { key: "single", label: "單階 BOM", children: langItems(exportUrl("single"), "bom-export-single") },
                { key: "multi", label: "多階 BOM（含子組立）", children: langItems(exportUrl("multi"), "bom-export-multi") },
              ],
            }}
          >
            <Button icon={<DownloadOutlined />}>匯出 Excel</Button>
          </Dropdown>
          {canEditUser(user) ? (
            <Dropdown
              menu={{
                items: [
                  { key: "pack", label: <a href={authUrl(`/api/documents/${docId}/pack`)}>PDF 加浮水印</a> },
                  { key: "originals", label: <a href={authUrl(`/api/documents/${docId}/pack?originals=true`)}>含原檔（無浮水印）</a> },
                  { type: "divider" },
                  {
                    key: "hint",
                    disabled: true,
                    label: (
                      <Typography.Text type="secondary" style={{ display: "block", maxWidth: 280, whiteSpace: "normal" }}>
                        CAD 檔保留原始檔名，請全部解壓縮後再開組合件。「含原檔」會放組合件使用的零件版本；已有較新版的另外放在「較新版本」資料夾。
                      </Typography.Text>
                    ),
                  },
                ],
              }}
            >
              <Button icon={<FileZipOutlined />}>打包下載</Button>
            </Dropdown>
          ) : (
            <Tooltip title="PDF 會蓋浮水印；CAD 原檔改放轉出的 PDF">
              <Button icon={<FileZipOutlined />} href={authUrl(`/api/documents/${docId}/pack`)}>
                打包下載
              </Button>
            </Tooltip>
          )}
          <Button icon={<ReloadOutlined />} onClick={() => load()} aria-label="重新整理" />
        </Space>
        <Typography.Text type="secondary">
          {tree.version_label}
          {tree.released ? "（發行版，BOM 已凍結）" : ""}
          {tree.bom_source && `・${BOM_SOURCES[tree.bom_source] ?? tree.bom_source}`}
          {tree.bom_updated_at && `・${dayjs(tree.bom_updated_at).format("YYYY-MM-DD HH:mm")}`}
        </Typography.Text>
      </Space>

      {tree.bom_source === "cad" && canEdit && (
        <Alert
          type="info"
          showIcon
          message="這份 BOM 由 SolidWorks 組立自動產生"
          description="CAD Worker 預設以組立檔為準：手動修改後，下次簽入新的組立檔時會被覆寫。要保留手動內容，請請管理員把 CAD Worker 的 BOM 政策改為「只在 BOM 空白時寫入」。"
        />
      )}

      {tree.unresolved > 0 && (
        <Alert
          type="warning"
          showIcon
          message={`有 ${tree.unresolved} 行未對應到文件或外購件${canEdit ? "，請點該行的「對應」或編輯 BOM" : ""}`}
        />
      )}

      {!!tree.outdated && (
        <Alert
          type="info"
          showIcon
          data-testid="bom-outdated"
          message={`有 ${tree.outdated} 個零件已有較新版，組合件還在使用舊檔名`}
          description="要改用新版，請在 SolidWorks 把零件換成新檔名，再簽入組合件。打包「含原檔」時兩版都會放，新版在「較新版本」資料夾。"
        />
      )}

      {(rows.length > 0 || view === "compare") && (
        <Segmented
          value={view}
          onChange={(v) => setView(v as "structure" | "rollup" | "compare")}
          options={[
            { value: "structure", label: "BOM 結構" },
            { value: "rollup", label: "重量與成本" },
            { value: "compare", label: "版次比較" },
          ]}
          data-testid="bom-view"
        />
      )}

      {view === "compare" ? (
        <BomCompare docId={docId} currentVersionId={tree.version_id} initialLeft={compareLeft} initialRight={compareRight} />
      ) : view === "rollup" && rows.length > 0 ? (
        <BomRollup docId={docId} versionId={tree.version_id} />
      ) : rows.length === 0 ? (
        <Empty
          description={
            canEdit ? "還沒有 BOM，可以手動編輯、匯入 Excel 或從組立 STEP 產生" : "沒有 BOM"
          }
        />
      ) : (
        <>
          <Space>
            <Button size="small" onClick={() => setExpanded(allKeys)} disabled={!allKeys.length}>
              全部展開
            </Button>
            <Button size="small" onClick={() => setExpanded([])} disabled={!allKeys.length}>
              全部收合
            </Button>
          </Space>
          <Table<Row>
            rowKey="key"
            size="small"
            pagination={false}
            dataSource={rows}
            expandable={{ expandedRowKeys: expanded, onExpandedRowsChange: (k) => setExpanded([...k]) }}
            rowClassName={(r) => (r.kind === "unresolved" ? "bom-unresolved" : "")}
            columns={[
              { title: "項次", width: 110, render: (_, r) => r.path },
              {
                title: "圖號／料號",
                width: 200,
                render: (_, r) =>
                  r.document ? (
                    <Space size={6}>
                      <Link href={`/documents/${r.document.id}`}>{r.number}</Link>
                      {r.document.doc_type === "model_3d" && (
                        <Link
                          href={`/part-search?tab=geometry&doc=${r.document.id}`}
                          style={{ fontSize: 12 }}
                          title="在整個庫中找 3D 外形相似的零件"
                          data-testid={`bom-similar-${r.path}`}
                        >
                          找相似
                        </Link>
                      )}
                    </Space>
                  ) : r.part ? (
                    <Link href={`/parts/${r.part.id}`}>{r.number}</Link>
                  ) : (
                    <Typography.Text type="danger">{r.number || "（無料號）"}</Typography.Text>
                  ),
              },
              {
                title: "名稱",
                render: (_, r) => (
                  <span>
                    {r.name}
                    <span style={{ marginLeft: 6 }}>
                      <PreferenceTag mark={r} testid={`bom-pref-${r.path}`} />
                      <LifecycleTag
                        lifecycle={r.lifecycle}
                        message={r.lifecycle_message}
                        suggest={r.lifecycle_suggest}
                        testid={`bom-lc-${r.path}`}
                      />
                    </span>
                    {r.uses && (
                      <Tooltip title={`${r.uses.used_file} → ${r.uses.newer_file}${r.uses.inferred ? "（依上傳時間推定）" : ""}`}>
                        <Tag color="orange" style={{ marginLeft: 6 }} data-testid={`bom-uses-${r.path}`}>
                          組合件使用 {r.uses.used} 版，已有 {r.uses.newer} 版
                        </Tag>
                      </Tooltip>
                    )}
                    {r.cycle && (
                      <Tag color="red" style={{ marginLeft: 6 }}>
                        循環參照
                      </Tag>
                    )}
                  </span>
                ),
              },
              {
                title: "類型",
                width: 100,
                render: (_, r) =>
                  r.document ? (
                    <Tag color="blue">{DOC_TYPES[r.document.doc_type]}</Tag>
                  ) : (
                    <Tag color={BOM_KINDS[r.kind].color}>{BOM_KINDS[r.kind].label}</Tag>
                  ),
              },
              {
                title: "版次",
                width: 110,
                render: (_, r) =>
                  r.document ? (
                    <span>
                      {r.revision ?? "—"} {r.released ? <Tag color="green">發行</Tag> : <Tag>未發行</Tag>}
                    </span>
                  ) : (
                    r.part?.vendor ?? ""
                  ),
              },
              { title: "數量", width: 70, render: (_, r) => r.quantity },
              { title: "累計", width: 70, render: (_, r) => (r.level > 1 ? r.total_quantity : "") },
              { title: "單位", dataIndex: "unit", width: 60 },
              { title: "備註", dataIndex: "note", width: 160 },
              ...(canEdit
                ? [
                    {
                      title: "",
                      width: 80,
                      render: (_: unknown, r: Row) =>
                        r.level === 1 && r.kind === "unresolved" ? (
                          <Button
                            size="small"
                            type="link"
                            icon={<LinkOutlined />}
                            onClick={() => {
                              setMapping(r as unknown as BomNode);
                              setMapItem(null);
                            }}
                          >
                            對應
                          </Button>
                        ) : null,
                    },
                  ]
                : []),
            ]}
          />
        </>
      )}

      <BomEditor
        docId={docId}
        tree={tree}
        open={editing}
        onClose={() => setEditing(false)}
        onSaved={async () => {
          setEditing(false);
          await load();
        }}
      />
      {importMode && (
        <BomImportModal
          docId={docId}
          mode={importMode}
          ownFileIsStep={ownFileIsStep}
          hasBom={tree.lines.length > 0}
          open
          onClose={() => setImportMode(null)}
          onDone={async () => {
            setImportMode(null);
            await load();
          }}
        />
      )}
      <Modal
        title={`對應：${mapping?.raw_number ?? ""} ${mapping?.raw_name ?? ""}`}
        open={!!mapping}
        onCancel={() => setMapping(null)}
        onOk={saveMapping}
        okButtonProps={{ disabled: !mapItem }}
        okText="對應"
        destroyOnHidden
      >
        <ItemPicker value={mapItem} onSelect={setMapItem} style={{ width: "100%" }} />
      </Modal>
      <style>{`.bom-unresolved td { background: #fff1f0 !important; }`}</style>
    </Space>
  );
}
