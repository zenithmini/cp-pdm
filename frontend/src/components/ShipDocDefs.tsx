"use client";

import { ArrowDownOutlined, ArrowUpOutlined, CopyOutlined, DeleteOutlined, PlusOutlined } from "@ant-design/icons";
import { Alert, App, Button, Input, Select, Space, Table, Tag, Typography } from "antd";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import DocPicker from "@/components/DocPicker";
import { api, DOC_LANGS, SHIP_REV_MODES, type DocLang, type ShipDocDefs, type ShipRevMode, type WiDocBrief } from "@/lib/api";

type Row = { document: WiDocBrief; label: string; revision_mode: ShipRevMode; lang: DocLang | "" };
const langOptions = [
  { value: "", label: "所有語言" },
  ...(Object.keys(DOC_LANGS) as DocLang[]).map((k) => ({ value: k, label: `只限${DOC_LANGS[k]}` })),
];
const modeOptions = (Object.keys(SHIP_REV_MODES) as ShipRevMode[]).map((k) => ({ value: k, label: SHIP_REV_MODES[k] }));

/** 文件頁「隨機文件」分頁（P76）：機種出貨時要附給客戶的文件（使用手冊、外形圖、迴路圖…）。 */
export default function ShipDocDefsTab({ docId, editable }: { docId: number; editable: boolean }) {
  const { message } = App.useApp();
  const [data, setData] = useState<ShipDocDefs | null>(null);
  const [rows, setRows] = useState<Row[]>([]);
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState(false);
  const [pick, setPick] = useState<number[]>([]);

  const load = useCallback(() => {
    api<ShipDocDefs>(`/api/ship-docs/models/${docId}/defs`)
      .then((d) => {
        setData(d);
        setRows(d.items.map((x) => ({ document: x.document, label: x.label, revision_mode: x.revision_mode, lang: x.lang ?? "" })));
        setDirty(false);
      })
      .catch((e) => message.error(e.message));
  }, [docId, message]);
  useEffect(load, [load]);

  const change = (next: Row[]) => {
    setRows(next);
    setDirty(true);
  };
  const move = (i: number, d: number) => {
    const next = [...rows];
    [next[i], next[i + d]] = [next[i + d], next[i]];
    change(next);
  };
  async function add() {
    if (!pick.length) return;
    try {
      const d = await api<{ id: number; doc_number: string; title: string; doc_type: string; latest_released_version: { revision: string } | null }>(
        `/api/documents/${pick[0]}`,
      );
      if (rows.some((r) => r.document.id === d.id)) return message.warning("這份文件已經在清單裡");
      const doc: WiDocBrief = {
        id: d.id,
        doc_number: d.doc_number,
        full_number: d.doc_number,
        title: d.title,
        doc_type: d.doc_type,
        released_revision: d.latest_released_version?.revision ?? null,
      };
      change([...rows, { document: doc, label: d.title, revision_mode: "machine", lang: "" }]);
      setPick([]);
    } catch (e) {
      message.error((e as Error).message);
    }
  }
  async function copyFrom(modelId: number) {
    try {
      const src = await api<ShipDocDefs>(`/api/ship-docs/models/${modelId}/defs`);
      change(src.items.map((x) => ({ document: x.document, label: x.label, revision_mode: x.revision_mode, lang: x.lang ?? "" })));
      message.info(`已帶入 ${src.model.full_number} 的 ${src.items.length} 份，確認後按儲存`);
    } catch (e) {
      message.error((e as Error).message);
    }
  }
  async function save() {
    setBusy(true);
    try {
      const d = await api<ShipDocDefs>(`/api/ship-docs/models/${docId}/defs`, {
        method: "PUT",
        json: { items: rows.map((r) => ({ document_id: r.document.id, label: r.label, revision_mode: r.revision_mode, lang: r.lang })) },
      });
      setData(d);
      setDirty(false);
      message.success("已儲存隨機文件清單");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Space direction="vertical" style={{ width: "100%" }} data-testid="ship-doc-defs">
      <Typography.Text type="secondary">
        機台出貨時，出貨文件包會依這份清單附上各文件的發行 PDF（加核准章與客戶版浮水印）。「照機台組態版次」用機台凍結時的版次，組態裡沒有這份文件時改用最新發行版。
      </Typography.Text>
      {editable && (
        <Space wrap>
          <div style={{ width: 360 }}>
            <DocPicker value={pick} onChange={(ids) => setPick(ids.slice(-1))} maxCount={1} placeholder="搜尋要附上的文件（使用手冊、外形圖…）" />
          </div>
          <Button icon={<PlusOutlined />} onClick={add} disabled={!pick.length} data-testid="ship-def-add">
            加入
          </Button>
          {data && data.models.length > 0 && (
            <Select
              placeholder="從其他機種複製"
              style={{ width: 260 }}
              suffixIcon={<CopyOutlined />}
              options={data.models.map((m) => ({ value: m.id, label: `${m.full_number} ${m.title}` }))}
              onChange={copyFrom}
              value={null}
            />
          )}
          <Button type="primary" onClick={save} loading={busy} disabled={!dirty} data-testid="ship-def-save">
            儲存
          </Button>
        </Space>
      )}
      {dirty && <Alert type="info" showIcon message="清單已修改，記得按「儲存」。" />}
      <Table<Row>
        rowKey={(r) => r.document.id}
        size="small"
        pagination={false}
        loading={!data}
        dataSource={rows}
        locale={{ emptyText: "還沒有設定隨機文件" }}
        columns={[
          { title: "#", width: 40, render: (_, __, i) => i + 1 },
          {
            title: "標籤",
            width: 220,
            render: (_, r, i) =>
              editable ? (
                <Input
                  value={r.label}
                  maxLength={100}
                  onChange={(e) => change(rows.map((x, j) => (j === i ? { ...x, label: e.target.value } : x)))}
                  data-testid="ship-def-label"
                />
              ) : (
                r.label
              ),
          },
          {
            title: "文件",
            render: (_, r) => (
              <Link href={`/documents/${r.document.id}`}>
                {r.document.full_number} {r.document.title}
              </Link>
            ),
          },
          {
            title: "發行版",
            width: 80,
            render: (_, r) => (r.document.released_revision ? r.document.released_revision : <Tag color="red">未發行</Tag>),
          },
          {
            title: "版次方式",
            width: 170,
            render: (_, r, i) =>
              editable ? (
                <Select
                  value={r.revision_mode}
                  options={modeOptions}
                  style={{ width: 160 }}
                  onChange={(v) => change(rows.map((x, j) => (j === i ? { ...x, revision_mode: v } : x)))}
                />
              ) : (
                SHIP_REV_MODES[r.revision_mode]
              ),
          },
          {
            title: "語言版本",
            width: 150,
            render: (_, r, i) =>
              editable ? (
                <Select
                  value={r.lang}
                  options={langOptions}
                  style={{ width: 140 }}
                  onChange={(v) => change(rows.map((x, j) => (j === i ? { ...x, lang: v } : x)))}
                  data-testid={`ship-def-lang-${i}`}
                />
              ) : (
                langOptions.find((o) => o.value === r.lang)?.label
              ),
          },
          ...(editable
            ? [
                {
                  title: "",
                  width: 120,
                  render: (_: unknown, __: Row, i: number) => (
                    <Space size={2}>
                      <Button size="small" type="text" icon={<ArrowUpOutlined />} disabled={i === 0} onClick={() => move(i, -1)} />
                      <Button size="small" type="text" icon={<ArrowDownOutlined />} disabled={i === rows.length - 1} onClick={() => move(i, 1)} />
                      <Button size="small" type="text" danger icon={<DeleteOutlined />} onClick={() => change(rows.filter((_, j) => j !== i))} />
                    </Space>
                  ),
                },
              ]
            : []),
        ]}
      />
    </Space>
  );
}
