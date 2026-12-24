"use client";

import { useParams } from "next/navigation";
import LubeView from "@/components/lube/LubeView";

export default function LubeRecordPage() {
  const { id } = useParams<{ id: string }>();
  return <LubeView id={Number(id)} />;
}
