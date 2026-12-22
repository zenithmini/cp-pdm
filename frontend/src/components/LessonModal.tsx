"use client";

import { Alert, App, Form, Input, Modal, Radio, Select, Space } from "antd";
import { useEffect, useState } from "react";
import DocPicker from "@/components/DocPicker";
import {
  api,
  DOC_TYPES,
  LESSON_SEVERITY,
  LESSON_SOURCES,
  type Category,
  type DocRef,
  type Lesson,
  type LessonDraft,
  type LessonSeverity,
  type Project,
} from "@/lib/api";

interface Values {
  title: string;
  problem: string;
  cause: string;
  recommendation: string;
  severity: LessonSeverity;
  tags: string[];
  doc_types: string[];
  project_id?: number | null;
  category_id?: number | null;
  document_ids: number[];
}

type DocBrief = { id: number; number: string; title: string };
const toRef = (d: DocBrief) => ({ id: d.id, doc_number: d.number, title: d.title }) as DocRef;

/** 新增／編輯設計經驗；可帶入「一鍵轉入」的草稿。 */
export default function LessonModal({
  open,
  lesson,
  draft,
  initialTitle,
  onClose,
  onSaved,
}: {
  open: boolean;
  lesson?: Lesson | null;
  draft?: LessonDraft | null;
  initialTitle?: string;
  onClose: () => void;
  onSaved: (x: Lesson) => void;
}) {
  const { message } = App.useApp();
  const [form] = Form.useForm<Values>();
  const [saving, setSaving] = useState(false);
  const [projects, setProjects] = useState<Project[]>([]);
  const [categories, setCategories] = useState<Category[]>([]);
  const [tags, setTags] = useState<string[]>([]);
  const [docs, setDocs] = useState<DocRef[]>([]);

  useEffect(() => {
    if (!open) return;
    api<Project[]>("/api/projects").then(setProjects).catch(() => {});
    api<Category[]>("/api/categories").then(setCategories).catch(() => {});
    api<string[]>("/api/lessons/tags").then(setTags).catch(() => {});
    const src = lesson ?? draft;
    setDocs((src?.documents ?? []).map(toRef));
    form.resetFields();
    if (lesson) {
      form.setFieldsValue({
        ...lesson,
        project_id: lesson.project?.id ?? null,
        category_id: lesson.category?.id ?? null,
        document_ids: lesson.documents.map((d) => d.id),
      });
    } else if (draft) {
      form.setFieldsValue({ ...draft, category_id: draft.category_id ?? null });
    } else {
      form.setFieldsValue({ title: initialTitle ?? "", severity: "important", tags: [], doc_types: [], document_ids: [] });
    }
  }, [open, lesson, draft, form, initialTitle]);

  const save = async () => {
    const v = await form.validateFields();
    setSaving(true);
    try {
      const body = { ...v, project_id: v.project_id ?? null, category_id: v.category_id ?? null };
      const x = lesson
        ? await api<Lesson>(`/api/lessons/${lesson.id}`, { method: "PUT", json: body })
        : await api<Lesson>("/api/lessons", {
            method: "POST",
            json: { ...body, source_type: draft?.source_type ?? "manual", source_id: draft?.source_id ?? null, source_label: draft?.source_label ?? "" },
          });
      message.success(lesson ? "已更新設計經驗" : `已建立設計經驗 ${x.number}`);
      onSaved(x);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setSaving(false);
    }
  };

  const source = lesson ? (lesson.source.type !== "manual" ? lesson.source : null) : draft && draft.source_type !== "manual" ? { type: draft.source_type, label: draft.source_label } : null;

  return (
    <Modal
      title={lesson ? `編輯設計經驗 ${lesson.number}` : "新增設計經驗"}
      open={open}
      onCancel={onClose}
      onOk={save}
      okText="儲存"
      confirmLoading={saving}
      width={720}
      destroyOnClose
    >
      {source && (
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 12 }}
          message={`來源：${LESSON_SOURCES[source.type] ?? source.type} ${source.label}`}
          description={lesson ? undefined : "內容已從原紀錄帶入，請整理成下次可照做的建議再儲存。"}
        />
      )}
      <Form form={form} layout="vertical" data-testid="lesson-form">
        <Form.Item name="title" label="標題" rules={[{ required: true, whitespace: true, message: "請填寫標題" }]}>
          <Input maxLength={255} />
        </Form.Item>
        <Form.Item name="severity" label="嚴重度">
          <Radio.Group>
            {(Object.keys(LESSON_SEVERITY) as LessonSeverity[]).map((k) => (
              <Radio.Button key={k} value={k}>
                {LESSON_SEVERITY[k].label}
              </Radio.Button>
            ))}
          </Radio.Group>
        </Form.Item>
        <Form.Item name="problem" label="發生了什麼">
          <Input.TextArea autoSize={{ minRows: 2, maxRows: 6 }} />
        </Form.Item>
        <Form.Item name="cause" label="原因">
          <Input.TextArea autoSize={{ minRows: 1, maxRows: 4 }} />
        </Form.Item>
        <Form.Item name="recommendation" label="下次怎麼做" extra="送審時會顯示這段給設計人確認">
          <Input.TextArea autoSize={{ minRows: 2, maxRows: 6 }} />
        </Form.Item>
        <Form.Item name="tags" label="標籤">
          <Select mode="tags" options={tags.map((t) => ({ value: t, label: t }))} placeholder="輸入後按 Enter" />
        </Form.Item>
        <Space.Compact block style={{ gap: 12 }}>
          <Form.Item name="doc_types" label="適用文件類型" style={{ flex: 1 }} extra="空白＝所有類型">
            <Select mode="multiple" allowClear options={Object.entries(DOC_TYPES).map(([value, label]) => ({ value, label }))} />
          </Form.Item>
          <Form.Item name="category_id" label="適用類別" style={{ flex: 1 }} extra="含下層類別">
            <Select allowClear options={categories.map((c) => ({ value: c.id, label: c.name }))} />
          </Form.Item>
          <Form.Item name="project_id" label="適用專案" style={{ flex: 1 }}>
            <Select allowClear showSearch optionFilterProp="label" options={projects.map((p) => ({ value: p.id, label: `${p.code} ${p.name}` }))} />
          </Form.Item>
        </Space.Compact>
        <Form.Item name="document_ids" label="關聯文件" extra="關聯的文件送審時一定會看到這條經驗；沒設任何適用範圍時只對關聯文件提示">
          <DocPicker initial={docs} />
        </Form.Item>
      </Form>
    </Modal>
  );
}
