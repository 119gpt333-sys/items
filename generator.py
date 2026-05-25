from __future__ import annotations

from dataclasses import dataclass, asdict
from datetime import date
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Optional
import html
import io
import os
import re
import zipfile

try:
    from PIL import Image
except Exception:  # Pillow is optional at import time; app runs with --with pillow.
    Image = None

BASE_DIR = Path(__file__).resolve().parent
TEMPLATE_PATH = BASE_DIR / "templates" / "source.hwpx"
OUTPUT_DIR = Path("/tmp/hwpx-item-inspection-output") if os.environ.get("VERCEL") else BASE_DIR / "output"


@dataclass
class InspectionData:
    doc_title_item: str = "러닝머신 윤활제"
    document_no: str = "화곡119안전센터-1490"
    receiver: str = "내부결재"
    contract_name: str = "4월 중 사무관리비(러닝머신 윤활제 구매) 지출"
    supplier_name: str = "쿠팡"
    supplier_address: str = "강서구 허준로 198"
    supplier_person: str = "-"
    contract_amount: int = 8900
    contract_date: str = "2026년 4월 10일"
    delivery_deadline: str = "2026년 4월 15일"
    delivery_date: str = "2026년 4월 12일"
    inspection_date: str = "2026년 4월 12일"
    inspection_place: str = "화곡119안전센터 내"
    center_name: str = "화곡119안전센터"
    inspector_rank: str = "소방장"
    inspector_name: str = "성명"
    item_name: str = "러닝머신윤활유"
    unit: str = "세트"
    unit_price: int = 8900
    contract_quantity: int = 1
    previous_quantity: int = 0
    inspection_quantity: int = 1
    remark: str = "-"
    photo_caption: str = "러닝머신 윤활제 검수"
    quantity_ok: str = "예"
    spec_ok: str = "예"
    special_feature: str = "해당없음"
    components_ok: str = "해당없음"
    asset_registration: str = "비대상"


