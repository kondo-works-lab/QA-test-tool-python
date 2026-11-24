"""保存（Excel／PDF）・ファイル名（【NG】・_n回目）・保存履歴・DB 登録。

画面は使わない。確認のダイアログ（保存形式・保存先・上書き・不足の確認）は画面の側で出す。
使い方：
  1. check_ready_to_save で不足を調べ、あれば「このまま保存しますか」と確認する
  2. plan_save で保存の準備（DB に書けるかの確認・NG 回数・保存先・上書きの有無）
  3. 上書きになるファイル（plan.existing_files）と DB の上書き（plan.db_overwrite）を確認する
     どれかで「いいえ」なら何もしない（細部 e）
  4. execute_save で保存し、build_result_message の文を表示する
"""

from __future__ import annotations

import sqlite3
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from app import db, excel_out, mail, pdf_out
from app.judge import RESULT_NG, calc_overall, normalize_ok_ng, to_text

# ---------------------------------------------------------------
# 定数
# ---------------------------------------------------------------
NG_FILE_PREFIX = "【NG】"
EXCEL_FOLDER_NAME = "Excel"
PDF_FOLDER_NAME = "PDF"
EXCEL_EXT = ".xlsx"
PDF_EXT = ".pdf"
FILE_DATE_FORMAT = "%Y%m%d"
INVALID_FILE_CHARS = ("\\", "/", ":", "*", "?", '"', "<", ">", "|")
CONTROL_CHAR_MAX = 0x1F       # これ以下の文字（改行・タブなど）はファイル名に使えない
PDF_WORK_NAME = "PDF変換用.xlsx"


class SaveError(Exception):
    """保存を始められない（何も保存していない）。"""


# ---------------------------------------------------------------
# 入力
# ---------------------------------------------------------------
@dataclass
class DetailInput:
    """明細（検査1つ）の入力。"""

    name: str                                   # 検査名
    values: list[str]                           # 検査値（No.1 から順）
    ok_values: list[str]                        # OK欄
    standard: str = ""                          # 基準値欄の文
    result: str = ""                            # 明細の総合判定（OK／NG、未判定は ""）
    inspector: str = ""                         # 検査者印の氏名（押していなければ ""）
    inspector_dept: str = ""                    # 検査者の部署（データ印の上の段）
    stamped_on: date | None = None              # 検査者印を押した日（データ印の中の段）


@dataclass
class CoverInput:
    """表紙の入力と、明細の一覧。"""

    product: str
    lot: str
    state: str
    day: date | None
    details: list[DetailInput] = field(default_factory=list)
    approver: str = ""                          # 承認者印の氏名
    charge: str = ""                            # 担当者印の氏名

    @property
    def overall(self) -> str:
        """総合判定（明細の判定結果から決める）。"""
        return calc_overall(d.result for d in self.details)

    @property
    def is_ng(self) -> bool:
        return self.overall == RESULT_NG


@dataclass
class SavePlan:
    """plan_save の結果（保存の準備）。"""

    folder: Path
    want_excel: bool
    want_pdf: bool
    is_ng: bool
    ng_count: int                               # NG なら何回目か、OK なら 0
    excel_path: Path | None
    pdf_path: Path | None
    existing_files: list[Path]                  # 上書きになるファイル
    db_errors: list[str]                        # DB に登録できない理由（空なら登録できる）
    db_overwrite: bool                          # DB の同じ品名＋ロット＋NG回数を上書きするか
    saved_at: datetime                          # 保存の時刻（検査日時・保存日時に使う）


@dataclass
class SaveResult:
    """execute_save の結果。"""

    plan: SavePlan
    saved: list[Path] = field(default_factory=list)
    failed: dict[str, str] = field(default_factory=dict)     # 形式 → 失敗の理由
    history_errors: list[str] = field(default_factory=list)
    db_registered: int = 0
    db_skipped: list[str] = field(default_factory=list)      # 登録しなかった理由
    db_error: str = ""                                       # 登録に失敗した理由
    mail: mail.MailResult | None = None                      # NG メールの下書き（NG のときだけ）


# ---------------------------------------------------------------
# ファイル名
# ---------------------------------------------------------------
def _has_invalid_file_char(text: str) -> bool:
    return any(ch in text for ch in INVALID_FILE_CHARS) or any(ord(ch) <= CONTROL_CHAR_MAX for ch in text)


def check_file_name_parts(cover: CoverInput) -> list[str]:
    """ファイル名に使う品名・ロット・日付を調べ、問題の一覧を返す（問題なしなら空）。"""
    errors: list[str] = []
    product, lot = to_text(cover.product), to_text(cover.lot)
    if product == "":
        errors.append("・品名が入力されていません")
    if lot == "":
        errors.append("・ロットが入力されていません")
    if cover.day is None:
        errors.append("・日付が入力されていません")
    elif not isinstance(cover.day, date):
        errors.append("・日付を日付として読み取れません")
    if _has_invalid_file_char(product):
        errors.append('・品名に使用できない文字（\\ / : * ? " < > | や改行など）が含まれています')
    if _has_invalid_file_char(lot):
        errors.append('・ロットに使用できない文字（\\ / : * ? " < > | や改行など）が含まれています')
    return errors


