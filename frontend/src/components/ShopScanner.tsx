"use client";

import { Button, Modal, Typography } from "antd";
import { useEffect, useRef, useState } from "react";

interface Detector {
  detect(source: HTMLVideoElement): Promise<{ rawValue: string }[]>;
}
type DetectorCtor = new (opts: { formats: string[] }) => Detector;

/** 瀏覽器有沒有內建條碼辨識（Chrome／Edge／Android；iPad Safari 目前沒有）。 */
export function canScan(): boolean {
  return typeof window !== "undefined" && "BarcodeDetector" in window && !!navigator.mediaDevices?.getUserMedia;
}

/** 車間平板：用後鏡頭掃描圖面上的 QR 碼或條碼（P74）。不支援的裝置改用掃描槍或手動輸入。 */
export default function ShopScanner({ open, onClose, onCode }: { open: boolean; onClose: () => void; onCode: (code: string) => void }) {
  const video = useRef<HTMLVideoElement>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!open) return;
    let stream: MediaStream | null = null;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let stopped = false;
    setError("");
    (async () => {
      try {
        const Ctor = (window as unknown as { BarcodeDetector: DetectorCtor }).BarcodeDetector;
        const detector = new Ctor({ formats: ["qr_code", "code_128", "code_39", "data_matrix"] });
        stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" }, audio: false });
        if (stopped || !video.current) return;
        video.current.srcObject = stream;
        await video.current.play();
        const tick = async () => {
          if (stopped || !video.current) return;
          try {
            const found = await detector.detect(video.current);
            if (found[0]?.rawValue) {
              onCode(found[0].rawValue);
              return;
            }
          } catch {
            // 單一畫格辨識失敗就再試
          }
          timer = setTimeout(tick, 250);
        };
        tick();
      } catch (e) {
        setError((e as Error).name === "NotAllowedError" ? "沒有相機權限：請在瀏覽器設定允許使用相機。" : "無法開啟相機，請改用掃描槍或手動輸入。");
      }
    })();
    return () => {
      stopped = true;
      if (timer) clearTimeout(timer);
      stream?.getTracks().forEach((t) => t.stop());
    };
  }, [open, onCode]);

  return (
    <Modal open={open} onCancel={onClose} footer={null} width="min(720px, 96vw)" title="掃描 QR 碼" destroyOnClose>
      {error ? (
        <Typography.Paragraph type="danger" style={{ fontSize: 20 }}>
          {error}
        </Typography.Paragraph>
      ) : (
        <video ref={video} muted playsInline style={{ width: "100%", borderRadius: 8, background: "#000" }} />
      )}
      <Typography.Paragraph type="secondary">把圖面上的 QR 碼放進畫面中央，辨識到會自動開啟。</Typography.Paragraph>
      <Button size="large" block onClick={onClose}>
        取消
      </Button>
    </Modal>
  );
}
