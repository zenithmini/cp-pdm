"use client";

import { useParams } from "next/navigation";
import ClampView from "@/components/clamp/ClampView";

export default function ClampTestPage() {
  const { id } = useParams<{ id: string }>();
  return <ClampView id={Number(id)} />;
}