def build_base_name(cover: CoverInput) -> str:
    """品名_ロット_yyyymmdd。"""
    return f"{to_text(cover.product)}_{to_text(cover.lot)}_{cover.day.strftime(FILE_DATE_FORMAT)}"


def ng_suffix(ng_count: int) -> str:
    """NG の2回目以降は「_n回目」、それ以外は ""。"""
    return f"_{ng_count}回目" if ng_count >= 2 else ""


def build_file_name(cover: CoverInput, extension: str, ng_count: int) -> str:
    """保存のファイル名。NG（ng_count が1以上）なら先頭に【NG】、2回目以降は末尾に「_n回目」。"""
    prefix = NG_FILE_PREFIX if ng_count >= 1 else ""
    return f"{prefix}{build_base_name(cover)}{ng_suffix(ng_count)}{extension}"


# ---------------------------------------------------------------
# 保存の前の確認
# ---------------------------------------------------------------
def check_ready_to_save(cover: CoverInput) -> list[str]:
    """判定・印鑑の不足の一覧（空でなければ「このまま保存しますか」と確認する）。"""
    missing: list[str] = []
    if any(normalize_ok_ng(d.result) == "" for d in cover.details):
        missing.append("・判定が済んでいない検査があります")
    if to_text(cover.approver) == "":
        missing.append("・承認者印がありません")
    if to_text(cover.charge) == "":
        missing.append("・担当者印がありません")
    no_stamp = [to_text(d.name) for d in cover.details if to_text(d.inspector) == ""]
    if no_stamp:
        missing.append("・検査担当者印がありません：" + "、".join(no_stamp))
    return missing


def registration_data(cover: CoverInput, saved_at: datetime) -> tuple[dict, list[dict]]:
    """DB 登録に渡す表紙と明細（検査日時は今回の保存の時刻。決定#14）。"""
    header = {"品名": cover.product, "ロット番号": cover.lot, "状態": cover.state,
              "日付": cover.day, "検査日時": saved_at}
    details = [{db.DETAIL_NAME: d.name, db.DETAIL_RESULT: d.result,
                db.DETAIL_ITEMS: list(d.values), db.DETAIL_INSPECTOR: d.inspector}
               for d in cover.details]
    return header, details


def last_folder(conn: sqlite3.Connection) -> Path | None:
    """前回の保存先（フォルダが今も有れば）。保存先を選ぶ画面の初めの場所に使う。"""
    text = db.get_settings(conn).get(db.SETTING_LAST_FOLDER, "")
    if text and Path(text).is_dir():
        return Path(text)
    return None


def plan_save(
    conn: sqlite3.Connection,
    cover: CoverInput,
    folder: Path,
    want_excel: bool,
    want_pdf: bool,
    now: datetime | None = None,
) -> SavePlan:
    """保存の準備。始められなければ SaveError、DB が使用中なら db.DbBusyError（どちらも何も保存しない）。

    NG のときは形式に関係なく Excel・PDF の両方を保存する。
    """
    if not cover.details:
        raise SaveError("明細がありません。表紙の品名を入力してください。")
    is_ng = cover.is_ng
    if is_ng:
        want_excel = want_pdf = True
    if not (want_excel or want_pdf):
        raise SaveError("保存する形式（Excel／PDF）を選んでください。")
    errors = check_file_name_parts(cover) + excel_out.check_sheet_names(d.name for d in cover.details)
    if errors:
        raise SaveError("保存できません。\n" + "\n".join(errors))

    db.check_writable(conn)    # Excel・PDF より先に、DB に書けるか確かめる（6.3）

    folder = Path(folder)
    ng_count = db.count_ng_saves(conn, cover.product, cover.lot) + 1 if is_ng else 0
    excel_path = folder / EXCEL_FOLDER_NAME / build_file_name(cover, EXCEL_EXT, ng_count) if want_excel else None
    pdf_path = folder / PDF_FOLDER_NAME / build_file_name(cover, PDF_EXT, ng_count) if want_pdf else None
    existing = [p for p in (excel_path, pdf_path) if p is not None and p.exists()]

    saved_at = (now or datetime.now()).replace(microsecond=0)
    header, details = registration_data(cover, saved_at)
    db_errors = db.validate_registration(header, details)
    db_overwrite = not db_errors and db.inspection_exists(conn, cover.product, cover.lot, ng_count)

    return SavePlan(folder, want_excel, want_pdf, is_ng, ng_count, excel_path, pdf_path,
                    existing, db_errors, db_overwrite, saved_at)


# ---------------------------------------------------------------
# 保存
# ---------------------------------------------------------------
def _prepare_folder(path: Path) -> None:
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise SaveError(f"保存用のフォルダを作れませんでした。\n{path}\n{e}") from e


