"use client";

// P100：夾緊與剎車測試單：各夾緊器的量測（分頁）、接受／重開／作廢、同機台出廠與回廠對照、保持扭矩衰退。

import { DownloadOutlined, FileExcelOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Descriptions, Input, Modal, Space, Table, Tabs, Tag, Typography } from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import ClamperForm, { ResultLines } from "@/components/clamp/ClamperForm";
import HoldingChart from "@/components/clamp/HoldingChart";
import { api, authUrl, CLAMP_JUDGE, CLAMP_STATUS, type ClampBrief, type ClampDecay, type ClampTest } from "@/lib/api";

export default function ClampView({ id, tablet, onLoaded }: { id: number; tablet?: boolean; onLoaded?: (t: ClampTest) => void }) {
  const { message } = App.useApp();
  const [t, setT] = useState<ClampTest | null>(null);
  const [dlg, setDlg] = useState<"accept" | "reopen" | "cancel" | null>(null);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [tab, setTab] = useState<string>();
  const got = useCallback(
    (x: ClampTest) => {
      setT(x);
      onLoaded?.(x);
    },
    [onLoaded],
  );
  useEffect(() => {
    api<ClampTest>(`/api/clamp/${id}`).then(got).catch((e) => message.error(e.message));
  }, [id, got, message]);
  if (!t) return <Card loading />;
  const needDev = t.judge === "fail";
  const curves = t.items
    .filter((x) => x.results?.holding?.curve?.length)
    .map((x) => ({ label: x.clamper.name, curve: x.results!.holding!.curve, threshold: x.results!.holding!.threshold, slip: x.results!.holding!.slip_torque }));

  async function submit() {
    setBusy(true);
    try {
      const json = dlg === "accept" ? { deviation_note: text } : { reason: text };
      got(await api<ClampTest>(`/api/clamp/${t!.id}/${dlg}`, { method: "POST", json }));
      setDlg(null);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div data-testid="cl-detail">
      <Card
        title={
          <Space wrap>
            <span style={tablet ? { fontSize: 26 } : undefined}>夾緊與剎車測試 {t.number}</span>
            <Tag color={CLAMP_STATUS[t.status].color} data-testid="cl-status">
              {t.status_label}
              {t.result_label && `（${t.result_label}）`}
            </Tag>
            <Tag>{t.kind_label}</Tag>
            {t.status === "open" && (
              <Tag color={CLAMP_JUDGE[t.judge]?.color} data-testid="cl-overall">
                目前判定：{t.judge_label}
              </Tag>
            )}
          </Space>
        }
        extra={
          <Space wrap>
            {!tablet && (
              <>
                <Button icon={<DownloadOutlined />} href={authUrl(`/api/clamp/${t.id}/pdf`)} target="_blank" data-testid="cl-pdf">
                  測試報告 PDF
                </Button>
                <Button icon={<FileExcelOutlined />} href={authUrl(`/api/clamp/${t.id}/export.xlsx`)}>
                  Excel
                </Button>
              </>
            )}
            {t.can_edit && (
              <Button type="primary" size={tablet ? "large" : "middle"} onClick={() => (setText(""), setDlg("accept"))} disabled={t.judge === "incomplete"} data-testid="cl-accept">
                {needDev ? "特採接受" : "接受（完成測試）"}
              </Button>
            )}
            {t.can_reopen && <Button onClick={() => (setText(""), setDlg("reopen"))}>重新開啟</Button>}
            {t.can_edit && (
              <Button danger onClick={() => (setText(""), setDlg("cancel"))}>
                作廢
              </Button>
            )}
          </Space>
        }
      >
        <Descriptions size="small" column={{ xs: 1, md: 3 }}>
          <Descriptions.Item label="機台">{tablet ? t.machine.serial : <Link href={`/machines/${t.machine.id}`}>{t.machine.serial}</Link>}</Descriptions.Item>
          {t.assembly && (
            <Descriptions.Item label="組裝紀錄">
              {tablet ? (
                <a href={`/shop?r=${t.assembly.id}&s=${t.assembly.step_seq}`} data-testid="cl-asm-link">
                  {t.assembly.number} 步驟 {t.assembly.step_seq}
                </a>
              ) : (
                <Link href={`/assembly/records/${t.assembly.id}`} data-testid="cl-asm-link">
                  {t.assembly.number} 步驟 {t.assembly.step_seq}
                </Link>
              )}
            </Descriptions.Item>
          )}
          {t.service_order && (
            <Descriptions.Item label="服務工單">
              <Link href={`/service/${t.service_order.id}`}>{t.service_order.number}</Link>
            </Descriptions.Item>
          )}
          <Descriptions.Item label="夾緊器">
            已量 {t.measured}／{t.clampers} 組
          </Descriptions.Item>
          {t.missing.length > 0 && t.status === "open" && <Descriptions.Item label="還沒量">{t.missing.join("；")}</Descriptions.Item>}
          {t.deviation_note && <Descriptions.Item label="特採說明">{t.deviation_note}</Descriptions.Item>}
          {t.cancel_reason && <Descriptions.Item label="作廢原因">{t.cancel_reason}</Descriptions.Item>}
          {t.accepted_by && (
            <Descriptions.Item label="接受">
              {t.accepted_by} {t.accepted_at && dayjs(t.accepted_at).format("YYYY-MM-DD HH:mm")}
            </Descriptions.Item>
          )}
        </Descriptions>
      </Card>

      {t.decay.length > 0 && (
        <Card size="small" title={`保持扭矩與出廠值比較（${t.decay[0].base_number}）`} style={{ marginTop: 12 }} data-testid="cl-decay">
          <Table<ClampDecay>
            size="small"
            rowKey="key"
            pagination={false}
            dataSource={t.decay}
            columns={[
              { title: "夾緊器", dataIndex: "name" },
              { title: "出廠（N·m）", render: (_, x) => x.base ?? "—" },
              { title: "這次（N·m）", render: (_, x) => x.now ?? "—" },
              {
                title: "衰退",
                render: (_, x) => (x.decay === null ? "—" : <span style={{ color: x.decay > 10 ? "#cf1322" : undefined }}>{x.decay}%</span>),
              },
            ]}
          />
        </Card>
      )}

      {t.machine_history.length > 0 && (
        <Card size="small" title="這台機台之前的測試（出廠與回廠）" style={{ marginTop: 12 }} data-testid="cl-history">
          <Table<ClampBrief>
            size="small"
            rowKey="id"
            pagination={false}
            dataSource={t.machine_history}
            columns={[
              { title: "單號", dataIndex: "number", render: (v, x) => (tablet ? v : <Link href={`/clamp/${x.id}`}>{v}</Link>) },
              { title: "種類", dataIndex: "kind_label" },
              { title: "接受日期", render: (_, x) => x.accepted_at?.slice(0, 10) },
              { title: "保持扭矩", dataIndex: "summary", render: (v: string) => v.split("、").slice(1).join("、") },
            ]}
          />
        </Card>
      )}

      {curves.length > 0 && !t.can_edit && (
        <Card size="small" style={{ marginTop: 12 }}>
          <HoldingChart series={curves} testid="cl-chart-all" />
        </Card>
      )}

      <Card size="small" title="各組夾緊器" style={{ marginTop: 12 }}>
        <Tabs
          activeKey={tab ?? t.items[0]?.clamper.key}
          onChange={setTab}
          size={tablet ? "large" : "middle"}
          items={t.items.map((it) => ({
            key: it.clamper.key,
            label: (
              <span data-testid={`cl-tab-${it.clamper.key}`}>
                {it.clamper.name}{" "}
                <Tag color={it.judge ? CLAMP_JUDGE[it.judge]?.color : "default"} data-testid="cl-item-judge">
                  {it.judge ? it.judge_label : "未量測"}
                </Tag>
              </span>
            ),
            children: t.can_edit ? (
              <ClamperForm key={`${it.clamper.key}-${it.at ?? ""}`} test={t} item={it} tablet={tablet} onSaved={got} />
            ) : it.results ? (
              <div>
                <Typography.Paragraph type="secondary">
                  {it.type_label}・設計扭矩 {it.clamper.design_torque ?? "—"} N·m・量測 {it.by} {it.at && dayjs(it.at).format("MM-DD HH:mm")}
                </Typography.Paragraph>
                <ResultLines res={it.results} />
              </div>
            ) : (
              <Typography.Text type="secondary">沒有量測</Typography.Text>
            ),
          }))}
        />
      </Card>

      <Modal
        title={dlg === "accept" ? (needDev ? "特採接受" : "接受夾緊測試") : dlg === "reopen" ? "重新開啟" : "作廢測試單"}
        open={dlg !== null}
        onCancel={() => setDlg(null)}
        onOk={submit}
        okButtonProps={{ loading: busy, disabled: dlg !== "accept" || needDev ? !text.trim() : false, "data-testid": "cl-dlg-ok" } as never}
        destroyOnHidden
      >
        {dlg === "accept" && !needDev && (
          <Typography.Paragraph>
            全部夾緊器合格。{t.assembly && "組裝紀錄的「夾緊測試」檢查項會自動填入。"}
            {t.kind !== "service" && "出貨文件包會附上這份測試報告。"}
          </Typography.Paragraph>
        )}
        {dlg === "accept" && needDev && (
          <Alert type="warning" showIcon style={{ marginBottom: 8 }} message={`有夾緊器不合格，要寫特採說明，並由品保核准人接受${t.can_approve ? "" : "（你沒有核准權限）"}`} />
        )}
        {(dlg !== "accept" || needDev) && (
          <Input.TextArea
            rows={3}
            value={text}
            onChange={(e) => setText(e.target.value)}
            placeholder={dlg === "accept" ? "特採說明" : dlg === "reopen" ? "重新開啟的原因" : "作廢原因"}
            data-testid="cl-dlg-text"
          />
        )}
      </Modal>
    </div>
  );
}
