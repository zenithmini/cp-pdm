import type { Locale } from "antd/es/locale";
import zhTW from "antd/locale/zh_TW";

const type = "${label}的格式不正確";

/** antd 內建的 zh_TW 夾雜非台灣用語（條/頁、數據、字符、點擊…），在這裡改掉。 */
const locale: Locale = {
  ...zhTW,
  Pagination: { ...zhTW.Pagination, items_per_page: "筆／頁", page_size: "每頁筆數" },
  Table: {
    ...zhTW.Table,
    filterTitle: "篩選",
    filterReset: "清除",
    filterEmptyText: "沒有可篩選的項目",
    filterSearchPlaceholder: "搜尋篩選項目",
    emptyText: "沒有資料",
    selectNone: "全部取消",
    selectionAll: "選取全部資料",
    expand: "展開",
    collapse: "收合",
    triggerDesc: "按一下由大到小排序",
    triggerAsc: "按一下由小到大排序",
  },
  Transfer: { ...zhTW.Transfer!, remove: "刪除", removeCurrent: "刪除本頁", removeAll: "刪除全部", selectCurrent: "全選本頁", selectAll: "全選", selectInvert: "反向選取本頁" },
  Upload: { ...zhTW.Upload, uploading: "上傳中…", previewFile: "預覽檔案", downloadFile: "下載檔案" },
  Empty: { description: "沒有資料" },
  Icon: { icon: "圖示" },
  Text: { ...zhTW.Text, copied: "已複製", collapse: "收合" },
  Form: {
    optional: "（選填）",
    defaultValidateMessages: {
      ...zhTW.Form!.defaultValidateMessages,
      default: "${label}不正確",
      required: "請填寫${label}",
      enum: "${label}必須是下列其中一個：${enum}",
      whitespace: "${label}不能只有空白",
      date: { format: "${label}的日期格式不正確", parse: "${label}無法轉換成日期", invalid: "${label}不是有效的日期" },
      types: {
        string: type, method: type, array: type, object: type, number: type, date: type, boolean: type,
        integer: type, float: type, regexp: type, email: type, url: type, hex: type,
      },
      string: { len: "${label}必須是 ${len} 個字", min: "${label}至少 ${min} 個字", max: "${label}最多 ${max} 個字", range: "${label}必須是 ${min}～${max} 個字" },
      pattern: { mismatch: "${label}的格式不正確" },
    },
  },
  QRCode: { ...zhTW.QRCode!, expired: "QR 碼已過期", refresh: "重新整理" },
  ColorPicker: { ...zhTW.ColorPicker!, presetEmpty: "沒有預設顏色", gradientColor: "漸層" },
};

export default locale;
