"use client";

import { CheckCircleFilled, CloseCircleFilled, ReloadOutlined, SaveOutlined, SendOutlined } from "@ant-design/icons";
import {
  Alert, App, Button, Card, Col, Descriptions, Form, Image, InputNumber, List, Popconfirm, Progress, Row, Space, Spin, Switch, Table, Tag, TimePicker, Typography,
} from "antd";
import dayjs, { type Dayjs } from "dayjs";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { api } from "@/lib/api";
import { BRAND } from "@/lib/brand";
import type { LineAccountRow, LineCheckItem, LineEdit, LineOverview, LinePushRow } from "@/lib/line";
import { useCurrentUser } from "@/lib/session";

type Values = Omit<LineEdit, "digest_time" | "quiet_from"> & { digest_time: Dayjs; quiet_from: Dayjs };
const PUSH_COLOR: Record<LinePushRow["status"], string> = { pending: "gold", sent: "green", failed: "red", skipped: "orange", cancelled: "default" };
const at = (v: string | null) => (v ? dayjs(v).format("MM/DD HH:mm") : "—");
const toForm = (s: LineEdit): Values => ({ ...s, digest_time: dayjs(s.digest_time, "HH:mm"), quiet_from: dayjs(s.quiet_from, "HH:mm") });

/** 管理員：LINE 連線狀態、用量、發送時間與已綁定的人。金鑰在主機的 .env，這裡看不到。 */
export default function LineSettingsPage() {
  const user = useCurrentUser();
  const { message, modal } = App.useApp();
  const [form] = Form.useForm<Values>();
  const [data, setData] = useState<LineOverview | null>(null);
  const [checks, setChecks] = useState<LineCheckItem[] | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const load = useCallback(() => api<LineOverview>("/api/line/settings").then(setData), []);
  useEffect(() => {
    if (user.role === "admin") load().catch((e) => message.error((e as Error).message));
  }, [load, message, user.role]);

  if (user.role !== "admin") return <Alert type="error" message="只有管理員可以設定 LINE 通知" />;
  if (!data) return <Spin />;

  async function run(name: string, job: () => Promise<void>) {
    setBusy(name);
    try {
      await job();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(null);
    }
  }
  const check = () =>
    run("check", async () => {
      const r = await api<{ items: LineCheckItem[]; overview: LineOverview }>("/api/line/check", { method: "POST" });
      setChecks(r.items);
      setData(r.overview);
    });
  const webhook = () =>
    run("webhook", async () => {
      await api("/api/line/webhook", { method: "POST" });
      message.success("已設定 Webhook");
      await check();
    });
  const publishMenu = () =>
    run("menu", async () => {
      setData(await api<LineOverview>("/api/line/menu", { method: "POST" }));
      setChecks((c) => c && c.map((x) => (x.name === "聊天室選單" ? { ...x, ok: true, text: "已建立", fix: "" } : x)));
      message.success("已建立選單，手機重新開啟聊天室後會更新");
    });
  const test = () =>
    run("test", async () => {
      await api("/api/line/test", { method: "POST" });
      message.success("已送出測試訊息，請看你的 LINE");
      await load();
    });
  const save = () =>
    run("save", async () => {
      const v = await form.validateFields();
      const json = { ...v, digest_time: v.digest_time.format("HH:mm"), quiet_from: v.quiet_from.format("HH:mm") };
      const r = await api<LineOverview>("/api/line/settings", { method: "PUT", json });
      setData(r);
      form.setFieldsValue(toForm(r.settings));
      message.success("已儲存");
    });
  const remove = (a: LineAccountRow) =>
    run("remove", async () => {
      setData(await api<LineOverview>(`/api/line/accounts/${a.id}`, { method: "DELETE" }));
      message.success(`已解除 ${a.user.display_name} 的綁定`);
    });
  const previewMenu = () =>
    modal.confirm({
      title: "建立聊天室選單",
      width: 640,
      icon: null,
      okText: data.menu ? "重新建立" : "建立選單",
      cancelText: "先不要",
      content: (
        <>
          <Typography.Paragraph type="secondary">顯示在官方帳號聊天室的下方，按下去就會查詢。所有好友都看得到，沒綁定的人只會看到綁定方式。</Typography.Paragraph>
          <Image src="/api/line/menu.png" alt="選單預覽" preview={false} width="100%" />
        </>
      ),
      onOk: publishMenu,
    });

  const { usage, relay } = data;
  const ready = data.missing.length === 0;
  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      {!ready && (
        <Alert
          type="warning"
          showIcon
          message="還沒設定完成"
          description={
            <>
              請在主機的 .env 設定：{data.missing.join("、")}。申請官方帳號與建立中繼的步驟見<Link href="/help?a=line-setup">說明文章</Link>。
            </>
          }
        />
      )}
      {usage.level !== "ok" && (
        <Alert
          type={usage.level === "full" ? "error" : "warning"}
          showIcon
          message={usage.level === "full" ? "本月則數已用完，下個月之前只在 PDM 內通知" : "本月則數已用八成，不急的通知改併入每天早上的彙整"}
          description="查詢的回覆不算則數。需要時請到 LINE 官方帳號管理後台調整方案。"
        />
      )}
      <Card
        title="LINE 通知"
        extra={
          <Space wrap>
            <Button icon={<ReloadOutlined />} onClick={check} loading={busy === "check"} type="primary">
              連線檢查
            </Button>
            <Button onClick={previewMenu} disabled={!ready} loading={busy === "menu"}>
              {data.menu ? "更新選單" : "建立選單"}
            </Button>
            <Button icon={<SendOutlined />} onClick={test} disabled={!ready} loading={busy === "test"}>
              傳測試給自己
            </Button>
          </Space>
        }
      >
        <Row gutter={[24, 16]}>
          <Col xs={24} lg={13}>
            <Descriptions size="small" column={1} styles={{ label: { width: 110 } }}>
              <Descriptions.Item label="官方帳號">{data.bot.id ? `${data.bot.name}（${data.bot.id}）` : "尚未確認，請按「連線檢查」"}</Descriptions.Item>
              <Descriptions.Item label="中繼連線">
                <Space wrap size={4} data-testid="line-relay">
                  {relay.connected ? <Tag color="green">已連線</Tag> : <Tag color={ready ? "red" : "default"}>{ready ? "未連線" : "尚未設定"}</Tag>}
                  <Typography.Text type="secondary">{relay.connected ? `從 ${at(relay.since)}` : relay.error}</Typography.Text>
                </Space>
              </Descriptions.Item>
              <Descriptions.Item label="最近收到訊息">{at(relay.last_event_at)}</Descriptions.Item>
              <Descriptions.Item label="等待送出">{data.waiting} 件</Descriptions.Item>
            </Descriptions>
            {!relay.connected && ready && <Typography.Text type="secondary">中繼沒有連線時，通知照常送出，只有查詢與綁定會暫停。</Typography.Text>}
          </Col>
          <Col xs={24} lg={11}>
            <Typography.Text type="secondary">本月用量</Typography.Text>
            <Typography.Title level={3} style={{ margin: "4px 0" }} data-testid="line-usage">
              {usage.used ?? usage.sent}
              {usage.limit ? ` ／ ${usage.limit} 則` : " 則"}
            </Typography.Title>
            {usage.limit ? (
              <Progress
                percent={Math.min(100, Math.floor(((usage.used ?? 0) / usage.limit) * 100))}
                status={usage.level === "full" ? "exception" : "normal"}
                strokeColor={usage.level === "soft" ? "#d48806" : usage.level === "full" ? undefined : BRAND.muted}
              />
            ) : null}
            <Typography.Text type="secondary">
              其中 PDM 送出 {usage.sent} 則。{usage.at ? `${at(usage.at)} 向 LINE 查詢` : "送出第一則或連線檢查後顯示額度"}
              {usage.error && `，查詢失敗：${usage.error}`}
            </Typography.Text>
          </Col>
        </Row>
        {checks && (
          <List
            size="small"
            style={{ marginTop: 16 }}
            header={<Typography.Text strong>檢查結果</Typography.Text>}
            dataSource={checks}
            data-testid="line-checks"
            renderItem={(c) => (
              <List.Item
                extra={
                  c.name === "Webhook 網址" &&
                  !c.ok &&
                  data.webhook_url && (
                    <Popconfirm
                      title="把官方帳號的 Webhook 改到 PDM 的中繼？"
                      description={
                        <div style={{ maxWidth: 360 }}>
                          改成 {data.webhook_url}。如果這個官方帳號正在給其他系統使用，那個系統會收不到訊息。
                        </div>
                      }
                      okText="設定 Webhook"
                      cancelText="先不要"
                      onConfirm={webhook}
                    >
                      <Button size="small" loading={busy === "webhook"}>
                        設定 Webhook
                      </Button>
                    </Popconfirm>
                  )
                }
              >
                <List.Item.Meta
                  avatar={c.ok ? <CheckCircleFilled style={{ color: "#389e0d" }} aria-label="正常" /> : <CloseCircleFilled style={{ color: "#cf1322" }} aria-label="有問題" />}
                  title={c.name}
                  description={
                    <>
                      <span style={{ overflowWrap: "anywhere" }}>{c.text}</span>
                      {c.fix && <div>處理方式：{c.fix}</div>}
                    </>
                  }
                />
              </List.Item>
            )}
          />
        )}
      </Card>
      <Card title="發送時間">
        <Form form={form} layout="vertical" initialValues={toForm(data.settings)}>
          <Row gutter={24}>
            <Col xs={24} sm={12} lg={6}>
              <Form.Item name="enabled" label="啟用 LINE 通知與查詢" valuePropName="checked">
                <Switch />
              </Form.Item>
            </Col>
            <Col xs={12} sm={12} lg={6}>
              <Form.Item name="digest_time" label="早上彙整" rules={[{ required: true, message: "請選時間" }]} extra="工作日才送，沒有事情就不送">
                <TimePicker format="HH:mm" minuteStep={10} needConfirm={false} allowClear={false} />
              </Form.Item>
            </Col>
            <Col xs={12} sm={12} lg={6}>
              <Form.Item name="quiet_from" label="幾點後不打擾" rules={[{ required: true, message: "請選時間" }]} extra="之後的變動併入隔天彙整">
                <TimePicker format="HH:mm" minuteStep={10} needConfirm={false} allowClear={false} />
              </Form.Item>
            </Col>
            <Col xs={24} sm={12} lg={6}>
              <Form.Item name="combine_minutes" label="合併時間" rules={[{ required: true, message: "請填分鐘" }]} extra="同一人在這段時間內的變動合併成一則">
                <InputNumber min={0} max={30} precision={0} addonAfter="分鐘" style={{ width: 130 }} />
              </Form.Item>
            </Col>
          </Row>
          <Form.Item name="show_link" label="訊息附上「開啟 PDM」按鈕" valuePropName="checked" extra="按鈕要連到公司網路或 VPN 才打得開。業務都在外面、連不回公司時可以關閉。">
            <Switch />
          </Form.Item>
          <Button type="primary" icon={<SaveOutlined />} onClick={save} loading={busy === "save"}>
            儲存
          </Button>
        </Form>
      </Card>
      <Card title={`已綁定（${data.accounts.length}）`}>
        {data.unbound.length > 0 && (
          <Typography.Paragraph type="secondary">還沒綁定：{data.unbound.map((u) => u.display_name).join("、")}。請他們到「我的帳號」綁定。</Typography.Paragraph>
        )}
        <Table
          size="small"
          rowKey="id"
          dataSource={data.accounts}
          pagination={false}
          scroll={{ x: 640 }}
          columns={[
            {
              title: "姓名",
              render: (_, a) => (
                <Space size={4}>
                  {a.user.display_name}
                  {!a.usable && <Tag color="red">不能使用</Tag>}
                </Space>
              ),
            },
            { title: "職務", render: (_, a) => a.jobs.join("、") || "—" },
            { title: "關閉的通知", render: (_, a) => a.muted.join("、") || "—" },
            { title: "綁定日", dataIndex: "bound_at", render: at, width: 120 },
            { title: "最近使用", dataIndex: "seen_at", render: at, width: 120 },
            {
              title: "",
              width: 100,
              render: (_, a) => (
                <Popconfirm title={`解除 ${a.user.display_name} 的綁定？`} okText="解除" cancelText="先不要" onConfirm={() => remove(a)}>
                  <Button size="small">解除綁定</Button>
                </Popconfirm>
              ),
            },
          ]}
        />
      </Card>
      <Card title="最近發送">
        <Table
          size="small"
          rowKey="id"
          dataSource={data.pushes}
          pagination={{ pageSize: 10, hideOnSinglePage: true, showSizeChanger: false }}
          scroll={{ x: 640 }}
          columns={[
            { title: "時間", dataIndex: "created_at", render: at, width: 120 },
            { title: "收件人", dataIndex: "user" },
            { title: "種類", render: (_, p) => (p.items > 1 ? `${p.kind}（${p.items} 件）` : p.kind) },
            { title: "結果", render: (_, p) => <Tag color={PUSH_COLOR[p.status]}>{p.status_label}</Tag> },
            { title: "說明", dataIndex: "error", render: (v: string, p) => v || (p.attempts > 1 ? `第 ${p.attempts} 次送達` : "—") },
          ]}
        />
        <Typography.Text type="secondary">這裡不顯示內容，紀錄保留 90 天。</Typography.Text>
      </Card>
    </Space>
  );
}
