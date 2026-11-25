"""Excel 出力（openpyxl でテンプレートに書き込む）。

テンプレート templates/検査表テンプレート.xlsx の「表紙」に書き込み、「明細」を検査の数だけ
コピーして「明細_検査名」にする（原本の「明細」は消す）。書く位置は VBA版と同じ。
印影の画像（stamp.py）も VBA版と同じ位置に貼る。
"""

from __future__ import annotations

import io
import os
from collections.abc import Iterable
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING

from openpyxl import Workbook, load_workbook
from openpyxl.drawing.image import Image as XlImage
from openpyxl.drawing.spreadsheet_drawing import AnchorMarker, OneCellAnchor
from openpyxl.drawing.xdr import XDRPositiveSize2D
from openpyxl.styles import Alignment, Border, Font, Side
from openpyxl.utils import get_column_letter
from openpyxl.utils.cell import range_boundaries
from openpyxl.utils.units import pixels_to_EMU
from openpyxl.worksheet.worksheet import Worksheet

from app import stamp
from app.judge import RESULT_NG, normalize_ok_ng, to_text

if TYPE_CHECKING:
    from app.save import CoverInput, DetailInput

# ---------------------------------------------------------------
# 定数
# ---------------------------------------------------------------
TEMPLATE_PATH = Path(__file__).resolve().parent.parent / "templates" / "検査表テンプレート.xlsx"
COVER_SHEET = "表紙"
DETAIL_TEMPLATE_SHEET = "明細"
DETAIL_PREFIX = "明細_"

# シート名の決まり（Excel）
SHEET_NAME_MAX = 31
INVALID_SHEET_CHARS = ("\\", "/", ":", "*", "?", "[", "]")
SHEET_QUOTE = "'"

FONT_NAME = "メイリオ"
FONT_SIZE = 10
COLOR_NG = "C00000"          # NG の文字色（RGB(192,0,0)）
COLOR_NORMAL = "000000"
DATE_NUMBER_FORMAT = "yyyy/mm/dd"
STAMP_ROW_HEIGHT = 64        # 表紙の一覧の行の高さ（データ印 56pt＋余白）

# 表紙
COVER_PRODUCT_CELL = "C4"
COVER_LOT_CELL = "C5"
COVER_STATE_CELL = "C6"
COVER_DATE_CELL = "C7"
COVER_OVERALL_CELL = "F4"
COVER_LIST_FIRST_ROW = 10
COVER_COL_NO, COVER_COL_NAME, COVER_COL_RESULT, COVER_COL_STAMP = 2, 3, 4, 5
COVER_NAME_INDENT = 1        # 一覧の検査名の左の余白（テンプレートの値の欄と同じ）

# 明細
DETAIL_TITLE_CELL = "B2"
DETAIL_PRODUCT_CELL = "C3"
DETAIL_LOT_CELL = "C4"
DETAIL_FIRST_ROW = 7
DETAIL_COL_STD, DETAIL_COL_NO, DETAIL_COL_VALUE, DETAIL_COL_OK = 2, 3, 4, 5
DETAIL_RESULT_CELL = "H7"

# 印鑑を貼る範囲（VBA版と同じ）
COVER_APPROVER_RANGE = "G4:G7"
COVER_CHARGE_RANGE = "H4:H7"
DETAIL_STAMP_RANGE = "G7:G10"
STAMP_DISPLAY_PX = round(stamp.STAMP_SIZE_PT * 96 / 72)   # 56pt を画面の px にした大きさ
DEFAULT_COL_WIDTH = 8.43            # 幅を決めていない列の幅（文字数）
DEFAULT_ROW_HEIGHT_PT = 15          # 高さを決めていない行の高さ

# PDF 用の印刷設定（Q3：PDF にだけ設定する）
PDF_PAPER_SIZE = Worksheet.PAPERSIZE_A4
PDF_ORIENTATION = "landscape"

_THIN = Side(style="thin")
_BORDER = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)
_FULL_WIDTH_DIGITS = str.maketrans("0123456789", "０１２３４５６７８９")


