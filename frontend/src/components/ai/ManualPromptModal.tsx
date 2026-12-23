"use client";

import { CopyOutlined } from "@ant-design/icons";
import { Alert, App, Button, Input, Modal, Space, Typography } from "antd";
import { useState } from "react";
import { api, type ManualPayload } from "@/lib/api";

const TASK_HINT: Record<ManualPayload["task"], string> = {
  ask: "把提示貼到你自己的 Claude（或其他 AI）對話，就能看到回答；出處的 [編號] 對應下方參考資料。",
  extract: "把提示貼到你的 AI 對話並附上檔案，再把它回覆的 JSON 貼回下面，系統會轉成「AI 建議」讓你逐項確認。",
  summary: "把提示貼到你的 AI 對話，再把它寫好的說明貼回下面，會放進變更說明草稿。",
  precheck: "把提示貼到你的 AI 對話並附上圖面，再把它回覆的 JSON 貼回下面，系統會比對標題欄。",
  translate: "把提示貼到你的 AI 對話，再把譯文填回表格（或整理成 Excel 匯入），確認後才會用在出貨文件。",
  cam_review: "把提示貼到你的 AI 對話，再把它回覆的 JSON 貼回下面，系統會存成「AI 建議」草稿，勾選後才寫入案例。",
  cam_merge: "把提示貼到你的 AI 對話，就能看到整併後的檢查清單；[編號] 對應下方的原條目。",
  ecr_review: "把提示貼到你的 AI 對話，再把它回覆的 JSON 貼回下面，系統會存成「AI 影響分析」草稿，勾選後才寫入 ECR。",
  dr_prep: "把提示貼到你的 AI 對話，再把它回覆的 JSON 貼回下面，系統會存成「AI 審查重點」草稿，勾選後才寫入會議。",
  dr_minutes: "把提示貼到你的 AI 對話，再把它回覆的 JSON 貼回下面，系統會存成「AI 決議與待辦」草稿，勾選後才建立待辦。",
  training_quiz: "把提示貼到你的 AI 對話，再把它回覆的 JSON 貼回下面，系統會存成「AI 草擬題目」草稿，勾選後才加入題庫。",
  inquiry_eval: "把提示貼到你的 AI 對話，再把它回覆的 JSON 貼回下面，系統會存成「AI 評估」草稿，逐欄勾選後才寫入評估。",
  wi_draft: "把提示貼到你的 AI 對話，再把它回覆的 JSON 貼回下面，系統會存成「AI 草擬」草稿，逐步勾選後才寫入指導書。",
  gate_check: "把提示貼到你的 AI 對話，再把它回覆的 JSON 貼回下面，系統會存成「AI 過關檢查」草稿，勾選後才寫入閘門。",
};

/** 手動模式：顯示系統組好的提示，讓使用者複製到自己的 AI 對話；需要時把回答貼回系統。 */
export default function ManualPromptModal({
  payload,
  onClose,
  onResult,
  onText,
}: {
  payload: ManualPayload | null;
  onClose: () => void;
  /** 貼回 JSON 後由後端轉換的結果（擷取：建議；檢查：findings） */
  onResult?: (result: unknown) => void;
  /** 純文字貼回（變更摘要） */
  onText?: (text: string) => void;
}) {
  const { message } = App.useApp();
  const [answer, setAnswer] = useState("");
  const [busy, setBusy] = useState(false);
  if (!payload) return null;
  const pasteBack = payload.expects_json ? !!onResult : !!onText;

  async function copy() {
    try {
      await navigator.clipboard.writeText(payload!.prompt);
      message.success("已複製提示");
    } catch {
      message.warning("瀏覽器不允許自動複製，請手動選取文字後複製");
    }
  }

  async function submit() {
    if (!payload) return;
    if (!payload.expects_json) {
      onText?.(answer.trim());
      setAnswer("");
      onClose();
      return;
    }
    let data: unknown;
    try {
      const m = answer.match(/```(?:json)?\s*([\s\S]*?)```/);
      const text = m ? m[1] : answer.slice(answer.indexOf("{"), answer.lastIndexOf("}") + 1);
      data = JSON.parse(text);
    } catch {
      message.error("貼上的內容不是有效的 JSON");
      return;
    }
    setBusy(true);
    try {
      const r = await api("/api/ai/manual-result", {
        method: "POST",
        json: { task: payload.task, target_type: payload.target?.type, target_id: payload.target?.id, target_key: payload.target?.key ?? "", data },
      });
      onResult?.(r);
      setAnswer("");
      onClose();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      open
      width={760}
      title="手動模式：複製到你的 AI 對話"
      onCancel={onClose}
      destroyOnHidden
      footer={
        <Space>
          <Button onClick={onClose}>關閉</Button>
          {pasteBack && (
            <Button type="primary" loading={busy} disabled={!answer.trim()} onClick={submit}>
              {payload.expects_json ? "送出 JSON" : "放進草稿"}
            </Button>
          )}
        </Space>
      }
    >
      <Space direction="vertical" style={{ width: "100%" }}>
        <Alert type="info" showIcon message={TASK_HINT[payload.task]} />
        {payload.attachments.length > 0 && (
          <Alert type="warning" showIcon message={`請在對話中附上檔案：${payload.attachments.join("、")}（可從文件頁下載）`} />
        )}
        <Space style={{ justifyContent: "space-between", width: "100%" }}>
          <Typography.Text strong>提示</Typography.Text>
          <Button icon={<CopyOutlined />} onClick={copy}>
            複製提示
          </Button>
        </Space>
        <Input.TextArea value={payload.prompt} readOnly autoSize={{ minRows: 6, maxRows: 14 }} data-testid="manual-prompt" />
        {pasteBack && (
          <>
            <Typography.Text strong>{payload.expects_json ? "貼回 AI 回覆的 JSON" : "貼回 AI 寫好的說明"}</Typography.Text>
            <Input.TextArea value={answer} onChange={(e) => setAnswer(e.target.value)} autoSize={{ minRows: 4, maxRows: 10 }} />
          </>
        )}
      </Space>
    </Modal>
  );
}
