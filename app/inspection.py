"""表紙・明細の入力の操作（画面を使わない）。

VBA版 modCover・modDetail のイベントの動きと同じ：
・品名を変えたら、マスタから明細を作り直す（入力・判定・印鑑は消す）
・ロットを変えても、入力・判定・印鑑はそのまま
・押印の後に明細の入力を変えたら、その検査の判定・検査者印と、承認者印・担当者印を消す
・明細削除／表紙削除／一括削除
画面（gui_cover.py・gui_detail.py）はこの関数を呼び、結果を表示するだけにする。
"""

from __future__ import annotations

import copy
import re
import sqlite3
import unicodedata
from dataclasses import asdict, dataclass
from datetime import date

from app import db, stamp
from app.judge import (
    judge_value, normalize_ok_ng, normalize_text, parse_count, standard_text, to_text,
    validate_master_row,
)
from app.save import CoverInput, DetailInput

# ---------------------------------------------------------------
# 定数
# ---------------------------------------------------------------
MAX_CANDIDATES = 10             # 似た品名の候補の数
CANDIDATE_PREFIX_LEN = 3        # 先頭が同じなら候補にする文字数
DATE_DISPLAY_FORMAT = "%Y/%m/%d"
_DATE_PATTERN = re.compile(r"(\d{4})[/\-.](\d{1,2})[/\-.](\d{1,2})")

INFO = "info"
WARNING = "warning"

MSG_REBUILT = "品名が変更されたため、明細を作り直しました。\n（入力データ・判定結果・印鑑は消去されました）"
MSG_INPUT_CHANGED = "入力内容が変更されたため、判定結果と印鑑を消去しました。\nもう一度「検査者押印」を押してください。"
CONFIRM_CLEAR_DETAIL = ("「{name}」の入力（検査項目・OK欄）と印鑑を削除します。\n"
                        "表紙のこの検査の判定結果・担当者印と、承認者印・担当者印も消えます。よろしいですか？")
CONFIRM_CLEAR_COVER = ("表紙の入力（品名・ロット番号・状態・日付）と印鑑を削除します。\n"
                       "品名が消えるため、明細も削除されます。よろしいですか？")
CONFIRM_CLEAR_ALL = ("表紙と全ての明細の入力と印鑑を削除します。\n"
                     "品名が消えるため、明細も削除されます。よろしいですか？")


@dataclass(frozen=True)
class Notice:
    """画面に出すメッセージ。kind が "" なら何も出さない。

    candidates：品名がマスタに無いときの似た品名（画面は一覧から選べるようにする）
    """

    kind: str = ""
    text: str = ""
    candidates: tuple[str, ...] = ()


# ---------------------------------------------------------------
# 品名とマスタ
# ---------------------------------------------------------------
def find_product_candidates(conn: sqlite3.Connection, product: str) -> list[str]:
    """マスタに無い品名の候補（最大10件）。入力が品名の一部・品名が入力の一部・先頭3文字が同じもの。"""
    key = normalize_text(product)
    if key == "":
        return []
    found: list[str] = []
    for row in db.list_master(conn):
        name = to_text(row["品名"])
        pk = normalize_text(name)
        if pk == "" or name in found:
            continue
        if key in pk or pk in key or (len(key) >= CANDIDATE_PREFIX_LEN
                                      and pk[:CANDIDATE_PREFIX_LEN] == key[:CANDIDATE_PREFIX_LEN]):
            found.append(name)
            if len(found) >= MAX_CANDIDATES:
                break
    return found


def validate_product_master(conn: sqlite3.Connection, product: str) -> list[str]:
    """品名のマスタの行をすべて調べ、誤りの一覧を返す（問題なしなら空）。"""
    errors: list[str] = []
    seen: dict[str, str] = {}
    rows = db.get_master_for_product(conn, product)
    for row in rows:
        name = to_text(row["検査名"])
        label = f"検査「{name}」" if name else f"ID {row['ID']} の行"
        errors.extend(f"・{label}：{e}" for e in validate_master_row(row))
        key = name.casefold()
        if name and key in seen:
            errors.append(f"・同じ品名に検査「{seen[key]}」と「{name}」があります")
        elif name:
            seen[key] = name
    if not errors and not any((parse_count(r["数"]) or 0) >= 1 for r in rows):
        errors.append(f"・品名「{product}」の検査（数が1以上）がマスタにありません")
    return errors


