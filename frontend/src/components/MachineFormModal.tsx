"use client";

import { App, Col, DatePicker, Form, Input, Modal, Row, Select, Switch, Typography } from "antd";
import dayjs from "dayjs";
import { useEffect, useState } from "react";
import DocPicker from "@/components/DocPicker";
import OptionPicker from "@/components/OptionPicker";
import { api, DOC_LANGS, type DocLang, type MachineDetail, type MachineStatus } from "@/lib/api";

type Values = {
  serial: string;
  model: number[];
  customer?: string;
  order_no?: string;
  site?: string;
  status: MachineStatus;
  built_on?: dayjs.Dayjs | null;
  shipped_on?: dayjs.Dayjs | null;
  note?: string;
  options?: number[];
  doc_lang: DocLang;
  doc_bilingual: boolean;
};

const day = (d?: dayjs.Dayjs | null) => (d ? d.format("YYYY-MM-DD") : null);

/** 新增或修改機台。狀態改成已出貨時，系統依出貨日當時的發行版凍結實際組態。 */
export default function MachineFormModal({
  open,
  machine,
  onClose,
  onSaved,
}: {
  open: boolean;
  machine: MachineDetail | null;
  onClose: () => void;
  onSaved: (m: MachineDetail) => void;
}) {
  const { message, modal } = App.useApp();
  const [form] = Form.useForm<Values>();
  const [saving, setSaving] = useState(false);
  const status = Form.useWatch("status", form);
  const model = Form.useWatch("model", form);
  const docLang = Form.useWatch("doc_lang", form);
  const modelId = model?.[0];
  const [hasOptions, setHasOptions] = useState(false);

  useEffect(() => {
    if (!open) return;
    form.resetFields();
    form.setFieldsValue(
      machine
        ? {
            serial: machine.serial,
            model: [machine.model.id],
            customer: machine.customer,
            order_no: machine.order_no,
            site: machine.site,
            status: machine.status,
            built_on: machine.built_on ? dayjs(machine.built_on) : null,
            shipped_on: machine.shipped_on ? dayjs(machine.shipped_on) : null,
            note: machine.note,
            options: machine.options,
            doc_lang: machine.doc_lang ?? "zh-TW",
            doc_bilingual: !!machine.doc_bilingual,
          }
        : { status: "building", model: [], doc_lang: "zh-TW", doc_bilingual: false },
    );
  }, [open, machine, form]);

  async function save() {
    let v: Values;
    try {
      v = await form.validateFields();
    } catch {
      return;
    }
    const body = {
      serial: v.serial.trim(),
      model_document_id: v.model[0],
      customer: v.customer ?? "",
      order_no: v.order_no ?? "",
      site: v.site ?? "",
      status: v.status,
      built_on: day(v.built_on),
      shipped_on: day(v.shipped_on),
      note: v.note ?? "",
      doc_lang: v.doc_lang ?? "zh-TW",
      doc_bilingual: v.doc_lang !== "zh-TW" && !!v.doc_bilingual,
      ...(hasOptions && !frozen ? { options: v.options ?? [] } : {}),
    };
    setSaving(true);
    try {
      const m = machine
        ? await api<MachineDetail>(`/api/machines/${machine.id}`, { method: "PUT", json: body })
        : await api<MachineDetail>("/api/machines", { method: "POST", json: body });
      message.success(m.config_frozen_at && !machine?.config_frozen_at ? `已儲存並凍結 ${m.serial} 的組態` : "已儲存");
      const warn = (m as MachineDetail & { ship_warnings?: string[] }).ship_warnings ?? [];
      if (warn.length)
        modal.warning({
          title: `已出貨，但還有 ${warn.length} 項沒完成`,
          content: (
            <ul style={{ paddingLeft: 18, margin: 0 }} data-testid="ship-warnings">
              {warn.map((w) => (
                <li key={w}>{w}</li>
              ))}
            </ul>
          ),
        });
      onSaved(m);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  const frozen = !!machine?.config_frozen_at;
  return (
    <Modal
      title={machine ? `修改機台 ${machine.serial}` : "新增機台"}
      open={open}
      onCancel={onClose}
      onOk={save}
      confirmLoading={saving}
      width={680}
      okButtonProps={{ "data-testid": "machine-save" } as never}
      destroyOnClose
    >
      <Form form={form} layout="vertical">
        <Row gutter={12}>
          <Col span={10}>
            <Form.Item name="serial" label="機台序號" rules={[{ required: true, whitespace: true, message: "請填寫序號" }]}>
              <Input placeholder="例如 M-2027-015" maxLength={64} data-testid="machine-serial" />
            </Form.Item>
          </Col>
          <Col span={14}>
            <Form.Item
              name="model"
              label="機種（頂層組立）"
              rules={[{ required: true, type: "array", min: 1, message: "請選擇機種" }]}
              extra={frozen ? "組態已凍結，不能更換機種" : undefined}
            >
              <DocPicker
                maxCount={1}
                initial={machine ? [{ id: machine.model.id, doc_number: machine.model.full_number, title: machine.model.title } as never] : []}
                placeholder="輸入組立圖號或名稱"
              />
            </Form.Item>
          </Col>
        </Row>
        <Row gutter={12}>
          <Col span={10}>
            <Form.Item name="customer" label="客戶">
              <Input maxLength={100} data-testid="machine-customer" />
            </Form.Item>
          </Col>
          <Col span={7}>
            <Form.Item name="order_no" label="訂單號">
              <Input maxLength={64} />
            </Form.Item>
          </Col>
          <Col span={7}>
            <Form.Item name="status" label="狀態">
              <Select
                data-testid="machine-status"
                options={[
                  { value: "building", label: "組裝中" },
                  { value: "shipped", label: "已出貨" },
                  { value: "retired", label: "已報廢／回收" },
                ]}
              />
            </Form.Item>
          </Col>
        </Row>
        <Row gutter={12}>
          <Col span={10}>
            <Form.Item name="site" label="安裝地點">
              <Input maxLength={200} />
            </Form.Item>
          </Col>
          <Col span={7}>
            <Form.Item name="built_on" label="組裝完成日">
              <DatePicker style={{ width: "100%" }} />
            </Form.Item>
          </Col>
          <Col span={7}>
            <Form.Item name="shipped_on" label="出貨日" extra={status === "shipped" ? "空白時用今天" : undefined}>
              <DatePicker style={{ width: "100%" }} disabledDate={(d) => d.isAfter(dayjs(), "day")} />
            </Form.Item>
          </Col>
        </Row>
        {modelId && !frozen && (
          <Form.Item
            name="options"
            label="選配"
            key={modelId}
            hidden={!hasOptions}
            extra={hasOptions ? "組態凍結時只放入選到的子組立與零件" : undefined}
          >
            <OptionPicker
              modelId={modelId}
              onLoaded={(gs) => {
                setHasOptions(gs.length > 0);
                // 換了機種：舊配置不屬於新機種時改用新機種的預設值
                const all = new Set(gs.flatMap((g) => g.values.map((v) => v.id)));
                const cur = form.getFieldValue("options") as number[] | undefined;
                if (cur && cur.some((i) => !all.has(i)))
                  form.setFieldValue("options", gs.flatMap((g) => g.values.filter((v) => v.is_default).map((v) => v.id)));
              }}
            />
          </Form.Item>
        )}
        {frozen && machine?.options_label && (
          <Typography.Paragraph type="secondary">選配：{machine.options_label}（已凍結，請由管理員在機台頁修改配置）</Typography.Paragraph>
        )}
        <Row gutter={12}>
          <Col span={10}>
            <Form.Item name="doc_lang" label="出貨文件語言" extra="外銷機台選英文或簡體，出貨文件包與匯出會用譯名">
              <Select
                data-testid="machine-doc-lang"
                options={(Object.keys(DOC_LANGS) as DocLang[]).map((l) => ({ value: l, label: DOC_LANGS[l] }))}
              />
            </Form.Item>
          </Col>
          <Col span={14}>
            <Form.Item name="doc_bilingual" label="雙語（外文＋繁體中文並列）" valuePropName="checked">
              <Switch disabled={docLang === "zh-TW"} data-testid="machine-doc-bilingual" />
            </Form.Item>
          </Col>
        </Row>
        <Form.Item name="note" label="備註">
          <Input.TextArea rows={2} />
        </Form.Item>
        {status === "shipped" && !frozen && (
          <Typography.Text type="secondary">儲存後依出貨日當時各圖面的發行版凍結實際組態，之後改版不會影響這台機台的組態。</Typography.Text>
        )}
      </Form>
    </Modal>
  );
}
