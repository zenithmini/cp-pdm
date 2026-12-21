"use client";

import { ArrowDownOutlined, ArrowUpOutlined, DeleteOutlined, PlusOutlined, UploadOutlined } from "@ant-design/icons";
import {
  Alert,
  App,
  Button,
  Card,
  Checkbox,
  Descriptions,
  Empty,
  Image,
  Input,
  InputNumber,
  Popconfirm,
  Segmented,
  Select,
  Space,
  Spin,
  Table,
  Tag,
  Typography,
  Upload,
} from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import {
  api,
  apiForm,
  WI_CHECK_KINDS,
  WI_KINDS,
  type WiKind,
  type DocumentWorkInstruction,
  type WiCheck,
  type WiCheckKind,
  type WiStep,
  type WorkInstruction,
  type SpcDocLink,
} from "@/lib/api";
import { SpcLinkTag } from "@/components/Spc";
import { SpecialTag } from "@/components/ControlPlan";
import { canEdit, useCurrentUser } from "@/lib/session";

const STATUS_COLOR: Record<string, string> = { draft: "default", released: "green", obsolete: "red" };

/** 一個步驟的唯讀顯示（文件頁預覽、組裝紀錄詳情共用）。 */
export function WiStepView({ step, extra, spc }: {
  step: WiStep;
  extra?: React.ReactNode;
  /** P80：發行版的量測項顯示 SPC 連結 */
  spc?: { links: SpcDocLink[]; documentId: number; canCreate: boolean };
}) {
  return (
    <Card size="small" title={`步驟 ${step.seq}　${step.title}`} data-testid="wi-step-view" style={{ marginBottom: 12 }}>
      <div style={{ display: "flex", gap: 16, flexWrap: "wrap" }}>
        {step.image_url && <Image src={step.image_url} width={220} alt={step.title} style={{ borderRadius: 4 }} />}
        <div style={{ flex: 1, minWidth: 260 }}>
          {step.caution && <Alert type="error" showIcon message={step.caution} style={{ marginBottom: 8 }} />}
          {step.body && <Typography.Paragraph style={{ whiteSpace: "pre-wrap" }}>{step.body}</Typography.Paragraph>}
          {(step.tools || step.parts) && (
            <Descriptions size="small" column={1}>
              {step.tools && <Descriptions.Item label="工具／治具">{step.tools}</Descriptions.Item>}
              {step.parts && <Descriptions.Item label="零件">{step.parts}</Descriptions.Item>}
            </Descriptions>
          )}
          {step.checks.length > 0 && !extra && (
            <Table<WiCheck>
              rowKey="key"
              size="small"
              pagination={false}
              dataSource={step.checks}
              columns={[
                {
                  title: "檢查項",
                  render: (_, c) => (
                    <>
                      <SpecialTag mark={c.special} />
                      {c.label}
                    </>
                  ),
                },
                { title: "種類", width: 70, render: (_, c) => WI_CHECK_KINDS[c.kind] },
                { title: "規格", render: (_, c) => c.spec || "—" },
                {
                  title: "",
                  width: spc ? 200 : 120,
                  render: (_, c) => (
                    <Space size={4} wrap>
                      {c.required && <Tag>必填</Tag>}
                      {c.photo && <Tag color="blue">拍照</Tag>}
                      {spc && (c.kind === "torque" || c.kind === "measure") && (
                        <>
                          <SpcLinkTag links={spc.links} source="assembly" documentId={spc.documentId} matchKey={`${step.seq}:${c.key}`} canCreate={spc.canCreate} />
                          {spc.links
                            .filter((l) => l.source === "calibration" && l.match_key === `${step.seq}:${c.key}`)
                            .map((l) => (
                              <Link key={l.id} href={`/spc/${l.id}`}>
                                <Tag color="geekblue">SPC 校正</Tag>
                              </Link>
                            ))}
                        </>
                      )}
                    </Space>
                  ),
                },
              ]}
            />
          )}
          {extra}
        </div>
      </div>
    </Card>
  );
}

