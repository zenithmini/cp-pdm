"use client";

import { CheckCircleOutlined, DownloadOutlined, SaveOutlined } from "@ant-design/icons";
import { Alert, App, Button, Card, Descriptions, Input, InputNumber, Popconfirm, Space, Tag, Tooltip, Typography } from "antd";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import InspectionItemsEditor, { fromDrafts, toDrafts, type QcDraft } from "@/components/InspectionItemsEditor";
import { useGaugeOverride } from "@/components/Gauges";
import { InspectionCompleteModal } from "@/components/InspectionModals";
import LessonFromSource from "@/components/LessonFromSource";
import QualityFromSource from "@/components/QualityFromSource";
import QcResultTag from "@/components/QcResultTag";
import { api, QC_KINDS, type Inspection, type SpcDocLink } from "@/lib/api";
import { canEdit, useCurrentUser } from "@/lib/session";

export default function InspectionPage() {
  const { id } = useParams<{ id: string }>();
  const user = useCurrentUser();
  const router = useRouter();
  const { message } = App.useApp();
  const [x, setX] = useState<Inspection | null>(null);
  const [rows, setRows] = useState<QcDraft[]>([]);
  const [header, setHeader] = useState({ supplier: "", lot_no: "", sample_size: 1, note: "" });
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [completing, setCompleting] = useState(false);
  const withOverride = useGaugeOverride(user.role === "admin");
  const [spcLinks, setSpcLinks] = useState<SpcDocLink[] | null>(null);

  const apply = useCallback((r: Inspection) => {
    setX(r);
    setRows(toDrafts(r.items ?? []));
    setHeader({ supplier: r.supplier, lot_no: r.lot_no, sample_size: r.sample_size, note: r.note });
    setDirty(false);
  }, []);

  const load = useCallback(() => {
    api<Inspection>(`/api/inspections/${id}`)
      .then(apply)
      .catch((e) => message.error(e.message));
  }, [id, apply, message]);
  useEffect(load, [load]);
  const docId = x?.document?.id;
  useEffect(() => {
    if (docId) api<SpcDocLink[]>(`/api/spc/by-document/${docId}`).then(setSpcLinks).catch(() => setSpcLinks(null));
  }, [docId]);

  const save = useCallback(async () => {
    if (!x) return null;
    setSaving(true);
    try {
      const r = await withOverride((reason) =>
        api<Inspection>(`/api/inspections/${x.id}`, {
          method: "PUT",
          json: { ...header, items: fromDrafts(rows, header.sample_size), ...(reason ? { gauge_override_reason: reason } : {}) },
        }),
      );
      apply(r);
      message.success("已儲存檢驗資料");
      return r;
    } catch (e) {
      message.error((e as Error).message);
      return null;
    } finally {
      setSaving(false);
    }
  }, [x, header, rows, apply, message, withOverride]);

  const sampleSize = header.sample_size || 1;
  const editable = !!x?.can_edit;

  if (!x) return <Card loading />;

  const post = async (path: string, done: string) => {
    try {
      const r = await api<Inspection>(`/api/inspections/${x.id}/${path}`, { method: "POST" });
      apply(r);
      message.success(done);
    } catch (e) {
      message.error((e as Error).message);
    }
  };

  const toEcr = async () => {
    try {
      const e = await api<{ id: number; number: string }>(`/api/inspections/${x.id}/ecr`, { method: "POST" });
      message.success(`已建立 ${e.number}`);
      router.push(`/changes/ecr/${e.id}`);
    } catch (err) {
      message.error((err as Error).message);
    }
  };

  const remove = async () => {
    try {
      await api(`/api/inspections/${x.id}`, { method: "DELETE" });
      message.success("已刪除檢驗單");
      router.push("/inspections");
    } catch (e) {
      message.error((e as Error).message);
    }
  };

  const startComplete = async () => {
    if (dirty) {
      const r = await save();
      if (!r) return;
    }
    setCompleting(true);
  };

  const ngResult = x.status === "completed" && (x.result === "fail" || x.result === "conditional");

  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Card
        title={
          <Space>
            <span>
              {x.number} {QC_KINDS[x.kind]}
            </span>
            <QcResultTag x={x} />
            {x.ecr && (
              <Link href={`/changes/ecr/${x.ecr.id}`}>
                <Tag color="purple">已轉 {x.ecr.number}</Tag>
              </Link>
            )}
          </Space>
        }
        extra={
          <Space wrap>
            {editable && (
              <>
                <Button icon={<SaveOutlined />} loading={saving} disabled={!dirty} onClick={save} data-testid="qc-save">
                  儲存
                </Button>
                <Tooltip title={x.summary.total === 0 && !rows.length ? "請先填寫檢驗項目" : ""}>
                  <Button type="primary" icon={<CheckCircleOutlined />} onClick={startComplete} disabled={!rows.length} data-testid="qc-complete">
                    完成檢驗
                  </Button>
                </Tooltip>
              </>
            )}
            {ngResult && canEdit(user) && !x.ecr && (
              <Popconfirm title="把 NG 項目轉成 ECR 草稿？" onConfirm={toEcr}>
                <Button danger data-testid="qc-ecr">
                  轉 ECR
                </Button>
              </Popconfirm>
            )}
            {ngResult && canEdit(user) && <LessonFromSource sourceType="inspection" sourceId={x.id} label="轉成設計經驗" />}
            {ngResult && <QualityFromSource sourceType="inspection" sourceId={x.id} />}
            {x.can_reopen && (
              <Button onClick={() => post("reopen", "已重新開啟")} data-testid="qc-reopen">
                重新開啟
              </Button>
            )}
            {(user.role === "admin" || editable) && (
              <Popconfirm title="刪除這張檢驗單？" onConfirm={remove}>
                <Button danger type="text">
                  刪除
                </Button>
              </Popconfirm>
            )}
            <Button icon={<DownloadOutlined />} href={`/api/inspections/${x.id}/export.xlsx`} data-testid="qc-export">
              匯出檢驗報告
            </Button>
          </Space>
        }
      >
        {!x.version_released && (
          <Alert style={{ marginBottom: 12 }} type="warning" showIcon message="這張檢驗單依據的是未發行的版本" />
        )}
        {x.revision !== x.document.current_revision && (
          <Alert style={{ marginBottom: 12 }} type="info" showIcon message={`文件目前是 ${x.document.current_revision} 版；這張檢驗單依據 ${x.revision} 版`} />
        )}
        <Descriptions size="small" column={{ xs: 1, md: 3 }} data-testid="qc-info">
          <Descriptions.Item label="圖號">
            <Link href={`/documents/${x.document.id}?tab=qc`}>{x.version_number}</Link>
          </Descriptions.Item>
          <Descriptions.Item label="名稱">{x.document.title}</Descriptions.Item>
          <Descriptions.Item label="專案">{x.project ? `${x.project.code} ${x.project.name}` : "—"}</Descriptions.Item>
          <Descriptions.Item label="加工廠">
            {editable ? (
              <Input size="small" value={header.supplier} onChange={(e) => (setHeader({ ...header, supplier: e.target.value }), setDirty(true))} style={{ width: 180 }} />
            ) : (
              x.supplier || "—"
            )}
          </Descriptions.Item>
          <Descriptions.Item label="批號">
            {editable ? (
              <Input size="small" value={header.lot_no} onChange={(e) => (setHeader({ ...header, lot_no: e.target.value }), setDirty(true))} style={{ width: 140 }} />
            ) : (
              x.lot_no || "—"
            )}
          </Descriptions.Item>
          <Descriptions.Item label="批量／抽樣">
            {x.quantity ?? "—"} ／{" "}
            {editable ? (
              <InputNumber
                size="small"
                min={1}
                max={10}
                value={header.sample_size}
                onChange={(v) => (setHeader({ ...header, sample_size: v ?? 1 }), setDirty(true))}
                style={{ width: 64 }}
                data-testid="qc-samples"
              />
            ) : (
              x.sample_size
            )}
          </Descriptions.Item>
          <Descriptions.Item label="檢驗日期">{x.inspected_on ?? "—"}</Descriptions.Item>
          <Descriptions.Item label="檢驗人">{x.inspector?.display_name ?? "—"}</Descriptions.Item>
          <Descriptions.Item label="判定">
            <Space size={4}>
              <Typography.Text type="success">OK {x.summary.ok}</Typography.Text>
              <Typography.Text type={x.summary.ng ? "danger" : "secondary"}>NG {x.summary.ng}</Typography.Text>
              <Typography.Text type="secondary">未量 {x.summary.pending}</Typography.Text>
            </Space>
          </Descriptions.Item>
          {x.status === "completed" && (
            <Descriptions.Item label="判定說明" span={3}>
              {x.disposition || "—"}
              <Typography.Text type="secondary">
                {" "}
                （{x.completed_by?.display_name}，{x.completed_at?.slice(0, 10)}）
              </Typography.Text>
            </Descriptions.Item>
          )}
        </Descriptions>
      </Card>

      <Card title={`檢驗項目（${rows.length}）`} size="small" extra={dirty && <Tag color="orange">尚未儲存</Tag>}>
        <InspectionItemsEditor
          rows={rows}
          sampleSize={sampleSize}
          editable={editable}
          onChange={(r) => {
            setRows(r);
            setDirty(true);
          }}
          spc={x.status === "completed" && spcLinks && docId ? { links: spcLinks, documentId: docId, canCreate: canEdit(user) } : undefined}
        />
      </Card>

      <InspectionCompleteModal
        x={x}
        open={completing}
        onClose={() => setCompleting(false)}
        onDone={(r) => {
          setCompleting(false);
          apply(r);
        }}
      />
    </Space>
  );
}
