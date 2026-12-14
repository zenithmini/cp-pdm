"use client";

import { Input, Tooltip } from "antd";
import { api, type FitParse } from "@/lib/api";

const hasFit = (t: string) => /\d\s*(JS|js|[A-HJKMNPRSTUa-hjkmnprstu])\d{1,2}/.test(t);

/** 「20H7」「Ø20 h6」→ 公稱與上下公差（mm）；不是配合寫法回傳 null，看不懂時丟出錯誤。 */
export async function fitToTol(text: string): Promise<{ nominal: string; upper_tol: string; lower_tol: string } | null> {
  if (!hasFit(text)) return null;
  const p = await api<FitParse>(`/api/fits/parse?text=${encodeURIComponent(text)}`);
  if (p.nominal === undefined) throw new Error("公稱欄只能寫單一公差，例如 20H7");
  return { nominal: String(p.nominal), upper_tol: String(p.upper_tol), lower_tol: String(p.lower_tol) };
}

/** 檢驗項目、尺寸鏈共用的公稱輸入：可以直接寫「20H7」，離開欄位時依 ISO 286 換算上下公差（上下公差已填時保留）。 */
export default function FitNominalInput({
  value,
  readOnly,
  onChange,
  onConvert,
  onError,
  testid,
}: {
  value: string;
  readOnly?: boolean;
  onChange: (v: string) => void;
  onConvert: (t: { nominal: string; upper_tol: string; lower_tol: string }) => void;
  onError: (msg: string) => void;
  testid?: string;
}) {
  return (
    <Tooltip title={readOnly ? undefined : "可寫 20H7、Ø20 h6，自動換算上下公差"} mouseEnterDelay={0.6}>
      <Input
        size="small"
        value={value}
        readOnly={readOnly}
        onChange={(e) => onChange(e.target.value)}
        onBlur={async () => {
          if (readOnly) return;
          try {
            const t = await fitToTol(value);
            if (t) onConvert(t);
          } catch (e) {
            onError((e as Error).message);
          }
        }}
        data-testid={testid}
      />
    </Tooltip>
  );
}

/** 貼上的多列：公稱欄是配合寫法時換算（上下公差已填的列只換公稱）；看不懂的列保留原字，儲存時後端會再檢查。 */
export async function convertFitRows<T extends { nominal: string; upper_tol: string; lower_tol: string }>(rows: T[]): Promise<T[]> {
  return Promise.all(
    rows.map(async (r) => {
      try {
        const t = await fitToTol(r.nominal);
        if (!t) return r;
        const keep = r.upper_tol.trim() !== "" || r.lower_tol.trim() !== "";
        return { ...r, nominal: t.nominal, ...(keep ? {} : { upper_tol: t.upper_tol, lower_tol: t.lower_tol }) };
      } catch {
        return r;
      }
    }),
  );
}
