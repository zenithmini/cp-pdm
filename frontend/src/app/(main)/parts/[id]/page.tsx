"use client";

import { ArrowLeftOutlined, EditOutlined } from "@ant-design/icons";
import { App, Button, Card, Descriptions, Space, Spin, Tag } from "antd";
import dayjs from "dayjs";
import Link from "next/link";
import TranslationCard from "@/components/TranslationCard";
import ErpStatusTag from "@/components/ErpStatusTag";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import DocMachines from "@/components/DocMachines";
import LifecycleTag from "@/components/LifecycleTag";
import PartDocuments from "@/components/PartDocuments";
import PartLifecycleCard from "@/components/PartLifecycleCard";
import WhereUsed from "@/components/WhereUsed";
import PartFormModal from "@/components/PartFormModal";
import PreferenceModal from "@/components/PreferenceModal";
import PreferenceTag from "@/components/PreferenceTag";
import AiSuggestions from "@/components/ai/AiSuggestions";
import SimilarItems from "@/components/ai/SimilarItems";
import { api, formatSpec, PART_STATUS, STD_STATUS, type Part, type PartClass, type Vendor } from "@/lib/api";
import { Can, canEdit, useCurrentUser } from "@/lib/session";

export default function PartPage() {
  const { id } = useParams<{ id: string }>();
  const user = useCurrentUser();
  const { message } = App.useApp();
  const [part, setPart] = useState<Part | null>(null);
  const [classes, setClasses] = useState<PartClass[]>([]);
  const [vendors, setVendors] = useState<Vendor[]>([]);
  const [editing, setEditing] = useState(false);
  const [marking, setMarking] = useState(false);

  const load = useCallback(async () => setPart(await api<Part>(`/api/parts/${id}`)), [id]);

  useEffect(() => {
    load().catch((e) => message.error(e.message));
    api<PartClass[]>("/api/part-classes").then(setClasses);
    api<Vendor[]>("/api/vendors").then(setVendors);
  }, [load, message]);

  if (!part) return <Spin />;
  const editable = canEdit(user);

  return (
    <Space direction="vertical" size={16} style={{ width: "100%" }}>
      <Link href="/parts">
        <ArrowLeftOutlined /> 回外購件庫
      </Link>
      <Card
        title={
          <Space>
            <span>{part.part_number}</span>
            <span>{part.name}</span>
            <Tag color={PART_STATUS[part.status].color}>{PART_STATUS[part.status].label}</Tag>
            <PreferenceTag mark={part} testid="part-pref" />
            <LifecycleTag lifecycle={part.lifecycle} testid="part-lc" />
          </Space>
        }
        extra={
          <Space>
            {user.role === "admin" && (
              <Button onClick={() => setMarking(true)} data-testid="part-mark">
                優選／限用
              </Button>
            )}
            {editable && (
              <Button icon={<EditOutlined />} onClick={() => setEditing(true)}>
                編輯
              </Button>
            )}
          </Space>
        }
      >
        <Descriptions column={{ xs: 1, md: 2, xl: 3 }} size="small">
          <Descriptions.Item label="廠牌">{part.manufacturer || "—"}</Descriptions.Item>
          <Descriptions.Item label="型號">{part.model_no || "—"}</Descriptions.Item>
          <Descriptions.Item label="分類">{part.part_class?.name ?? "—"}</Descriptions.Item>
          <Descriptions.Item label="標準件">
            <Tag color={STD_STATUS[part.std_status ?? "unchecked"].color} data-testid="part-std-status">
              {STD_STATUS[part.std_status ?? "unchecked"].label}
            </Tag>
            {part.std_status === "nonstandard" && part.std_reason}
          </Descriptions.Item>
          <Descriptions.Item label="主要供應商">{part.vendor ? `${part.vendor.code} ${part.vendor.name}` : "—"}</Descriptions.Item>
          <Descriptions.Item label="參考單價">
            {part.unit_price != null ? `${part.unit_price.toLocaleString()} ${part.currency}` : "—"}
          </Descriptions.Item>
          <Descriptions.Item label="交期">{part.lead_time_days != null ? `${part.lead_time_days} 天` : "—"}</Descriptions.Item>
          <Descriptions.Item label="重量">{part.weight != null ? `${part.weight} kg` : "—"}</Descriptions.Item>
          <Descriptions.Item label="單位">{part.unit}</Descriptions.Item>
          <Descriptions.Item label="使用">{part.uses ? `用在 ${part.uses} 個組立` : "尚未用在 BOM"}</Descriptions.Item>
          {part.preference && part.preference !== "normal" && (
            <Descriptions.Item label={part.preference === "restricted" ? "限用原因" : "優選說明"}>
              {part.preference_note || "—"}
              {part.alt_number ? `；建議改用 ${part.alt_number}` : ""}
            </Descriptions.Item>
          )}
          <Descriptions.Item label="ERP 同步">
            <ErpStatusTag erp={part.erp} />
          </Descriptions.Item>
          <Descriptions.Item label="建立">
            {part.created_by.display_name}・{dayjs(part.created_at).format("YYYY-MM-DD")}
          </Descriptions.Item>
          {part.notes && (
            <Descriptions.Item label="備註" span={3}>
              {part.notes}
            </Descriptions.Item>
          )}
        </Descriptions>
      </Card>

      <PartLifecycleCard partId={part.id} editable={canEdit(user, "change")} onChanged={() => load()} />

      <Can module="documents">
        <TranslationCard kind="part" id={part.id} editable={canEdit(user, "documents")} />
      </Can>

      {part.part_class && part.part_class.spec_fields.length > 0 && (
        <Card title="規格">
          <Descriptions column={{ xs: 1, md: 2, xl: 4 }} size="small" bordered>
            {part.part_class.spec_fields.map((f) => (
              <Descriptions.Item key={f.key} label={f.label}>
                {formatSpec(f, part.specs[f.key])}
              </Descriptions.Item>
            ))}
          </Descriptions>
        </Card>
      )}

      <AiSuggestions targetType="part" targetId={part.id} editable={editable} onApplied={() => load()} />

      <Card title="相關文件（規格書、3D 模型）">
        <PartDocuments part={part} editable={editable} onChange={setPart} />
      </Card>

      <Can module="documents">
        <Card title="被引用（用到這個外購件的組立）">
          <WhereUsed partId={part.id} />
        </Card>
      </Can>

      <Can module="production">
        <Card title="出貨機台（實際組態用到這個外購件）">
          <DocMachines partId={part.id} />
        </Card>
      </Can>

      <Card title="相似外購件">
        <SimilarItems kind="part" id={part.id} />
      </Card>

      <PreferenceModal
        kind="part"
        target={marking ? { id: part.id, number: part.part_number, name: part.name, preference: part.preference, preference_note: part.preference_note, alt_number: part.alt_number } : null}
        onClose={() => setMarking(false)}
        onSaved={() => load()}
      />
      <PartFormModal
        part={part}
        open={editing}
        classes={classes}
        vendors={vendors}
        onClose={() => setEditing(false)}
        onSaved={(p) => {
          setEditing(false);
          setPart(p);
        }}
      />
    </Space>
  );
}
