from __future__ import annotations

from dataclasses import asdict
from datetime import datetime
import html
import io
import json
import os
from pathlib import Path
import re
from typing import Optional
import zipfile

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from generator import InspectionData, build_hwpx, defaults, format_won

BASE_DIR = Path(__file__).resolve().parent
IS_VERCEL = bool(os.environ.get("VERCEL"))
DATA_DIR = Path("/tmp/hwpx-item-inspection-data") if IS_VERCEL else BASE_DIR / "data"
HISTORY_PATH = DATA_DIR / "history.json"
app = FastAPI(title="물품검사(수)조서 HWPX 생성기")
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
templates = Jinja2Templates(directory=BASE_DIR / "templates")


def make_document_no() -> str:
    """Create a non-editable local document number for the input form."""
    return f"검수-{datetime.now().strftime('%Y%m%d-%H%M%S')}"


def load_history() -> list[dict]:
    if not HISTORY_PATH.exists():
        return []
    try:
        data = json.loads(HISTORY_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def save_history(data: InspectionData) -> None:
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        record = asdict(data)
        record["saved_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        record["label"] = f"{record['inspection_date']} · {record['doc_title_item']} · {record['supplier_name']} · {record['contract_amount']:,}원"

        history = load_history()
        # 같은 문서/품명/납품자/검사일 조합은 최신 기록으로 갱신
        key_fields = ("document_no", "doc_title_item", "supplier_name", "inspection_date")
        history = [
            item for item in history
            if tuple(str(item.get(k, "")) for k in key_fields) != tuple(str(record.get(k, "")) for k in key_fields)
        ]
        history.insert(0, record)
        HISTORY_PATH.write_text(json.dumps(history[:80], ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        # Serverless deployments may provide only ephemeral/limited storage.
        # HWPX generation must still succeed even if history persistence is unavailable.
        return


def _clean_text(text: str) -> str:
    text = html.unescape(text)
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _extract_text_from_zip_xml(data: bytes, filename: str) -> str:
    parts: list[str] = []
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = z.namelist()
        if filename.lower().endswith(".docx"):
            targets = [n for n in names if n.startswith("word/") and n.endswith(".xml")]
            pattern = r"<w:t[^>]*>(.*?)</w:t>"
            break_tag = "<w:br/>"
        else:
            targets = [n for n in names if n.startswith("Contents/section") and n.endswith(".xml")]
            pattern = r"<hp:t[^>]*>(.*?)</hp:t>"
            break_tag = "<hp:lineBreak/>"
        for name in sorted(targets):
            raw = z.read(name).decode("utf-8", errors="replace")
            raw = raw.replace(break_tag, "\n")
            texts = re.findall(pattern, raw, flags=re.S)
            if texts:
                parts.extend(re.sub(r"<[^>]+>", "", t) for t in texts)
    return _clean_text("\n".join(t.strip() for t in parts if t.strip()))


def extract_document_text(data: bytes, filename: str) -> str:
    lower = filename.lower()
    if zipfile.is_zipfile(io.BytesIO(data)) and (lower.endswith(".hwpx") or lower.endswith(".docx")):
        return _extract_text_from_zip_xml(data, lower)
    for enc in ("utf-8", "cp949", "euc-kr"):
        try:
            return _clean_text(data.decode(enc))
        except UnicodeDecodeError:
            continue
    return _clean_text(data.decode("utf-8", errors="replace"))


def _first_match(patterns: list[str], text: str) -> str:
    for pat in patterns:
        m = re.search(pat, text, flags=re.I | re.M)
        if m:
            return next((g.strip() for g in m.groups() if g and g.strip()), "")
    return ""


def _normalize_date(raw: str) -> str:
    nums = re.findall(r"\d+", raw)
    if len(nums) >= 3:
        return f"{int(nums[0])}년 {int(nums[1])}월 {int(nums[2])}일"
    return raw.strip()


def _extract_amount(text: str) -> int:
    candidates = re.findall(r"(?:계약금액|지출금액|청구금액|합계|금액|계)\s*[:：]?\s*(?:금)?\s*([0-9][0-9,\. ]*)\s*원", text)
    if not candidates:
        candidates = re.findall(r"([0-9][0-9,\. ]*)\s*원", text)
    nums = []
    for c in candidates:
        digits = re.sub(r"[^0-9]", "", c)
        if digits:
            nums.append(int(digits))
    return max(nums) if nums else 0


def _derive_item(contract_name: str, text: str) -> str:
    for source in [contract_name, text]:
        m = re.search(r"[\(（]([^\)）]{2,40}?)(?:\s*구매)?[\)）]", source)
        if m:
            return m.group(1).strip()
    m = re.search(r"(?:품명|물품명|구매품목)\s*[:：]?\s*([^\n]{2,40})", text)
    return m.group(1).strip() if m else ""


def extract_expense_fields(text: str) -> dict:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    joined = "\n".join(lines)
    contract_name = _first_match([
        r"(?:건명|계약건명|지출건명|제목)\s*[:：]?\s*([^\n]{4,80})",
        r"([^\n]{4,80}(?:구매|구입|지출)[^\n]{0,40})",
    ], joined)
    supplier_line = _first_match([
        r"(?:상호|업체명|거래처|납품자|공급자)\s*[:：]?\s*([^\n]{2,60})",
    ], joined)
    supplier_name = supplier_line
    supplier_address = ""
    m = re.match(r"(.+?)[\(（]([^\)）]+)[\)）]", supplier_line)
    if m:
        supplier_name, supplier_address = m.group(1).strip(), m.group(2).strip()
    if not supplier_address:
        supplier_address = _first_match([r"(?:주소|사업장소재지|소재지)\s*[:：]?\s*([^\n]{4,80})"], joined)
    item = _derive_item(contract_name, joined)
    amount = _extract_amount(joined)
    dates = re.findall(r"\d{4}\s*[.년/-]\s*\d{1,2}\s*[.월/-]\s*\d{1,2}\s*일?", joined)
    contract_date = _normalize_date(_first_match([r"(?:계약체결일|계약일|작성일|지출일)\s*[:：]?\s*([^\n]{8,20})"], joined) or (dates[0] if dates else ""))
    delivery_deadline = _normalize_date(_first_match([r"(?:납품기한|납품기일)\s*[:：]?\s*([^\n]{8,20})"], joined) or (dates[1] if len(dates) > 1 else contract_date))
    delivery_date = _normalize_date(_first_match([r"(?:납품일|납품년월일|배송완료일)\s*[:：]?\s*([^\n]{8,20})"], joined) or (dates[-1] if dates else contract_date))
    fields = {
        "contract_name": contract_name,
        "supplier_name": supplier_name,
        "supplier_address": supplier_address,
        "supplier_person": _first_match([r"(?:대표자|성명|담당자)\s*[:：]?\s*([^\n]{1,30})"], joined) or "-",
        "contract_amount": amount or "",
        "contract_date": contract_date,
        "delivery_deadline": delivery_deadline,
        "delivery_date": delivery_date,
        "inspection_date": delivery_date,
        "doc_title_item": item,
        "item_name": item.replace(" ", "") if item else "",
        "unit_price": amount or "",
        "contract_quantity": 1,
        "previous_quantity": 0,
        "inspection_quantity": 1,
        "photo_caption": f"{item} 검수" if item else "검수사진",
    }
    return {k: v for k, v in fields.items() if v not in ("", None)}


@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    d = defaults()
    # 화면에서는 문서번호 칸을 비워두고, HWPX 생성 시 서버에서 자동 부여한다.
    d["document_no"] = ""
    return templates.TemplateResponse(request, "form.html", {"d": d, "history": load_history()[:30]})


@app.post("/generate")
async def generate(
    doc_title_item: str = Form(...),
    document_no: str = Form(""),
    receiver: str = Form("내부결재"),
    contract_name: str = Form(...),
    supplier_name: str = Form(...),
    supplier_address: str = Form(""),
    supplier_person: str = Form("-"),
    contract_amount: int = Form(...),
    contract_date: str = Form(...),
    delivery_deadline: str = Form(...),
    delivery_date: str = Form(...),
    inspection_date: str = Form(...),
    inspection_place: str = Form(...),
    center_name: str = Form(...),
    inspector_rank: str = Form(...),
    inspector_name: str = Form(...),
    item_name: str = Form(...),
    unit: str = Form(...),
    unit_price: int = Form(...),
    contract_quantity: int = Form(...),
    previous_quantity: int = Form(...),
    inspection_quantity: int = Form(...),
    remark: str = Form("-"),
    photo_caption: str = Form(...),
    quantity_ok: str = Form("예"),
    spec_ok: str = Form("예"),
    special_feature: str = Form("해당없음"),
    components_ok: str = Form("해당없음"),
    asset_registration: str = Form("비대상"),
    photo: Optional[UploadFile] = File(None),
):
    data = InspectionData(
        doc_title_item=doc_title_item.strip(),
        document_no=make_document_no(),
        receiver=receiver.strip(),
        contract_name=contract_name.strip(),
        supplier_name=supplier_name.strip(),
        supplier_address=supplier_address.strip(),
        supplier_person=supplier_person.strip() or "-",
        contract_amount=contract_amount,
        contract_date=contract_date.strip(),
        delivery_deadline=delivery_deadline.strip(),
        delivery_date=delivery_date.strip(),
        inspection_date=inspection_date.strip(),
        inspection_place=inspection_place.strip(),
        center_name=center_name.strip(),
        inspector_rank=inspector_rank.strip(),
        inspector_name=inspector_name.strip(),
        item_name=item_name.strip(),
        unit=unit.strip(),
        unit_price=unit_price,
        contract_quantity=contract_quantity,
        previous_quantity=previous_quantity,
        inspection_quantity=inspection_quantity,
        remark=remark.strip() or "-",
        photo_caption=photo_caption.strip(),
        quantity_ok=quantity_ok,
        spec_ok=spec_ok,
        special_feature=special_feature,
        components_ok=components_ok,
        asset_registration=asset_registration,
    )
    image_bytes = None
    if photo and photo.filename:
        image_bytes = await photo.read()
    out = build_hwpx(data, image_bytes=image_bytes)
    save_history(data)
    return FileResponse(
        out,
        media_type="application/octet-stream",
        filename=out.name,
    )


@app.get("/health")
def health():
    return {"ok": True, "app": "hwpx-item-inspection"}


@app.get("/api/money/{amount}")
def money(amount: int):
    return {"amount": amount, "text": format_won(amount)}


@app.get("/api/history")
def history():
    return {"items": load_history()[:80]}


@app.post("/api/extract-expense")
async def extract_expense(expense_doc: UploadFile = File(...)):
    data = await expense_doc.read()
    text = extract_document_text(data, expense_doc.filename or "")
    fields = extract_expense_fields(text)
    return {
        "filename": expense_doc.filename,
        "fields": fields,
        "preview": text[:1200],
        "text_length": len(text),
        "message": f"{len(fields)}개 항목을 추출했습니다. 추출값은 생성 전 반드시 확인하세요.",
    }
