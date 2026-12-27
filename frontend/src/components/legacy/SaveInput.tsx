"use client";

import { Input } from "antd";
import { useEffect, useRef, useState } from "react";

/** 離開欄位或按 Enter 才儲存；同一個值只送一次（按 Enter 之後離開欄位不會再送）。 */
export default function SaveInput({ value, onSave, disabled, placeholder, maxLength }: { value: string; onSave: (v: string) => void; disabled: boolean; placeholder: string; maxLength: number }) {
  const [v, setV] = useState(value);
  const sent = useRef(value);
  useEffect(() => {
    setV(value);
    sent.current = value;
  }, [value]);
  const save = () => {
    const x = v.trim();
    if (x === sent.current) return;
    sent.current = x;
    onSave(x);
  };
  return <Input value={v} disabled={disabled} placeholder={placeholder} maxLength={maxLength} onChange={(e) => setV(e.target.value)} onBlur={save} onPressEnter={save} />;
}
