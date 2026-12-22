"use client";

import { ImportOutlined } from "@ant-design/icons";
import { Alert, App, Col, Divider, Form, Input, InputNumber, Modal, Row, Select, Space, Typography } from "antd";
import { useEffect, useMemo, useRef, useState } from "react";
import DocPicker from "@/components/DocPicker";
import { api, type CamCaseDetail, type CamFromRuns, type CamMeta, type DocRef, type MechRunRow, type Project } from "@/lib/api";

export const CAM_RUN_TOOLS = ["cam_lead", "cam_index", "roller_cam", "axis_motor", "index_budget", "iso230"];

const GROUPS: { title: string; keys: string[] }[] = [
  { title: "幾何", keys: ["z", "starts", "stops", "turret_r", "center", "roller_d", "roller_w", "wrap", "theta_h", "curve"] },
  { title: "受力與運轉", keys: ["pressure_max", "preload", "preload_note", "ratio", "max_rpm", "t_rated", "t_max"] },
  { title: "材料", keys: ["cam_material", "cam_hardness"] },
  { title: "精度", keys: ["acc_design", "acc_measured", "repeat_measured", "backlash"] },
];
export { GROUPS as CAM_GROUPS };

type Values = Record<string, any>; // eslint-disable-line @typescript-eslint/no-explicit-any

