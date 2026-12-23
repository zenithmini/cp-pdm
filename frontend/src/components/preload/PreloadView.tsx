"use client";

// P99：預壓調整紀錄：回合表、各位置背隙曲線、新回合輸入與建議、接受／重開／作廢、同機台出廠與回廠對照。

import { DownloadOutlined, FileExcelOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Descriptions, Empty, Input, Modal, Space, Table, Tag, Typography } from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import CompChart from "@/components/indexcomp/CompChart";
import RoundForm, { ACTION } from "@/components/preload/RoundForm";
import { api, authUrl, PRELOAD_JUDGE, PRELOAD_STATUS, type PreloadBrief, type PreloadRecord, type PreloadRound } from "@/lib/api";

export function FinalCell({ r }: { r: PreloadBrief }) {
  const f = r.final;
  if (!f) return <Typography.Text type="secondary">—</Typography.Text>;
  return (
    <span>
      {f.ecc_angle !== null && `偏心套 ${f.ecc_angle}°`}
      {f.backlash_max !== null && `、背隙 ${f.backlash_max}″`}
      {f.torque_mean !== null && `、扭矩 ${f.torque_mean} N·cm`}
    </span>
  );
}

export default function PreloadView({ id, tablet, onLoaded }: { id: number; tablet?: boolean; onLoaded?: (r: PreloadRecord) => void }) {
  const { message } = App.useApp();
  const [r, setR] = useState<PreloadRecord | null>(null);
  const [edit, setEdit] = useState<PreloadRound | null>(null);
  const [dlg, setDlg] = useState<"accept" | "reopen" | "cancel" | null>(null);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const got = useCallback(
    (x: PreloadRecord) => {
      setR(x);
      onLoaded?.(x);
    },
    [onLoaded],
  );
  useEffect(() => {
    api<PreloadRecord>(`/api/preload/${id}`).then(got).catch((e) => message.error(e.message));
  }, [id, got, message]);
  if (!r) return <Card loading />;
  const last = r.rounds_detail[r.rounds_detail.length - 1];
  const n = r.spec.positions;
  const angles = Array.from({ length: n }, (_, i) => Math.round((i * 3600) / n) / 10);
  const series = r.rounds_detail
    .filter((x) => x.results.backlash?.values)
    .slice(-4)
    .map((x) => ({ label: `第 ${x.seq} 回合`, targets: angles, values: x.results.backlash!.values as number[] }));
  const needDev = last?.judge === "fail";

  async function submit() {
    setBusy(true);
    try {
      const path = dlg === "accept" ? "accept" : dlg === "reopen" ? "reopen" : "cancel";
      const json = dlg === "accept" ? { deviation_note: text } : { reason: text };
      got(await api<PreloadRecord>(`/api/preload/${r!.id}/${path}`, { method: "POST", json }));
      setDlg(null);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div data-testid="pl-detail">
      <Card
        title={
          <Space wrap>
            <span style={tablet ? { fontSize: 26 } : undefined}>預壓調整 {r.number}</span>
            <Tag color={PRELOAD_STATUS[r.status].color} data-testid="pl-status">
              {r.status_label}
              {r.result_label && `（${r.result_label}）`}
            </Tag>
            <Tag>{r.kind_label}</Tag>
          </Space>
        }
        extra={
          <Space wrap>
            {!tablet && (
              <>
                <Button icon={<DownloadOutlined />} href={authUrl(`/api/preload/${r.id}/pdf`)} target="_blank" data-testid="pl-pdf">
                  紀錄 PDF
                </Button>
                <Button icon={<FileExcelOutlined />} href={authUrl(`/api/preload/${r.id}/export.xlsx`)}>
                  Excel
                </Button>
              </>
            )}
            {r.can_edit && last && (
              <Button
                type="primary"
                size={tablet ? "large" : "middle"}
                onClick={() => (setText(""), setDlg("accept"))}
                disabled={last.judge === "incomplete"}
                data-testid="pl-accept"
              >
                {needDev ? "特採接受" : "接受（完成調整）"}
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
                <a href={`/shop?r=${r.assembly.id}&s=${r.assembly.step_seq}`} data-testid="pl-asm-link">
                  {r.assembly.number} 步驟 {r.assembly.step_seq}
                </a>
              ) : (
                <Link href={`/assembly/records/${r.assembly.id}`} data-testid="pl-asm-link">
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
          <Descriptions.Item label="理論係數">{r.theory_coef}″／mm 中心距</Descriptions.Item>
          <Descriptions.Item label="同機種歷史">
            {r.history_coef?.backlash
              ? `${r.history_coef.backlash.per_mm}″/mm（${r.history_coef.backlash.n} 組，R² ${r.history_coef.backlash.r2}${r.history_coef.backlash.used ? "，採用" : "，不採用"}）`
              : `${r.history_coef?.n_backlash ?? 0} 組資料（滿 6 組才回歸）`}
          </Descriptions.Item>
          {r.deviation_note && <Descriptions.Item label="特採說明">{r.deviation_note}</Descriptions.Item>}
          {r.cancel_reason && <Descriptions.Item label="作廢原因">{r.cancel_reason}</Descriptions.Item>}
          {r.accepted_by && (
            <Descriptions.Item label="接受">
              {r.accepted_by} {r.accepted_at && dayjs(r.accepted_at).format("YYYY-MM-DD HH:mm")}
            </Descriptions.Item>
          )}
        </Descriptions>
      </Card>

      {r.machine_history.length > 0 && (
        <Card size="small" title="這台機台之前的調整（出廠與回廠）" style={{ marginTop: 12 }} data-testid="pl-history">
          <Table<PreloadBrief>
            size="small"
            rowKey="id"
            pagination={false}
            dataSource={r.machine_history}
            columns={[
              { title: "單號", dataIndex: "number", render: (v, x) => (tablet ? v : <Link href={`/preload/${x.id}`}>{v}</Link>) },
              { title: "種類", dataIndex: "kind_label" },
              { title: "接受日期", render: (_, x) => x.accepted_at?.slice(0, 10) },
              { title: "最終值", render: (_, x) => <FinalCell r={x} /> },
            ]}
          />
        </Card>
      )}

      <Card size="small" title="調整回合" style={{ marginTop: 12 }}>
        {r.rounds_detail.length ? (
          <>
            <Table<PreloadRound>
              size={tablet ? "middle" : "small"}
              rowKey="seq"
              pagination={false}
              dataSource={r.rounds_detail}
              data-testid="pl-rounds"
              columns={[
                { title: "回合", dataIndex: "seq", width: 60 },
                { title: "偏心套", render: (_, x) => (x.ecc_angle === null ? "" : `${x.ecc_angle}°`) },
                { title: "軸向", render: (_, x) => (x.axial_pos === null ? "" : `${x.axial_pos} mm`) },
                { title: "背隙（″）", render: (_, x) => (x.results.backlash ? `${x.results.backlash.min}～${x.results.backlash.max}` : "") },
                { title: "啟動扭矩（N·cm）", render: (_, x) => (x.results.start_torque ? `${x.results.start_torque.min}～${x.results.start_torque.max}` : "") },
                {
                  title: "判定",
                  render: (_, x) => <Tag color={PRELOAD_JUDGE[x.judge]?.color}>{PRELOAD_JUDGE[x.judge]?.label}</Tag>,
                },
                {
                  title: "當時建議",
                  render: (_, x) =>
                    x.suggestion && x.judge !== "pass" ? `${ACTION[x.suggestion.action]}${x.suggestion.angle !== null ? ` → ${x.suggestion.angle}°` : ""}` : "",
                },
                { title: "量測", render: (_, x) => `${x.by ?? ""} ${x.at ? dayjs(x.at).format("MM-DD HH:mm") : ""}` },
                ...(r.can_edit && !tablet
                  ? [{ title: "", width: 70, render: (_: unknown, x: PreloadRound) => <Button size="small" onClick={() => setEdit(x)}>修改</Button> }]
                  : []),
              ]}
            />
            {series.length > 0 && (
              <div style={{ marginTop: 12 }}>
                <CompChart
                  title="各位置背隙（最近 4 回合）"
                  series={series}
                  hint="轉盤位置的背隙（角秒）；滑過位置看數值"
                  testid="pl-chart"
                />
              </div>
            )}
          </>
        ) : (
          <Empty description="還沒有回合" image={Empty.PRESENTED_IMAGE_SIMPLE} />
        )}
      </Card>

      {r.can_edit && (
        <Card size="small" title={edit ? `修改第 ${edit.seq} 回合` : `第 ${r.rounds_detail.length + 1} 回合`} style={{ marginTop: 12 }}
          extra={edit && <Button size="small" onClick={() => setEdit(null)}>改為新增回合</Button>}>
          <RoundForm key={edit ? `e${edit.seq}` : `n${r.rounds_detail.length}`} rec={r} round={edit} tablet={tablet} onSaved={(x) => (got(x), setEdit(null))} />
        </Card>
      )}

      <Modal
        title={dlg === "accept" ? (needDev ? "特採接受" : "接受預壓調整") : dlg === "reopen" ? "重新開啟" : "作廢紀錄"}
        open={dlg !== null}
        onCancel={() => setDlg(null)}
        onOk={submit}
        okButtonProps={{ loading: busy, disabled: dlg !== "accept" || needDev ? !text.trim() : false, "data-testid": "pl-dlg-ok" } as never}
        destroyOnHidden
      >
        {dlg === "accept" && !needDev && (
          <Typography.Paragraph>
            以第 {last?.seq} 回合為最終結果（偏心套 {last?.ecc_angle ?? "—"}°）。
            {r.assembly && " 組裝紀錄的「預壓調整」檢查項會自動填入。"}
          </Typography.Paragraph>
        )}
        {dlg === "accept" && needDev && (
          <Alert type="warning" showIcon style={{ marginBottom: 8 }} message={`最後一回合不合格，要寫特採說明，並由品保核准人接受${r.can_approve ? "" : "（你沒有核准權限）"}`} />
        )}
        {(dlg !== "accept" || needDev) && (
          <Input.TextArea
            rows={3}
            value={text}
            onChange={(e) => setText(e.target.value)}
            placeholder={dlg === "accept" ? "特採說明" : dlg === "reopen" ? "重新開啟的原因" : "作廢原因"}
            data-testid="pl-dlg-text"
          />
        )}
      </Modal>
    </div>
  );
}