def execute_save(
    conn: sqlite3.Connection,
    plan: SavePlan,
    cover: CoverInput,
    db_path: Path = db.DEFAULT_DB_PATH,
    template_path: Path = excel_out.TEMPLATE_PATH,
    converter: Callable[[Path, Path], None] = pdf_out.convert_to_pdf,
    copy_text: Callable[[str], None] | None = None,
) -> SaveResult:
    """Excel・PDF を保存し、保存履歴に書き、DB に登録する。NG なら最後に Gmail の下書きを開く。

    フォルダを作れなければ SaveError（何も保存しない）。それ以外の失敗は結果に入れて返す。
    copy_text：NG メールの本文をクリップボードにコピーする（画面から渡す）
    """
    result = SaveResult(plan)
    for path in (plan.excel_path, plan.pdf_path):
        if path is not None:
            _prepare_folder(path.parent)

    approver = to_text(cover.approver)

    def record(kind: str, path: Path | str) -> None:
        try:
            db.add_history(conn, kind, cover.product, cover.lot, approver, str(path), plan.ng_count, plan.saved_at)
        except (db.DbError, sqlite3.Error) as e:
            result.history_errors.append(f"保存履歴（{kind}）の記録に失敗しました：{e}")

    if plan.excel_path is not None:
        try:
            excel_out.save_excel(cover, plan.excel_path, template_path)
            result.saved.append(plan.excel_path)
            record(db.HIST_TYPE_EXCEL, plan.excel_path)
        except (excel_out.ExcelOutError, OSError) as e:
            result.failed[db.HIST_TYPE_EXCEL] = str(e)

    if plan.pdf_path is not None:
        try:
            with tempfile.TemporaryDirectory(prefix="qa_save_") as work:
                work_xlsx = Path(work) / PDF_WORK_NAME
                excel_out.save_excel(cover, work_xlsx, template_path, for_pdf=True)
                converter(work_xlsx, plan.pdf_path)
            result.saved.append(plan.pdf_path)
            record(db.HIST_TYPE_PDF, plan.pdf_path)
        except (excel_out.ExcelOutError, pdf_out.PdfError, OSError) as e:
            result.failed[db.HIST_TYPE_PDF] = str(e)

    # DB 登録（Q2：ファイルが1つも保存できなければ登録しない。決定#15：登録できない内容なら登録しない）
    if not result.saved:
        result.db_skipped.append("・ファイルを保存できなかったため、DB に登録していません")
    elif plan.db_errors:
        result.db_skipped.extend(plan.db_errors)
    else:
        header, details = registration_data(cover, plan.saved_at)
        try:
            result.db_registered = db.register_inspections(
                conn, header, details, plan.ng_count, overwrite=plan.db_overwrite, now=plan.saved_at)
            record(db.HIST_TYPE_DB, db_path)
        except (db.DbError, ValueError, sqlite3.Error) as e:
            result.db_error = str(e)

    if result.saved:
        try:
            db.save_settings(conn, {db.SETTING_LAST_FOLDER: str(plan.folder)})
        except (db.DbError, sqlite3.Error) as e:
            result.history_errors.append(f"前回の保存先を覚えられませんでした：{e}")

    # NG なら Gmail の下書きを開く（送信はしない）。設定は DB から読み直す（細部 k）
    if plan.is_ng:
        excel = plan.excel_path if plan.excel_path in result.saved else None
        pdf = plan.pdf_path if plan.pdf_path in result.saved else None
        try:
            settings = db.get_settings(conn)
        except sqlite3.Error as e:
            result.mail = mail.MailResult(False, error=f"設定を読めませんでした。\n{e}")
        else:
            result.mail = mail.open_ng_draft(settings, cover, plan.ng_count, excel, pdf, copy_text=copy_text)
            if result.mail.opened:
                record(db.HIST_TYPE_MAIL, result.mail.to)
    return result


def build_result_message(result: SaveResult) -> str:
    """保存の結果のメッセージ。"""
    lines: list[str] = []
    if not result.failed:
        lines.append("保存しました。")
    elif result.saved:
        lines.append(f"一部だけ保存しました。（保存できなかった形式：{' '.join(result.failed)}）")
    else:
        lines.append("保存できませんでした。")
    lines.extend(str(p) for p in result.saved)
    for kind, reason in result.failed.items():
        lines.append(f"※ {kind} の保存に失敗しました：{reason}")

    if result.db_registered:
        ng = f"NG {result.plan.ng_count}回目" if result.plan.ng_count else "判定 OK"
        lines.append(f"DB に登録しました（{result.db_registered}件、{ng}）")
    elif result.db_error:
        lines.append("ファイルは保存しました。DB 登録に失敗しました")
        lines.append(result.db_error)
    elif result.db_skipped:
        lines.append("DB には登録していません。")
        lines.extend(result.db_skipped)

    if result.mail is not None:
        lines.append("")
        lines.extend(mail.result_lines(result.mail, result.plan.ng_count, result.plan.pdf_path in result.saved))

    lines.extend(result.history_errors)
    return "\n".join(lines)
