"use client";

import { QuestionCircleOutlined } from "@ant-design/icons";
import { App, Button, Drawer, Space, Spin, Tooltip, Typography } from "antd";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useState } from "react";
import HelpMarkdown from "@/components/HelpMarkdown";
import { api, type HelpArticle, type HelpArticleRow } from "@/lib/api";

/** 頁首「這頁怎麼用」：依目前頁面找對應的說明文章，沒有時開說明中心 */
export default function HelpButton() {
  const pathname = usePathname();
  const router = useRouter();
  const { message } = App.useApp();
  const [loading, setLoading] = useState(false);
  const [article, setArticle] = useState<HelpArticle | null>(null);

  const open = async () => {
    setLoading(true);
    try {
      const r = await api<{ article: HelpArticleRow | null }>(`/api/help/for-path?path=${encodeURIComponent(pathname)}`);
      if (!r.article) {
        router.push("/help");
        return;
      }
      setArticle(await api<HelpArticle>(`/api/help/${r.article.slug}`));
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setLoading(false);
    }
  };

  return (
    <>
      <Tooltip title="這頁怎麼用" open={article || loading ? false : undefined}>
        <Button type="text" icon={loading ? <Spin size="small" /> : <QuestionCircleOutlined />} onClick={open} data-testid="help-button" aria-label="這頁怎麼用" />
      </Tooltip>
      <Drawer
        open={!!article}
        width={640}
        onClose={() => setArticle(null)}
        title={article?.title}
        extra={
          article && (
            <Link href={`/help?a=${article.slug}`} onClick={() => setArticle(null)}>
              在說明中心開啟
            </Link>
          )
        }
      >
        {article && (
          <Space direction="vertical" style={{ width: "100%" }}>
            <HelpMarkdown body={article.body} />
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              更多教學請到 <Link href="/help" onClick={() => setArticle(null)}>說明中心</Link>
            </Typography.Text>
          </Space>
        )}
      </Drawer>
    </>
  );
}
