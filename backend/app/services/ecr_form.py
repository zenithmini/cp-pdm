"""設計變更單（P106）：把 ECR 印成一張紙本格式，附線上簽核紀錄與紙本簽名欄。"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import ChangeRequest, ReviewRequest
from app.services import impact, pdf_brand, reports

STATUS = {"draft": "草稿", "in_review": "審核中", "approved": "已核准", "rejected": "已退回", "closed": "已結案", "returned": "退回修改"}
PRIORITY = {"low": "低", "normal": "一般", "high": "高", "urgent": "緊急"}
DECISION = {"approve": "同意", "reject": "不同意", "return_step": "退回前一關", "return_submitter": "退回修改"}


def ecr_pdf(db: Session, e: ChangeRequest) -> bytes:
    # 送審後以送審當時的版次與影響為準，改版後重印也不會變
    result = e.impact_snapshot or impact.for_ecr(db, e)
    pdf = pdf_brand.Simple(f"設計變更單　{e.number}")
    pdf.fields([
        ("名稱", e.title),
        ("狀態", f"{STATUS[e.status.value]}　優先：{PRIORITY.get(e.priority, e.priority)}"),
        ("專案", f"{e.project.code} {e.project.name}" if e.project else ""),
        ("提出", f"{e.raised_by.display_name}　{reports.local(e.created_at):%Y-%m-%d}"),
        ("變更原因", e.reason),
        ("變更前", e.before_text),
        ("變更後", e.after_text),
        ("變更內容說明", e.description),
    ])
    pdf.heading("受影響的圖面")
    docs = [[d["number"], d["title"], d["revision"]] for d in result["sources"]]
    pdf.table(["圖號", "名稱", "版次"], docs, [56, 104, 26], empty="尚未加入圖面")
    pdf.heading("影響摘要")
    s = result["summary"]
    names = (("parents", "上層組立"), ("top_assemblies", "最上層組立"), ("projects", "專案"),
             ("recipients", "收過圖的單位"), ("transmittals", "發圖單"), ("suggestions", "建議一併檢查的文件"))
    pdf.text("　".join(f"{label} {s.get(k, 0)}" for k, label in names))
    if e.ai_summary and e.ai_summary.get("text"):
        pdf.text(e.ai_summary["text"])
    if e.notices:
        pdf.heading("變更通知（ECN）")
        pdf.text("、".join(f"{n.number} {n.title}" for n in e.notices))
    pdf.heading("簽核紀錄")
    rows = []
    for r in db.scalars(select(ReviewRequest).where(ReviewRequest.ecr_id == e.id).order_by(ReviewRequest.id)).all():
        for step in r.steps:
            for d in step.decisions:
                who = d.user.display_name + (f"（代理 {d.on_behalf_of.display_name}）" if d.on_behalf_of else "")
                rows.append([r.number, step.name, who, DECISION[d.decision.value], d.comment, f"{reports.local(d.decided_at):%Y-%m-%d %H:%M}"])
    pdf.table(["審核單", "關卡", "簽核人", "結果", "意見", "時間"], rows, [26, 28, 34, 22, 46, 30], empty="尚無線上簽核紀錄")
    pdf.signatures(["提出", "審核", "核准", "生管／採購"])
    return pdf.render()
