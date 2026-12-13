"use client";

import { ArrowDownOutlined, ArrowUpOutlined, DeleteOutlined, PlusOutlined } from "@ant-design/icons";
import { Alert, App, Button, Input, InputNumber, Modal, Space, Table, Typography } from "antd";
import { useEffect, useState } from "react";
import ItemPicker from "@/components/ItemPicker";
import { api, type BomLineInput, type BomNode, type BomSearchItem, type BomTree } from "@/lib/api";

interface Row {
  key: number;
  find_no: string;
  quantity: number;
  unit: string;
  note: string;
  item: BomSearchItem | null;
  number: string;
  name: string;
}

let seq = 0;

export function nodeToRow(n: BomNode): Row {
  return {
    key: ++seq,
    find_no: n.find_no,
    quantity: n.quantity,
    unit: n.unit,
    note: n.note,
    item: n.document
      ? { kind: "document", ...n.document, preference: n.preference, preference_note: n.preference_note, alt_number: n.alt_number, alt: n.alt }
      : n.part
        ? { kind: "part", ...n.part, preference: n.preference, preference_note: n.preference_note, alt_number: n.alt_number, alt: n.alt }
        : null,
    number: n.raw_number,
    name: n.raw_name,
  };
}

export function rowToLine(r: Row): BomLineInput {
  return {
    find_no: r.find_no,
    quantity: r.quantity,
    unit: r.unit,
    note: r.note,
    child_document_id: r.item?.kind === "document" ? r.item.id : null,
    child_part_id: r.item?.kind === "part" ? r.item.id : null,
    number: r.item ? "" : r.number,
    name: r.item ? "" : r.name,
  };
}

