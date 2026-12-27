"use client";

import { ArrowLeftOutlined, DeleteOutlined, DownloadOutlined, EditOutlined, LockOutlined, TranslationOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Descriptions, Empty, Input, Modal, Popconfirm, Space, Table, Tag, Typography } from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import QualityIssueCard from "@/components/QualityIssueCard";
import MachineFormModal from "@/components/MachineFormModal";
import MachineSpares from "@/components/MachineSpares";
import MachineAssembly from "@/components/MachineAssembly";
import MachineShipPackage from "@/components/MachineShipPackage";
import MachinePrecision from "@/components/MachinePrecision";
import MachinePreload from "@/components/MachinePreload";
import MachineClamp from "@/components/MachineClamp";
import MachineLube from "@/components/MachineLube";
import MachineService from "@/components/MachineService";
import MachineParams from "@/components/MachineParams";
import OptionPicker from "@/components/OptionPicker";
import RetrofitActions from "@/components/RetrofitActions";
import { can, Can, canEdit, useCurrentUser } from "@/lib/session";
import {
  api,
  MACHINE_CATEGORY_COLOR,
  DOC_LANGS,
  MACHINE_STATUS_COLOR,
  type MachineDetail,
  type MachineEcnRow,
  type MachineLine,
  type ModelOptions,
} from "@/lib/api";

const dt = (v: string | null) => (v ? dayjs(v).format("YYYY-MM-DD HH:mm") : "—");

