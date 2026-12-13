"use client";

import { StarFilled, StopOutlined } from "@ant-design/icons";
import { Tag, Tooltip } from "antd";
import Link from "next/link";
import { PREFERENCE, type ReuseMark } from "@/lib/api";

/** 優選（綠、星號）／限用（紅、禁止）標籤；一般不顯示。限用時滑過顯示原因與建議改用的料號。 */
export default function PreferenceTag({ mark, showNote = true, testid }: { mark: ReuseMark; showNote?: boolean; testid?: string }) {
  const p = mark.preference;
  if (!p || p === "normal") return null;
  const tag = (
    <Tag
      color={PREFERENCE[p].color}
      icon={p === "preferred" ? <StarFilled /> : <StopOutlined />}
      style={{ marginInlineEnd: 4 }}
      data-testid={testid}
    >
      {PREFERENCE[p].label}
    </Tag>
  );
  if (!showNote || (!mark.preference_note && !mark.alt_number)) return tag;
  const alt = mark.alt ?? null;
  return (
    <Tooltip
      title={
        <div>
          {mark.preference_note && <div>{mark.preference_note}</div>}
          {mark.alt_number && (
            <div>
              建議改用：
              {alt ? (
                <Link href={alt.link} style={{ color: "#91caff" }}>
                  {alt.number} {alt.name}
                </Link>
              ) : (
                mark.alt_number
              )}
            </div>
          )}
        </div>
      }
    >
      {tag}
    </Tooltip>
  );
}
