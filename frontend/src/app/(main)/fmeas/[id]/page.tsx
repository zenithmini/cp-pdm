"use client";

import { CheckCircleOutlined, CopyOutlined, DeleteOutlined, DownloadOutlined, EditOutlined, SaveOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Descriptions, Input, Popconfirm, Space, Typography } from "antd";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import FmeaActionDrawer from "@/components/FmeaActionDrawer";
import { FmeaCoverage } from "@/components/ControlPlan";
import FmeaEditor, { fromDrafts, toDrafts, type FmeaDraft } from "@/components/FmeaEditor";
import { ApCounts, FmeaStatusTag } from "@/components/FmeaTags";
import { api, type Fmea, type FmeaSettings } from "@/lib/api";
import { useCurrentUser } from "@/lib/session";

interface Header {
  title: string;
  scope: string;
  team: string;
}

export default function FmeaPage() {
  const { id } = useParams<{ id: string }>();
  const user = useCurrentUser();
  const router = useRouter();
  const { message } = App.useApp();
  const [f, setF] = useState<Fmea | null>(null);
  const [rows, setRows] = useState<FmeaDraft[]>([]);
  const [header, setHeader] = useState<Header>({ title: "", scope: "", team: "" });
  const [settings, setSettings] = useState<FmeaSettings | null>(null);
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [acting, setActing] = useState<FmeaDraft | null>(null);

  const apply = useCallback((r: Fmea) => {
    setF(r);
    setRows(toDrafts(r.rows ?? []));
    setHeader({ title: r.title, scope: r.scope, team: r.team });
    setDirty(false);
  }, []);
  const load = useCallback(() => {
    api<Fmea>(`/api/fmeas/${id}`)
      .then(apply)
      .catch((e) => message.error(e.message));
  }, [id, apply, message]);
  useEffect(load, [load]);
  useEffect(() => {
    api<FmeaSettings>("/api/fmeas/settings").then(setSettings).catch(() => undefined);
  }, []);

  const save = useCallback(async () => {
    if (!f) return null;
    setSaving(true);
    try {
      const r = await api<Fmea>(`/api/fmeas/${f.id}`, { method: "PUT", json: { ...header, rows: fromDrafts(rows) } });
      apply(r);
      message.success("已儲存");
      return r;
    } catch (e) {
      message.error((e as Error).message);
      return null;
    } finally {
      setSaving(false);
    }
  }, [f, header, rows, apply, message]);

  if (!f) return <Card loading />;
  const editable = !!f.can_edit;
  const isEditor = !!user && (user.role === "admin" || user.id === f.created_by.id);
  const change = (patch: Partial<Header>) => {
    setHeader((h) => ({ ...h, ...patch }));
    setDirty(true);
  };
  const post = async (path: string, done: string) => {
    if (path === "confirm" && dirty && !(await save())) return;
    try {
      const r = await api<Fmea>(`/api/fmeas/${f.id}/${path}`, { method: "POST" });
      if (path === "copy") {
        message.success(`已複製成 ${r.number}`);
        router.push(`/fmeas/${r.id}`);
        return;
      }
      apply(r);
      message.success(done);
    } catch (e) {
      message.error((e as Error).message);
    }
  };
  const c = f.counts;

  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Card
        title={
          <Space wrap>
            <span>
              {f.number} {f.title}
            </span>
            <FmeaStatusTag f={f} />
          </Space>
        }
        extra={
          <Space wrap>
            {editable && (
              <Button icon={<SaveOutlined />} type={dirty ? "primary" : "default"} loading={saving} disabled={!dirty} onClick={save} data-testid="fmea-save">
                儲存
              </Button>
            )}
            {f.can_confirm && (
              <Button icon={<CheckCircleOutlined />} type="primary" onClick={() => post("confirm", "已確認")} data-testid="fmea-confirm">
                {f.needs_review ? "重新確認" : "確認"}
              </Button>
            )}
            {f.can_reopen && (
              <Button icon={<EditOutlined />} onClick={() => post("reopen", "已重新開啟")} data-testid="fmea-reopen">
                重新開啟
              </Button>
            )}
            {f.can_copy && (
              <Button icon={<CopyOutlined />} onClick={() => post("copy", "")}>
                複製
              </Button>
            )}
            <Button icon={<DownloadOutlined />} href={`/api/fmeas/${f.id}/export.xlsx`} data-testid="fmea-export">
              匯出
            </Button>
            {f.can_delete && (
              <Popconfirm
                title="刪除這份 DFMEA？"
                onConfirm={async () => {
                  try {
                    await api(`/api/fmeas/${f.id}`, { method: "DELETE" });
                    message.success("已刪除");
                    router.push("/fmeas");
                  } catch (e) {
                    message.error((e as Error).message);
                  }
                }}
              >
                <Button icon={<DeleteOutlined />} danger>
                  刪除
                </Button>
              </Popconfirm>
            )}
          </Space>
        }
      >
        {f.needs_review && (
          <Alert
            style={{ marginBottom: 12 }}
            type="warning"
            showIcon
            message="分析對象或對策關聯的文件已發行新版，請檢討失效模式與評分是否仍適用，然後按「重新確認」。"
          />
        )}
        {c.h_no_action > 0 && (
          <Alert
            style={{ marginBottom: 12 }}
            type="error"
            showIcon
            data-testid="fmea-h-missing"
            message={`${c.h_no_action} 項 AP＝H 還沒有對策`}
            description="請按該列的「對策」填寫建議對策、負責人與期限，或註明不採取的原因。"
          />
        )}
        <Descriptions size="small" column={{ xs: 1, md: 3 }}>
          <Descriptions.Item label="分析對象">
            <Link href={`/documents/${f.document.id}?tab=fmea`}>
              {f.document.full_number} {f.document.title}
            </Link>
          </Descriptions.Item>
          <Descriptions.Item label="版本">
            {f.version?.label ?? "—"}
            {f.latest_version && f.version && f.latest_version.id !== f.version.id ? `（最新 ${f.latest_version.label}）` : ""}
          </Descriptions.Item>
          <Descriptions.Item label="專案">{f.project ? `${f.project.code} ${f.project.name}` : "—"}</Descriptions.Item>
          <Descriptions.Item label="AP 分布">
            <ApCounts f={f} />
          </Descriptions.Item>
          <Descriptions.Item label="對策">
            進行中 {c.actions_open}・已完成 {c.actions_done}
            {c.overdue ? <Typography.Text type="danger">・逾期 {c.overdue}</Typography.Text> : null}
          </Descriptions.Item>
          <Descriptions.Item label="確認">
            {f.confirmed_by ? `${f.confirmed_by.display_name} ${f.confirmed_at?.slice(0, 16).replace("T", " ")}` : "—"}
          </Descriptions.Item>
        </Descriptions>
        {editable ? (
          <Space direction="vertical" style={{ width: "100%", marginTop: 8 }}>
            <Input value={header.title} maxLength={255} onChange={(e) => change({ title: e.target.value })} addonBefore="標題" />
            <Input value={header.team} maxLength={255} onChange={(e) => change({ team: e.target.value })} addonBefore="團隊" />
            <Input.TextArea value={header.scope} autoSize={{ minRows: 1, maxRows: 4 }} onChange={(e) => change({ scope: e.target.value })} placeholder="分析範圍" />
          </Space>
        ) : (
          (f.team || f.scope) && (
            <Typography.Paragraph type="secondary" style={{ marginTop: 8, marginBottom: 0 }}>
              {f.team && <>團隊：{f.team}　</>}
              {f.scope && <>範圍：{f.scope}</>}
            </Typography.Paragraph>
          )
        )}
      </Card>
      <Card title="失效模式" size="small">
        <FmeaEditor
          rows={rows}
          editable={editable}
          settings={settings}
          onChange={(r) => {
            setRows(r);
            setDirty(true);
          }}
          onAction={(r) => {
            if (dirty) {
              message.warning("請先儲存表格的修改，再填寫對策");
              return;
            }
            setActing(r);
          }}
        />
      </Card>
      {f.rows && <FmeaCoverage fmeaId={f.id} documentId={f.document.id} rows={f.rows} />}
      <FmeaActionDrawer
        fmea={f}
        row={acting}
        editor={isEditor}
        onClose={() => setActing(null)}
        onSaved={(r) => {
          setActing(null);
          apply(r);
        }}
      />
    </Space>
  );
}