def money_to_korean(num: int) -> str:
    """Return Korean money text such as 금팔천구백원."""
    if num == 0:
        return "금영원"
    if num < 0:
        return "금마이너스" + money_to_korean(abs(num))[1:]
    digits = "영일이삼사오육칠팔구"
    small_units = ["", "십", "백", "천"]
    big_units = ["", "만", "억", "조"]

    def group_to_korean(n: int) -> str:
        s = ""
        thousands = [n // 1000, (n // 100) % 10, (n // 10) % 10, n % 10]
        for idx, d in enumerate(thousands):
            if d == 0:
                continue
            unit = small_units[3 - idx]
            # 공문 금액 표기에서는 일십보다 십을 선호
            if d == 1 and unit:
                s += unit
            else:
                s += digits[d] + unit
        return s

    parts = []
    group_index = 0
    while num > 0:
        group = num % 10000
        if group:
            parts.append(group_to_korean(group) + big_units[group_index])
        num //= 10000
        group_index += 1
    return "금" + "".join(reversed(parts)) + "원"


def format_won(num: int) -> str:
    return f"금{num:,}원({money_to_korean(num)})"


def _xml_escape_text(value: str) -> str:
    return html.escape(str(value), quote=False)


def _checkbox_line(label: str, selected: str) -> str:
    # Keep the original wording/spacing style.
    if label == "quantity":
        return "① 수량은 일치 하는가?             예( ○ ) ,  아니오(   )" if selected == "예" else "① 수량은 일치 하는가?             예(   ) ,  아니오( ○ )"
    if label == "spec":
        return "② 계약규격과 외형은 일치 하는가    예( ○ ) ,  아니오(   )" if selected == "예" else "② 계약규격과 외형은 일치 하는가    예(   ) ,  아니오( ○ )"
    if label == "special":
        return "③ 특허 등 특수기능은 있는가       예( ○ ) ,  해당없음(   )" if selected == "예" else "③ 특허 등 특수기능은 있는가       예(    ) ,  해당없음( ○ )"
    if label == "components":
        if selected == "예":
            return "④ 구성품은 부착되어 있는가        예( ○ ) ,  아니오(   ), 해당없음(   )"
        if selected == "아니오":
            return "④ 구성품은 부착되어 있는가        예(    ) ,  아니오( ○ ), 해당없음(   )"
        return "④ 구성품은 부착되어 있는가        예(    ) ,  아니오(   ), 해당없음( ○ )"
    raise ValueError(label)


def _asset_line(selected: str) -> str:
    if selected == "대상-등록":
        return "비대상 (   ), 대상(등록 ○,  미등록  )"
    if selected == "대상-미등록":
        return "비대상 (   ), 대상(등록  ,  미등록 ○)"
    return "비대상 ( ○ ), 대상(등록  ,  미등록  )"


def _replace_text(xml: str, old: str, new: str, *, count: int = -1) -> str:
    old_e = _xml_escape_text(old)
    new_e = _xml_escape_text(new)
    if old_e not in xml:
        # Do not fail hard for optional/repeated fields, but make the function deterministic.
        return xml
    return xml.replace(old_e, new_e, count)


def _replace_hp_t_occurrence(xml: str, old: str, new: str, occurrence: int = 1) -> str:
    """Replace the Nth exact hp:t text node. Useful for short duplicate cells like 1, 0, -."""
    old_e = _xml_escape_text(old)
    new_e = _xml_escape_text(new)
    pattern = re.compile(r"(<hp:t[^>]*>)" + re.escape(old_e) + r"(</hp:t>)")
    seen = 0

    def repl(match: re.Match) -> str:
        nonlocal seen
        seen += 1
        if seen == occurrence:
            return match.group(1) + new_e + match.group(2)
        return match.group(0)

    return pattern.sub(repl, xml)


def _prepare_image_png(image_bytes: Optional[bytes]) -> Optional[bytes]:
    if not image_bytes:
        return None
    if Image is None:
        return image_bytes
    try:
        with Image.open(io.BytesIO(image_bytes)) as img:
            img = img.convert("RGB")
            img.thumbnail((1600, 1600))
            out = io.BytesIO()
            img.save(out, format="PNG", optimize=True)
            return out.getvalue()
    except Exception:
        return image_bytes


def build_hwpx(data: InspectionData, image_bytes: Optional[bytes] = None) -> Path:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    safe_item = re.sub(r"[^0-9A-Za-z가-힣_-]+", "_", data.doc_title_item).strip("_") or "물품"
    nums = re.findall(r"\d+", data.inspection_date)
    if len(nums) >= 3:
        safe_date = f"{int(nums[0]):04d}{int(nums[1]):02d}{int(nums[2]):02d}"
    else:
        safe_date = date.today().strftime("%Y%m%d")
    out_path = OUTPUT_DIR / f"물품검사수조서_{safe_item}_{safe_date}.hwpx"

    supplier_line = data.supplier_name.strip()
    if data.supplier_address.strip():
        supplier_line += f"({data.supplier_address.strip()})"

    replacements = [
        ("물품검사(수)조서(러닝머신 윤활제)", f"물품검사(수)조서({data.doc_title_item})"),
        ("화곡119안전센터-1490", data.document_no),
        ("내부결재", data.receiver),
        ("4월 중 사무관리비(러닝머신 윤활제 구매) 지출", data.contract_name),
        ("쿠팡(강서구 허준로 198)", supplier_line),
        ("금8,900원(금팔천구백원)", format_won(data.contract_amount)),
        ("2026년 4월 10일", data.contract_date),
        ("2026년 4월 15일", data.delivery_deadline),
        ("화곡119안전센터 내", data.inspection_place),
        ("비대상 ( ○ ), 대상(등록  ,  미등록  )", _asset_line(data.asset_registration)),
        ("러닝머신윤활유", data.item_name),
        ("세트", data.unit),
        ("8,900", f"{data.unit_price:,}"),
        ("러닝머신 윤활제 검수", data.photo_caption),
    ]

    png = _prepare_image_png(image_bytes)

    tmp = out_path.with_suffix(".tmp.hwpx")
    with zipfile.ZipFile(TEMPLATE_PATH, "r") as zin, zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            raw = zin.read(item.filename)
            if item.filename == "Contents/section0.xml":
                xml = raw.decode("utf-8")
                for old, new in replacements:
                    xml = _replace_text(xml, old, new)
                xml = xml.replace("러닝머신<hp:lineBreak/>윤활유", _xml_escape_text(data.item_name))
                # The original same date appears as 납품일, 검사일, and 서명일. Replace from back to front.
                xml = _replace_hp_t_occurrence(xml, "2026년 4월 12일", data.inspection_date, occurrence=3)
                xml = _replace_hp_t_occurrence(xml, "2026년 4월 12일", data.inspection_date, occurrence=2)
                xml = _replace_hp_t_occurrence(xml, "2026년 4월 12일", data.delivery_date, occurrence=1)
                xml = _replace_text(xml, "① 수량은 일치 하는가?             예( ○ ) ,  아니오(   )", _checkbox_line("quantity", data.quantity_ok))
                xml = _replace_text(xml, "② 계약규격과 외형은 일치 하는가    예( ○ ) ,  아니오(   )", _checkbox_line("spec", data.spec_ok))
                xml = _replace_text(xml, "③ 특허 등 특수기능은 있는가       예(    ) ,  해당없음( ○ )", _checkbox_line("special", data.special_feature))
                xml = _replace_text(xml, "④ 구성품은 부착되어 있는가        예(    ) ,  아니오(   ), 해당없음( ○ )", _checkbox_line("components", data.components_ok))
                # Short duplicate table cells must be changed by text-node occurrence.
                xml = _replace_hp_t_occurrence(xml, "-", data.supplier_person, occurrence=1)
                xml = _replace_hp_t_occurrence(xml, "1", str(data.inspection_quantity), occurrence=3)
                xml = _replace_hp_t_occurrence(xml, "1", str(data.contract_quantity), occurrence=2)
                xml = _replace_hp_t_occurrence(xml, "0", str(data.previous_quantity), occurrence=1)
                xml = _replace_hp_t_occurrence(xml, "-", data.remark, occurrence=2)
                xml = _replace_text(xml, "화곡119안전센터", data.center_name)
                xml = _replace_text(xml, "소방장", data.inspector_rank)
                xml = _replace_text(xml, "성명", data.inspector_name)
                raw = xml.encode("utf-8")
            if item.filename == "BinData/image1.png" and png:
                raw = png
            zout.writestr(item, raw)
    tmp.replace(out_path)
    validate_hwpx(out_path)
    return out_path


def validate_hwpx(path: Path) -> dict:
    with zipfile.ZipFile(path) as z:
        bad = z.testzip()
        if bad is not None:
            raise ValueError(f"HWPX ZIP 오류: {bad}")
        xml = z.read("Contents/section0.xml")
        import xml.etree.ElementTree as ET
        ET.fromstring(xml)
        text = extract_text(path)
    return {"path": str(path), "text_length": len(text)}


def extract_text(path: Path) -> str:
    parts = []
    with zipfile.ZipFile(path) as z:
        for name in sorted(n for n in z.namelist() if n.startswith("Contents/section") and n.endswith(".xml")):
            raw = z.read(name).decode("utf-8", errors="replace")
            texts = re.findall(r"<hp:t[^>]*>(.*?)</hp:t>", raw, flags=re.S)
            parts.extend(html.unescape(re.sub(r"<[^>]+>", "", t)).strip() for t in texts)
    return "\n".join(t for t in parts if t)


def defaults() -> dict:
    d = asdict(InspectionData())
    d["contract_amount_text"] = format_won(d["contract_amount"])
    return d
