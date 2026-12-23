"use client";

import { ArrowLeftOutlined } from "@ant-design/icons";
import { Button } from "antd";
import { useParams, useRouter } from "next/navigation";
import TemplateEditor from "@/components/precision/TemplateEditor";
import { canEdit, useCurrentUser } from "@/lib/session";

export default function PrecisionTemplatePage() {
  const { modelId } = useParams<{ modelId: string }>();
  const router = useRouter();
  const user = useCurrentUser();
  return (
    <div>
      <Button icon={<ArrowLeftOutlined />} onClick={() => router.back()} style={{ marginBottom: 12 }}>
        返回
      </Button>
      <TemplateEditor modelId={Number(modelId)} canEdit={canEdit(user)} />
    </div>
  );
}