function newCheck(n: number): WiCheck {
  return { key: `c${Date.now().toString(36)}${n}`, label: "", kind: "torque", nominal: null, upper: null, lower: null, unit: "", required: true, photo: false };
}

function newStep(seq: number): WiStep {
  return { seq, title: "", body: "", caution: "", tools: "", parts: "", image_key: "", image_url: null, image_w: 0, image_h: 0, checks: [] };
}

function StepEditor({
  wiId,
  step,
  index,
  total,
  onChange,
  onMove,
  onRemove,
}: {
  wiId: number;
  step: WiStep;
  index: number;
  total: number;
  onChange: (s: WiStep) => void;
  onMove: (d: -1 | 1) => void;
  onRemove: () => void;
}) {
  const { message } = App.useApp();
  const set = (patch: Partial<WiStep>) => onChange({ ...step, ...patch });
  const setCheck = (i: number, patch: Partial<WiCheck>) => set({ checks: step.checks.map((c, j) => (j === i ? { ...c, ...patch } : c)) });
  const numeric = (k: WiCheckKind) => k === "torque" || k === "measure";
  return (
    <Card
      size="small"
      data-testid="wi-step-editor"
      style={{ marginBottom: 12 }}
      title={`步驟 ${index + 1}`}
      extra={
        <Space>
          <Button size="small" icon={<ArrowUpOutlined />} disabled={index === 0} onClick={() => onMove(-1)} aria-label="上移" />
          <Button size="small" icon={<ArrowDownOutlined />} disabled={index === total - 1} onClick={() => onMove(1)} aria-label="下移" />
          <Popconfirm title="刪除這個步驟？" onConfirm={onRemove}>
            <Button size="small" danger icon={<DeleteOutlined />} aria-label="刪除步驟" />
          </Popconfirm>
        </Space>
      }
    >
      <div style={{ display: "flex", gap: 16, flexWrap: "wrap" }}>
        <Space direction="vertical" style={{ flex: 1, minWidth: 320 }}>
          <Input placeholder="步驟標題（例：安裝交叉滾子軸承）" value={step.title} onChange={(e) => set({ title: e.target.value })} data-testid="wi-step-title" />
          <Input.TextArea placeholder="作業說明" autoSize={{ minRows: 2 }} value={step.body} onChange={(e) => set({ body: e.target.value })} />
          <Input placeholder="注意事項（現場以紅底顯示）" value={step.caution} onChange={(e) => set({ caution: e.target.value })} />
          <Space.Compact style={{ width: "100%" }}>
            <Input placeholder="工具／治具" value={step.tools} onChange={(e) => set({ tools: e.target.value })} />
            <Input placeholder="零件（料號或 BOM 項次）" value={step.parts} onChange={(e) => set({ parts: e.target.value })} />
          </Space.Compact>
        </Space>
        <Space direction="vertical" align="center" style={{ width: 200 }}>
          {step.image_url ? <Image src={step.image_url} width={180} alt="" /> : <Typography.Text type="secondary">尚無圖片</Typography.Text>}
          <Space>
            <Upload
              accept="image/*"
              showUploadList={false}
              customRequest={async ({ file, onSuccess, onError }) => {
                const fd = new FormData();
                fd.append("file", file as Blob);
                try {
                  const r = await apiForm<Pick<WiStep, "image_key" | "image_url" | "image_w" | "image_h">>(`/api/assembly/instructions/${wiId}/image`, fd);
                  set(r);
                  onSuccess?.(r);
                } catch (e) {
                  message.error((e as Error).message);
                  onError?.(e as Error);
                }
              }}
            >
              <Button size="small" icon={<UploadOutlined />}>
                上傳圖片
              </Button>
            </Upload>
            {step.image_key && (
              <Button size="small" onClick={() => set({ image_key: "", image_url: null, image_w: 0, image_h: 0 })}>
                移除
              </Button>
            )}
          </Space>
        </Space>
      </div>
      <Table<WiCheck>
        style={{ marginTop: 12 }}
        rowKey="key"
        size="small"
        pagination={false}
        dataSource={step.checks}
        locale={{ emptyText: "沒有檢查項" }}
        columns={[
          {
            title: "種類",
            width: 100,
            render: (_, c, i) => (
              <Select<WiCheckKind>
                size="small"
                style={{ width: 90 }}
                value={c.kind}
                onChange={(k) => setCheck(i, { kind: k, unit: k === "torque" ? "N·m" : k === "measure" ? "mm" : "" })}
                options={Object.entries(WI_CHECK_KINDS).map(([value, label]) => ({ value, label }))}
              />
            ),
          },
          {
            title: "檢查項名稱",
            render: (_, c, i) => <Input size="small" value={c.label} placeholder="例：軸承壓板螺栓 M8" onChange={(e) => setCheck(i, { label: e.target.value })} data-testid="wi-check-label" />,
          },
          ...(["nominal", "upper", "lower"] as const).map((f) => ({
            title: { nominal: "規定值", upper: "上公差", lower: "下公差" }[f],
            width: 100,
            render: (_: unknown, c: WiCheck, i: number) =>
              numeric(c.kind) ? (
                <InputNumber size="small" style={{ width: 90 }} value={c[f]} onChange={(v) => setCheck(i, { [f]: v ?? null })} data-testid={`wi-check-${f}`} />
              ) : null,
          })),
          {
            title: "單位",
            width: 80,
            render: (_, c, i) => (numeric(c.kind) ? <Input size="small" value={c.unit} onChange={(e) => setCheck(i, { unit: e.target.value })} /> : null),
          },
          { title: "必填", width: 56, render: (_, c, i) => <Checkbox checked={c.required} onChange={(e) => setCheck(i, { required: e.target.checked })} /> },
          {
            title: "拍照",
            width: 56,
            render: (_, c, i) => <Checkbox checked={c.photo} onChange={(e) => setCheck(i, { photo: e.target.checked })} data-testid="wi-check-photo" />,
          },
          {
            title: "",
            width: 40,
            render: (_, _c, i) => (
              <Button size="small" type="text" danger icon={<DeleteOutlined />} onClick={() => set({ checks: step.checks.filter((_, j) => j !== i) })} aria-label="刪除檢查項" />
            ),
          },
        ]}
      />
      <Button size="small" type="dashed" icon={<PlusOutlined />} style={{ marginTop: 8 }} onClick={() => set({ checks: [...step.checks, newCheck(step.checks.length)] })}>
        加檢查項
      </Button>
      <Typography.Text type="secondary" style={{ marginLeft: 12, fontSize: 12 }}>
        上下公差是相對規定值的差（例：背隙 0.01、上 0.005、下 −0.005）；只要求最低扭力時下公差填 0、上公差留空。
      </Typography.Text>
    </Card>
  );
}