def build_details(conn: sqlite3.Connection, product: str) -> list[DetailInput]:
    """品名の検査（数が1以上）の明細を、マスタの順に空の入力で作る。"""
    details = []
    for row in db.get_master_for_product(conn, product):
        n = parse_count(row["数"]) or 0
        if n >= 1:
            details.append(DetailInput(to_text(row["検査名"]), [""] * n, [""] * n, standard_text(row)))
    return details


# ---------------------------------------------------------------
# 入力の変更
# ---------------------------------------------------------------
def has_any_input(detail: DetailInput) -> bool:
    """明細の入力欄（検査値・OK欄）に何か入っているか。"""
    return any(to_text(v) for v in list(detail.values) + list(detail.ok_values))


def _has_data(cover: CoverInput) -> bool:
    return bool(to_text(cover.approver) or to_text(cover.charge)) or any(
        has_any_input(d) or to_text(d.result) or to_text(d.inspector) for d in cover.details)


def change_product(conn: sqlite3.Connection, cover: CoverInput, product: str) -> Notice:
    """品名を変える。明細を作り直し、入力・判定・印鑑を消す（VBA版 OnProductChanged）。"""
    had_data = _has_data(cover)
    cover.product = to_text(product)
    cover.details = []
    cover.approver = cover.charge = ""
    if cover.product == "":
        return Notice()

    master_rows = db.get_master_for_product(conn, cover.product)
    if not master_rows:
        text = f"品名「{cover.product}」がマスタにありません。\n"
        candidates = find_product_candidates(conn, cover.product)
        if candidates:
            text += "\n似た品名の候補：\n　" + "、".join(candidates) + "\n"
        return Notice(WARNING, text + "\n品名を確認してください。", tuple(candidates))

    # 品名はマスタの書き方にそろえる（aaa-111 → AAA-111。NG 回数・ファイル名・DB の品名がそろう）
    cover.product = to_text(master_rows[0]["品名"])
    errors = validate_product_master(conn, cover.product)
    if errors:
        return Notice(WARNING, f"マスタの「{cover.product}」の設定に誤りがあります。\n" + "\n".join(errors)
                      + "\nマスタを修正してから、品名を入れ直してください。")

    cover.details = build_details(conn, cover.product)
    return Notice(INFO, MSG_REBUILT) if had_data else Notice()


def change_lot(cover: CoverInput, lot: str) -> None:
    """ロットを変える（入力・判定・印鑑はそのまま。VBA版 OnLotChanged）。"""
    cover.lot = to_text(lot)


def _clear_judgement(cover: CoverInput, index: int) -> bool:
    """明細の判定・検査者印と、表紙の承認者印・担当者印を消す。何か消したら True。"""
    detail = cover.details[index]
    removed = bool(to_text(detail.result) or to_text(detail.inspector)
                   or to_text(cover.approver) or to_text(cover.charge))
    detail.result = detail.inspector = detail.inspector_dept = ""
    detail.stamped_on = None
    cover.approver = cover.charge = ""
    return removed


def on_detail_changed(cover: CoverInput, index: int) -> Notice:
    """明細の入力が変わった。判定・印鑑を消し、入力が残っていればメッセージを返す（VBA版 OnDetailInputChanged）。"""
    removed = _clear_judgement(cover, index)
    if removed and has_any_input(cover.details[index]):
        return Notice(INFO, MSG_INPUT_CHANGED)
    return Notice()


# ---------------------------------------------------------------
# 押印
# ---------------------------------------------------------------
def check_inspector(conn: sqlite3.Connection, cover: CoverInput, index: int) -> stamp.InspectorCheck:
    """検査者印を押せるか（マスタは DB から読み直す。細部 k）。"""
    detail = cover.details[index]
    master = db.get_master_row(conn, cover.product, detail.name)
    return stamp.check_inspector_stamp(detail, master, cover.product)


