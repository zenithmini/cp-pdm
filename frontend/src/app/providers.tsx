"use client";

import { App, ConfigProvider } from "antd";
import zhTW from "antd/locale/zh_TW";
import dayjs from "dayjs";
import "dayjs/locale/zh-tw";

dayjs.locale("zh-tw");

export default function Providers({ children }: { children: React.ReactNode }) {
  return (
    <ConfigProvider locale={zhTW} theme={{ token: { colorPrimary: "#1f5fa8", borderRadius: 6 } }}>
      <App>{children}</App>
    </ConfigProvider>
  );
}
