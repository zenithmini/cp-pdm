"use client";

import { CheckOutlined, DeleteOutlined, EditOutlined, PlayCircleOutlined, PlusOutlined, StopOutlined } from "@ant-design/icons";
import { Alert, App, Button, Checkbox, Descriptions, Drawer, Input, List, Modal, Popconfirm, Progress, Select, Space, Spin, Tag, Tooltip, Typography } from "antd";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import DocPicker from "@/components/DocPicker";
import TaskEditModal from "@/components/TaskEditModal";
import { FileList } from "@/components/sales/shared";
import TaskFiles from "@/components/TaskFiles";
import { TaskDue, TaskTags } from "@/components/TaskTags";
import { api, DELIVERABLE_STATUS, TASK_PRIORITY, TASK_STATUS, type Deliverable, type WorkTask } from "@/lib/api";
import { can, useCurrentUser } from "@/lib/session";

/** 工作可以按的動作：開始、完成、卡住。清單與詳細視窗共用。 */
export function TaskActions({ t, onDone, size = "small" }: { t: WorkTask; onDone: () => void; size?: "small" | "middle" }) {
  const { message } = App.useApp();
  const [blocking, setBlocking] = useState(false);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState("");
  const open = t.status !== "done" && t.status !== "cancelled";

  async function go(action: string, note = "") {
    setBusy(action);
    try {
      await api(`/api/tasks/${t.id}/report`, { method: "POST", json: { action, text: note } });
      setBlocking(false);
      setText("");
      onDone();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy("");
    }
  }
  const compact = size === "small"; // 表格內：完成不用主色，卡住只放圖示
  if (!t.can_report || (t.status === "done" && t.units > 0) || (t.status === "cancelled" && !t.can_edit)) return null;
  return (
    <Space size={4} wrap onClick={(e) => e.stopPropagation()}>
      {t.status === "not_started" && (
        <Button size={size} icon={<PlayCircleOutlined />} loading={busy === "start"} onClick={() => go("start")}>
          開始
        </Button>
      )}
      {open && (t.units === 0 || (!!t.rework && t.units_done === t.units)) && (
        <Button size={size} type={compact ? "default" : "primary"} icon={<CheckOutlined />} loading={busy === "done"} onClick={() => go("done")}>
          完成
        </Button>
      )}
      {open && !t.blocked && (
        <Tooltip title={compact ? "回報卡住" : ""}>
          <Button size={size} icon={<StopOutlined />} aria-label="回報卡住" onClick={() => setBlocking(true)}>
            {compact ? null : "回報卡住"}
          </Button>
        </Tooltip>
      )}
      {open && t.blocked && (
        <Button size={size} loading={busy === "unblock"} onClick={() => go("unblock")}>
          已解決
        </Button>
      )}
      {t.status === "done" && t.units === 0 && (
        <Button size={size} loading={busy === "reopen"} onClick={() => go("reopen")}>
          重新開啟
        </Button>
      )}
      {t.status === "cancelled" && t.can_edit && (
        <Button size={size} loading={busy === "restore"} onClick={() => go("restore")}>
          恢復
        </Button>
      )}
      <Modal
        title={`回報卡住：${t.title}`}
        open={blocking}
        onCancel={() => setBlocking(false)}
        onOk={() => go("block", text)}
        okText="送出"
        okButtonProps={{ disabled: !text.trim(), loading: busy === "block" }}
      >
        <Input.TextArea autoFocus rows={3} maxLength={1000} value={text} onChange={(e) => setText(e.target.value)} placeholder="卡在哪裡、需要誰幫忙；會通知派工的人與專案負責人" />
      </Modal>
    </Space>
  );
}

function AddDeliverables({ t, onDone }: { t: WorkTask; onDone: (ids: number[]) => void }) {
  const [items, setItems] = useState<Deliverable[] | null>(null);
  const [ids, setIds] = useState<number[]>([]);
  useEffect(() => {
    api<{ items: Deliverable[] }>(`/api/projects/${t.project!.id}/deliverables`)
      .then((r) => setItems(r.items.filter((d) => !d.task && !d.waived)))
      .catch(() => setItems([]));
  }, [t]);
  return (
    <Space.Compact style={{ width: "100%" }}>
      <Select
        mode="multiple"
        style={{ width: "100%" }}
        value={ids}
        onChange={setIds}
        loading={!items}
        optionFilterProp="label"
        placeholder="從交付清單選擇"
        notFoundContent="沒有可選的交付項目"
        options={(items ?? []).map((d) => ({ value: d.id, label: `${d.doc_number} ${d.title}`.trim() }))}
      />
      <Button disabled={!ids.length} onClick={() => onDone(ids)}>
        加入
      </Button>
    </Space.Compact>
  );
}

