"""電子印鑑（丸印・データ印）の画像と、押せる条件。

VBA版 modStamp と同じ形・大きさ・文字の大きさの式で、Pillow の画像（背景は透明）を作る。
・丸印（承認者・担当者）：苗字だけを円の中に書く
・データ印（検査者）：円を3段に分け、上から部署／日付（押した日）／氏名
文字が収まらないときは、さらに小さくして円・段の中に収める（段階3 Q3）。
"""

from __future__ import annotations

import io
import math
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PIL import Image, ImageDraw, ImageFont

from app.judge import (
    RESULT_NG, RESULT_OK, calc_overall, check_against_standard, check_ok_column,
    normalize_ok_ng, to_text,
)

if TYPE_CHECKING:
    from app.save import CoverInput, DetailInput

# ---------------------------------------------------------------
# 定数
# ---------------------------------------------------------------
STAMP_SIZE_PT = 56                      # 印鑑の直径（VBA版 STAMP_SIZE）
RENDER_PX_PER_PT = 4                    # 画像は 1pt を 4px で描く（印刷でもぼやけないように）
STAMP_COLOR = (192, 0, 0, 255)          # RGB(192, 0, 0)

FONT_DIR = Path(r"C:\Windows\Fonts")
FONT_CANDIDATES = ("meiryob.ttc", "YuGothB.ttc", "msgothic.ttc")   # メイリオ太字 → 游ゴシック太字 → MS ゴシック
MSG_NO_FONT = "印鑑の書体（メイリオ・游ゴシック・MS ゴシック）が見つかりません"

# 丸印
ROUND_LINE_PT = 2.25
ROUND_BASE_FONT_PT = 16
ROUND_FONT_FLOOR_PT = 6                 # VBA版の下限（収まらなければさらに小さくする）
ROUND_TEXT_WIDTH_RATIO = 0.8            # 円の中で文字に使える幅（直径に対する割合）

# データ印
DATA_CIRCLE_LINE_PT = 1.5
DATA_DIVIDER_LINE_PT = 1.0
DATA_FONT_FLOOR_PT = 4.5
DATA_DEPT_MAX_PT = 8
DATA_DATE_MAX_PT = 8
DATA_NAME_MAX_PT = 10
DATA_DATE_FORMAT = "%Y.%m.%d"
WIDE_CHAR_UNITS = 1.05                  # 全角1文字の幅（VBA版の見積もり）
NARROW_CHAR_UNITS = 0.62                # 半角1文字の幅

MIN_FONT_PT = 1.0                       # 収まるまで小さくするときの下限
FONT_STEP_PT = 0.5

# メッセージ（VBA版と同じ。明細シート → 明細画面）
MSG_FIX_AND_RETRY = "修正してから、もう一度「検査者押印」を押してください。"
MSG_APPROVER_NOT_JUDGED = ("判定が済んでいない検査があるため、承認者印を押せません。\n"
                           "先に各明細で「検査者押印」を押してください。")
MSG_APPROVER_NG = "NG の検査があるため、承認者印を押せません。\n承認者印は全検査が OK のときに押せます。"
MSG_CHARGE_NOT_JUDGED = ("判定が済んでいない検査があるため、担当者印を押せません。\n"
                         "先に各明細で「検査者押印」を押してください。")


class StampError(Exception):
    """印鑑を作れなかった。"""


# ---------------------------------------------------------------
# 文字の大きさ（VBA版と同じ式）
# ---------------------------------------------------------------
def surname_of(name: Any) -> str:
    """苗字（氏名の最初の空白より前。空白が無ければ氏名全体）。"""
    s = to_text(name).replace("　", " ").strip()
    return s.split(" ", 1)[0] if s else ""


def round_font_size(surname: str) -> float:
    """丸印の文字の大きさ（pt）。3文字以上は「56×0.75÷文字数×2」を0.5刻み。6pt より小さくしない。"""
    size = float(ROUND_BASE_FONT_PT)
    if len(surname) > 2:
        size = math.floor(STAMP_SIZE_PT * 0.75 / len(surname) * 2) / 2
    return max(min(size, ROUND_BASE_FONT_PT), ROUND_FONT_FLOOR_PT)


def data_font_size(text: str, width_pt: float, max_pt: float) -> float:
    """データ印の1段の文字の大きさ（pt）。全角1.05・半角0.62 で幅を見積もる。4.5pt より小さくしない。"""
    units = sum(NARROW_CHAR_UNITS if ord(ch) <= 0xFF else WIDE_CHAR_UNITS for ch in text)
    size = float(max_pt)
    if units > 0 and width_pt / units < size:
        size = math.floor(width_pt / units * 2) / 2
    return max(size, DATA_FONT_FLOOR_PT)


# ---------------------------------------------------------------
# 描画
# ---------------------------------------------------------------
@lru_cache(maxsize=1)
def font_path() -> Path:
    """使う書体のファイル。無ければ StampError。"""
    for name in FONT_CANDIDATES:
        path = FONT_DIR / name
        if path.is_file():
            return path
    raise StampError(MSG_NO_FONT)


@lru_cache(maxsize=256)
def _font(size_pt: float) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(font_path()), max(1, round(size_pt * RENDER_PX_PER_PT)), index=0)


def _px(pt: float) -> int:
    return max(1, round(pt * RENDER_PX_PER_PT))


