import type { Project, ProjectStatus } from "@/lib/api";

export const PROJECT_STATUS: Record<ProjectStatus, { label: string; color: string }> = {
  active: { label: "進行中", color: "blue" },
  paused: { label: "暫停", color: "gold" },
  closed: { label: "已結案", color: "default" },
};

const label = (p: Project) => `${p.code} ${p.name}${p.status === "paused" ? "（暫停）" : ""}`;

/** 新增、修改資料時的專案選單：不列已結案的；原本就選在已結案專案的（keep）要留著，否則畫面只剩編號。 */
export function projectOptions(projects: Project[], keep: unknown[] = []) {
  return projects
    .filter((p) => p.status !== "closed" || keep.includes(p.id))
    .map((p) => ({ value: p.id, label: p.status === "closed" ? `${p.code} ${p.name}（已結案）` : label(p) }));
}

/** 查詢條件的專案選單：已結案的另外放在最後一組，仍然查得到。 */
export function projectFilterOptions<V extends number | string = number>(projects: Project[], id: (n: number) => V = (n) => n as V) {
  const row = (p: Project) => ({ value: id(p.id), label: label(p) });
  const closed = projects.filter((p) => p.status === "closed");
  const rest = projects.filter((p) => p.status !== "closed").map(row);
  return closed.length ? [...rest, { label: "已結案", title: "已結案", options: closed.map(row) }] : rest;
}
