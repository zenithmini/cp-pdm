"use client";

import { CheckOutlined, EditOutlined, RollbackOutlined, SendOutlined } from "@ant-design/icons";
import { Alert, App, Button, Descriptions, Drawer, Input, List, Modal, Popconfirm, Space, Spin, Tag, Typography } from "antd";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import DispatchModal from "@/components/sales/DispatchModal";
import RequestForm from "@/components/sales/RequestForm";
import { Events, FileList, SalesFiles } from "@/components/sales/shared";
import { api, TASK_STATUS } from "@/lib/api";
import { daysText, REQUEST_STATUS, type SalesRequest } from "@/lib/sales";
import { can, useCurrentUser } from "@/lib/session";

const ASKS = {
  reject: { title: "哪裡不符合？", ok: "退回修改", hint: "寫清楚要改什麼，負責的組員會收到並重新處理", required: true },
  ask: { title: "請業務補充", ok: "送出", hint: "需要什麼資料；業務會收到通知", required: true },
  comment: { title: "加說明", ok: "送出", hint: "開單的業務與負責的組員都看得到", required: true },
  cancel: { title: "取消需求單", ok: "取消這張需求單", hint: "原因（派工後取消會通知組員）", required: true },
} as const;
type Ask = keyof typeof ASKS;