class ExcelOutError(Exception):
    """Excel を作れなかった。"""


# ---------------------------------------------------------------
# シート名
# ---------------------------------------------------------------
def detail_sheet_name(inspection: str) -> str:
    """明細のシート名（明細_検査名）。"""
    return DETAIL_PREFIX + to_text(inspection)


def sheet_name_error(inspection: str) -> str:
    """検査名がシート名に使えなければ理由、使えれば ""。"""
    name = to_text(inspection)
    if name == "":
        return "検査名が空です"
    if len(DETAIL_PREFIX + name) > SHEET_NAME_MAX:
        return f"検査名が {SHEET_NAME_MAX - len(DETAIL_PREFIX)} 文字を超えています"
    if any(ch in name for ch in INVALID_SHEET_CHARS):
        return "検査名に使えない文字（\\ / : * ? [ ]）があります"
    if name.startswith(SHEET_QUOTE) or name.endswith(SHEET_QUOTE):
        return "検査名の先頭・末尾に ' は使えません"
    return ""


def check_sheet_names(inspections: Iterable[str]) -> list[str]:
    """検査名の一覧がシート名に使えるか調べ、問題の一覧を返す（問題なしなら空）。

    大文字小文字だけが違う検査名も、Excel では同じシート名になるので問題とする。
    """
    errors: list[str] = []
    seen: dict[str, str] = {}
    for name in inspections:
        text = to_text(name)
        reason = sheet_name_error(text)
        if reason:
            errors.append(f"・「{text}」：{reason}")
            continue
        key = text.casefold()
        if key in seen:
            errors.append(f"・「{seen[key]}」と「{text}」は Excel で同じシート名になります")
        else:
            seen[key] = text
    return errors


# ---------------------------------------------------------------
# 書き込み
# ---------------------------------------------------------------
def _font(size: int = FONT_SIZE, bold: bool = False, color: str = COLOR_NORMAL) -> Font:
    return Font(name=FONT_NAME, size=size, bold=bold, color=color)


def _result_color(result: str) -> str:
    return COLOR_NG if normalize_ok_ng(result) == RESULT_NG else COLOR_NORMAL


def write_cover(ws: Worksheet, form: CoverInput) -> None:
    """表紙に品名・ロット・状態・日付・総合判定・検査の一覧を書く。"""
    ws[COVER_PRODUCT_CELL] = to_text(form.product)
    ws[COVER_LOT_CELL] = to_text(form.lot)
    ws[COVER_STATE_CELL] = to_text(form.state)
    if isinstance(form.day, date):
        ws[COVER_DATE_CELL] = form.day
        ws[COVER_DATE_CELL].number_format = DATE_NUMBER_FORMAT
    overall = form.overall
    ws[COVER_OVERALL_CELL] = overall
    ws[COVER_OVERALL_CELL].font = _font(16, True, _result_color(overall))

    for i, detail in enumerate(form.details):
        r = COVER_LIST_FIRST_ROW + i
        result = normalize_ok_ng(detail.result)
        ws.cell(r, COVER_COL_NO, i + 1)
        ws.cell(r, COVER_COL_NAME, to_text(detail.name))
        ws.cell(r, COVER_COL_RESULT, result)
        for col in range(COVER_COL_NO, COVER_COL_STAMP + 1):
            c = ws.cell(r, col)
            c.border = _BORDER
            c.font = _font()
            if col == COVER_COL_NAME:       # 検査名は左の罫線にくっつかないよう、少し余白を空ける
                c.alignment = Alignment(vertical="center", horizontal="left", indent=COVER_NAME_INDENT)
            else:
                c.alignment = Alignment(vertical="center",
                                        horizontal="center" if col in (COVER_COL_NO, COVER_COL_RESULT) else None)
        ws.cell(r, COVER_COL_RESULT).font = _font(14, True, _result_color(result))
        ws.row_dimensions[r].height = STAMP_ROW_HEIGHT