/** 新增／編輯凸輪案例（P87）；可從機構計算紀錄帶入參數 */
export default function CamCaseModal({
  open,
  meta,
  editing,
  copyFrom,
  initialRuns,
  onClose,
  onSaved,
}: {
  open: boolean;
  meta: CamMeta | null;
  editing?: CamCaseDetail | null;
  copyFrom?: CamCaseDetail | null;
  initialRuns?: number[];
  onClose: () => void;
  onSaved: (c: CamCaseDetail) => void;
}) {
  const { message } = App.useApp();
  const [form] = Form.useForm<Values>();
  const [runs, setRuns] = useState<MechRunRow[]>([]);
  const [projects, setProjects] = useState<Project[]>([]);
  const [models, setModels] = useState<DocRef[]>([]);
  const [docs, setDocs] = useState<DocRef[]>([]);
  const [sources, setSources] = useState<CamFromRuns | null>(null);
  const [busy, setBusy] = useState(false);
  const camType = Form.useWatch("cam_type", form);
  const prevRuns = useRef<number[]>([]);

  async function pull(ids: number[]) {
    if (!ids.length) return;
    try {
      const r = await api<CamFromRuns>("/api/cam-cases/from-runs", { method: "POST", json: { run_ids: ids } });
      form.setFieldsValue(r.values);
      setSources(r);
    } catch (e) {
      message.error((e as Error).message);
    }
  }

  useEffect(() => {
    if (!open) return;
    api<{ items: MechRunRow[] }>("/api/mech-calc/runs")
      .then((r) => setRuns(r.items.filter((x) => CAM_RUN_TOOLS.includes(x.tool))))
      .catch(() => {});
    api<Project[]>("/api/projects").then(setProjects).catch(() => {});
    form.resetFields();
    setSources(null);
    prevRuns.current = editing ? editing.links.filter((l) => l.kind === "calc").map((l) => l.ref_id) : (initialRuns ?? []);
    const src = editing ?? copyFrom;
    const toRef = (l: { ref_id: number; number: string; title: string }) => ({ id: l.ref_id, doc_number: l.number, title: l.title }) as DocRef;
    if (src) {
      form.setFieldsValue({
        ...src,
        title: copyFrom ? `${src.title}（複製）` : src.title,
        project_id: src.project?.id ?? null,
        model_document_id: src.model?.id ? [src.model.id] : [],
        roller_part_id: src.roller_part?.id ?? null,
        run_ids: editing ? src.links.filter((l) => l.kind === "calc").map((l) => l.ref_id) : [],
        doc_ids: src.links.filter((l) => l.kind === "document").map((l) => l.ref_id),
      });
      setModels(src.model ? [{ id: src.model.id, doc_number: src.model.number, title: src.model.title } as DocRef] : []);
      setDocs(src.links.filter((l) => l.kind === "document").map(toRef));
    } else {
      form.setFieldsValue({ cam_type: "lead", axis: "c", status: "design", verdict: "unknown", run_ids: initialRuns ?? [], doc_ids: [] });
      setModels([]);
      setDocs([]);
      if (initialRuns?.length) pull(initialRuns);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, editing, copyFrom]);

  const fields = useMemo(() => Object.fromEntries((meta?.fields ?? []).map((f) => [f.key, f])), [meta]);

  async function save() {
    const v = await form.validateFields();
    const { run_ids = [], doc_ids = [], model_document_id, ...rest } = v;
    const roles = Object.fromEntries((editing?.links ?? []).filter((l) => l.kind === "document").map((l) => [l.ref_id, l.role]));
    const body = {
      ...rest,
      model_document_id: Array.isArray(model_document_id) ? (model_document_id[0] ?? null) : (model_document_id ?? null),
      links: [
        ...(run_ids as number[]).map((id) => ({ kind: "calc", ref_id: id })),
        ...(doc_ids as number[]).map((id) => ({ kind: "document", ref_id: id, role: roles[id] ?? "other" })),
      ],
    };
    setBusy(true);
    try {
      const c = editing
        ? await api<CamCaseDetail>(`/api/cam-cases/${editing.id}`, { method: "PUT", json: body })
        : await api<CamCaseDetail>("/api/cam-cases", { method: "POST", json: body });
      message.success("已存檔");
      onSaved(c);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const hidden = (k: string) => (camType === "index" ? ["z", "starts", "roller_w", "wrap"].includes(k) : ["stops", "theta_h"].includes(k));
  const sel = (o: Record<string, string>) => Object.entries(o).map(([value, label]) => ({ value, label }));

  return (
    <Modal
      open={open}
      title={editing ? `編輯 ${editing.number}` : "新增凸輪案例"}
      okText="存檔"
      onOk={save}
      confirmLoading={busy}
      onCancel={onClose}
      width={880}
      destroyOnClose
      okButtonProps={{ "data-testid": "cam-save" } as never}
    >
      <Form form={form} layout="vertical" size="small">
        <Form.Item
          name="run_ids"
          label={
            <Space>
              <ImportOutlined />
              連結計算紀錄（選了會帶入參數）
            </Space>
          }
          extra="等導程／分度凸輪、滾齒凸輪傳動、馬達選型、分度精度誤差預算、ISO 230-2 量測評估"
        >
          <Select
            mode="multiple"
            showSearch
            optionFilterProp="label"
            data-testid="cam-runs"
            options={runs.map((r) => ({ value: r.id, label: `${r.number} ${r.tool_label}｜${r.title}` }))}
            onChange={(ids: number[]) => {
              // Form.Item 會先更新欄位值，所以用 ref 記上一次的選擇判斷是否新增
              const added = ids.some((x) => !prevRuns.current.includes(x));
              prevRuns.current = ids;
              if (added) pull(ids);
            }}
          />
        </Form.Item>
        {sources && Object.keys(sources.values).length > 0 && (
          <Alert
            type="info"
            showIcon
            style={{ marginBottom: 12 }}
            data-testid="cam-pulled"
            message={`已帶入 ${Object.keys(sources.sources).length} 個欄位，請確認後存檔`}
            description={Object.entries(sources.sources)
              .map(([k, s]) => `${fields[k]?.label ?? k}←${s.number}`)
              .join("、")}
          />
        )}
        <Row gutter={12}>
          <Col span={12}>
            <Form.Item name="title" label="名稱" rules={[{ required: true, message: "請輸入名稱" }]}>
              <Input placeholder="例如：RT-320 C 軸滾齒凸輪" data-testid="cam-title" />
            </Form.Item>
          </Col>
          <Col span={6}>
            <Form.Item name="cam_type" label="型式">
              <Select options={sel(meta?.cam_types ?? {})} />
            </Form.Item>
          </Col>
          <Col span={6}>
            <Form.Item name="axis" label="軸">
              <Select options={sel(meta?.axes ?? {})} />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item name="model_document_id" label="機種（頂層組立）">
              <DocPicker initial={models} maxCount={1} />
            </Form.Item>
          </Col>
          <Col span={6}>
            <Form.Item name="status" label="狀態">
              <Select options={sel(meta?.status ?? {})} />
            </Form.Item>
          </Col>
          <Col span={6}>
            <Form.Item name="verdict" label="判定">
              <Select options={sel(meta?.verdict ?? {})} data-testid="cam-verdict" />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item name="project_id" label="專案">
              <Select allowClear showSearch optionFilterProp="label" options={projects.map((p) => ({ value: p.id, label: `${p.code} ${p.name}` }))} />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item name="doc_ids" label="連結圖面（凸輪圖、轉塔圖等）">
              <DocPicker initial={docs} />
            </Form.Item>
          </Col>
        </Row>
        {GROUPS.map((g) => (
          <div key={g.title}>
            <Divider orientation="left" plain style={{ margin: "4px 0 8px" }}>
              {g.title}
            </Divider>
            <Row gutter={12}>
              {g.keys
                .filter((k) => fields[k] && !hidden(k))
                .map((k) => {
                  const f = fields[k];
                  return (
                    <Col key={k} span={f.type === "str" && k !== "curve" ? 12 : 6}>
                      <Form.Item name={k} label={f.label}>
                        {f.type === "str" ? (
                          <Input />
                        ) : (
                          <InputNumber style={{ width: "100%" }} min={0} precision={f.type === "int" ? 0 : undefined} addonAfter={f.unit || undefined}
                            data-testid={`cam-f-${k}`} />
                        )}
                      </Form.Item>
                    </Col>
                  );
                })}
            </Row>
          </div>
        ))}
        <Form.Item name="summary" label="經驗摘要" extra="後來怎麼樣：精度、壽命、異音、改善對策。這段最有用">
          <Input.TextArea autoSize={{ minRows: 3 }} data-testid="cam-summary" />
        </Form.Item>
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          數值都可以空白；舊機種只填知道的部分即可。
        </Typography.Text>
      </Form>
    </Modal>
  );
}