export default function RequestDrawer({ id, onClose, onChanged }: { id: number | null; onClose: () => void; onChanged: () => void }) {
  const user = useCurrentUser();
  const { message } = App.useApp();
  const [r, setR] = useState<SalesRequest | null>(null);
  const [asking, setAsking] = useState<Ask | null>(null);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState("");
  const [editing, setEditing] = useState(false);
  const [dispatching, setDispatching] = useState(false);

  const load = useCallback(() => {
    if (!id) return;
    api<SalesRequest>(`/api/sales-requests/${id}`)
      .then(setR)
      .catch((e) => {
        message.error((e as Error).message);
        onClose();
      });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id, message]);
  useEffect(() => {
    setR(null);
    load();
  }, [load]);

  const set = (x: SalesRequest) => {
    setR(x);
    onChanged();
  };
  async function go(action: string, body: string, done?: string) {
    setBusy(action);
    try {
      set(await api<SalesRequest>(`/api/sales-requests/${id}/${action}`, { method: "POST", json: { text: body } }));
      setAsking(null);
      setText("");
      if (done) message.success(done);
    } catch (e) {
      message.error((e as Error).message);
      load();
    } finally {
      setBusy("");
    }
  }
  const a = asking ? ASKS[asking] : null;
  const s = r ? REQUEST_STATUS[r.status] : null;
  const t = r?.task;
  const results = t ? t.files.length + t.documents.length : 0;

  return (
    <Drawer open={!!id} onClose={onClose} width={680} styles={{ wrapper: { maxWidth: "100vw" } }} title={r ? `${r.number}　${r.kind}` : "需求單"} data-testid="sr-drawer">
      {!r || !s ? (
        <Spin />
      ) : (
        <Space direction="vertical" size={16} style={{ width: "100%" }}>
          <Space wrap>
            <Tag color={s.color} data-testid="sr-status">
              {s.label}
            </Tag>
            {r.days_left !== null && <Typography.Text type={r.overdue ? "danger" : "secondary"}>{daysText(r.days_left)}</Typography.Text>}
            {r.auto_closed && r.status === "closed" && <Typography.Text type="secondary">業務沒有回覆，系統自動結案</Typography.Text>}
          </Space>

          {r.status === "need_info" && <Alert type="warning" showIcon message="請業務補充" description={<span style={{ whiteSpace: "pre-wrap" }}>{r.question}</span>} />}
          {r.status === "confirming" && (
            <Alert
              type="info"
              showIcon
              message={r.can.confirm ? "設計部已完成，請確認是否符合需求" : `設計部已完成，等${r.requester.display_name}確認`}
              description={
                r.can.confirm && (
                  <Space wrap style={{ marginTop: 8 }}>
                    <Button type="primary" icon={<CheckOutlined />} loading={busy === "confirm"} onClick={() => go("confirm", "", "已結案")} data-testid="sr-confirm">
                      符合，結案
                    </Button>
                    <Button icon={<RollbackOutlined />} onClick={() => setAsking("reject")} data-testid="sr-reject">
                      不符合，退回
                    </Button>
                  </Space>
                )
              }
            />
          )}

          {(r.can.dispatch || r.can.edit || (r.status === "closed" && r.can.reject)) && (
            <Space wrap>
              {r.can.dispatch && (
                <Button type="primary" icon={<SendOutlined />} onClick={() => setDispatching(true)} data-testid="sr-dispatch">
                  派工
                </Button>
              )}
              {r.can.ask && r.can.dispatch && r.status === "waiting" && <Button onClick={() => setAsking("ask")}>請業務補充</Button>}
              {r.can.edit && (
                <Button type={r.status === "need_info" && !r.can.dispatch ? "primary" : "default"} icon={<EditOutlined />} onClick={() => setEditing(true)} data-testid="sr-edit">
                  {r.status === "need_info" ? "補充內容" : "修改"}
                </Button>
              )}
              {r.status === "closed" && r.can.reject && (
                <Button icon={<RollbackOutlined />} onClick={() => setAsking("reject")}>
                  發現不符合，退回
                </Button>
              )}
            </Space>
          )}

          <Descriptions
            size="small"
            column={1}
            bordered
            items={[
              { key: "n", label: "說明", children: <span style={{ whiteSpace: "pre-wrap", wordBreak: "break-word" }}>{r.note}</span> },
              ...(r.customer ? [{ key: "c", label: "客戶", children: r.customer }] : []),
              ...(r.order ? [{ key: "o", label: "訂單", children: <Link href={`/orders?id=${r.order.id}`}>{r.order.number}</Link> }] : []),
              ...(r.inquiry
                ? [{ key: "i", label: "詢價", children: can(user, "inquiry") ? <Link href={`/inquiries/${r.inquiry.id}`}>{`${r.inquiry.number} ${r.inquiry.title}`}</Link> : r.inquiry.number }]
                : []),
              { key: "w", label: "希望完成日", children: r.wanted_on },
              {
                key: "p",
                label: "預計完成日",
                children: r.promised_on ? (
                  <Space>
                    {r.promised_on}
                    {r.late_promise && <Tag color="orange">比希望的日期晚</Tag>}
                  </Space>
                ) : (
                  "派工後才會有"
                ),
              },
              { key: "a", label: "負責組員", children: r.assignee?.display_name ?? "—" },
              {
                key: "r",
                label: "開單業務",
                children: r.requester.display_name + (r.created_by && r.created_by.id !== r.requester.id ? `（${r.created_by.display_name} 代開）` : ""),
              },
            ]}
          />

          {t && (
            <div data-testid="sr-result">
              <Typography.Title level={5}>設計部的進度與成果</Typography.Title>
              <Space wrap style={{ marginBottom: 8 }}>
                <Tag color={TASK_STATUS[t.status].color}>{TASK_STATUS[t.status].label}</Tag>
                {t.units > 0 && <span>圖面 {t.units_done}/{t.units} 張完成</span>}
                {t.visible && <Link href={`/tasks?task=${t.id}`}>開啟工作</Link>}
              </Space>
              {t.blocked && <Alert type="warning" showIcon style={{ marginBottom: 8 }} message={`目前卡住：${t.blocked}`} />}
              {t.documents.length > 0 && (
                <List size="small" bordered style={{ marginBottom: 8 }}>
                  {t.documents.map((d) => (
                    <List.Item key={d.id}>
                      <Space wrap size={6}>
                        {can(user, "documents") ? <Link href={`/documents/${d.id}`}>{d.number}</Link> : d.number}
                        {d.title}
                        <Tag color={d.released ? "green" : "default"}>{d.released ? `${d.revision} 版已發行` : "尚未發行"}</Tag>
                      </Space>
                    </List.Item>
                  ))}
                </List>
              )}
              <FileList files={t.files} href={(f) => `/api/sales-requests/${r.id}/task-files/${f.id}`} />
              {t.hidden_documents > 0 && <Typography.Text type="secondary">另有 {t.hidden_documents} 張圖面，你的職務沒有查看權限</Typography.Text>}
              {!results && !t.hidden_documents && <Typography.Text type="secondary">還沒有附上圖面或檔案</Typography.Text>}
            </div>
          )}

          <SalesFiles files={r.files} base={`/api/sales-requests/${r.id}`} canAdd={r.can.add_file} onChanged={load} title="業務提供的附件" />
          <Events events={r.events} />

          <Space wrap>
            {r.can.comment && (
              <Button onClick={() => setAsking("comment")} data-testid="sr-comment">
                加說明
              </Button>
            )}
            {r.can.ask && !(r.can.dispatch && r.status === "waiting") && <Button onClick={() => setAsking("ask")}>請業務補充</Button>}
            {r.can.cancel &&
              (t || r.requester.id !== user.id ? (
                <Button danger onClick={() => setAsking("cancel")}>
                  取消需求單
                </Button>
              ) : (
                <Popconfirm title="取消這張需求單？" onConfirm={() => go("cancel", "")}>
                  <Button danger>取消需求單</Button>
                </Popconfirm>
              ))}
          </Space>
        </Space>
      )}
      <Modal
        title={a?.title}
        open={!!a}
        onCancel={() => setAsking(null)}
        onOk={() => go(asking!, text)}
        okText={a?.ok}
        okButtonProps={{ disabled: a?.required && !text.trim(), loading: busy === asking, "data-testid": "sr-text-ok" } as never}
      >
        <Input.TextArea id="sr-text" autoFocus rows={4} maxLength={2000} value={text} onChange={(e) => setText(e.target.value)} placeholder={a?.hint} />
      </Modal>
      <RequestForm
        open={editing}
        editing={r}
        onClose={() => setEditing(false)}
        onSaved={(x) => {
          setEditing(false);
          set(x);
          load();
        }}
      />
      <DispatchModal
        request={dispatching ? r : null}
        onClose={() => setDispatching(false)}
        onDone={(x) => {
          setDispatching(false);
          set(x);
        }}
      />
    </Drawer>
  );
}
