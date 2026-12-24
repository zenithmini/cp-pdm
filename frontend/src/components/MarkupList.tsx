"use client";

import { DeleteOutlined, EditOutlined } from "@ant-design/icons";
import { App, Button, Empty, Input, Modal, Popconfirm, Segmented, Space, Tag, Typography } from "antd";
import dayjs from "dayjs";
import { useState } from "react";
import { api, MARKUP_ACTION, MARKUP_STATUS, type Markup } from "@/lib/api";

const fmt = (t: string) => dayjs(t).format("MM-DD HH:mm");

export type ListFilter = "unresolved" | "all" | "resolved";

type Props = {
  items: Markup[];
  numbers: Map<number, number>;
  currentVersionId: number | null;
  selectedId: number | null;
  filter: ListFilter;
  onFilter: (f: ListFilter) => void;
  onSelect: (m: Markup) => void;
  onChanged: () => void;
};

/** 審查意見清單：每個標註一列，依權限顯示「已修改／結案／不採納／重新開啟／回覆」。 */
export default function MarkupList({ items, numbers, currentVersionId, selectedId, filter, onFilter, onSelect, onChanged }: Props) {
  const { message } = App.useApp();
  const [acting, setActing] = useState<{ m: Markup; action: string } | null>(null);
  const [editing, setEditing] = useState<Markup | null>(null);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState<Set<number>>(new Set());

  const unresolved = items.filter((m) => m.status === "open" || m.status === "answered").length;
  const shown = items.filter((m) =>
    filter === "all" ? true : filter === "unresolved" ? m.status === "open" || m.status === "answered" : m.status === "closed" || m.status === "rejected",
  );

  async function submit() {
    if (!acting && !editing) return;
    const needText = acting ? acting.action === "comment" || acting.action === "rejected" : true;
    if (needText && !text.trim()) {
      message.warning(acting?.action === "rejected" ? "請填寫不採納的原因" : "請填寫內容");
      return;
    }
    setBusy(true);
    try {
      if (editing) {
        await api(`/api/markups/${editing.id}`, { method: "PUT", json: { comment: text } });
      } else if (acting) {
        await api(`/api/markups/${acting.m.id}/reply`, { method: "POST", json: { action: acting.action, text } });
        message.success(MARKUP_ACTION[acting.action] + "完成");
      }
      setActing(null);
      setEditing(null);
      setText("");
      onChanged();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function remove(m: Markup) {
    try {
      await api(`/api/markups/${m.id}`, { method: "DELETE" });
      onChanged();
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  const act = (m: Markup, action: string) => {
    setText("");
    setActing({ m, action });
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 8, minHeight: 0 }}>
      <Space style={{ justifyContent: "space-between", width: "100%" }}>
        <Segmented<ListFilter>
          size="small"
          value={filter}
          onChange={onFilter}
          options={[
            { value: "unresolved", label: `未結案 ${unresolved}` },
            { value: "resolved", label: `已結案 ${items.length - unresolved}` },
            { value: "all", label: `全部 ${items.length}` },
          ]}
        />
      </Space>
      {shown.length === 0 && <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={items.length ? "沒有符合的意見" : "還沒有審查意見"} />}
      {shown.map((m) => {
        const st = MARKUP_STATUS[m.status];
        const other = currentVersionId !== null && m.version.id !== currentVersionId;
        const expanded = open.has(m.id);
        return (
          <div
            key={m.id}
            data-testid={`markup-item-${m.id}`}
            onClick={() => onSelect(m)}
            style={{
              border: `1px solid ${selectedId === m.id ? "var(--cp-accent)" : "#f0f0f0"}`,
              background: selectedId === m.id ? "var(--cp-tint)" : "#fff",
              borderRadius: 8,
              padding: "8px 10px",
              cursor: "pointer",
            }}
          >
            <Space size={6} wrap>
              <span
                style={{
                  display: "inline-flex",
                  alignItems: "center",
                  justifyContent: "center",
                  minWidth: 22,
                  height: 22,
                  borderRadius: 11,
                  background: m.color,
                  color: "#fff",
                  fontSize: 12,
                  fontWeight: 600,
                }}
              >
                {numbers.get(m.id)}
              </span>
              <Tag color={st.color} style={{ marginInlineEnd: 0 }}>
                {st.label}
              </Tag>
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                {m.where}・{other ? <Tag style={{ marginInlineEnd: 0 }}>標在 {m.version.label}</Tag> : m.version.label}
              </Typography.Text>
            </Space>
            <div style={{ margin: "6px 0 4px", whiteSpace: "pre-line" }}>{m.comment}</div>
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              {m.author.display_name}・{fmt(m.created_at)}
              {m.closed_by && m.closed_at ? `　${m.closed_by.display_name} ${MARKUP_STATUS[m.status].label} ${fmt(m.closed_at)}` : ""}
            </Typography.Text>
            {m.replies.length > 0 && (
              <div>
                <Button
                  type="link"
                  size="small"
                  style={{ padding: 0 }}
                  onClick={(e) => {
                    e.stopPropagation();
                    const n = new Set(open);
                    if (expanded) n.delete(m.id);
                    else n.add(m.id);
                    setOpen(n);
                  }}
                >
                  {expanded ? "收合" : `${m.replies.length} 則處理紀錄`}
                </Button>
                {expanded && (
                  <div style={{ borderLeft: "2px solid #f0f0f0", paddingLeft: 8, marginTop: 4 }}>
                    {m.replies.map((r) => (
                      <div key={r.id} style={{ fontSize: 12, marginBottom: 4 }}>
                        <Typography.Text strong style={{ fontSize: 12 }}>
                          {r.author.display_name}
                        </Typography.Text>{" "}
                        <Tag style={{ fontSize: 11, lineHeight: "16px", marginInlineEnd: 4 }}>{MARKUP_ACTION[r.action] ?? r.action}</Tag>
                        <Typography.Text type="secondary" style={{ fontSize: 11 }}>
                          {fmt(r.created_at)}
                        </Typography.Text>
                        {r.text && <div style={{ whiteSpace: "pre-line" }}>{r.text}</div>}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}
            <Space size={4} wrap style={{ marginTop: 6 }} onClick={(e) => e.stopPropagation()}>
              {m.can_answer && (
                <Button size="small" onClick={() => act(m, "answered")}>
                  已修改
                </Button>
              )}
              {m.can_close && (
                <Button size="small" type="primary" ghost onClick={() => act(m, "closed")}>
                  結案
                </Button>
              )}
              {m.can_close && (
                <Button size="small" onClick={() => act(m, "rejected")}>
                  不採納
                </Button>
              )}
              {m.can_reopen && (
                <Button size="small" onClick={() => act(m, "reopened")}>
                  重新開啟
                </Button>
              )}
              <Button size="small" type="text" onClick={() => act(m, "comment")}>
                回覆
              </Button>
              {m.can_edit && (
                <Button
                  size="small"
                  type="text"
                  aria-label="修改意見"
                  icon={<EditOutlined />}
                  onClick={() => {
                    setText(m.comment);
                    setEditing(m);
                  }}
                />
              )}
              {m.can_delete && (
                <Popconfirm title="刪除這則意見？" onConfirm={() => remove(m)}>
                  <Button size="small" type="text" danger aria-label="刪除意見" icon={<DeleteOutlined />} />
                </Popconfirm>
              )}
            </Space>
          </div>
        );
      })}
      <Modal
        title={editing ? "修改意見" : acting ? MARKUP_ACTION[acting.action] : ""}
        open={!!acting || !!editing}
        onOk={submit}
        confirmLoading={busy}
        onCancel={() => {
          setActing(null);
          setEditing(null);
        }}
        okText="確定"
        destroyOnHidden
      >
        {acting && (
          <Typography.Paragraph type="secondary" ellipsis={{ rows: 2 }}>
            #{numbers.get(acting.m.id)}　{acting.m.comment}
          </Typography.Paragraph>
        )}
        <Input.TextArea
          aria-label="內容"
          rows={3}
          autoFocus
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder={
            editing
              ? ""
              : acting?.action === "answered"
                ? "說明修改內容（選填），例：已補上公差"
                : acting?.action === "rejected"
                  ? "不採納的原因"
                  : acting?.action === "comment"
                    ? "回覆內容"
                    : "說明（選填）"
          }
        />
      </Modal>
    </div>
  );
}
