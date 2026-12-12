"use client";

import { CheckOutlined, EditOutlined, SettingOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Descriptions, Form, Input, InputNumber, Modal, Select, Space, Timeline, Typography } from "antd";
import dayjs from "dayjs";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import PeriodicReviewTag from "@/components/PeriodicReviewTag";
import { api, type PeriodicReviewDetail, type User } from "@/lib/api";

type Mode = "confirm" | "revise" | "settings" | null;

/** 文件頁：定期複審（P27，只有設計規範、表單範本、外購件型錄）。 */
export default function PeriodicReviewCard({
  docId,
  editable,
  released,
  refresh,
  onChanged,
}: {
  docId: number;
  editable: boolean;
  released: boolean;
  refresh: string;
  onChanged: () => void;
}) {
  const { message } = App.useApp();
  const router = useRouter();
  const [data, setData] = useState<PeriodicReviewDetail | null>(null);
  const [mode, setMode] = useState<Mode>(null);
  const [comment, setComment] = useState("");
  const [users, setUsers] = useState<User[]>([]);
  const [busy, setBusy] = useState(false);
  const [form] = Form.useForm<{ owner_id: number | null; custom: "default" | "custom"; months: number | null }>();

  const load = useCallback(() => {
    api<PeriodicReviewDetail>(`/api/documents/${docId}/periodic-review`)
      .then(setData)
      .catch((e) => message.error(e.message));
  }, [docId, message]);
  useEffect(load, [load, refresh]);

  const pr = data?.periodic_review;
  if (!data || !pr || !pr.enabled) return null;

  function open(m: Mode) {
    setComment("");
    if (m === "settings") {
      if (!users.length) api<User[]>("/api/users").then(setUsers).catch(() => undefined);
      form.setFieldsValue({
        owner_id: pr!.owner_custom ? pr!.owner.id : null,
        custom: pr!.months_source,
        months: pr!.months_source === "custom" ? pr!.months : null,
      });
    }
    setMode(m);
  }

  async function submit() {
    setBusy(true);
    try {
      if (mode === "settings") {
        const v = await form.validateFields();
        setData(
          await api<PeriodicReviewDetail>(`/api/documents/${docId}/periodic-review`, {
            method: "PUT",
            json: { owner_id: v.owner_id ?? null, months: v.custom === "custom" ? (v.months ?? 0) : null },
          }),
        );
        message.success("已更新複審設定");
      } else if (mode === "confirm") {
        setData(await api<PeriodicReviewDetail>(`/api/documents/${docId}/periodic-review/confirm`, { method: "POST", json: { comment } }));
        message.success("已確認仍有效");
      } else if (mode === "revise") {
        const out = await api<PeriodicReviewDetail & { revision?: string; ecr_id?: number; ecr_number?: string }>(
          `/api/documents/${docId}/periodic-review/revise`,
          { method: "POST", json: { comment } },
        );
        if (out.ecr_id) {
          message.success(`已建立 ${out.ecr_number}，請補充變更內容後送審`);
          router.push(`/changes/ecr/${out.ecr_id}`);
          return;
        }
        message.success(`已開新版次 ${out.revision}，請簽出修改後送審`);
        setData(out);
        onChanged();
      }
      setMode(null);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card
      title={
        <Space>
          定期複審
          <PeriodicReviewTag info={pr} />
        </Space>
      }
      data-testid="pr-card"
      extra={
        editable && (
          <Space wrap>
            {released && pr.status !== "none" && (
              <>
                <Button type={pr.status === "ok" ? "default" : "primary"} icon={<CheckOutlined />} onClick={() => open("confirm")}>
                  確認仍有效
                </Button>
                <Button icon={<EditOutlined />} onClick={() => open("revise")}>
                  需改版
                </Button>
              </>
            )}
            <Button icon={<SettingOutlined />} onClick={() => open("settings")}>
              設定
            </Button>
          </Space>
        )
      }
    >
      {pr.status === "overdue" && (
        <Alert
          type="error"
          showIcon
          style={{ marginBottom: 12 }}
          message={`已逾期 ${-(pr.days_left ?? 0)} 天未複審`}
          description="請確認內容是否仍有效（引用標準、產品型號、法規），或提出改版。逾期期間照常可以下載。"
        />
      )}
      {pr.status === "revising" && (
        <Alert type="info" showIcon style={{ marginBottom: 12 }} message="複審結果需改版，新版發行後會從發行日重新起算" />
      )}
      <Descriptions column={{ xs: 1, md: 3 }} size="small">
        <Descriptions.Item label="到期日">{pr.status === "none" ? "—" : (pr.due ?? "—")}</Descriptions.Item>
        <Descriptions.Item label="週期">
          {pr.months === 0 ? "不需複審" : `${pr.months} 個月`}
          {pr.months_source === "custom" ? "（個別設定）" : "（類別預設）"}
        </Descriptions.Item>
        <Descriptions.Item label="負責人">
          {pr.owner.display_name}
          {!pr.owner_custom && "（建立者）"}
        </Descriptions.Item>
      </Descriptions>
      {data.history.length > 0 && (
        <Timeline
          style={{ marginTop: 16, marginBottom: -16 }}
          items={data.history.map((h) => ({
            color: h.result === "valid" ? "green" : "blue",
            children: (
              <div>
                <Space size={6} wrap>
                  <Typography.Text strong>{h.result === "valid" ? "確認仍有效" : "需改版"}</Typography.Text>
                  {h.revision && <Typography.Text type="secondary">{h.revision} 版</Typography.Text>}
                  <Typography.Text type="secondary">
                    {h.user.display_name}・{dayjs(h.created_at).format("YYYY-MM-DD")}
                  </Typography.Text>
                </Space>
                <div style={{ whiteSpace: "pre-wrap" }}>{h.comment}</div>
              </div>
            ),
          }))}
        />
      )}

      <Modal
        open={mode === "confirm" || mode === "revise"}
        title={mode === "confirm" ? "確認仍有效" : "需改版"}
        okText={mode === "confirm" ? "確認仍有效" : "開新版次"}
        okButtonProps={{ disabled: !comment.trim(), loading: busy }}
        onOk={submit}
        onCancel={() => setMode(null)}
      >
        <Typography.Paragraph type="secondary">
          {mode === "confirm"
            ? "不會出新版，也不走審核；記下複審紀錄並從今天重新起算下次到期日。"
            : "會開新版次讓你修改（系統規定改版要有 ECN 時，改為建立 ECR 草稿）。新版發行後重新起算。"}
        </Typography.Paragraph>
        <Input.TextArea
          rows={4}
          maxLength={2000}
          value={comment}
          onChange={(e) => setComment(e.target.value)}
          placeholder={mode === "confirm" ? "例如：已核對引用的 CNS 4355 仍為現行版" : "例如：CNS 已改版，扭力值需更新"}
        />
      </Modal>

      <Modal forceRender open={mode === "settings"} title="複審設定" okText="儲存" okButtonProps={{ loading: busy }} onOk={submit} onCancel={() => setMode(null)}>
        <Form form={form} layout="vertical">
          <Form.Item name="owner_id" label="負責人" extra="空白表示由文件建立者負責">
            <Select
              allowClear
              showSearch
              optionFilterProp="label"
              placeholder="文件建立者"
              options={users.filter((u) => u.is_active && u.role !== "viewer").map((u) => ({ value: u.id, label: u.display_name }))}
            />
          </Form.Item>
          <Form.Item name="custom" label="週期">
            <Select
              options={[
                { value: "default", label: "使用類別預設" },
                { value: "custom", label: "個別設定" },
              ]}
            />
          </Form.Item>
          <Form.Item noStyle shouldUpdate={(a, b) => a.custom !== b.custom}>
            {({ getFieldValue }) =>
              getFieldValue("custom") === "custom" && (
                <Form.Item name="months" label="個別週期（月）" extra="0 表示這份文件不需複審" rules={[{ required: true, message: "請填週期" }]}>
                  <InputNumber min={0} max={120} addonAfter="個月" />
                </Form.Item>
              )
            }
          </Form.Item>
        </Form>
      </Modal>
    </Card>
  );
}