def problem_rows(conn: sqlite3.Connection, cover: CoverInput, index: int) -> set[int]:
    """押印できない原因になっている行（0始まり）。OK欄が空・不正、基準で判定できない、基準と食い違う行。"""
    detail = cover.details[index]
    master = db.get_master_row(conn, cover.product, detail.name)
    rows: set[int] = set()
    for i, (value, ok_value) in enumerate(zip(detail.values, detail.ok_values)):
        ok_text = normalize_ok_ng(ok_value)
        if ok_text == "":
            rows.add(i)
            continue
        if master is None:
            continue
        judged = judge_value(master.get("検査のルール"), master.get("基準値1"), master.get("基準値2"), value)
        if not judged.judged or judged.result != ok_text:
            rows.add(i)
    return rows


def apply_inspector_stamp(conn: sqlite3.Connection, cover: CoverInput, index: int, person: str,
                          today: date) -> stamp.InspectorCheck:
    """押す直前にもう一度確かめてから、検査者印を押す（判定結果・部署・押した日を入れる）。"""
    check = check_inspector(conn, cover, index)
    if not check.ok:
        return check
    name = to_text(person)
    if name == "":
        return stamp.InspectorCheck(["・押す人が選ばれていません"])
    row = db.get_stamp(conn, name)
    detail = cover.details[index]
    detail.result = check.result
    detail.inspector = name
    detail.inspector_dept = to_text(row["部署"]) if row else ""
    detail.stamped_on = today
    return check


def apply_approver_stamp(cover: CoverInput, person: str) -> str:
    """承認者印を押す。押せなければ理由を返す。"""
    reason = stamp.check_approver_stamp(cover)
    if not reason:
        cover.approver = to_text(person)
    return reason


def apply_charge_stamp(cover: CoverInput, person: str) -> str:
    """担当者印を押す。押せなければ理由を返す。"""
    reason = stamp.check_charge_stamp(cover)
    if not reason:
        cover.charge = to_text(person)
    return reason


# ---------------------------------------------------------------
# 削除
# ---------------------------------------------------------------
def clear_detail(cover: CoverInput, index: int) -> None:
    """明細削除：明細の入力・判定・検査者印と、表紙の承認者印・担当者印を消す。"""
    detail = cover.details[index]
    detail.values = [""] * len(detail.values)
    detail.ok_values = [""] * len(detail.ok_values)
    _clear_judgement(cover, index)


def clear_cover(cover: CoverInput) -> None:
    """表紙削除：表紙の入力と印鑑を消す（品名が消えるので明細も消える）。"""
    cover.product = cover.lot = cover.state = ""
    cover.day = None
    cover.details = []
    cover.approver = cover.charge = ""


def clear_all(cover: CoverInput) -> None:
    """一括削除：全明細の入力と印鑑を消してから、表紙削除と同じことをする。"""
    for i in range(len(cover.details)):
        clear_detail(cover, i)
    clear_cover(cover)


# ---------------------------------------------------------------
# 日付・保存していない入力
# ---------------------------------------------------------------
def parse_date(text: str) -> date | None:
    """日付の文字を date にする（2026/09/01・2026-9-1・全角も可）。空なら None、読めなければ ValueError。"""
    s = unicodedata.normalize("NFKC", to_text(text)).strip()
    if s == "":
        return None
    m = _DATE_PATTERN.fullmatch(s)
    if not m:
        raise ValueError(f"日付を読み取れません（{text}）。2026/09/01 の形で入力してください")
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError as e:
        raise ValueError(f"日付を読み取れません（{text}）。存在しない日付です") from e


def format_date(day: date | None) -> str:
    """画面に出す日付（2026/09/01）。"""
    return day.strftime(DATE_DISPLAY_FORMAT) if isinstance(day, date) else ""


def snapshot(cover: CoverInput) -> dict:
    """入力の内容の写し（保存した時の内容と比べるのに使う）。"""
    return copy.deepcopy(asdict(cover))


def is_empty(cover: CoverInput) -> bool:
    """表紙も明細も何も入っていないか。"""
    return not (to_text(cover.product) or to_text(cover.lot) or to_text(cover.state) or cover.day
                or _has_data(cover))


def has_unsaved_input(cover: CoverInput, saved: dict | None) -> bool:
    """保存していない入力があるか（何も入っていなければ False）。"""
    if is_empty(cover):
        return False
    return saved is None or snapshot(cover) != saved