function Editor({ wi, onSaved }: { wi: WorkInstruction; onSaved: () => void }) {
  const { message, modal } = App.useApp();
  const [title, setTitle] = useState(wi.title);
  const [note, setNote] = useState(wi.note);
  const [steps, setSteps] = useState<WiStep[]>(wi.steps);
  const [problems, setProblems] = useState<string[]>(wi.problems);
  const [busy, setBusy] = useState(false);
  const [dirty, setDirty] = useState(false);

  const change = (s: WiStep[]) => {
    setSteps(s);
    setDirty(true);
  };
  const save = async (quiet = false) => {
    setBusy(true);
    try {
      const r = await api<WorkInstruction>(`/api/assembly/instructions/${wi.id}`, { method: "PUT", json: { title, note, steps } });
      setSteps(r.steps);
      setProblems(r.problems);
      setDirty(false);
      if (!quiet) message.success("已儲存草稿");
      return r;
    } catch (e) {
      message.error((e as Error).message);
      return null;
    } finally {
      setBusy(false);
    }
  };
  const release = async () => {
    const r = await save(true);
    if (!r) return;
    if (r.problems.length) {
      message.error("還不能發行：" + r.problems.slice(0, 3).join("；"));
      return;
    }
    modal.confirm({
      title: "發行作業指導書？",
      content: "發行後現場就會照這份指導書填寫組裝紀錄；之後要修改請開新版。",
      okText: "發行",
      onOk: async () => {
        try {
          await api(`/api/assembly/instructions/${wi.id}/release`, { method: "POST" });
          message.success("已發行");
          onSaved();
        } catch (e) {
          message.error((e as Error).message);
        }
      },
    });
  };
  return (
    <div data-testid="wi-editor">
      <Space style={{ marginBottom: 12 }} wrap>
        <Input addonBefore="名稱" style={{ width: 420 }} value={title} onChange={(e) => (setTitle(e.target.value), setDirty(true))} />
        <Button type="primary" loading={busy} onClick={() => save()} data-testid="wi-save">
          儲存草稿
        </Button>
        <Button loading={busy} onClick={release} data-testid="wi-release">
          發行
        </Button>
        <Popconfirm
          title="刪除這份草稿？"
          onConfirm={async () => {
            await api(`/api/assembly/instructions/${wi.id}/obsolete`, { method: "POST" });
            onSaved();
          }}
        >
          <Button danger>刪除草稿</Button>
        </Popconfirm>
        {dirty && <Typography.Text type="warning">尚未儲存</Typography.Text>}
      </Space>
      {problems.length > 0 && !dirty && (
        <Alert type="warning" showIcon style={{ marginBottom: 12 }} message="發行前要處理" description={problems.join("；")} />
      )}
      {steps.map((s, i) => (
        <StepEditor
          key={`${i}-${s.seq}`}
          wiId={wi.id}
          step={s}
          index={i}
          total={steps.length}
          onChange={(n) => change(steps.map((x, j) => (j === i ? n : x)))}
          onMove={(d) => {
            const a = [...steps];
            [a[i], a[i + d]] = [a[i + d], a[i]];
            change(a);
          }}
          onRemove={() => change(steps.filter((_, j) => j !== i))}
        />
      ))}
      <Button type="dashed" block icon={<PlusOutlined />} onClick={() => change([...steps, newStep(steps.length + 1)])} data-testid="wi-add-step">
        加步驟
      </Button>
      <Input.TextArea style={{ marginTop: 12 }} placeholder="備註（工程內部）" autoSize value={note} onChange={(e) => (setNote(e.target.value), setDirty(true))} />
    </div>
  );
}