/** 編輯第一階 BOM：加行、刪行、上下移、搜尋文件或外購件，或直接輸入料號（存檔時自動對應）。 */
export default function BomEditor({
  docId,
  tree,
  open,
  onClose,
  onSaved,
}: {
  docId: number;
  tree: BomTree;
  open: boolean;
  onClose: () => void;
  onSaved: (t: BomTree) => void;
}) {
  const { message } = App.useApp();
  const [rows, setRows] = useState<Row[]>([]);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (open) setRows(tree.lines.map(nodeToRow));
  }, [open, tree]);

  const update = (key: number, patch: Partial<Row>) => setRows((rs) => rs.map((r) => (r.key === key ? { ...r, ...patch } : r)));
  const move = (i: number, d: number) =>
    setRows((rs) => {
      const j = i + d;
      if (j < 0 || j >= rs.length) return rs;
      const copy = [...rs];
      [copy[i], copy[j]] = [copy[j], copy[i]];
      return copy;
    });

  function addRow() {
    const nums = rows.map((r) => parseInt(r.find_no, 10)).filter((n) => !isNaN(n));
    setRows((rs) => [
      ...rs,
      { key: ++seq, find_no: String((nums.length ? Math.max(...nums) : 0) + 1), quantity: 1, unit: "PCS", note: "", item: null, number: "", name: "" },
    ]);
  }

  /** 限用件改成建議的料號：用料號搜尋找到同一筆（自製件取 3D／2D 文件）。 */
  async function switchToAlt(key: number, alt: NonNullable<BomSearchItem["alt"]>) {
    try {
      const found = await api<BomSearchItem[]>(`/api/bom/items?q=${encodeURIComponent(alt.number)}`);
      const hit =
        alt.kind === "part"
          ? found.find((i) => i.kind === "part" && i.id === alt.id)
          : found.find((i) => i.kind === "document" && (i.base_number === alt.number || i.id === alt.document_id));
      if (!hit) {
        message.warning(`找不到 ${alt.number} 的文件，請手動搜尋`);
        return;
      }
      update(key, { item: hit });
      message.success(`已改用 ${alt.number} ${alt.name}`);
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  async function save() {
    setSaving(true);
    try {
      const t = await api<BomTree>(`/api/documents/${docId}/bom`, { method: "PUT", json: { lines: rows.map(rowToLine) } });
      message.success(t.unresolved ? `已儲存 BOM，還有 ${t.unresolved} 行未對應` : "已儲存 BOM");
      if (t.warnings?.length) message.warning({ content: `BOM 含限用料號：${t.warnings.join("；")}`, duration: 8 });
      onSaved(t);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <Modal
      title={`編輯 BOM：${tree.number} ${tree.document.title}`}
      open={open}
      onCancel={onClose}
      onOk={save}
      okText="儲存"
      confirmLoading={saving}
      width={1100}
      destroyOnHidden
    >
      <Typography.Paragraph type="secondary">
        可以搜尋選擇文件或外購件；找不到的直接輸入料號與名稱，儲存時會自動對應，仍找不到的標成「未對應」。
      </Typography.Paragraph>
      <Table<Row>
        rowKey="key"
        size="small"
        pagination={false}
        dataSource={rows}
        scroll={{ y: 480 }}
        columns={[
          {
            title: "項次",
            width: 80,
            render: (_, r) => <Input value={r.find_no} maxLength={20} onChange={(e) => update(r.key, { find_no: e.target.value })} />,
          },
          {
            title: "子件（文件／外購件）",
            render: (_, r) => (
              <Space direction="vertical" size={4} style={{ width: "100%" }}>
                <ItemPicker value={r.item} onSelect={(item) => update(r.key, { item })} style={{ width: "100%" }} />
                {!r.item && (
                  <Space.Compact style={{ width: "100%" }}>
                    <Input
                      status={r.number || r.name ? "warning" : undefined}
                      placeholder="料號"
                      value={r.number}
                      onChange={(e) => update(r.key, { number: e.target.value })}
                      style={{ width: "45%" }}
                    />
                    <Input placeholder="名稱" value={r.name} onChange={(e) => update(r.key, { name: e.target.value })} />
                  </Space.Compact>
                )}
                {r.item?.preference === "restricted" && (
                  <Alert
                    type="warning"
                    showIcon
                    data-testid={`bom-restricted-${r.find_no}`}
                    message={`${r.item.number} 已限用${r.item.preference_note ? `：${r.item.preference_note}` : ""}`}
                    description={r.item.alt ? `建議改用 ${r.item.alt.number} ${r.item.alt.name}` : undefined}
                    action={
                      r.item.alt ? (
                        <Button size="small" onClick={() => switchToAlt(r.key, r.item!.alt!)} data-testid={`bom-use-alt-${r.find_no}`}>
                          改用
                        </Button>
                      ) : undefined
                    }
                  />
                )}
                {r.item && (
                  <Button type="link" size="small" style={{ padding: 0 }} onClick={() => update(r.key, { item: null })}>
                    改為輸入料號
                  </Button>
                )}
              </Space>
            ),
          },
          {
            title: "數量",
            width: 100,
            render: (_, r) => (
              <InputNumber min={0.0001} value={r.quantity} onChange={(v) => update(r.key, { quantity: Number(v) || 1 })} style={{ width: "100%" }} />
            ),
          },
          {
            title: "單位",
            width: 80,
            render: (_, r) => <Input value={r.unit} maxLength={16} onChange={(e) => update(r.key, { unit: e.target.value })} />,
          },
          {
            title: "備註",
            width: 180,
            render: (_, r) => <Input value={r.note} onChange={(e) => update(r.key, { note: e.target.value })} />,
          },
          {
            title: "",
            width: 110,
            render: (_, r, i) => (
              <Space size={0}>
                <Button type="text" size="small" icon={<ArrowUpOutlined />} disabled={i === 0} onClick={() => move(i, -1)} />
                <Button type="text" size="small" icon={<ArrowDownOutlined />} disabled={i === rows.length - 1} onClick={() => move(i, 1)} />
                <Button
                  type="text"
                  size="small"
                  danger
                  icon={<DeleteOutlined />}
                  aria-label="刪除"
                  onClick={() => setRows((rs) => rs.filter((x) => x.key !== r.key))}
                />
              </Space>
            ),
          },
        ]}
      />
      <Button style={{ marginTop: 12 }} icon={<PlusOutlined />} onClick={addRow}>
        加一行
      </Button>
    </Modal>
  );
}