def fit_font_size(text: str, size_pt: float, width_pt: float) -> float:
    """実際の文字の幅が width_pt に収まるまで、0.5pt ずつ小さくする（下限 1pt）。"""
    size = size_pt
    while size > MIN_FONT_PT and _font(size).getlength(text) > _px(width_pt):
        size -= FONT_STEP_PT
    return max(size, MIN_FONT_PT)


def _canvas() -> tuple[Image.Image, ImageDraw.ImageDraw, int]:
    n = _px(STAMP_SIZE_PT)
    img = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    return img, ImageDraw.Draw(img), n


def make_round_stamp(name: str) -> Image.Image:
    """丸印（苗字）の画像。"""
    surname = surname_of(name)
    if surname == "":
        raise StampError("押す人の氏名がありません。電子印鑑の氏名を確認してください。")
    img, draw, n = _canvas()
    draw.ellipse([0, 0, n - 1, n - 1], outline=STAMP_COLOR, width=_px(ROUND_LINE_PT))
    size = fit_font_size(surname, round_font_size(surname), STAMP_SIZE_PT * ROUND_TEXT_WIDTH_RATIO)
    draw.text((n / 2, n / 2), surname, font=_font(size), fill=STAMP_COLOR, anchor="mm")
    return img


def make_data_stamp(dept: str, day: date | None, name: str) -> Image.Image:
    """データ印（部署／日付／氏名の3段）の画像。"""
    person = to_text(name)
    if person == "":
        raise StampError("押す人の氏名がありません。電子印鑑の氏名を確認してください。")
    img, draw, n = _canvas()
    s = STAMP_SIZE_PT
    draw.ellipse([0, 0, n - 1, n - 1], outline=STAMP_COLOR, width=_px(DATA_CIRCLE_LINE_PT))
    half_chord = math.sqrt((n / 2) ** 2 - (n / 6) ** 2)
    for y in (n / 3, n * 2 / 3):
        draw.line([(n / 2 - half_chord, y), (n / 2 + half_chord, y)], fill=STAMP_COLOR,
                  width=_px(DATA_DIVIDER_LINE_PT))

    day_text = day.strftime(DATA_DATE_FORMAT) if isinstance(day, date) else ""
    # （文字, 段の幅, 最大の大きさ, 段の上端, 段の高さ）VBA版 DrawDataStamp と同じ配置
    rows = (
        (to_text(dept), s * 0.7, DATA_DEPT_MAX_PT, s * 0.06, s / 3 - s * 0.06),
        (day_text, s * 0.92, DATA_DATE_MAX_PT, s / 3, s / 3),
        (person, s * 0.7, DATA_NAME_MAX_PT, s * 2 / 3, s / 3 - s * 0.06),
    )
    for text, width, max_pt, top, height in rows:
        if text == "":
            continue
        size = fit_font_size(text, data_font_size(text, width, max_pt), width)
        draw.text((n / 2, _px(top + height / 2)), text, font=_font(size), fill=STAMP_COLOR, anchor="mm")
    return img


def stamp_png(image: Image.Image) -> bytes:
    """画像を PNG のバイト列にする（Excel に貼る）。"""
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    return buf.getvalue()


@lru_cache(maxsize=64)
def round_stamp_png(name: str) -> bytes:
    """丸印の PNG（同じ人の印は作り直さない。提案1）。"""
    return stamp_png(make_round_stamp(name))


@lru_cache(maxsize=64)
def data_stamp_png(dept: str, day: date | None, name: str) -> bytes:
    """データ印の PNG（同じ内容の印は作り直さない。提案1）。"""
    return stamp_png(make_data_stamp(dept, day, name))


# ---------------------------------------------------------------
# 押せる条件（画面を使わない。段階3 Q1）
# ---------------------------------------------------------------
@dataclass(frozen=True)
class InspectorCheck:
    """検査者印を押せるかの結果。errors が空なら押せる。result は OK欄から決めた判定結果。"""

    errors: list[str]
    result: str = ""

    @property
    def ok(self) -> bool:
        return not self.errors


def check_inspector_stamp(detail: DetailInput, master_row: dict | None, product: str = "") -> InspectorCheck:
    """検査者印を押せるか。OK欄のチェック → 基準との照合 → OK欄から判定結果を決める（VBA版と同じ順）。"""
    errors = check_ok_column(detail.ok_values)
    if errors:
        return InspectorCheck(errors)
    errors = check_against_standard(master_row, detail.values, detail.ok_values, product, detail.name)
    if errors:
        return InspectorCheck(errors)
    has_ng = any(normalize_ok_ng(v) == RESULT_NG for v in detail.ok_values)
    return InspectorCheck([], RESULT_NG if has_ng else RESULT_OK)


def all_judged(cover: CoverInput) -> bool:
    """全検査が判定済みか（検査が無ければ False）。"""
    return bool(cover.details) and all(normalize_ok_ng(d.result) != "" for d in cover.details)


def check_approver_stamp(cover: CoverInput) -> str:
    """承認者印を押せなければ理由、押せれば ""。全検査が判定済みで、総合判定が OK のときだけ押せる。"""
    if not all_judged(cover):
        return MSG_APPROVER_NOT_JUDGED
    if calc_overall(d.result for d in cover.details) != RESULT_OK:
        return MSG_APPROVER_NG
    return ""


def check_charge_stamp(cover: CoverInput) -> str:
    """担当者印を押せなければ理由、押せれば ""。全検査が判定済みなら押せる。"""
    return "" if all_judged(cover) else MSG_CHARGE_NOT_JUDGED
