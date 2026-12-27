"use client";

import { App, Button, Input, Modal, Select, Space, Tag, Typography } from "antd";
import { useState } from "react";
import { api, type Project, type ProjectStatus } from "@/lib/api";
import { PROJECT_STATUS } from "@/lib/projects";

export function ProjectStatusTag({ status }: { status: ProjectStatus }) {
  const s = PROJECT_STATUS[status];
  return <Tag color={s.color}>{s.label}</Tag>;
}

const EFFECT: Record<ProjectStatus, string> = {
  active: "恢復提醒，重新列入主管總覽、工作量與週報。",
  paused: "工作與交付項目保留，但不提醒、不算逾期，也不列入主管總覽與工作量。",
  closed: "不能再新增工作與交付項目，選單預設不顯示。還有未完成的工作時不能結案。",
};

/** 更改專案狀態（P108）：主管與專案負責人可用。 */
export function ProjectStatusButton({ project, onChanged }: { project: Project; onChanged: (p: Project) => void }) {
  const { message } = App.useApp();
  const [open, setOpen] = useState(false);
  const [status, setStatus] = useState<ProjectStatus>(project.status);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);

  async function save() {
    setBusy(true);
    try {
      const p = await api<Project>(`/api/projects/${project.id}/status`, { method: "PUT", json: { status, reason } });
      message.success(`已改為「${PROJECT_STATUS[p.status].label}」`);
      setOpen(false);
      onChanged(p);
    } catch (e) {
      message.error((e as Error).message, 6);
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <Button
        onClick={() => {
          setStatus(project.status);
          setReason("");
          setOpen(true);
        }}
        data-testid="project-status"
      >
        更改狀態
      </Button>
      <Modal
        title={`更改專案狀態：${project.code}`}
        open={open}
        onCancel={() => setOpen(false)}
        onOk={save}
        okText="儲存"
        confirmLoading={busy}
        okButtonProps={{ disabled: status === project.status, "data-testid": "project-status-save" } as never}
      >
        <Space direction="vertical" style={{ width: "100%" }}>
          <Select
            style={{ width: "100%" }}
            value={status}
            onChange={setStatus}
            options={(Object.keys(PROJECT_STATUS) as ProjectStatus[]).map((k) => ({ value: k, label: PROJECT_STATUS[k].label }))}
            data-testid="project-status-select"
          />
          <Typography.Text type="secondary">{EFFECT[status]}</Typography.Text>
          <Input.TextArea rows={2} maxLength={500} value={reason} onChange={(e) => setReason(e.target.value)} placeholder="原因（選填），會通知專案負責人" />
        </Space>
      </Modal>
    </>
  );
}
