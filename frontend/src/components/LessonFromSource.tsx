"use client";

import { BulbOutlined } from "@ant-design/icons";
import { App, Button } from "antd";
import { useState } from "react";
import LessonModal from "@/components/LessonModal";
import { api, type LessonDraft } from "@/lib/api";

/** 「整理成設計經驗」：從現場回報、ECR、廠商送審帶出草稿。 */
export default function LessonFromSource({ sourceType, sourceId }: { sourceType: "field_report" | "ecr" | "submittal"; sourceId: number }) {
  const { message } = App.useApp();
  const [draft, setDraft] = useState<LessonDraft | null>(null);
  const [loading, setLoading] = useState(false);

  const start = async () => {
    setLoading(true);
    try {
      setDraft(await api<LessonDraft>(`/api/lessons/draft?source_type=${sourceType}&source_id=${sourceId}`));
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setLoading(false);
    }
  };

  return (
    <>
      <Button icon={<BulbOutlined />} loading={loading} onClick={start} data-testid="lesson-from-source">
        整理成設計經驗
      </Button>
      <LessonModal
        open={!!draft}
        draft={draft}
        onClose={() => setDraft(null)}
        onSaved={() => setDraft(null)}
      />
    </>
  );
}
