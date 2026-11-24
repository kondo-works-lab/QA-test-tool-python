"""NG メールの下書き（Gmail の作成画面を開く。送信はしない）。

VBA版 modMail と同じ：
・既定のブラウザで Gmail の新規メール作成画面を、宛先・CC・件名・本文を入れて開く
・PDF は自動で添付できないため、PDF を選んだ状態で保存先フォルダを開く（人がドラッグして添付・送信する）
・宛先が空なら開かない。件名が空なら「【NG】QA試験 品名 ロット番号」。アカウントが空ならログイン中のアカウント
Python版で足したこと：
・URL が長すぎるときは、本文の NG の行を一部だけにする（段階6 Q1）
・本文（短くしていない全文）をクリップボードにもコピーする（段階6 提案2）
ブラウザ・エクスプローラー・クリップボードを使う部分は、引数で差し替えられる（テストでは開かない）。
"""

from __future__ import annotations

import subprocess
import urllib.parse
import webbrowser
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from app import db
from app.judge import RESULT_NG, normalize_ok_ng, to_text

if TYPE_CHECKING:
    from app.save import CoverInput

# ---------------------------------------------------------------
# 定数
# ---------------------------------------------------------------
GMAIL_COMPOSE_URL = "https://mail.google.com/mail/?view=cm&fs=1"
URL_MAX_LENGTH = 2000                   # これより長い URL は本文を短くする（ブラウザ・Windows で開けないことがあるため）
DEFAULT_SUBJECT = "【NG】QA試験 {product} {lot}"
NG_ITEM_SEPARATOR = "、"
DATE_FORMAT = "%Y/%m/%d"

MSG_NO_TO = "宛先が設定されていません。「管理」→「設定」の「NGメール 宛先」を入れてください。"
MSG_BROWSER_FAILED = "ブラウザで Gmail の作成画面を開けませんでした。"
MSG_OMITTED = "　ほか {count} 件（添付の PDF を見てください）"


@dataclass
class MailResult:
    """下書きを開いた結果。"""

    opened: bool
    to: str = ""
    error: str = ""                 # 開けなかった理由
    omitted: int = 0                # URL が長いため本文から省いた NG の項目の数
    copied: bool = False            # 本文をクリップボードにコピーできたか
    copy_error: str = ""
    folder_error: str = ""          # PDF のフォルダを開けなかった理由


# ---------------------------------------------------------------
# 件名・本文・URL
# ---------------------------------------------------------------
def build_subject(settings: dict[str, str], cover: CoverInput) -> str:
    """件名。設定が空なら「【NG】QA試験 品名 ロット番号」。"""
    subject = to_text(settings.get(db.SETTING_MAIL_SUBJECT))
    return subject or DEFAULT_SUBJECT.format(product=to_text(cover.product), lot=to_text(cover.lot))


def ng_items(cover: CoverInput) -> list[tuple[str, list[str]]]:
    """NG の検査ごとに（見出し、NG の項目「No.n：検査値」の一覧）。"""
    result = []
    for detail in cover.details:
        if normalize_ok_ng(detail.result) != RESULT_NG:
            continue
        items = [f"No.{i}：{to_text(v)}" for i, (v, ok) in enumerate(zip(detail.values, detail.ok_values), start=1)
                 if normalize_ok_ng(ok) == RESULT_NG]
        result.append((f"・{to_text(detail.name)}（検査員：{to_text(detail.inspector)}）", items))
    return result


def build_body(cover: CoverInput, ng_count: int, excel_path: Path | None, pdf_path: Path | None,
               max_items: int | None = None) -> tuple[str, int]:
    """本文と、省いた NG の項目の数。max_items を決めると、NG の項目をその数までにする。"""
    lines = ["QA試験で NG の検査がありました。", "",
             f"品名：{to_text(cover.product)}",
             f"ロット番号：{to_text(cover.lot)}",
             f"状態：{to_text(cover.state)}"]
    if cover.day is not None:
        lines.append(f"日付：{cover.day.strftime(DATE_FORMAT)}")
    lines += [f"NG 回数：{ng_count}回目", "", "■ NG の検査"]

    remaining = max_items
    omitted = 0
    for heading, items in ng_items(cover):
        shown = items if remaining is None else items[:max(remaining, 0)]
        omitted += len(items) - len(shown)
        if remaining is not None:
            remaining -= len(shown)
        lines.append(heading)
        if shown:
            lines.append("　" + NG_ITEM_SEPARATOR.join(shown))
    if omitted:
        lines.append(MSG_OMITTED.format(count=omitted))

    # URL が長くなりすぎないよう、ファイルはフォルダを除いた名前だけ書く（VBA版と同じ）
    lines += ["", "■ 保存したファイル"]
    if excel_path:
        lines.append(Path(excel_path).name)
    if pdf_path:
        lines.append(f"{Path(pdf_path).name}（添付）")
    return "\n".join(lines) + "\n", omitted


def _quote(text: str) -> str:
    """URL 用に UTF-8 で変換する。"""
    return urllib.parse.quote(text, safe="")


