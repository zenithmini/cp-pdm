import { apiForm, type WiStep, type WiView3d } from "@/lib/api";
import type { Viewer3D } from "@/lib/viewer3d";

export type StepImage = Pick<WiStep, "image_key" | "image_url" | "image_w" | "image_h">;

/** 把 3D 截圖上傳成步驟圖（沿用指導書圖片上傳，PDF 與舊的平板版面不用改） */
export async function uploadShot(wiId: number, dataUrl: string): Promise<StepImage> {
  const blob = await (await fetch(dataUrl)).blob();
  const fd = new FormData();
  fd.append("file", new File([blob], "step.png", { type: "image/png" }));
  return apiForm<StepImage>(`/api/assembly/instructions/${wiId}/image`, fd);
}

/** 等畫面真的畫完（套用畫面後要等兩個 frame 再截圖） */
export function frames(n = 2): Promise<void> {
  return new Promise((ok) => {
    const go = (k: number) => (k <= 0 ? ok() : requestAnimationFrame(() => go(k - 1)));
    go(n);
  });
}

/** 截圖前去掉選取高亮 */
export async function shot(v: Viewer3D): Promise<string> {
  v.highlight(null);
  await frames();
  return v.screenshot();
}

/** 路徑最後一段的名稱（「RT250 組立#1/轉盤#1」→「轉盤」） */
export function pathTitle(path: string): string {
  const last = path.split("/").pop() ?? path;
  return last.replace(/#\d+$/, "").replace(/^_$/, "零件");
}

export function emptyView(): WiView3d {
  return { pos: [], target: [], hidden: [], highlight: [], explode: { f: 0, level: "top" }, section: null };
}

export function blankStep(seq: number): WiStep {
  return {
    seq, title: "", body: "", caution: "", tools: "", parts: "", image_key: "", image_url: null, image_w: 0, image_h: 0, checks: [],
    view3d: null, bom_items: [], fasteners: [],
  };
}
