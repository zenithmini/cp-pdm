"use client";

import { FilePdfOutlined, FileZipOutlined } from "@ant-design/icons";
import { Button, Card, Descriptions, List, Result, Space, Spin, Typography } from "antd";
import dayjs from "dayjs";
import { useParams } from "next/navigation";
import { useEffect, useState } from "react";
import type { ShipPublic } from "@/lib/api";

// P84：外銷機台依文件包語言顯示（英文、簡體；雙語時並列）
const TEXT: Record<string, { en: string; cn: string }> = {
  出貨文件: { en: "Shipping Documents", cn: "出货文件" },
  機台: { en: "Machine", cn: "机台" },
  機種: { en: "Model", cn: "机种" },
  客戶: { en: "Customer", cn: "客户" },
  出貨日期: { en: "Shipping Date", cn: "出货日期" },
  文件包編號: { en: "Package No.", cn: "文件包编号" },
  品保核准: { en: "QA Approval", cn: "品保核准" },
  連結有效至: { en: "Link Valid Until", cn: "链接有效至" },
  下載合併PDF: { en: "Download PDF", cn: "下载合并 PDF" },
  頁: { en: "pages", cn: "页" },
  下載zip: { en: "Download ZIP (individual files and Excel)", cn: "下载 zip（含个别文件与 Excel）" },
  文件內容: { en: "Contents", cn: "文件内容" },
  保存: {
    en: "Please keep these documents. Contact our sales or service staff if you have any questions.",
    cn: "请妥善保存本文件；如有疑问请与原厂业务或服务人员联络。",
  },
};
const ZH: Record<string, string> = {
  下載合併PDF: "下載合併 PDF",
  頁: "頁",
  下載zip: "下載 zip（含個別檔案與 Excel）",
  保存: "請妥善保存本文件；如有疑問請與原廠業務或服務人員聯絡。",
};

function translator(lang: string | undefined, bilingual: boolean | undefined) {
  return (k: string) => {
    const zh = ZH[k] ?? k;
    const t = lang === "en" ? TEXT[k]?.en : lang === "zh-CN" ? TEXT[k]?.cn : undefined;
    if (!t) return zh;
    return bilingual && t !== zh ? `${t}／${zh}` : t;
  };
}

/** 客戶出貨文件包（P76）：免登入，下載合併 PDF 或 zip。 */
export default function ShipPackagePublicPage() {
  const { token } = useParams<{ token: string }>();
  const base = `/api/public/sp/${encodeURIComponent(token)}`;
  const [data, setData] = useState<ShipPublic | null>(null);
  const [error, setError] = useState<{ status: number; text: string } | null>(null);

  useEffect(() => {
    fetch(base, { credentials: "omit" })
      .then(async (res) => {
        const body = await res.json().catch(() => null);
        if (!res.ok) throw Object.assign(new Error(typeof body?.detail === "string" ? body.detail : "連結無效"), { status: res.status });
        setData(body as ShipPublic);
      })
      .catch((e) => setError({ status: e.status ?? 0, text: e.message === "Failed to fetch" ? "連不到伺服器，請確認網路連線" : e.message }));
  }, [base]);

  const wrap = (node: React.ReactNode, company?: string) => (
    <div style={{ minHeight: "100vh", background: "#f5f5f5", padding: "24px 12px" }}>
      <div style={{ maxWidth: 820, margin: "0 auto" }}>
        <Typography.Title level={5} type="secondary" style={{ marginTop: 0 }}>
          {company || "出貨文件"}
        </Typography.Title>
        {node}
      </div>
    </div>
  );

  if (error) {
    const expired = error.status === 410;
    return wrap(
      <div data-testid="sp-error">
        <Result
          status={expired ? "warning" : error.status === 429 ? "info" : "404"}
          title={error.text}
          subTitle={expired ? "請與原廠業務聯絡，重新提供下載連結。" : "請確認連結完整；若連結已停用，請與原廠業務聯絡。"}
        />
      </div>,
    );
  }
  if (!data) return wrap(<Spin />);
  const t = translator(data.lang, data.bilingual);

  return wrap(
    <Space direction="vertical" size={12} style={{ width: "100%" }} data-testid="sp-view">
      <Card>
        <Typography.Title level={4} style={{ marginTop: 0 }}>
          {t("機台")} {data.serial} {t("出貨文件")}
        </Typography.Title>
        <Descriptions column={{ xs: 1, sm: 2 }} size="small">
          <Descriptions.Item label={t("機種")}>{data.model}</Descriptions.Item>
          <Descriptions.Item label={t("客戶")}>{data.customer || "—"}</Descriptions.Item>
          <Descriptions.Item label={t("出貨日期")}>{data.shipped_on ?? "—"}</Descriptions.Item>
          <Descriptions.Item label={t("文件包編號")}>{data.number}</Descriptions.Item>
          <Descriptions.Item label={t("品保核准")}>{data.approved_at ? dayjs(data.approved_at).format("YYYY-MM-DD") : "—"}</Descriptions.Item>
          <Descriptions.Item label={t("連結有效至")}>{data.expires_on ?? "—"}</Descriptions.Item>
        </Descriptions>
        <Space wrap style={{ marginTop: 12 }}>
          <Button type="primary" size="large" icon={<FilePdfOutlined />} href={`${base}/pdf`} data-testid="sp-pdf">
            {t("下載合併PDF")}（{data.pages} {t("頁")}）
          </Button>
          <Button size="large" icon={<FileZipOutlined />} href={`${base}/zip`} data-testid="sp-zip">
            {t("下載zip")}
          </Button>
        </Space>
      </Card>
      <Card title={t("文件內容")} size="small">
        <List
          size="small"
          dataSource={data.contents}
          renderItem={(c, i) => (
            <List.Item>
              <span>
                {i + 1}. {c.label}
              </span>
              <Typography.Text type="secondary">{c.note}</Typography.Text>
            </List.Item>
          )}
        />
      </Card>
      <Typography.Text type="secondary">{t("保存")}</Typography.Text>
    </Space>,
    data.company,
  );
}
