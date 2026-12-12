"use client";

import { Alert, App, DatePicker, Form, Input, InputNumber, Modal, Radio, Select, Space, Typography } from "antd";
import dayjs, { type Dayjs } from "dayjs";
import { useEffect, useRef, useState } from "react";
import { api, type Doc, type PaperCopy, type PaperCopyBrief, type Recipient, type User, type Version } from "@/lib/api";

type DocLite = { id: number; doc_number: string; title: string };

/** 單選文件（遠端搜尋圖號、名稱）。 */
function DocSearch({ value, onChange }: { value?: number; onChange?: (id: number) => void }) {
  const [options, setOptions] = useState<{ value: number; label: string }[]>([]);
  const timer = useRef<ReturnType<typeof setTimeout>>();
  const search = (q: string) => {
    clearTimeout(timer.current);
    timer.current = setTimeout(async () => {
      const sp = new URLSearchParams({ limit: "30" });
      if (q) sp.set("q", q);
      const page = await api<{ items: Doc[] }>(`/api/documents?${sp}`).catch(() => ({ items: [] as Doc[] }));
      setOptions(page.items.map((d) => ({ value: d.id, label: `${d.base_number || d.doc_number} ${d.title}` })));
    }, 250);
  };
  useEffect(() => search(""), []);
  return (
    <Select
      showSearch
      value={value}
      onChange={onChange}
      options={options}
      filterOption={false}
      onSearch={search}
      placeholder="輸入圖號或名稱搜尋"
      data-testid="paper-doc"
    />
  );
}

interface RegisterValues {
  document_id: number;
  version_id: number;
  kind: "issued" | "master";
  holder_type: "text" | "recipient" | "user";
  holder_name?: string;
  recipient_id?: number;
  holder_user_id?: number;
  copies: number;
  location?: string;
  note?: string;
}

