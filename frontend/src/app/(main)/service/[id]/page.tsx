"use client";

import { ArrowLeftOutlined, TabletOutlined } from "@ant-design/icons";
import { Button, Space } from "antd";
import Link from "next/link";
import { useParams } from "next/navigation";
import ServiceOrderView from "@/components/ServiceOrderView";

export default function ServiceOrderPage() {
  const { id } = useParams<{ id: string }>();
  return (
    <Space direction="vertical" size="middle" style={{ width: "100%" }}>
      <Space>
        <Link href="/service">
          <Button icon={<ArrowLeftOutlined />}>服務工單</Button>
        </Link>
        <Button icon={<TabletOutlined />} href={`/shop?so=${id}`} target="_blank">
          用車間平板開啟
        </Button>
      </Space>
      <ServiceOrderView id={Number(id)} />
    </Space>
  );
}
