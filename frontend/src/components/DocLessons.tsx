"use client";

import { PlusOutlined } from "@ant-design/icons";
import { Button, Space, Typography } from "antd";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import LessonModal from "@/components/LessonModal";
import LessonTable from "@/components/LessonTable";
import { api, type DocType, type Lesson, type LessonDraft } from "@/lib/api";

/** 文件頁「設計經驗」：這份文件送審時會看到的經驗。 */
export default function DocLessons({
  doc,
  editable,
}: {
  doc: { id: number; doc_number: string; title: string; doc_type: DocType };
  editable: boolean;
}) {
  const [rows, setRows] = useState<Lesson[] | null>(null);
  const [draft, setDraft] = useState<LessonDraft | null>(null);
  const load = useCallback(() => {
    api<Lesson[]>(`/api/documents/${doc.id}/lessons`)
      .then(setRows)
      .catch(() => setRows([]));
  }, [doc.id]);
  useEffect(load, [load]);

  const add = () =>
    setDraft({
      title: "",
      problem: "",
      cause: "",
      recommendation: "",
      severity: "important",
      tags: [],
      doc_types: [],
      project_id: null,
      document_ids: [doc.id],
      documents: [{ id: doc.id, number: doc.doc_number, title: doc.title }],
      source_type: "manual",
      source_id: null,
      source_label: "",
    });

  return (
    <>
      <Space style={{ marginBottom: 12, justifyContent: "space-between", width: "100%" }}>
        <Typography.Text type="secondary">
          符合這份文件類型、類別或專案的經驗，以及直接關聯到這份文件的經驗；送審時會提示。<Link href="/lessons">看全部</Link>
        </Typography.Text>
        {editable && (
          <Button icon={<PlusOutlined />} onClick={add} data-testid="doc-lesson-new">
            新增經驗
          </Button>
        )}
      </Space>
      <LessonTable rows={rows ?? []} loading={rows === null} compact />
      <LessonModal
        open={!!draft}
        draft={draft}
        onClose={() => setDraft(null)}
        onSaved={() => {
          setDraft(null);
          load();
        }}
      />
    </>
  );
}