/** 手動登記紙本：發給加工廠、組裝線、內部單位，或資料室正本。 */
export function RegisterModal({
  open,
  doc,
  onClose,
  onSaved,
}: {
  open: boolean;
  doc?: DocLite;
  onClose: () => void;
  onSaved: (c: PaperCopy) => void;
}) {
  const { message } = App.useApp();
  const [form] = Form.useForm<RegisterValues>();
  const [versions, setVersions] = useState<Version[] | null>(null);
  const [recipients, setRecipients] = useState<Recipient[]>([]);
  const [users, setUsers] = useState<User[]>([]);
  const [saving, setSaving] = useState(false);
  const docId = Form.useWatch("document_id", form);
  const kind = Form.useWatch("kind", form);
  const holderType = Form.useWatch("holder_type", form);

  useEffect(() => {
    if (!open) return;
    form.resetFields();
    form.setFieldsValue({ document_id: doc?.id, kind: "issued", holder_type: "text", copies: 1 });
    api<Recipient[]>("/api/recipients").then(setRecipients).catch(() => {});
    api<User[]>("/api/users").then(setUsers).catch(() => {});
  }, [open, doc, form]);

  useEffect(() => {
    setVersions(null);
    if (!docId) return;
    api<Version[]>(`/api/documents/${docId}/versions`)
      .then((vs) => {
        const released = vs.filter((v) => v.released_at);
        setVersions(released);
        form.setFieldValue("version_id", released.length ? released[released.length - 1].id : undefined);
      })
      .catch(() => setVersions([]));
  }, [docId, form]);

  async function save() {
    const v = await form.validateFields();
    setSaving(true);
    try {
      const body = {
        document_id: v.document_id,
        version_id: v.version_id,
        kind: v.kind,
        copies: v.copies,
        location: v.location ?? "",
        note: v.note ?? "",
        holder_name: v.kind === "master" || v.holder_type === "text" ? (v.holder_name ?? "") : "",
        recipient_id: v.kind === "issued" && v.holder_type === "recipient" ? v.recipient_id : null,
        holder_user_id: v.kind === "issued" && v.holder_type === "user" ? v.holder_user_id : null,
      };
      const c = await api<PaperCopy>("/api/paper-copies", { method: "POST", json: body });
      message.success(c.status === "recall" ? `已登記 ${c.number}；這一版已不是最新版，直接列為待回收` : `已登記 ${c.number}`);
      onSaved(c);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  const latestId = versions?.length ? versions[versions.length - 1].id : undefined;
  return (
    <Modal title="登記紙本圖" open={open} onOk={save} confirmLoading={saving} onCancel={onClose} okText="登記" destroyOnClose>
      <Form form={form} layout="vertical">
        {doc ? (
          <>
            <Form.Item label="文件">
              <Typography.Text>
                {doc.doc_number} {doc.title}
              </Typography.Text>
            </Form.Item>
            <Form.Item name="document_id" hidden>
              <Input />
            </Form.Item>
          </>
        ) : (
          <Form.Item name="document_id" label="文件" rules={[{ required: true, message: "請選擇文件" }]}>
            <DocSearch />
          </Form.Item>
        )}
        {versions && versions.length === 0 && <Alert type="warning" showIcon style={{ marginBottom: 12 }} message="這份文件還沒有發行版，紙本只能登記已發行的版次。" />}
        <Space size={16} align="start" wrap>
          <Form.Item name="version_id" label="版次" rules={[{ required: true, message: "請選擇版次" }]}>
            <Select
              style={{ width: 160 }}
              options={(versions ?? []).map((v) => ({ value: v.id, label: v.id === latestId ? `${v.revision}（最新）` : `${v.revision}（舊版）` }))}
            />
          </Form.Item>
          <Form.Item name="kind" label="種類">
            <Radio.Group
              optionType="button"
              options={[
                { value: "issued", label: "發出" },
                { value: "master", label: "資料室正本" },
              ]}
            />
          </Form.Item>
          <Form.Item name="copies" label="份數" rules={[{ required: true }]}>
            <InputNumber min={1} max={999} style={{ width: 90 }} />
          </Form.Item>
        </Space>
        {kind === "issued" && (
          <>
            <Form.Item name="holder_type" label="持有者">
              <Radio.Group
                options={[
                  { value: "text", label: "自填" },
                  { value: "recipient", label: "通訊錄" },
                  { value: "user", label: "同仁" },
                ]}
              />
            </Form.Item>
            {holderType === "text" && (
              <Form.Item name="holder_name" rules={[{ required: true, message: "請填寫持有者" }]}>
                <Input placeholder="例如：三廠組裝線、大成機械加工課" maxLength={200} data-testid="paper-holder" />
              </Form.Item>
            )}
            {holderType === "recipient" && (
              <Form.Item name="recipient_id" rules={[{ required: true, message: "請選擇收件單位" }]}>
                <Select
                  showSearch
                  optionFilterProp="label"
                  placeholder="收件單位"
                  options={recipients.filter((r) => r.is_active).map((r) => ({ value: r.id, label: r.contact ? `${r.name} ${r.contact}` : r.name }))}
                />
              </Form.Item>
            )}
            {holderType === "user" && (
              <Form.Item name="holder_user_id" rules={[{ required: true, message: "請選擇同仁" }]} extra="同仁持有的紙本要回收時，本人也會收到通知。">
                <Select
                  showSearch
                  optionFilterProp="label"
                  placeholder="同仁"
                  options={users.filter((u) => u.is_active).map((u) => ({ value: u.id, label: u.display_name }))}
                />
              </Form.Item>
            )}
          </>
        )}
        {kind === "master" && (
          <Form.Item name="holder_name" label="保管單位" extra="空白時為「資料室」。正本可以借給同仁，設定歸還日。">
            <Input placeholder="資料室" maxLength={200} />
          </Form.Item>
        )}
        <Form.Item name="location" label="存放位置">
          <Input placeholder="例如：組裝線看板、資料室 A-3 櫃" maxLength={200} />
        </Form.Item>
        <Form.Item name="note" label="備註">
          <Input.TextArea rows={2} />
        </Form.Item>
      </Form>
    </Modal>
  );
}

/** 回收結果：已回收、已銷毀、遺失（可多筆）。 */
export function MarkModal({ copies, onClose, onDone }: { copies: PaperCopyBrief[]; onClose: () => void; onDone: () => void }) {
  const { message } = App.useApp();
  const [status, setStatus] = useState<"returned" | "destroyed" | "lost">("returned");
  const [note, setNote] = useState("");
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    if (copies.length) {
      setStatus("returned");
      setNote("");
    }
  }, [copies]);

  async function save() {
    setSaving(true);
    try {
      if (copies.length === 1) await api(`/api/paper-copies/${copies[0].id}/mark`, { method: "POST", json: { status, note } });
      else await api("/api/paper-copies/bulk-mark", { method: "POST", json: { ids: copies.map((c) => c.id), status, note } });
      message.success(`已登記 ${copies.length} 筆`);
      onDone();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <Modal title={`登記回收結果（${copies.length} 筆）`} open={copies.length > 0} onOk={save} confirmLoading={saving} onCancel={onClose} okText="確定">
      <Typography.Paragraph type="secondary" ellipsis={{ rows: 2 }}>
        {copies.map((c) => `${c.number} ${c.document.number} ${c.holder_name}`).join("、")}
      </Typography.Paragraph>
      <Radio.Group
        value={status}
        onChange={(e) => setStatus(e.target.value)}
        optionType="button"
        options={[
          { value: "returned", label: "已回收" },
          { value: "destroyed", label: "已銷毀" },
          { value: "lost", label: "遺失" },
        ]}
      />
      <Input.TextArea style={{ marginTop: 12 }} rows={2} placeholder="說明（選填），例如：廠商自行銷毀，林經理電話確認" value={note} onChange={(e) => setNote(e.target.value)} />
    </Modal>
  );
}

/** 借出正本。 */
export function LendModal({ copy, loanDays, onClose, onDone }: { copy: PaperCopyBrief | null; loanDays: number; onClose: () => void; onDone: () => void }) {
  const { message } = App.useApp();
  const [users, setUsers] = useState<User[]>([]);
  const [mode, setMode] = useState<"user" | "name">("user");
  const [userId, setUserId] = useState<number>();
  const [name, setName] = useState("");
  const [due, setDue] = useState<Dayjs | null>(null);
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    if (!copy) return;
    setMode("user");
    setUserId(undefined);
    setName("");
    setDue(dayjs().add(loanDays, "day"));
    api<User[]>("/api/users").then(setUsers).catch(() => {});
  }, [copy, loanDays]);

  async function save() {
    if (!copy) return;
    setSaving(true);
    try {
      await api(`/api/paper-copies/${copy.id}/lend`, {
        method: "POST",
        json: { borrower_user_id: mode === "user" ? userId : null, borrower_name: mode === "name" ? name : "", due_on: due?.format("YYYY-MM-DD") },
      });
      message.success("已借出");
      onDone();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <Modal title={copy ? `借出正本 ${copy.number}` : "借出正本"} open={!!copy} onOk={save} confirmLoading={saving} onCancel={onClose} okText="借出">
      {copy && (
        <Typography.Paragraph type="secondary">
          {copy.document.number} {copy.document.title}（{copy.location || copy.holder_name}）
        </Typography.Paragraph>
      )}
      <Space direction="vertical" style={{ width: "100%" }}>
        <Radio.Group
          value={mode}
          onChange={(e) => setMode(e.target.value)}
          options={[
            { value: "user", label: "同仁" },
            { value: "name", label: "其他借閱人" },
          ]}
        />
        {mode === "user" ? (
          <Select
            showSearch
            optionFilterProp="label"
            placeholder="借閱的同仁"
            value={userId}
            onChange={setUserId}
            style={{ width: "100%" }}
            data-testid="paper-borrower"
            options={users.filter((u) => u.is_active).map((u) => ({ value: u.id, label: u.display_name }))}
          />
        ) : (
          <Input placeholder="借閱人（例如：客戶 王工程師）" value={name} onChange={(e) => setName(e.target.value)} maxLength={100} />
        )}
        <Space>
          <Typography.Text>應還日</Typography.Text>
          <DatePicker value={due} onChange={setDue} allowClear={false} disabledDate={(d) => d.isBefore(dayjs(), "day")} />
        </Space>
      </Space>
    </Modal>
  );
}

/** 延長借期。 */
export function ExtendModal({ copy, onClose, onDone }: { copy: PaperCopyBrief | null; onClose: () => void; onDone: () => void }) {
  const { message } = App.useApp();
  const [due, setDue] = useState<Dayjs | null>(null);
  useEffect(() => {
    if (copy?.loan) setDue(dayjs(copy.loan.due_on).isBefore(dayjs()) ? dayjs().add(7, "day") : dayjs(copy.loan.due_on).add(7, "day"));
  }, [copy]);
  async function save() {
    if (!copy?.loan) return;
    try {
      await api(`/api/paper-loans/${copy.loan.id}/extend`, { method: "POST", json: { due_on: due?.format("YYYY-MM-DD") } });
      message.success("已延長借期");
      onDone();
    } catch (e) {
      message.error((e as Error).message);
    }
  }
  return (
    <Modal title="延長借期" open={!!copy} onOk={save} onCancel={onClose} okText="延長">
      <Space>
        <Typography.Text>新的應還日</Typography.Text>
        <DatePicker value={due} onChange={setDue} allowClear={false} disabledDate={(d) => d.isBefore(dayjs(), "day")} />
      </Space>
    </Modal>
  );
}
