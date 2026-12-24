"use client";

// P101：潤滑紀錄：各潤滑點（分頁）、運轉時數讀值、接受／重開／作廢、回廠檢查與上次的比較。

import { DownloadOutlined, FileExcelOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Descriptions, Input, InputNumber, Modal, Space, Table, Tabs, Tag, Typography } from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import LubePointForm, { LubeResultLines } from "@/components/lube/LubePointForm";
import { api, authUrl, LUBE_JUDGE, LUBE_STATUS, type LubeCompare, type LubeRecord } from "@/lib/api";

export default function LubeView({ id, tablet, onLoaded }: { id: number; tablet?: boolean; onLoaded?: (r: LubeRecord) => void }) {
  const { message } = App.useApp();
  const [r, setR] = useState<LubeRecord | null>(null);
  const [dlg, setDlg] = useState<"accept" | "reopen" | "cancel" | null>(null);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [tab, setTab] = useState<string>();
  const [hours, setHours] = useState<number | null>(null);
  const got = useCallback(
    (x: LubeRecord) => {
      setR(x);
      setHours(x.run_hours);
      onLoaded?.(x);
    },
    [onLoaded],
  );
  useEffect(() => {
    api<LubeRecord>(`/api/lube/${id}`).then(got).catch((e) => message.error(e.message));
  }, [id, got, message]);
  if (!r) return <Card loading />;
  const needDev = r.judge === "fail";
  const hoursDirty = hours !== r.run_hours;

  async function submit() {
    setBusy(true);
    try {
      const json = dlg === "accept" ? { deviation_note: text } : { reason: text };
      got(await api<LubeRecord>(`/api/lube/${r!.id}/${dlg}`, { method: "POST", json }));
      setDlg(null);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function saveHours() {
    try {
      got(await api<LubeRecord>(`/api/lube/${r!.id}`, { method: "PUT", json: { run_hours: hours } }));
      message.success("已儲存運轉時數");
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  return (
    <div data-testid="lb-detail">
      <Card
        title={
          <Space wrap>
            <span style={tablet ? { fontSize: 26 } : undefined}>
              {r.kind === "service" ? "潤滑回廠檢查" : "潤滑紀錄"} {r.number}
            </span>
            <Tag color={LUBE_STATUS[r.status].color} data-testid="lb-status">
              {r.status_label}
              {r.result_label && `（${r.result_label}）`}
            </Tag>
            <Tag>{r.kind_label}</Tag>
            {r.status === "open" && (
              <Tag color={LUBE_JUDGE[r.judge]?.color} data-testid="lb-overall">
                目前判定：{r.judge_label}
              </Tag>
            )}
          </Space>
        }
        extra={
          <Space wrap>
            {!tablet && (
              <>
                <Button icon={<DownloadOutlined />} href={authUrl(`/api/lube/${r.id}/pdf`)} target="_blank" data-testid="lb-pdf">
                  紀錄 PDF
                </Button>
                <Button icon={<FileExcelOutlined />} href={authUrl(`/api/lube/${r.id}/export.xlsx`)}>
                  Excel
                </Button>
              </>
            )}
            {r.can_edit && (
              <Button type="primary" size={tablet ? "large" : "middle"} onClick={() => (setText(""), setDlg("accept"))} disabled={r.missing.length > 0} data-testid="lb-accept">
                {needDev ? "特採接受" : "接受"}
              </Button>
            )}
            {r.can_reopen && <Button onClick={() => (setText(""), setDlg("reopen"))}>重新開啟</Button>}
            {r.can_edit && (
              <Button danger onClick={() => (setText(""), setDlg("cancel"))}>
                作廢
              </Button>
            )}
          </Space>
        }
      >
        <Descriptions size="small" column={{ xs: 1, md: 3 }}>
          <Descriptions.Item label="機台">{tablet ? r.machine.serial : <Link href={`/machines/${r.machine.id}`}>{r.machine.serial}</Link>}</Descriptions.Item>
          {r.assembly && (
            <Descriptions.Item label="組裝紀錄">
              {tablet ? (
                <a href={`/shop?r=${r.assembly.id}&s=${r.assembly.step_seq}`}>
                  {r.assembly.number} 步驟 {r.assembly.step_seq}
                </a>
              ) : (
                <Link href={`/assembly/records/${r.assembly.id}`}>
                  {r.assembly.number} 步驟 {r.assembly.step_seq}
                </Link>
              )}
            </Descriptions.Item>
          )}
          {r.service_order && (
            <Descriptions.Item label="服務工單">
              <Link href={`/service/${r.service_order.id}`}>{r.service_order.number}</Link>
            </Descriptions.Item>
          )}
          <Descriptions.Item label="日期">{r.done_on}</Descriptions.Item>
          <Descriptions.Item label="運轉時數">
            {r.can_edit ? (
              <Space>
                <InputNumber
                  size={tablet ? "large" : "small"}
                  min={0}
                  addonAfter="h"
                  value={hours}
                  onChange={(v) => setHours(v === null ? null : Number(v))}
                  placeholder={r.kind === "service" ? "必填" : "選填"}
                  style={{ width: 150 }}
                  data-testid="lb-hours"
                />
                {hoursDirty && (
                  <Button size={tablet ? "large" : "small"} onClick={saveHours} data-testid="lb-hours-save">
                    存
                  </Button>
                )}
              </Space>
            ) : r.run_hours === null ? (
              "—"
            ) : (
              `${r.run_hours} h`
            )}
          </Descriptions.Item>
          <Descriptions.Item label="潤滑點">
            已填 {r.measured}／{r.points}
          </Descriptions.Item>
          {r.missing.length > 0 && r.status === "open" && <Descriptions.Item label="還沒填">{r.missing.join("；")}</Descriptions.Item>}
          {r.deviation_note && <Descriptions.Item label="特採說明">{r.deviation_note}</Descriptions.Item>}
          {r.cancel_reason && <Descriptions.Item label="作廢原因">{r.cancel_reason}</Descriptions.Item>}
          {r.accepted_by && (
            <Descriptions.Item label="接受">
              {r.accepted_by} {r.accepted_at && dayjs(r.accepted_at).format("YYYY-MM-DD HH:mm")}
            </Descriptions.Item>
          )}
        </Descriptions>
      </Card>

      {r.compare.length > 0 && (
        <Card size="small" title="和上次比較" style={{ marginTop: 12 }} data-testid="lb-compare">
          <Table<LubeCompare>
            size="small"
            rowKey="key"
            pagination={false}
            dataSource={r.compare}
            columns={[
              { title: "潤滑點", dataIndex: "name" },
              { title: "上次", render: (_, x) => (x.prev_number ? `${x.prev_number}${x.prev_hours !== null ? `（${x.prev_hours} h）` : ""}` : "—") },
              { title: "新油黏度", render: (_, x) => x.ref_nu40 ?? "—" },
              { title: "上次黏度", render: (_, x) => x.prev_nu40 ?? "—" },
              {
                title: "這次黏度",
                render: (_, x) => {
                  if (x.nu40 === null) return "—";
                  const ch = x.ref_nu40 ? Math.round(((x.nu40 - x.ref_nu40) / x.ref_nu40) * 1000) / 10 : null;
                  return (
                    <span style={{ color: ch !== null && Math.abs(ch) > 10 ? "#cf1322" : undefined }}>
                      {x.nu40}
                      {ch !== null && `（${ch > 0 ? "+" : ""}${ch}%）`}
                    </span>
                  );
                },
              },
              { title: "清淨度", render: (_, x) => `${x.prev_iso ?? "—"} → ${x.iso ?? "—"}` },
              { title: "漏油", render: (_, x) => (x.leak === null ? "—" : x.leak ? <Tag color="error">有</Tag> : "沒有") },
            ]}
          />
        </Card>
      )}

      <Card size="small" title="各潤滑點" style={{ marginTop: 12 }}>
        <Tabs
          activeKey={tab ?? r.items[0]?.point.key}
          onChange={setTab}
          size={tablet ? "large" : "middle"}
          items={r.items.map((it) => ({
            key: it.point.key,
            label: (
              <span data-testid={`lb-tab-${it.point.key}`}>
                {it.point.name}{" "}
                <Tag color={it.judge ? LUBE_JUDGE[it.judge]?.color : "default"} data-testid="lb-item-judge">
                  {it.judge ? it.judge_label : "未填"}
                </Tag>
              </span>
            ),
            children: r.can_edit ? (
              <LubePointForm key={`${it.point.key}-${it.at ?? ""}`} rec={r} item={it} tablet={tablet} onSaved={got} />
            ) : it.results ? (
              <div>
                <Typography.Paragraph type="secondary">
                  {it.part_label}・{it.action_label}
                  {it.lot && `・批號 ${it.lot}`}・{it.by} {it.at && dayjs(it.at).format("MM-DD HH:mm")}
                </Typography.Paragraph>
                <LubeResultLines res={it.results} unit={it.point.unit} />
                {it.note && <Typography.Paragraph type="secondary">備註：{it.note}</Typography.Paragraph>}
              </div>
            ) : (
              <Typography.Text type="secondary">沒有填寫</Typography.Text>
            ),
          }))}
        />
      </Card>

      <Modal
        title={dlg === "accept" ? (needDev ? "特採接受" : "接受潤滑紀錄") : dlg === "reopen" ? "重新開啟" : "作廢紀錄"}
        open={dlg !== null}
        onCancel={() => setDlg(null)}
        onOk={submit}
        okButtonProps={{ loading: busy, disabled: dlg !== "accept" || needDev ? !text.trim() : false, "data-testid": "lb-dlg-ok" } as never}
        destroyOnHidden
      >
        {dlg === "accept" && !needDev && (
          <Typography.Paragraph>
            全部潤滑點合格。{r.assembly && "組裝紀錄的「潤滑加注」檢查項會自動填入。"}
            {(r.kind === "assembly" || r.kind === "ship") && "出貨文件包會附上加注紀錄與潤滑保養表。"}
            {(r.kind === "change" || r.kind === "service") && "有換油的潤滑點會從這次重新起算換油週期。"}
          </Typography.Paragraph>
        )}
        {dlg === "accept" && needDev && (
          <Alert type="warning" showIcon style={{ marginBottom: 8 }} message={`有潤滑點不合格，要寫特採說明，並由品保核准人接受${r.can_approve ? "" : "（你沒有核准權限）"}`} />
        )}
        {(dlg !== "accept" || needDev) && (
          <Input.TextArea
            rows={3}
            value={text}
            onChange={(e) => setText(e.target.value)}
            placeholder={dlg === "accept" ? "特採說明" : dlg === "reopen" ? "重新開啟的原因" : "作廢原因"}
            data-testid="lb-dlg-text"
          />
        )}
      </Modal>
    </div>
  );
}
