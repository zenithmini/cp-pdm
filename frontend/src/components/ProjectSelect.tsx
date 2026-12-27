"use client";

import { Select, type SelectProps } from "antd";
import type { Project } from "@/lib/api";
import { projectOptions } from "@/lib/projects";

/** 新增、修改資料時選專案：不列已結案的；原本就選在已結案專案的會留著，畫面才不會只剩編號。 */
export default function ProjectSelect({ projects, value, ...rest }: Omit<SelectProps, "options"> & { projects: Project[] }) {
  const keep = value == null ? [] : Array.isArray(value) ? value : [value];
  return <Select showSearch optionFilterProp="label" {...rest} value={value} options={projectOptions(projects, keep)} />;
}
