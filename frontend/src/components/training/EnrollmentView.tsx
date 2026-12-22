"use client";

import { CheckOutlined, DownloadOutlined, FormOutlined, RollbackOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Descriptions, Input, Modal, Progress, Space, Table, Tag, Tooltip, Typography } from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import QuizModal from "@/components/training/QuizModal";
import { api, authUrl, TRAINING_ITEM_STATE, type TrainingEnrollment, type TrainingItemView, type TrainingStageView } from "@/lib/api";

const fmt = (t?: string | null) => (t ? dayjs(t).format("YYYY-MM-DD HH:mm") : "");

/** 一位學員的訓練：各階段項目、測驗、導師簽核與主管結訓（學員、導師、主管共用，按鈕依角色顯示）。 */
export default function EnrollmentView({ eid, onChanged }: { eid: number; onChanged?: () => void }) {
  const { message } = App.useApp();
  const [e, setE] = useState<TrainingEnrollment | null>(null);
  const [quiz, setQuiz] = useState<string | null>(null);
  const [ask, setAsk] = useState<null | { title: string; ok: string; required: boolean; run: (note: string) => Promise<void> }>(null);
  const [note, setNote] = useState("");

  const load = useCallback(() => {
    api<TrainingEnrollment>(`/api/training/enrollments/${eid}`)
      .then(setE)
      .catch((x) => message.error((x as Error).message));
  }, [eid, message]);
  useEffect(load, [load]);

  if (!e) return <Card loading />;
  const base = `/api/training/enrollments/${e.id}`;
  const active = e.status === "active";

  async function post(path: string, json: unknown, ok: string) {
    try {
      setE(await api<TrainingEnrollment>(base + path, { method: "POST", json }));
      message.success(ok);
      onChanged?.();
    } catch (x) {
      message.error((x as Error).message);
      throw x;
    }
  }
  const item = (s: TrainingStageView, it: TrainingItemView, action: string, n = "", ok = "已更新") =>
    post(`/items/${s.key}/${it.key}`, { action, note: n }, ok);
  function prompt(title: string, okText: string, required: boolean, run: (n: string) => Promise<void>) {
    setNote("");
    setAsk({ title, ok: okText, required, run });
  }

  function actions(s: TrainingStageView, it: TrainingItemView) {
    if (!active || s.signoff) return null;
    const id = `${s.key}-${it.key}`;
    const btns = [];
    if (e!.role.trainee) {
      if (it.type !== "task" && it.state !== "done")
        btns.push(<Button key="r" size="small" onClick={() => item(s, it, "read", "", "已標記讀完")} data-testid={`tr-read-${id}`}>已讀完</Button>);
      if (it.type === "task" && (it.state === "todo" || it.state === "rejected"))
        btns.push(
          <Button key="s" size="small" type="primary" data-testid={`tr-submit-${id}`}
            onClick={() => prompt(`提出完成：${it.title}`, "提出", true, (n) => item(s, it, "submit", n, "已提出，等導師確認"))}>
            提出完成
          </Button>,
        );
      if (it.type !== "task" && it.state === "done" && !it.auto)
        btns.push(<Button key="u" size="small" type="link" onClick={() => item(s, it, "undo")}>取消</Button>);
    }
    if ((e!.role.mentor || e!.role.manager) && !e!.role.trainee && it.state === "submitted") {
      btns.push(
        <Button key="c" size="small" type="primary" icon={<CheckOutlined />} data-testid={`tr-confirm-${id}`}
          onClick={() => prompt(`確認任務：${it.title}`, "確認", false, (n) => item(s, it, "confirm", n, "已確認"))}>
          確認
        </Button>,
        <Button key="x" size="small" danger data-testid={`tr-reject-${id}`}
          onClick={() => prompt(`退回任務：${it.title}`, "退回", true, (n) => item(s, it, "reject", n, "已退回"))}>
          退回
        </Button>,
      );
    }
    if ((e!.role.mentor || e!.role.manager) && it.type === "task" && it.state === "done")
      btns.push(<Button key="u2" size="small" type="link" onClick={() => item(s, it, "undo")}>取消確認</Button>);
    return <Space size={4}>{btns}</Space>;
  }

  return (
    <Space direction="vertical" style={{ width: "100%" }} size={16} data-testid="tr-enrollment">
      <Card
        size="small"
        title={
          <Space>
            <span>{e.user.display_name}：{e.path_name}</span>
            <Tag color={e.status === "completed" ? "green" : e.status === "cancelled" ? "default" : e.overdue ? "red" : "blue"}>
              {e.overdue ? "逾期" : e.status_label}
            </Tag>
          </Space>
        }
        extra={
          <Space>
            <Button icon={<DownloadOutlined />} href={authUrl(`${base}/export.xlsx`)} data-testid="tr-export">訓練紀錄</Button>
            {e.can_final && (
              <Button type="primary" data-testid="tr-final"
                onClick={() => prompt("結訓簽核", "結訓", false, (n) => post("/final", { comment: n }, "已結訓"))}>
                結訓
              </Button>
            )}
          </Space>
        }
      >
        <Descriptions size="small" column={4}>
          <Descriptions.Item label="導師">{e.mentor?.display_name ?? "—"}</Descriptions.Item>
          <Descriptions.Item label="開始">{e.start_on}</Descriptions.Item>
          <Descriptions.Item label="到期">
            {e.due_on ?? "—"}
            {e.status === "active" && e.days_left !== null && (e.days_left < 0 ? `（逾期 ${-e.days_left} 天）` : `（剩 ${e.days_left} 天）`)}
          </Descriptions.Item>
          <Descriptions.Item label="已簽核">{e.stages_signed}／{e.stage_count} 階段</Descriptions.Item>
        </Descriptions>
        <Progress percent={e.percent} data-testid="tr-percent" />
        {e.final_signoff && (
          <Alert type="success" showIcon data-testid="tr-final-signoff"
            message={`${e.final_signoff.by} 於 ${fmt(e.final_signoff.at)} 結訓簽核${e.final_signoff.comment ? `：${e.final_signoff.comment}` : ""}`} />
        )}
      </Card>

      {e.stages.map((s, n) => (
        <Card
          key={s.key}
          size="small"
          data-testid={`tr-stage-${s.key}`}
          title={
            <Space>
              <span>{n + 1}. {s.name}</span>
              <Typography.Text type="secondary">{s.done}／{s.total}</Typography.Text>
              {s.signoff ? <Tag color="green">已簽核</Tag> : s.ready ? <Tag color="blue">可以簽核</Tag> : null}
            </Space>
          }
          extra={
            <Space>
              {s.quiz.count > 0 && (
                <Space size={4}>
                  <Typography.Text type="secondary">
                    測驗 {s.quiz.count} 題・{s.quiz.pass_score} 分及格{s.quiz.best !== null ? `・最高 ${s.quiz.best}` : ""}
                  </Typography.Text>
                  {s.quiz.passed ? <Tag color="green">及格</Tag> : null}
                  {e.role.trainee && active && !s.signoff && (
                    <Button size="small" icon={<FormOutlined />} onClick={() => setQuiz(s.key)} data-testid={`tr-quiz-${s.key}`}>
                      {s.quiz.tries ? "重考" : "開始測驗"}
                    </Button>
                  )}
                </Space>
              )}
              {e.can_sign && !s.signoff && (!e.role.trainee || e.role.manager) && (
                <Tooltip title={s.ready ? "" : `還有未完成：${s.missing.join("、")}`}>
                  <Button size="small" type="primary" disabled={!s.ready} data-testid={`tr-sign-${s.key}`}
                    onClick={() => prompt(`簽核階段：${s.name}`, "簽核", false, (c) => post(`/sign/${s.key}`, { comment: c }, "已簽核"))}>
                    簽核階段
                  </Button>
                </Tooltip>
              )}
              {e.can_sign && s.signoff && !e.final_signoff && (!e.role.trainee || e.role.manager) && (
                <Button size="small" icon={<RollbackOutlined />} onClick={() => post(`/sign/${s.key}`, { undo: true }, "已撤回簽核")}>撤回簽核</Button>
              )}
            </Space>
          }
        >
          {s.signoff && (
            <Typography.Paragraph type="secondary" style={{ marginBottom: 8 }}>
              {s.signoff.by} 於 {fmt(s.signoff.at)} 簽核{s.signoff.comment ? `：${s.signoff.comment}` : ""}
            </Typography.Paragraph>
          )}
          <Table<TrainingItemView>
            rowKey="key"
            size="small"
            pagination={false}
            dataSource={s.items}
            columns={[
              { title: "類型", width: 100, render: (_, it) => <Tag>{it.type_label}</Tag> },
              {
                title: "項目",
                render: (_, it) => (
                  <Space direction="vertical" size={0}>
                    <span data-testid={`tr-item-${s.key}-${it.key}`}>
                      {it.link ? <Link href={it.link} target="_blank">{it.title}</Link> : it.title}
                      {!it.required && <Tag style={{ marginLeft: 6 }}>選修</Tag>}
                    </span>
                    {it.note && <Typography.Text type="secondary" style={{ fontSize: 12 }}>{it.note}</Typography.Text>}
                    {it.memo && (
                      <Typography.Text style={{ fontSize: 12 }} data-testid={`tr-memo-${s.key}-${it.key}`}>
                        {it.by} 提出：{it.memo}
                      </Typography.Text>
                    )}
                    {it.state === "rejected" && <Typography.Text type="danger" style={{ fontSize: 12 }}>退回原因：{it.reason}</Typography.Text>}
                    {it.state === "done" && it.checked_by && (
                      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                        {it.checked_by} 確認{it.comment ? `：${it.comment}` : ""}
                      </Typography.Text>
                    )}
                  </Space>
                ),
              },
              {
                title: "狀態",
                width: 120,
                render: (_, it) => (
                  <Tag color={TRAINING_ITEM_STATE[it.state].color} data-testid={`tr-state-${s.key}-${it.key}`}>
                    {it.auto ? "已讀" : TRAINING_ITEM_STATE[it.state].label}
                  </Tag>
                ),
              },
              { title: "", width: 200, render: (_, it) => actions(s, it) },
            ]}
          />
        </Card>
      ))}

      <QuizModal eid={e.id} stage={quiz} onClose={() => setQuiz(null)} onDone={load} />
      <Modal
        open={!!ask}
        title={ask?.title}
        okText={ask?.ok}
        onCancel={() => setAsk(null)}
        okButtonProps={{ disabled: !!ask?.required && !note.trim(), id: "tr-ask-ok" }}
        onOk={async () => {
          try {
            await ask?.run(note.trim());
            setAsk(null);
          } catch {
            /* 已顯示錯誤 */
          }
        }}
        destroyOnClose
      >
        <Input.TextArea
          rows={3}
          value={note}
          onChange={(x) => setNote(x.target.value)}
          placeholder={ask?.required ? "必填" : "意見（選填）"}
          data-testid="tr-ask-note"
        />
      </Modal>
    </Space>
  );
}