export default function MachinePage() {
  const user = useCurrentUser();
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const { message } = App.useApp();
  const [m, setM] = useState<MachineDetail | null>(null);
  const [editing, setEditing] = useState(false);
  const [refreeze, setRefreeze] = useState(false);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [optEdit, setOptEdit] = useState<number[] | null>(null);
  const [optReason, setOptReason] = useState("");
  const [hasOptions, setHasOptions] = useState(false);

  const load = useCallback(async () => {
    try {
      setM(await api<MachineDetail>(`/api/machines/${id}`));
    } catch (e) {
      message.error((e as Error).message);
    }
  }, [id, message]);

  useEffect(() => {
    load();
  }, [load]);

  async function freeze(r = "") {
    setBusy(true);
    try {
      setM(await api<MachineDetail>(`/api/machines/${id}/freeze`, { method: "POST", json: { reason: r } }));
      message.success("已凍結組態");
      setRefreeze(false);
      setReason("");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const modelId = m?.model.id;
  useEffect(() => {
    if (!modelId) return;
    api<ModelOptions>(`/api/documents/${modelId}/options`)
      .then((d) => setHasOptions(d.groups.length > 0))
      .catch(() => setHasOptions(false));
  }, [modelId]);

  async function saveOptions() {
    if (!optEdit) return;
    setBusy(true);
    try {
      setM(await api<MachineDetail>(`/api/machines/${id}/options`, { method: "PUT", json: { options: optEdit, reason: optReason.trim() } }));
      message.success(m?.config_frozen_at ? "已修改配置並重新凍結組態" : "已修改配置");
      setOptEdit(null);
      setOptReason("");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function remove() {
    try {
      await api(`/api/machines/${id}`, { method: "DELETE" });
      message.success("已刪除");
      router.push("/machines");
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  if (!m) return <Card loading />;
  const pending = m.ecns.filter((x) => x.retrofit?.status === "pending").length;
  return (
    <Space direction="vertical" size="middle" style={{ width: "100%" }}>
      <Link href="/machines">
        <ArrowLeftOutlined /> 回出貨機台
      </Link>
      <Card
        title={
          <Space>
            <span data-testid="machine-title">機台 {m.serial}</span>
            <Tag color={MACHINE_STATUS_COLOR[m.status]}>{m.status_label}</Tag>
            {m.doc_lang && m.doc_lang !== "zh-TW" && (
              <Tag icon={<TranslationOutlined />} color="geekblue" data-testid="machine-lang">
                出貨文件 {DOC_LANGS[m.doc_lang]}
                {m.doc_bilingual ? "＋中文" : ""}
              </Tag>
            )}
            {m.config_frozen_at ? (
              <Tag icon={<LockOutlined />} color="purple">
                組態已凍結
              </Tag>
            ) : (
              <Tag>組態未凍結</Tag>
            )}
          </Space>
        }
        extra={
          <Space>
            <Button icon={<DownloadOutlined />} href={`/api/machines/${m.id}/export.xlsx`}>
              匯出履歷
            </Button>
            {m.can_edit && (
              <Button icon={<EditOutlined />} onClick={() => setEditing(true)} data-testid="machine-edit">
                修改
              </Button>
            )}
            {m.can_edit && !m.config_frozen_at && (
              <Popconfirm title="用目前各圖面的發行版凍結這台機台的組態？" onConfirm={() => freeze()}>
                <Button loading={busy} data-testid="machine-freeze">
                  凍結組態
                </Button>
              </Popconfirm>
            )}
            {m.can_refreeze && m.config_frozen_at && (
              <Button onClick={() => setRefreeze(true)} data-testid="machine-refreeze">
                重新凍結
              </Button>
            )}
            {m.can_edit && (
              <Popconfirm title={`刪除機台 ${m.serial}？組態與改裝紀錄會一起刪除`} onConfirm={remove}>
                <Button danger icon={<DeleteOutlined />} />
              </Popconfirm>
            )}
          </Space>
        }
      >
        <Descriptions size="small" column={3}>
          <Descriptions.Item label="機種">
            <Link href={`/documents/${m.model.id}`}>{m.model.doc_number}</Link>&nbsp;{m.model.title}
            {m.config_revision && `（${m.config_revision} 版）`}
          </Descriptions.Item>
          <Descriptions.Item label="客戶">{m.customer || "—"}</Descriptions.Item>
          <Descriptions.Item label="訂單">
            {m.order_id && can(user, "sales") ? <Link href={`/orders?id=${m.order_id}`}>{m.order_no}</Link> : m.order_no || "—"}
          </Descriptions.Item>
          <Descriptions.Item label="安裝地點">{m.site || "—"}</Descriptions.Item>
          <Descriptions.Item label="組裝完成">{m.built_on ?? "—"}</Descriptions.Item>
          <Descriptions.Item label="出貨">{m.shipped_on ?? "—"}</Descriptions.Item>
          <Descriptions.Item label="組態凍結">
            {m.config_frozen_at ? `${dt(m.config_frozen_at)}（依 ${dt(m.config_as_of)} 的發行版）` : "—"}
          </Descriptions.Item>
          <Descriptions.Item label="建立">{m.created_by ?? "—"}</Descriptions.Item>
          <Descriptions.Item label="備註">{m.note || "—"}</Descriptions.Item>
          {(m.options_snapshot.length > 0 || hasOptions) && (
            <Descriptions.Item label="選配" span={3}>
              <Space size={4} wrap data-testid="machine-options">
                {m.options_snapshot.map((x) => (
                  <Tag key={x.value_id} color="geekblue">
                    {x.group_name}：{x.name}
                  </Tag>
                ))}
                {!m.options_snapshot.length && <Typography.Text type="secondary">沒有選配</Typography.Text>}
                {m.can_edit && (!m.config_frozen_at || m.can_refreeze) && (
                  <Button size="small" type="link" onClick={() => setOptEdit(m.options)} data-testid="machine-options-edit">
                    修改配置
                  </Button>
                )}
              </Space>
            </Descriptions.Item>
          )}
        </Descriptions>

        {(m.mismatch > 0 || pending > 0) && (
          <Alert
            style={{ marginTop: 12 }}
            type={m.mismatch ? "error" : "warning"}
            showIcon
            message={[m.mismatch ? `有 ${m.mismatch} 項不符 ECN 生效點（應該用新版卻是舊版）` : "", pending ? `${pending} 項待改裝` : ""]
              .filter(Boolean)
              .join("；")}
          />
        )}
      </Card>

      <Card title={`實際組態（${m.line_count} 項）`} data-testid="machine-config">
        {m.config_frozen_at ? (
          <Table<MachineLine>
            rowKey="id"
            size="small"
            pagination={false}
            dataSource={m.lines}
            columns={[
              {
                title: "圖號／料號",
                render: (_, ln) => (
                  <span style={{ paddingLeft: ln.level * 18 }}>
                    {ln.document_id ? (
                      <Link href={`/documents/${ln.document_id}`}>{ln.number}</Link>
                    ) : ln.part_id ? (
                      <Link href={`/parts/${ln.part_id}`}>{ln.number}</Link>
                    ) : (
                      ln.number
                    )}
                  </span>
                ),
              },
              { title: "名稱", dataIndex: "name" },
              { title: "項次", dataIndex: "path", width: 80 },
              { title: "總數", width: 90, align: "right", render: (_, ln) => `${ln.total_quantity} ${ln.unit}` },
              {
                title: "版次",
                width: 300,
                render: (_, ln) =>
                  ln.revision == null ? (
                    "—"
                  ) : (
                    <Space size={4} wrap data-testid={`machine-line-${ln.number.slice(0, 10)}`}>
                      <span>{ln.revision}</span>
                      {ln.replaced_by_ecn && (
                        <Tag color="green">
                          {ln.original_revision} → {ln.revision}，<Link href={`/changes/ecn/${ln.replaced_by_ecn.id}`}>{ln.replaced_by_ecn.number}</Link> 改裝
                        </Tag>
                      )}
                      {ln.lag > 0 && (
                        <Typography.Text type="warning">
                          目前 {ln.current_revision}、落後 {ln.lag} 版
                          {ln.lag_ecns.length > 0 && (
                            <>
                              （
                              {ln.lag_ecns.map((e, i) => (
                                <span key={e.id}>
                                  {i > 0 && "、"}
                                  <Link href={`/changes/ecn/${e.id}`}>{e.number}</Link>
                                </span>
                              ))}
                              ）
                            </>
                          )}
                        </Typography.Text>
                      )}
                    </Space>
                  ),
              },
            ]}
          />
        ) : (
          <Empty description="出貨時自動凍結；組裝中的機台也可以手動凍結" />
        )}
      </Card>

      <MachineAssembly serial={m.serial} key={`asm-${m.status}`} />

      <MachinePreload machineId={m.id} modelId={m.model.id} />
      <MachineClamp machineId={m.id} modelId={m.model.id} />
      <MachineLube machineId={m.id} modelId={m.model.id} />

      <MachinePrecision machineId={m.id} modelId={m.model.id} />

      <MachineShipPackage serial={m.serial} key={`ship-${m.status}-${m.config_frozen_at ?? ""}-${m.doc_lang}-${m.doc_bilingual}`} />

      <MachineService serial={m.serial} key={`svc-${m.status}-${m.shipped_on ?? ""}`} />

      <MachineParams machineId={m.id} />

      <QualityIssueCard machineId={m.id} />

      <MachineSpares machineId={m.id} frozen={!!m.config_frozen_at} modelId={m.model.id} canEdit={canEdit(user, "service")} key={m.config_frozen_at ?? ""} />

      <Can module="change">
        <Card title={`ECN 與改裝（${m.ecns.length}）`} data-testid="machine-ecns">
          <Table<MachineEcnRow>
            rowKey={(x) => x.item_id}
            size="small"
            pagination={false}
            dataSource={m.ecns}
            locale={{ emptyText: "沒有影響這台機台的 ECN" }}
            columns={[
              {
                title: "ECN",
                render: (_, x) => (
                  <>
                    <Link href={`/changes/ecn/${x.ecn.id}`}>{x.ecn.number}</Link> {x.ecn.title}
                  </>
                ),
              },
              { title: "文件", width: 170, render: (_, x) => <Link href={`/documents/${x.document.id}`}>{x.document.full_number}</Link> },
              { title: "機台版次 → 新版", width: 120, render: (_, x) => `${x.revision ?? "—"} → ${x.to_revision ?? "—"}` },
              { title: "生效", dataIndex: "effectivity_text", width: 170 },
              {
                title: "判定",
                width: 100,
                render: (_, x) => <Tag color={MACHINE_CATEGORY_COLOR[x.category]}>{x.category_label}</Tag>,
              },
              {
                title: "改裝",
                width: 260,
                render: (_, x) => (
                  <RetrofitActions retrofit={x.retrofit} editable={m.can_edit} testId={`retrofit-${x.document.full_number}`} onDone={load} />
                ),
              },
            ]}
          />
        </Card>
      </Can>

      <Can module="service">
        <Card title={`現場回報（${m.field_reports.length}）`} data-testid="machine-reports">
          <Table
            rowKey="id"
            size="small"
            pagination={false}
            dataSource={m.field_reports}
            locale={{ emptyText: "沒有這台機台的現場回報" }}
            columns={[
              { title: "單號", dataIndex: "number", width: 110, render: (v: string, r) => <Link href={`/field-reports/${r.id}`}>{v}</Link> },
              { title: "日期", dataIndex: "created_at", width: 110, render: (v: string | null) => (v ? dayjs(v).format("YYYY-MM-DD") : "") },
              { title: "文件", width: 140, render: (_, r) => r.document.doc_number },
              { title: "說明", dataIndex: "description", ellipsis: true },
            ]}
          />
        </Card>
      </Can>

      <MachineFormModal
        open={editing}
        machine={m}
        onClose={() => setEditing(false)}
        onSaved={(x) => {
          setEditing(false);
          setM(x);
        }}
      />
      <Modal
        title={`修改 ${m.serial} 的配置`}
        open={optEdit !== null}
        width={640}
        onCancel={() => setOptEdit(null)}
        onOk={saveOptions}
        okButtonProps={{ disabled: !!m.config_frozen_at && !optReason.trim(), loading: busy, "data-testid": "options-ok" } as never}
        destroyOnClose
      >
        <OptionPicker modelId={m.model.id} value={optEdit ?? []} onChange={setOptEdit} />
        {m.config_frozen_at && (
          <>
            <Typography.Paragraph type="secondary" style={{ marginTop: 12 }}>
              組態已凍結：儲存後依出貨日當時的發行版重新凍結，已記錄的改裝版次會被覆蓋。請寫原因，會留在稽核紀錄。
            </Typography.Paragraph>
            <Input.TextArea rows={2} value={optReason} onChange={(e) => setOptReason(e.target.value)} data-testid="options-reason" />
          </>
        )}
      </Modal>
      <Modal
        title={`重新凍結 ${m.serial} 的組態`}
        open={refreeze}
        onCancel={() => setRefreeze(false)}
        onOk={() => freeze(reason.trim())}
        okButtonProps={{ disabled: !reason.trim(), loading: busy, "data-testid": "refreeze-ok" } as never}
      >
        <Typography.Paragraph type="secondary">
          會依出貨日當時的發行版重新產生組態，已記錄的改裝版次會被覆蓋。請寫原因，會留在稽核紀錄。
        </Typography.Paragraph>
        <Input.TextArea rows={3} value={reason} onChange={(e) => setReason(e.target.value)} data-testid="refreeze-reason" />
      </Modal>
    </Space>
  );
}
