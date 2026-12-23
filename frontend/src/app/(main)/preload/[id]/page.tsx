"use client";

import { useParams } from "next/navigation";
import PreloadView from "@/components/preload/PreloadView";

export default function PreloadPage() {
  const { id } = useParams<{ id: string }>();
  return <PreloadView id={Number(id)} />;
}
