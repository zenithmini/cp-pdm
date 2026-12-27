"use client";

import { RobotOutlined } from "@ant-design/icons";
import { Button, Drawer } from "antd";
import Link from "next/link";
import { useContext, useState } from "react";
import ChatPanel, { type ChatTarget } from "@/components/ai/ChatPanel";
import { aiEnabled, useAiStatus } from "@/lib/ai";
import { can, SessionContext } from "@/lib/session";

const EXAMPLES: Record<ChatTarget["type"], string[]> = {
  document: ["這份文件的重點是什麼？", "過去有哪些相關的變更、異常或經驗？"],
  project: ["目前進度如何？有哪些逾期或卡住的工作？", "類似的專案過去遇過哪些問題？"],
  ecr: ["過去有沒有類似的變更？結果如何？", "這次變更要注意哪些規範或零件？"],
  quality: ["過去有沒有類似的異常？原因與對策是什麼？", "可能的原因有哪些？依據是什麼？"],
};

/** 各頁面的「問 AI」：不離開目前頁面，自動帶入這一筆。 */
export default function AskAiButton({ target }: { target: ChatTarget }) {
  const user = useContext(SessionContext);
  const status = useAiStatus(!!user);
  const [open, setOpen] = useState(false);
  const [cid, setCid] = useState<number | null>(null);
  const [key, setKey] = useState(0);
  if (!user || !can(user, "ai") || !aiEnabled(status, "ask")) return null;
  return (
    <>
      <Button icon={<RobotOutlined />} onClick={() => setOpen(true)} data-testid="ask-ai">問 AI</Button>
      <Drawer
        title="問 AI"
        open={open}
        onClose={() => setOpen(false)}
        width="min(560px, 100vw)"
        styles={{ body: { padding: 16 } }}
        extra={cid ? (
          <>
            <Button type="link" size="small" onClick={() => { setCid(null); setKey(key + 1); }}>新對話</Button>
            <Link href={`/ai?c=${cid}`}>在 AI 助理開啟</Link>
          </>
        ) : null}
      >
        <ChatPanel key={key} conversationId={null} target={target} examples={EXAMPLES[target.type]} onCreated={setCid} />
      </Drawer>
    </>
  );
}
