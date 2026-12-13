"use client";

import { CheckCircleOutlined, CopyOutlined, DownloadOutlined, SaveOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Col, Descriptions, Input, InputNumber, Popconfirm, Row, Space, Typography } from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";
import ToleranceStackEditor, { draftNumbers, fromDrafts, toDrafts, type TsDraft } from "@/components/ToleranceStackEditor";
import TsResultCard from "@/components/TsResultCard";
import { TsResultTag, TsStatusTag } from "@/components/TsTags";
import { api, tsCalc, type ToleranceStack } from "@/lib/api";
import { canEdit, useCurrentUser } from "@/lib/session";

interface Header {
  title: string;
  description: string;
  unit: string;
  req_lower: number | null;
  req_upper: number | null;
}

export default function ToleranceStackPage() {
  const { id } = useParams<{ id: string }>();
  const user = useCurrentUser();
  const router = useRouter();
  const { message } = App.useApp();
  const [s, setS] = useState<ToleranceStack | null>(null);
  const [rows, setRows] = useState<TsDraft[]>([]);
  const [header, setHeader] = useState<Header>({ title: "", description: "", unit: "mm", req_lower: null, req_upper: null });
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);

  const apply = useCallback((r: ToleranceStack) => {
    setS(r);
    setRows(toDrafts(r.items ?? []));
    setHeader({ title: r.title, description: r.description, unit: r.unit, req_lower: r.req_lower, req_upper: r.req_upper });
    setDirty(false);
  }, []);

  const load = useCallback(() => {
    api<ToleranceStack>(`/api/tolerance-stacks/${id}`)
      .then(apply)
      .catch((e) => message.error(e.message));
  }, [id, apply, message]);
  useEffect(load, [load]);

  const calc = useMemo(() => tsCalc(draftNumbers(rows), header.req_lower, header.req_upper), [rows, header.req_lower, header.req_upper]);

  const save = useCallback(async () => {
    if (!s) return null;
    if (header.req_lower !== null && header.req_upper !== null && header.req_upper < header.req_lower) {
      message.error("設計要求上限不能小於下限");
      return null;
    }
    setSaving(true);
    try {
      const r = await api<ToleranceStack>(`/api/tolerance-stacks/${s.id}`, { method: "PUT", json: { ...header, items: fromDrafts(rows) } });
      apply(r);
      message.success("已儲存");
      return r;
    } catch (e) {
      message.error((e as Error).message);
      return null;
    } finally {
      setSaving(false);
    }
  }, [s, header, rows, apply, message]);

  if (!s) return <Card loading />;
  const editable = !!s.can_edit;
  const change = (patch: Partial<Header>) => {
    setHeader((h) => ({ ...h, ...patch }));
    setDirty(true);
  };

  const post = async (path: string, done: string) => {
    try {
      const r = await api<ToleranceStack>(`/api/tolerance-stacks/${s.id}/${path}`, { method: "POST" });
      if (path === "copy") {
        message.success(`已複製成 ${r.number}`);
        router.push(`/tolerance-stacks/${r.id}`);
        return;
      }
      apply(r);
      message.success(done);
    } catch (e) {
      message.error((e as Error).message);
    }
  };

  const confirm = async () => {
    if (dirty && !(await save())) return;
    await post("confirm", "已確認公差分析");
  };

  const remove = async () => {
    try {
      await api(`/api/tolerance-stacks/${s.id}`, { method: "DELETE" });
      message.success("已刪除");
      router.push("/tolerance-stacks");
    } catch (e) {
      message.error((e as Error).message);
    }
  };

  const shown = editable ? calc : { ...s.calc, contributions: s.items?.map((it) => it.contribution ?? null) };
  const verdict = editable ? { status: s.status, result: calc.result } : s;

  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Card
        title={
          <Space wrap>
            <span>
              {s.number} {s.title}
            </span>
            <TsResultTag s={verdict} />
            <TsStatusTag s={s} />
          </Space>
        }
        extra={
          <Space wrap>
            {editable && (
              <>
                <Button icon={<SaveOutlined />} loading={saving} disabled={!dirty} onClick={save} data-testid="ts-save">
                  儲存
                </Button>
                <Popconfirm
                  title="確認這張公差分析？"
                  description="會記下組立與各零件目前的發行版次；之後改版發行會標示需重新確認。"
                  onConfirm={confirm}
                  disabled={!rows.length || calc.result === "fail"}
                >
                  <Button type="primary" icon={<CheckCircleOutlined />} disabled={!rows.length || calc.result === "fail"} data-testid="ts-confirm">
                    確認
                  </Button>
                </Popconfirm>
              </>
            )}
            {s.can_reopen && (
              <Button onClick={() => post("reopen", "已重新開啟")} data-testid="ts-reopen">
                重新開啟
              </Button>
            )}
            {canEdit(user) && (
              <Button icon={<CopyOutlined />} onClick={() => post("copy", "")} data-testid="ts-copy">
                複製
              </Button>
            )}
            <Button icon={<DownloadOutlined />} href={`/api/tolerance-stacks/${s.id}/export.xlsx`} data-testid="ts-export">
              匯出
            </Button>
            {s.can_delete && (
              <Popconfirm title="刪除這張公差分析？" onConfirm={remove}>
                <Button danger>刪除</Button>
              </Popconfirm>
            )}
          </Space>
        }
      >
        {s.stale && (
          <Alert
            type="warning"
            showIcon
            style={{ marginBottom: 12 }}
            data-testid="ts-stale"
            message="確認後有文件改版發行，請檢查尺寸是否仍正確，再重新開啟並確認"
            description={
              <ul style={{ margin: 0, paddingInlineStart: 18 }}>
                {s.changes.map((c) => (
                  <li key={c.document_id}>
                    <Link href={`/documents/${c.document_id}`}>{c.text}</Link>　{c.title}
                  </li>
                ))}
              </ul>
            }
          />
        )}
        {editable && calc.result === "fail" && (
          <Alert type="error" showIcon style={{ marginBottom: 12 }} message="RSS 範圍也超出設計要求，判定為不合格；請調整尺寸或公差後再確認" />
        )}
        <Descriptions size="small" column={{ xs: 1, md: 2 }} bordered>
          <Descriptions.Item label="組立">
            <Link href={`/documents/${s.document.id}?tab=ts`}>
              {s.document.doc_number} {s.document.title}
            </Link>
            {s.document.released_revision ? `（最新發行 ${s.document.released_revision} 版）` : "（未發行）"}
          </Descriptions.Item>
          <Descriptions.Item label="專案">{s.project ? `${s.project.code} ${s.project.name}` : "—"}</Descriptions.Item>
          <Descriptions.Item label="標題">
            {editable ? <Input value={header.title} maxLength={255} onChange={(e) => change({ title: e.target.value })} /> : s.title}
          </Descriptions.Item>
          <Descriptions.Item label="設計要求">
            {editable ? (
              <Space>
                <InputNumber
                  value={header.req_lower}
                  step={0.01}
                  placeholder="下限"
                  style={{ width: 110 }}
                  onChange={(v) => change({ req_lower: v ?? null })}
                  data-testid="ts-edit-lower"
                />
                ～
                <InputNumber
                  value={header.req_upper}
                  step={0.01}
                  placeholder="上限"
                  style={{ width: 110 }}
                  onChange={(v) => change({ req_upper: v ?? null })}
                  data-testid="ts-edit-upper"
                />
                <Input value={header.unit} maxLength={16} style={{ width: 64 }} onChange={(e) => change({ unit: e.target.value })} />
              </Space>
            ) : s.req_lower === null && s.req_upper === null ? (
              "未設定"
            ) : (
              `${s.req_lower ?? "−∞"} ～ ${s.req_upper ?? "+∞"} ${s.unit}`
            )}
          </Descriptions.Item>
          <Descriptions.Item label="建立人">
            {s.created_by?.display_name ?? "—"}　{dayjs(s.created_at).format("YYYY-MM-DD")}
          </Descriptions.Item>
          <Descriptions.Item label="確認">
            {s.confirmed_by ? (
              <>
                {s.confirmed_by.display_name}　{dayjs(s.confirmed_at).format("YYYY-MM-DD HH:mm")}
                {s.confirmed_revision && `（組立 ${s.confirmed_revision} 版）`}
              </>
            ) : (
              "—"
            )}
          </Descriptions.Item>
          <Descriptions.Item label="說明" span={2}>
            {editable ? (
              <Input.TextArea
                value={header.description}
                autoSize={{ minRows: 2, maxRows: 6 }}
                placeholder="例：封閉尺寸為軸承外環端面到軸承座蓋的軸向間隙，正值為間隙"
                onChange={(e) => change({ description: e.target.value })}
              />
            ) : (
              <Typography.Paragraph style={{ whiteSpace: "pre-wrap", margin: 0 }}>{s.description || "—"}</Typography.Paragraph>
            )}
          </Descriptions.Item>
        </Descriptions>
      </Card>
      <Row gutter={[16, 16]}>
        <Col span={24}>
          <Card size="small" title={`尺寸鏈（${rows.length} 項）`} extra={<Typography.Text type="secondary">＋ 使封閉尺寸變大，− 使它變小</Typography.Text>}>
            <ToleranceStackEditor
              rows={rows}
              editable={editable}
              unit={header.unit}
              contributions={shown.contributions}
              onChange={(r) => {
                setRows(r);
                setDirty(true);
              }}
            />
          </Card>
        </Col>
        <Col span={24}>
          <TsResultCard
            calc={shown}
            labels={rows.map((r) => r.label)}
            reqLower={editable ? header.req_lower : s.req_lower}
            reqUpper={editable ? header.req_upper : s.req_upper}
            unit={header.unit}
            live={editable && dirty}
          />
        </Col>
      </Row>
    </Space>
  );
}
