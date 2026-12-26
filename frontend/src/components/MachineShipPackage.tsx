"use client";

import {
  CheckCircleOutlined,
  CloseCircleOutlined,
  CopyOutlined,
  DownloadOutlined,
  ExclamationCircleOutlined,
  LinkOutlined,
  StopOutlined,
} from "@ant-design/icons";
import { Alert, App, Button, Card, Descriptions, Input, InputNumber, List, Modal, Popconfirm, Space, Table, Tag, Typography } from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import {
  api,
  authUrl,
  DOC_LANGS,
  SHIP_PACKAGE_STATUS,
  SHIP_SECTION_STATUS,
  type ShipDocItem,
  type ShipMachineView,
  type ShipPackage,
  type ShipRecordItem,
  type ShipSection,
} from "@/lib/api";
import { gated } from "@/lib/session";

const ICON = {
  ok: <CheckCircleOutlined style={{ color: "#52c41a" }} />,
  warn: <ExclamationCircleOutlined style={{ color: "#faad14" }} />,
  missing: <CloseCircleOutlined style={{ color: "#ff4d4f" }} />,
  incomplete: <CloseCircleOutlined style={{ color: "#ff4d4f" }} />,
};

function SectionDetail({ s }: { s: ShipSection }) {
  if (s.key === "docs" && s.items?.length) {
    return (
      <ul style={{ margin: "4px 0 0", paddingLeft: 18 }}>
        {(s.items as ShipDocItem[]).map((x) => (
          <li key={x.def_id}>
            {x.label}：
            {x.version ? (
              <Link href={`/documents/${x.document.id}`}>{x.version.full_number}</Link>
            ) : (
              <Link href={`/documents/${x.document.id}`}>{x.document.full_number}</Link>
            )}
            {x.status !== "ok" && <Tag color="red" style={{ marginLeft: 6 }}>{x.note}</Tag>}
            {x.status === "ok" && x.note && <Typography.Text type="secondary">（{x.note}）</Typography.Text>}
          </li>
        ))}
      </ul>
    );
  }
  if (s.key === "translation") {
    return (
      <div style={{ marginTop: 4 }}>
        {s.samples?.length ? (
          <Typography.Text type="secondary">
            例如：{s.samples.join("、")}
            {(s.missing ?? 0) + (s.suggested ?? 0) > s.samples.length ? " 等" : ""}
          </Typography.Text>
        ) : null}
        {s.link && (
          <Link href={s.link} style={{ marginLeft: 8 }} data-testid="ship-translation-link">
            到翻譯工作台補齊
          </Link>
        )}
      </div>
    );
  }
  if (s.key === "precision" && s.test_id) {
    return (
      <div style={{ marginTop: 4 }}>
        <Link href={`/precision-tests/${s.test_id}`} data-testid="ship-precision-link">
          開啟精度檢驗單
        </Link>
      </div>
    );
  }
  if (s.key === "clamp" && s.test_id) {
    return (
      <div style={{ marginTop: 4 }}>
        <Link href={`/clamp/${s.test_id}`} data-testid="ship-clamp-link">
          開啟夾緊測試單
        </Link>
      </div>
    );
  }
  if (s.key === "lube" && s.record_id) {
    return (
      <div style={{ marginTop: 4 }}>
        <Link href={`/lube/${s.record_id}`} data-testid="ship-lube-link">
          開啟潤滑加注紀錄
        </Link>
      </div>
    );
  }
  if ((s.key === "final_test" || s.key === "assembly") && s.items?.length) {
    return (
      <ul style={{ margin: "4px 0 0", paddingLeft: 18 }}>
        {(s.items as ShipRecordItem[]).map((x) => (
          <li key={x.document.id}>
            {x.document.full_number} {x.document.title}：
            {x.record ? (
              <Link href={`/assembly/records/${x.record.id}`}>
                {x.record.number} {x.record.done}/{x.record.step_total}
              </Link>
            ) : (
              "未開始"
            )}
            {x.record?.fail ? <Tag color="red" style={{ marginLeft: 6 }}>NG {x.record.fail}</Tag> : null}
            {x.record?.deviation ? <Tag color="orange" style={{ marginLeft: 6 }}>特採</Tag> : null}
          </li>
        ))}
      </ul>
    );
  }
  return null;
}

