// 把 STEP 讀檔用的 WebAssembly 複製到 public/，讓瀏覽器可以載入
import { copyFileSync, existsSync, mkdirSync } from "node:fs";

const src = "node_modules/occt-import-js/dist/occt-import-js.wasm";
if (existsSync(src)) {
  mkdirSync("public", { recursive: true });
  copyFileSync(src, "public/occt-import-js.wasm");
}