export default function TaskDrawer({ taskId, onClose, onChanged }: { taskId: number | null; onClose: () => void; onChanged: () => void }) {
  const user = useCurrentUser();
  const { message } = App.useApp();
  const [t, setT] = useState<WorkTask | null>(null);
  const [editing, setEditing] = useState(false);
  const [adding, setAdding] = useState<"" | "doc" | "deliverable">("");
  const [docs, setDocs] = useState<number[]>([]);

  const load = useCallback(() => {
    if (!taskId) return;
    api<WorkTask>(`/api/tasks/${taskId}`)
      .then(setT)
      .catch((e) => {
        message.error((e as Error).message);
        onClose();
      });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [taskId, message]);
  useEffect(() => {
    setT(null);
    setAdding("");
    load();
  }, [load]);

  const refresh = () => {
    load();
    onChanged();
  };
  async function call(url: string, method: string, json?: unknown, after?: () => void) {
    try {
      await api(url, { method, json });
      setAdding("");
      setDocs([]);
      (after ?? refresh)();
    } catch (e) {
      message.error((e as Error).message);
      load();
    }
  }
  const open = !!t && t.status !== "done" && t.status !== "cancelled";

  return (
    <Drawer open={!!taskId} onClose={onClose} width={600} styles={{ wrapper: { maxWidth: "100vw" } }} title={t?.title ?? "工作"} data-testid="task-drawer">
      {!t ? (
        <Spin />
      ) : (
        <Space direction="vertical" size={16} style={{ width: "100%" }}>
          <Space wrap>
            <TaskTags t={t} />
            <TaskDue t={t} />
          </Space>
          {t.blocked && <Alert type="error" showIcon message={`卡住：${t.blocked}`} />}
          {t.waiting_for.length > 0 && <Alert type="warning" showIcon message={`前置工作還沒完成：${t.waiting_for.join("、")}`} />}
          {t.rework && (
            <Alert
              type="warning"
              showIcon
              message="業務退回，請依原因修改"
              description={
                <>
                  <div style={{ whiteSpace: "pre-wrap" }}>{t.rework}</div>
                  <div>改好後按「完成」，業務會再確認一次。</div>
                </>
              }
            />
          )}
          <TaskActions t={t} onDone={refresh} size="middle" />
          {t.request && (
            <div data-testid="task-request">
              <Space wrap size={6} style={{ marginBottom: t.request.files.length ? 8 : 0 }}>
                <span>來自業務需求單</span>
                {t.request.visible ? <Link href={`/sales-requests?id=${t.request.id}`}>{t.request.number}</Link> : t.request.number}
                <Typography.Text type="secondary">
                  {[t.request.requester.display_name, t.request.customer, `希望 ${t.request.wanted_on} 完成`].filter(Boolean).join("・")}
                </Typography.Text>
              </Space>
              <FileList files={t.request.files} href={(f) => `/api/sales-requests/files/${f.id}`} />
            </div>
          )}
          <Descriptions
            size="small"
            column={1}
            bordered
            items={[
              { key: "p", label: "專案", children: t.project ? <Link href={`/projects/${t.project.id}?tab=tasks`}>{`${t.project.code} ${t.project.name}`}</Link> : "不屬於專案" },
              { key: "s", label: "階段", children: t.stage || "—" },
              { key: "o", label: "負責人", children: t.owner.display_name },
              ...(t.members.length ? [{ key: "m", label: "協作者", children: t.members.map((m) => m.display_name).join("、") }] : []),
              { key: "a", label: "派工人", children: t.assigned_by.display_name },
              { key: "d", label: "日期", children: `${t.start_date ?? "未定"} ～ ${t.due_date ?? "未定"}` },
              { key: "h", label: "預估工時", children: t.hours === 0 ? "里程碑，不計工時" : t.hours ? `${t.hours} 小時` : "未填" },
              { key: "r", label: "優先度", children: TASK_PRIORITY[t.priority] },
              ...(t.depends_on.length
                ? [
                    {
                      key: "x",
                      label: "前置工作",
                      children: (
                        <Space direction="vertical" size={2}>
                          {t.depends_on.map((d) => (
                            <span key={d.id}>
                              {d.title} <Tag color={TASK_STATUS[d.status].color}>{TASK_STATUS[d.status].label}</Tag>
                            </span>
                          ))}
                        </Space>
                      ),
                    },
                  ]
                : []),
              ...(t.note ? [{ key: "n", label: "說明", children: <span style={{ whiteSpace: "pre-wrap" }}>{t.note}</span> }] : []),
            ]}
          />

          <div>
            <Typography.Title level={5}>圖面與交付項目</Typography.Title>
            {t.units > 0 ? (
              <>
                <Progress percent={Math.round(t.progress * 100)} format={() => `${t.units_done}/${t.units} 張`} />
                <Typography.Paragraph type="secondary">簽出、送審、發行後狀態會自動更新；全部發行就自動完成。</Typography.Paragraph>
              </>
            ) : (
              <Typography.Paragraph type="secondary">沒有要完成的圖面，做完後請按「完成」。</Typography.Paragraph>
            )}
            {t.documents.length + t.deliverables.length > 0 && (
              <List size="small" bordered>
                {t.deliverables.map((d) => (
                  <List.Item
                    key={`d${d.id}`}
                    actions={
                      t.can_link
                        ? [
                            <Button
                              key="x"
                              type="text"
                              size="small"
                              aria-label="移出這項工作"
                              icon={<DeleteOutlined />}
                              onClick={() => call(`/api/tasks/${t.id}/deliverables`, "PUT", { ids: t.deliverables.filter((x) => x.id !== d.id).map((x) => x.id) })}
                            />,
                          ]
                        : undefined
                    }
                  >
                    <Space wrap size={4}>
                      {d.document ? <Link href={`/documents/${d.document.id}`}>{d.document.number}</Link> : d.doc_number}
                      {d.title}
                      <Tag color={DELIVERABLE_STATUS[d.status].color}>{DELIVERABLE_STATUS[d.status].label}</Tag>
                    </Space>
                  </List.Item>
                ))}
                {t.documents.map((d) => (
                  <List.Item
                    key={`f${d.link_id}`}
                    actions={
                      t.can_link
                        ? [
                            <Button
                              key="x"
                              type="text"
                              size="small"
                              aria-label="取消連結"
                              icon={<DeleteOutlined />}
                              onClick={() => call(`/api/tasks/${t.id}/documents/${d.link_id}`, "DELETE")}
                            />,
                          ]
                        : undefined
                    }
                  >
                    <Space wrap size={4}>
                      {d.number && <Link href={`/documents/${d.id}`}>{d.number}</Link>}
                      {d.title}
                      {d.unit_status && <Tag color={DELIVERABLE_STATUS[d.unit_status].color}>{DELIVERABLE_STATUS[d.unit_status].label}</Tag>}
                      {d.checked_out_by && <Typography.Text type="secondary">{d.checked_out_by} 簽出中</Typography.Text>}
                      {d.revise && !d.reference && d.unit_status === "not_started" && <Typography.Text type="secondary">等待開新版次</Typography.Text>}
                      <Checkbox
                        checked={d.reference}
                        disabled={!t.can_link}
                        onChange={(e) => call(`/api/tasks/${t.id}/documents/${d.link_id}`, "PUT", { reference: e.target.checked })}
                      >
                        僅參考
                      </Checkbox>
                    </Space>
                  </List.Item>
                ))}
              </List>
            )}
            {t.can_link && t.status !== "cancelled" && (
              <Space direction="vertical" style={{ width: "100%", marginTop: 8 }}>
                <Space wrap>
                  {can(user, "documents") && (
                    <Button size="small" icon={<PlusOutlined />} onClick={() => setAdding(adding === "doc" ? "" : "doc")} data-testid="task-add-doc">
                      連結圖面
                    </Button>
                  )}
                  {t.project && (
                    <Button size="small" icon={<PlusOutlined />} onClick={() => setAdding(adding === "deliverable" ? "" : "deliverable")}>
                      加入交付項目
                    </Button>
                  )}
                </Space>
                {adding === "doc" && (
                  <Space.Compact style={{ width: "100%" }}>
                    <DocPicker maxCount={1} value={docs} onChange={setDocs} />
                    <Button disabled={!docs.length} onClick={() => call(`/api/tasks/${t.id}/documents`, "POST", { document_id: docs[0] })} data-testid="task-link-doc">
                      連結
                    </Button>
                  </Space.Compact>
                )}
                {adding === "deliverable" && t.project && (
                  <AddDeliverables t={t} onDone={(ids) => call(`/api/tasks/${t.id}/deliverables`, "PUT", { ids: [...t.deliverables.map((d) => d.id), ...ids] })} />
                )}
              </Space>
            )}
          </div>

          <TaskFiles
            t={t}
            onChanged={(x) => {
              setT(x);
              onChanged();
            }}
          />

          {t.can_edit && (
            <Space wrap>
              <Button icon={<EditOutlined />} onClick={() => setEditing(true)} data-testid="task-edit">
                修改
              </Button>
              {open && !t.request && (
                <Popconfirm title="取消這項工作？" description="會通知負責人，之後可以恢復。" onConfirm={() => call(`/api/tasks/${t.id}/report`, "POST", { action: "cancel" })}>
                  <Button>取消工作</Button>
                </Popconfirm>
              )}
              {!t.request && (
                <Popconfirm
                  title="刪除這項工作？"
                  description="刪除後無法復原。"
                  onConfirm={() =>
                    call(`/api/tasks/${t.id}`, "DELETE", undefined, () => {
                      onClose();
                      onChanged();
                    })
                  }
                >
                  <Button danger icon={<DeleteOutlined />}>
                    刪除
                  </Button>
                </Popconfirm>
              )}
            </Space>
          )}
        </Space>
      )}
      <TaskEditModal editing={editing ? t : null} projectId={t?.project?.id} onClose={() => setEditing(false)} onSaved={refresh} />
    </Drawer>
  );
}