def _compose_url(settings: dict[str, str], subject: str, body: str) -> str:
    url = GMAIL_COMPOSE_URL + "&to=" + _quote(to_text(settings.get(db.SETTING_MAIL_TO)))
    cc = to_text(settings.get(db.SETTING_MAIL_CC))
    if cc:
        url += "&cc=" + _quote(cc)
    url += "&su=" + _quote(subject) + "&body=" + _quote(body)
    account = to_text(settings.get(db.SETTING_MAIL_ACCOUNT))
    if account:
        url += "&authuser=" + _quote(account)
    return url


def build_compose_url(settings: dict[str, str], cover: CoverInput, ng_count: int, excel_path: Path | None,
                      pdf_path: Path | None) -> tuple[str, str, int]:
    """（作成画面の URL、全文の本文、URL の本文から省いた NG の項目の数）。

    URL が URL_MAX_LENGTH を超えるときは、収まるまで NG の項目を減らす（段階6 Q1）。
    """
    subject = build_subject(settings, cover)
    full_body, _ = build_body(cover, ng_count, excel_path, pdf_path)
    url = _compose_url(settings, subject, full_body)
    if len(url) <= URL_MAX_LENGTH:
        return url, full_body, 0
    total = sum(len(items) for _, items in ng_items(cover))
    for keep in range(total - 1, -1, -1):
        body, omitted = build_body(cover, ng_count, excel_path, pdf_path, max_items=keep)
        url = _compose_url(settings, subject, body)
        if len(url) <= URL_MAX_LENGTH:
            return url, full_body, omitted
    return url, full_body, total                 # 項目を全部省いても長いとき（品名などが長い）はそのまま開く


# ---------------------------------------------------------------
# 開く
# ---------------------------------------------------------------
def select_in_explorer(path: Path) -> None:
    """ファイルを選んだ状態でフォルダを開く（explorer /select,）。"""
    subprocess.Popen(f'explorer /select,"{Path(path)}"')


def open_ng_draft(
    settings: dict[str, str],
    cover: CoverInput,
    ng_count: int,
    excel_path: Path | None,
    pdf_path: Path | None,
    open_url: Callable[[str], bool] | None = None,
    select_file: Callable[[Path], None] | None = None,
    copy_text: Callable[[str], None] | None = None,
) -> MailResult:
    """NG メールの下書きを開く。送信はしない。

    open_url：URL をブラウザで開く（既定は webbrowser.open）
    select_file：ファイルを選んだ状態でフォルダを開く（既定は select_in_explorer）
    copy_text：本文をクリップボードにコピーする（画面から渡す。無ければコピーしない）
    """
    open_url = open_url or webbrowser.open
    select_file = select_file or select_in_explorer
    to = to_text(settings.get(db.SETTING_MAIL_TO))
    if to == "":
        return MailResult(False, error=MSG_NO_TO)

    url, full_body, omitted = build_compose_url(settings, cover, ng_count, excel_path, pdf_path)
    try:
        opened = open_url(url)
    except (OSError, webbrowser.Error) as e:
        return MailResult(False, to, f"{MSG_BROWSER_FAILED}\n{e}")
    if opened is False:
        return MailResult(False, to, MSG_BROWSER_FAILED)

    result = MailResult(True, to, omitted=omitted)
    if pdf_path:            # PDF の保存に失敗したときはフォルダを開かない（VBA版と同じ）
        try:
            select_file(Path(pdf_path))
        except OSError as e:
            result.folder_error = f"保存先のフォルダを開けませんでした。\n{e}"
    if copy_text is not None:
        try:
            copy_text(full_body)
            result.copied = True
        except (OSError, RuntimeError) as e:
            result.copy_error = f"本文をクリップボードにコピーできませんでした。\n{e}"
    return result


def result_lines(result: MailResult, ng_count: int, pdf_saved: bool) -> list[str]:
    """保存の結果のメッセージに足す行（VBA版の文＋クリップボードのお知らせ）。"""
    if not result.opened:
        return ["※ NG メールの下書きを作れませんでした（ファイルは保存済み）。", result.error]
    lines = [f"NG メール（{ng_count}回目）の下書きを Gmail で開きました。（宛先：{result.to}）"]
    if pdf_saved:
        lines.append("開いたフォルダの PDF を作成画面にドラッグして添付し、内容を確認して送信してください。")
    else:
        lines.append("※ PDF を保存できなかったため、添付するファイルがありません。")
    if result.folder_error:
        lines.append(result.folder_error)
    if result.copied and result.omitted:
        lines += [f"※ URL が長くなるため、作成画面の本文は NG の検査を一部だけにしています（ほか {result.omitted} 件）。",
                  "　全文はクリップボードにコピーしました。本文を消して Ctrl+V で貼り付けてください。"]
    elif result.copied:
        lines += ["※ 本文はクリップボードにもコピーしました。作成画面の本文が切れていたら、",
                  "　本文を消して Ctrl+V で貼り付けてください。"]
    elif result.omitted:
        lines.append(f"※ URL が長くなるため、作成画面の本文は NG の検査を一部だけにしています（ほか {result.omitted} 件）。")
    if result.copy_error:
        lines.append(result.copy_error)
    return lines