/** 機台頁：出貨文件包（P76）。預覽各部分狀態、建立、品保核准、下載、客戶連結。 */
function MachineShipPackage({ serial }: { serial: string }) {
  const { message, modal } = App.useApp();
  const [data, setData] = useState<ShipMachineView | null>(null);
  const [busy, setBusy] = useState(false);
  const [cancelOpen, setCancelOpen] = useState(false);
  const [reason, setReason] = useState("");
  const [days, setDays] = useState<number | null>(null);

  const load = useCallback(() => {
    api<ShipMachineView>(`/api/ship-docs/machines/${encodeURIComponent(serial)}`)
      .then(setData)
      .catch((e) => message.error(e.message));
  }, [serial, message]);
  useEffect(load, [load]);

  async function run(fn: () => Promise<unknown>, ok?: string) {
    setBusy(true);
    try {
      await fn();
      if (ok) message.success(ok);
      load();
      return true;
    } catch (e) {
      message.error((e as Error).message);
      return false;
    } finally {
      setBusy(false);
    }
  }

  if (!data) return <Card title="出貨文件包" loading data-testid="machine-ship-package" />;
  const p: ShipPackage | null = data.package;
  const pv = data.preview;
  const base = p ? `/api/ship-docs/packages/${p.id}` : "";

  const approve = () =>
    modal.confirm({
      title: "核准出貨文件包",
      content: "核准後會凍結內容並產生合併 PDF 與 zip，合格證會填入你的姓名與今天日期。確定核准？",
      okText: "核准",
      onOk: () => run(() => api(`${base}/approve`, { method: "POST" }), "已核准，文件包已產生"),
    });

  return (
    <Card
      title={
        <Space>
          <span>出貨文件包</span>
          {p && <Tag color={SHIP_PACKAGE_STATUS[p.status].color}>{p.number} {p.status_label}</Tag>}
          {p?.changes.length ? <Tag color="red">內容已變更</Tag> : null}
          {(p?.status === "approved" ? p.lang : pv.lang) !== "zh-TW" && (
            <Tag color="geekblue" data-testid="ship-lang">
              {DOC_LANGS[(p?.status === "approved" ? p.lang : pv.lang) ?? "zh-TW"]}
              {(p?.status === "approved" ? p.bilingual : pv.bilingual) ? "＋中文" : ""}
            </Tag>
          )}
        </Space>
      }
      data-testid="machine-ship-package"
      extra={
        <Space>
          {!p && data.can_edit && (
            <Button type="primary" loading={busy} onClick={() => run(() => api("/api/ship-docs/packages", { method: "POST", json: { serial } }), "已建立文件包")} data-testid="ship-create">
              建立文件包
            </Button>
          )}
          {p?.status === "draft" && data.can_approve && (
            <Button type="primary" loading={busy} disabled={!pv.ready} onClick={approve} data-testid="ship-approve">
              品保核准
            </Button>
          )}
          {p?.status === "approved" && (
            <>
              <Button icon={<DownloadOutlined />} href={authUrl(`${base}/package.pdf`)} data-testid="ship-pdf">
                合併 PDF（{p.pdf_pages} 頁）
              </Button>
              <Button icon={<DownloadOutlined />} href={authUrl(`${base}/package.zip`)}>
                zip
              </Button>
            </>
          )}
          {p && data.can_edit && (
            <Button danger icon={<StopOutlined />} onClick={() => setCancelOpen(true)} data-testid="ship-cancel">
              作廢
            </Button>
          )}
        </Space>
      }
    >
      {p?.changes.length ? (
        <Alert
          type="error"
          showIcon
          style={{ marginBottom: 12 }}
          message="核准後內容已變更，請作廢後重做文件包"
          description={p.changes.join("；")}
          data-testid="ship-changes"
        />
      ) : null}
      {(!p || p.status === "draft") && !pv.ready && (
        <Alert
          type="warning"
          showIcon
          style={{ marginBottom: 12 }}
          message={`還有 ${pv.problems.length} 項缺少，補齊後才能核准`}
          description={pv.problems.join("；")}
          data-testid="ship-problems"
        />
      )}
      {!p && data.settings.require_package && (
        <Typography.Paragraph type="secondary">出貨檢查要求已核准的出貨文件包；機台改成已出貨前請先建立並由品保核准。</Typography.Paragraph>
      )}
      <List
        size="small"
        dataSource={p?.status === "approved" ? [] : pv.sections}
        locale={{ emptyText: " " }}
        style={{ display: p?.status === "approved" ? "none" : undefined }}
        data-testid="ship-sections"
        renderItem={(s) => (
          <List.Item>
            <div style={{ width: "100%" }}>
              <Space>
                {ICON[s.status]}
                <b>{s.label}</b>
                <Tag color={SHIP_SECTION_STATUS[s.status].color}>{s.status_label}</Tag>
                <Typography.Text type="secondary">{s.note}</Typography.Text>
              </Space>
              <SectionDetail s={s} />
            </div>
          </List.Item>
        )}
      />
      {p?.status === "approved" && (
        <>
          <Descriptions size="small" column={2} bordered>
            <Descriptions.Item label="核准">
              {p.approved_by} {p.approved_at ? dayjs(p.approved_at).format("YYYY-MM-DD HH:mm") : ""}
            </Descriptions.Item>
            <Descriptions.Item label="內容">{p.contents.map((c) => c.label).join("、")}</Descriptions.Item>
            <Descriptions.Item label="客戶連結" span={2}>
              {p.link.state === "none" ? (
                <Typography.Text type="secondary">尚未產生</Typography.Text>
              ) : (
                <Space wrap>
                  <Typography.Text copyable={{ text: p.link.url ?? "", icon: <CopyOutlined /> }} code data-testid="ship-link-url">
                    {p.link.url}
                  </Typography.Text>
                  <Tag color={p.link.state === "active" ? "green" : "red"}>
                    {p.link.state === "active" ? `有效至 ${p.link.expires_on}` : `已於 ${p.link.expires_on} 到期`}
                  </Tag>
                  <span>已下載 {p.downloads} 次</span>
                </Space>
              )}
            </Descriptions.Item>
          </Descriptions>
          {data.can_edit && (
            <Space style={{ marginTop: 12 }} wrap>
              <InputNumber min={1} max={365} placeholder={`${data.settings.link_days}`} value={days} onChange={setDays} addonAfter="天" style={{ width: 140 }} />
              <Button
                icon={<LinkOutlined />}
                loading={busy}
                onClick={() => run(() => api(`${base}/link`, { method: "POST", json: { days } }), p.link.state === "none" ? "已產生客戶連結" : "已重新產生，舊連結失效")}
                data-testid="ship-link-create"
              >
                {p.link.state === "none" ? "產生客戶連結" : "重新產生連結"}
              </Button>
              {p.link.state !== "none" && (
                <Popconfirm title="停用後客戶就不能再下載，確定？" onConfirm={() => run(() => api(`${base}/link`, { method: "DELETE" }), "已停用連結")}>
                  <Button danger data-testid="ship-link-disable">
                    停用連結
                  </Button>
                </Popconfirm>
              )}
            </Space>
          )}
          {p.download_log.length > 0 && (
            <Table
              style={{ marginTop: 12 }}
              size="small"
              rowKey={(x) => `${x.at}-${x.kind}`}
              pagination={false}
              dataSource={p.download_log.slice(0, 10)}
              columns={[
                { title: "下載時間", render: (_, x) => dayjs(x.at).format("YYYY-MM-DD HH:mm") },
                { title: "檔案", render: (_, x) => (x.kind === "zip" ? "zip" : "合併 PDF") },
                { title: "來源 IP", dataIndex: "ip" },
              ]}
            />
          )}
        </>
      )}
      {data.history.length > 0 && (
        <Typography.Paragraph type="secondary" style={{ marginTop: 12, marginBottom: 0 }}>
          已作廢：{data.history.map((h) => `${h.number}（${h.cancel_reason}）`).join("；")}
        </Typography.Paragraph>
      )}
      <Modal
        title="作廢出貨文件包"
        open={cancelOpen}
        okText="作廢"
        okButtonProps={{ danger: true, disabled: !reason.trim(), loading: busy }}
        onCancel={() => setCancelOpen(false)}
        onOk={async () => {
          if (await run(() => api(`${base}/cancel`, { method: "POST", json: { reason } }), "已作廢")) {
            setCancelOpen(false);
            setReason("");
          }
        }}
      >
        <Typography.Paragraph>作廢後客戶連結立即失效，之後可以重新建立文件包。</Typography.Paragraph>
        <Input.TextArea rows={3} placeholder="作廢原因（必填）" value={reason} onChange={(e) => setReason(e.target.value)} data-testid="ship-cancel-reason" />
      </Modal>
    </Card>
  );
}

export default gated("production", MachineShipPackage);
