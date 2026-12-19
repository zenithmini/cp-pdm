"use client";

import { Image } from "antd";
import Link from "next/link";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

/** 說明文章的 Markdown 顯示：站內連結用 Next 連結、圖片可放大、表格加框線 */
export default function HelpMarkdown({ body }: { body: string }) {
  return (
    <div className="help-md">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          a: ({ href, children }) =>
            href && href.startsWith("/") ? (
              <Link href={href}>{children}</Link>
            ) : (
              <a href={href} target="_blank" rel="noreferrer">
                {children}
              </a>
            ),
          img: ({ src, alt }) => (
            <Image src={typeof src === "string" ? src : undefined} alt={alt ?? ""} style={{ maxWidth: "100%", border: "1px solid #f0f0f0" }} />
          ),
        }}
      >
        {body}
      </ReactMarkdown>
      <style>{`
        .help-md { line-height: 1.75; font-size: 14px; }
        .help-md h1, .help-md h2, .help-md h3 { margin: 20px 0 8px; font-weight: 600; }
        .help-md h2 { font-size: 18px; } .help-md h3 { font-size: 16px; }
        .help-md h2:first-child, .help-md h3:first-child { margin-top: 0; }
        .help-md p, .help-md ul, .help-md ol { margin: 0 0 10px; }
        .help-md ul, .help-md ol { padding-left: 22px; }
        .help-md table { border-collapse: collapse; margin: 8px 0 14px; width: 100%; }
        .help-md th, .help-md td { border: 1px solid #e8e8e8; padding: 6px 10px; text-align: left; vertical-align: top; }
        .help-md th { background: #fafafa; font-weight: 600; }
        .help-md code { background: #f5f5f5; padding: 1px 5px; border-radius: 4px; font-size: 13px; }
        .help-md pre { background: #f5f5f5; padding: 10px 12px; border-radius: 6px; overflow-x: auto; }
        .help-md pre code { padding: 0; background: none; }
        .help-md blockquote { margin: 10px 0; padding: 6px 12px; border-left: 4px solid #91caff; background: #f0f7ff; color: rgba(0,0,0,0.75); }
        .help-md blockquote p { margin: 0; }
      `}</style>
    </div>
  );
}
