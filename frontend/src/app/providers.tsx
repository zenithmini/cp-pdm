"use client";

import { App, ConfigProvider } from "antd";
import zhTW from "antd/locale/zh_TW";
import dayjs from "dayjs";
import "dayjs/locale/zh-tw";
import { brandTheme } from "@/lib/brand";

dayjs.locale("zh-tw");

export default function Providers({ children }: { children: React.ReactNode }) {
  return (
    <ConfigProvider locale={zhTW} theme={brandTheme}>
      <App>{children}</App>
    </ConfigProvider>
  );
}