def write_detail(ws: Worksheet, no: int, form: CoverInput, detail: DetailInput) -> None:
    """明細シート1枚に見出し・品名・ロット・基準・検査値・OK欄・総合判定を書く。"""
    ws[DETAIL_TITLE_CELL] = f"{str(no).translate(_FULL_WIDTH_DIGITS)}．{to_text(detail.name)}"
    ws[DETAIL_PRODUCT_CELL] = to_text(form.product)
    ws[DETAIL_LOT_CELL] = to_text(form.lot)

    n = len(detail.values)
    last_row = DETAIL_FIRST_ROW + max(n, 1) - 1
    for i in range(n):
        r = DETAIL_FIRST_ROW + i
        ok_value = detail.ok_values[i] if i < len(detail.ok_values) else ""
        ws.cell(r, DETAIL_COL_NO, i + 1)
        ws.cell(r, DETAIL_COL_VALUE, to_text(detail.values[i]))
        ws.cell(r, DETAIL_COL_OK, normalize_ok_ng(ok_value) or to_text(ok_value))
    for r in range(DETAIL_FIRST_ROW, last_row + 1):
        for col in range(DETAIL_COL_STD, DETAIL_COL_OK + 1):
            c = ws.cell(r, col)
            c.border = _BORDER
            c.font = _font()
            if col != DETAIL_COL_STD:
                c.alignment = Alignment(horizontal="center", vertical="center")
    if last_row > DETAIL_FIRST_ROW:
        ws.merge_cells(start_row=DETAIL_FIRST_ROW, start_column=DETAIL_COL_STD,
                       end_row=last_row, end_column=DETAIL_COL_STD)
    std = ws.cell(DETAIL_FIRST_ROW, DETAIL_COL_STD, to_text(detail.standard))
    std.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)

    result = normalize_ok_ng(detail.result)
    ws[DETAIL_RESULT_CELL] = result
    ws[DETAIL_RESULT_CELL].font = _font(16, True, _result_color(result))


# ---------------------------------------------------------------
# 印鑑の画像
# ---------------------------------------------------------------
def _column_px(ws: Worksheet, col: int) -> int:
    width = ws.column_dimensions[get_column_letter(col)].width or DEFAULT_COL_WIDTH
    return int(width * 7 + 5)


def _row_px(ws: Worksheet, row: int) -> int:
    height = ws.row_dimensions[row].height or DEFAULT_ROW_HEIGHT_PT
    return round(height * 96 / 72)


def _marker(sizes: list[int], first: int, offset: int) -> tuple[int, int]:
    """範囲の先頭からの offset(px) を、（何番目の列・行か（0始まり）, その中の px）にする。"""
    index = first - 1
    for size in sizes:
        if offset < size:
            break
        offset -= size
        index += 1
    return index, max(offset, 0)