/** 文件頁「作業指導書」分頁。 */
export default function WorkInstructionTab({ docId, editable }: { docId: number; editable: boolean }) {
  const { message } = App.useApp();
  const params = useSearchParams();
  const [kind, setKind] = useState<WiKind>(params.get("kind") === "final_test" ? "final_test" : "assembly");
  const [data, setData] = useState<DocumentWorkInstruction | null>(null);
  const [loading, setLoading] = useState(true);
  const load = useCallback(() => {
    setLoading(true);
    api<DocumentWorkInstruction>(`/api/documents/${docId}/work-instruction?kind=${kind}`)
      .then(setData)
      .catch((e) => message.error(e.message))
      .finally(() => setLoading(false));
  }, [docId, kind, message]);
  useEffect(load, [load]);
  const user = useCurrentUser();
  const [spcLinks, setSpcLinks] = useState<SpcDocLink[] | null>(null);
  useEffect(() => {
    api<SpcDocLink[]>(`/api/spc/by-document/${docId}`).then(setSpcLinks).catch(() => setSpcLinks(null));
  }, [docId]);

  if (!data) return <Spin spinning={loading} />;
  const { released, draft } = data;
  const create = async () => {
    try {
      await api("/api/assembly/instructions", { method: "POST", json: { document_id: docId, kind } });
      load();
    } catch (e) {
      message.error((e as Error).message);
    }
  };
  const revise = async () => {
    try {
      await api(`/api/assembly/instructions/${released!.id}/revise`, { method: "POST" });
      load();
    } catch (e) {
      message.error((e as Error).message);
    }
  };
  return (
    <Spin spinning={loading}>
      <Space direction="vertical" style={{ width: "100%" }} data-testid="wi-tab">
        <Space wrap>
          <Segmented
            value={kind}
            onChange={(v) => setKind(v as WiKind)}
            options={(Object.keys(WI_KINDS) as WiKind[]).map((k) => ({
              value: k,
              label: `${WI_KINDS[k]}${data.kinds?.[k] ? `（${data.kinds[k]}）` : ""}`,
            }))}
            data-testid="wi-kind"
          />
          <Typography.Text type="secondary">
            {kind === "final_test"
              ? "出廠檢驗通常建在機種（頂層組立）上：定位精度、重複精度、試運轉溫升等，結果會放進出貨文件包的出廠檢驗報告。"
              : "組裝作業指導書：現場依步驟作業並記錄扭力、量測值與照片。"}
          </Typography.Text>
        </Space>
        {!released && !draft && (
          <Empty description={`這份文件還沒有${WI_KINDS[kind]}指導書`}>
            {editable && (
              <Button type="primary" onClick={create} data-testid="wi-create">
                建立{WI_KINDS[kind]}指導書
              </Button>
            )}
          </Empty>
        )}
        {released && (
          <Card
            size="small"
            title={
              <Space>
                <span>
                  {released.number} 第 {released.rev} 版　{released.title}
                </span>
                <Tag color="green">發行中</Tag>
              </Space>
            }
            extra={
              <Space>
                <Typography.Text type="secondary">
                  {released.released_by} {released.released_at ? dayjs(released.released_at).format("YYYY-MM-DD") : ""} 發行・依 {released.based_on_revision} 版撰寫・已有{" "}
                  {data.record_count} 筆{WI_KINDS[kind]}紀錄
                </Typography.Text>
                {editable && !draft && (
                  <Button size="small" onClick={revise} data-testid="wi-revise">
                    開新版
                  </Button>
                )}
              </Space>
            }
          >
            {released.stale && (
              <Alert
                type="warning"
                showIcon
                style={{ marginBottom: 12 }}
                message={`文件已改版（目前 ${data.document.released_revision} 版），指導書是依 ${released.based_on_revision} 版撰寫，請確認內容；需要修改請開新版。`}
                data-testid="wi-stale"
              />
            )}
            {released.steps.map((s) => (
              <WiStepView key={s.seq} step={s} spc={spcLinks ? { links: spcLinks, documentId: docId, canCreate: canEdit(user) } : undefined} />
            ))}
          </Card>
        )}
        {draft && (
          <Card size="small" title={`草稿：${draft.number} 第 ${draft.rev} 版`}>
            {editable ? (
              <Editor key={draft.id} wi={draft} onSaved={load} />
            ) : (
              draft.steps.map((s) => <WiStepView key={s.seq} step={s} />)
            )}
          </Card>
        )}
        {data.history.length > 1 && (
          <Table
            rowKey="id"
            size="small"
            pagination={false}
            dataSource={data.history}
            columns={[
              { title: "版", dataIndex: "rev", width: 50 },
              { title: "名稱", dataIndex: "title" },
              { title: "狀態", width: 90, render: (_, w) => <Tag color={STATUS_COLOR[w.status]}>{w.status_label}</Tag> },
              { title: "步驟", dataIndex: "step_count", width: 60 },
              { title: "發行", width: 160, render: (_, w) => (w.released_at ? `${w.released_by} ${dayjs(w.released_at).format("YYYY-MM-DD")}` : "—") },
            ]}
          />
        )}
      </Space>
    </Spin>
  );
}
