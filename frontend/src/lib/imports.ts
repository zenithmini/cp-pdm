/** P67 舊圖匯入精靈共用。 */

export const IMPORT_STATUS: Record<string, { color: string; label: string }> = {
  draft: { color: "default", label: "設定中" },
  analyzing: { color: "processing", label: "分析中" },
  ready: { color: "blue", label: "預覽中" },
  running: { color: "processing", label: "匯入中" },
  done: { color: "green", label: "已完成" },
  cancelled: { color: "orange", label: "已取消" },
  failed: { color: "red", label: "失敗" },
};

export function fmtSize(n: number) {
  if (n >= 1 << 30) return `${(n / (1 << 30)).toFixed(1)} GB`;
  if (n >= 1 << 20) return `${(n / (1 << 20)).toFixed(1)} MB`;
  if (n >= 1 << 10) return `${(n / (1 << 10)).toFixed(0)} KB`;
  return `${n} B`;
}

export const ACTION_TAG: Record<string, { color: string; label: string }> = {
  new: { color: "blue", label: "新文件" },
  revision: { color: "purple", label: "新版次" },
  skip: { color: "default", label: "已匯入" },
  excluded: { color: "default", label: "排除" },
};

export const TYPE_LABEL: Record<string, string> = { model_3d: "3D", drawing_2d: "2D 圖面", other: "其他" };

export const ROW_STATUS: Record<string, { color: string; label: string }> = {
  pending: { color: "default", label: "待匯入" },
  done: { color: "green", label: "已匯入" },
  skipped: { color: "default", label: "跳過" },
  error: { color: "red", label: "失敗" },
};