def place_image(ws: Worksheet, png: bytes, cell_range: str, size_px: int = STAMP_DISPLAY_PX) -> XlImage:
    """PNG を、セルの範囲の真ん中に貼る。"""
    min_col, min_row, max_col, max_row = range_boundaries(cell_range)
    col_sizes = [_column_px(ws, c) for c in range(min_col, max_col + 1)]
    row_sizes = [_row_px(ws, r) for r in range(min_row, max_row + 1)]
    col, col_off = _marker(col_sizes, min_col, max((sum(col_sizes) - size_px) // 2, 0))
    row, row_off = _marker(row_sizes, min_row, max((sum(row_sizes) - size_px) // 2, 0))

    img = XlImage(io.BytesIO(png))
    img.width = img.height = size_px
    img.anchor = OneCellAnchor(
        _from=AnchorMarker(col=col, colOff=pixels_to_EMU(col_off), row=row, rowOff=pixels_to_EMU(row_off)),
        ext=XDRPositiveSize2D(pixels_to_EMU(size_px), pixels_to_EMU(size_px)),
    )
    ws.add_image(img)
    return img


def add_cover_stamps(ws: Worksheet, form: CoverInput) -> None:
    """表紙に承認者・担当者の丸印と、検査ごとの担当者印（検査者のデータ印）を貼る。氏名が空なら貼らない。"""
    if to_text(form.approver):
        place_image(ws, stamp.round_stamp_png(to_text(form.approver)), COVER_APPROVER_RANGE)
    if to_text(form.charge):
        place_image(ws, stamp.round_stamp_png(to_text(form.charge)), COVER_CHARGE_RANGE)
    for i, detail in enumerate(form.details):
        if to_text(detail.inspector):
            cell = f"{get_column_letter(COVER_COL_STAMP)}{COVER_LIST_FIRST_ROW + i}"
            place_image(ws, _inspector_png(detail), f"{cell}:{cell}")


def add_detail_stamp(ws: Worksheet, detail: DetailInput) -> None:
    """明細の検査者欄にデータ印を貼る。氏名が空なら貼らない。"""
    if to_text(detail.inspector):
        place_image(ws, _inspector_png(detail), DETAIL_STAMP_RANGE)


def _inspector_png(detail: DetailInput) -> bytes:
    return stamp.data_stamp_png(to_text(detail.inspector_dept), detail.stamped_on, to_text(detail.inspector))


def set_pdf_page_layout(ws: Worksheet) -> None:
    """A4 横・1ページに収める印刷設定（PDF 用のブックにだけ使う）。"""
    ws.page_setup.paperSize = PDF_PAPER_SIZE
    ws.page_setup.orientation = PDF_ORIENTATION
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 1
    ws.print_options.horizontalCentered = True


def build_workbook(form: CoverInput, template_path: Path = TEMPLATE_PATH, for_pdf: bool = False) -> Workbook:
    """テンプレートから、表紙と明細シートのブックを作る。for_pdf なら PDF 用の印刷設定にする。"""
    errors = check_sheet_names(d.name for d in form.details)
    if errors:
        raise ExcelOutError("明細のシート名に使えない検査名があります\n" + "\n".join(errors))
    try:
        wb = load_workbook(template_path)
    except (OSError, KeyError, ValueError) as e:
        raise ExcelOutError(f"テンプレートを開けません：{template_path}\n{e}") from e
    if COVER_SHEET not in wb.sheetnames or DETAIL_TEMPLATE_SHEET not in wb.sheetnames:
        raise ExcelOutError(f"テンプレートに「{COVER_SHEET}」「{DETAIL_TEMPLATE_SHEET}」シートがありません")

    original = wb[DETAIL_TEMPLATE_SHEET]
    try:
        write_cover(wb[COVER_SHEET], form)
        add_cover_stamps(wb[COVER_SHEET], form)
        for no, detail in enumerate(form.details, start=1):
            ws = wb.copy_worksheet(original)
            ws.title = detail_sheet_name(detail.name)
            write_detail(ws, no, form, detail)
            add_detail_stamp(ws, detail)
    except stamp.StampError as e:
        raise ExcelOutError(f"電子印鑑を作れませんでした。\n{e}") from e
    wb.remove(original)
    wb.active = 0

    if for_pdf:
        for ws in wb.worksheets:
            set_pdf_page_layout(ws)
    return wb


def save_excel(form: CoverInput, path: Path, template_path: Path = TEMPLATE_PATH, for_pdf: bool = False) -> None:
    """ブックを作って保存する（印鑑の画像も貼る）。一時ファイルに書いてから置き換えるので、途中で失敗しても前のファイルは壊れない。"""
    path = Path(path)
    wb = build_workbook(form, template_path, for_pdf)
    tmp = path.with_name(f"~保存中_{path.name}")
    try:
        wb.save(tmp)
        os.replace(tmp, path)
    except PermissionError as e:
        raise ExcelOutError(f"Excel を保存できません。同じ名前のファイルが開かれていないか確認してください。\n{path}") from e
    except OSError as e:
        raise ExcelOutError(f"Excel を保存できません。\n{path}\n{e}") from e
    finally:
        if tmp.exists():
            tmp.unlink()
