"""mail.py のテスト（ブラウザ・エクスプローラーは開かず、開こうとした内容だけを確かめる）。"""

import urllib.parse
from datetime import datetime
from pathlib import Path

from app import db, mail, save
from app.mail import build_body, build_compose_url, build_subject, open_ng_draft, result_lines
from app.save import DetailInput
from tests.conftest import make_cover

AT = "@"                                     # 架空のアドレスを組み立てる（アドレスをそのまま書かない）
ADDR_TO = "qa" + AT + "example.test"
ADDR_CC = "lead" + AT + "example.test"
ADDR_ME = "me" + AT + "example.test"
EXCEL = Path(r"C:\out\Excel\【NG】AAA-111_S-LP999999_20260901.xlsx")
PDF = Path(r"C:\out\PDF\【NG】AAA-111_S-LP999999_20260901.pdf")


def settings(**kwargs):
    s = {db.SETTING_MAIL_ACCOUNT: "", db.SETTING_MAIL_TO: ADDR_TO, db.SETTING_MAIL_CC: "",
         db.SETTING_MAIL_SUBJECT: ""}
    s.update(kwargs)
    return s


def params(url):
    return {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlsplit(url).query).items()}


class TestText:
    def test_件名(self):
        cover = make_cover(result_a="NG")
        assert build_subject(settings(), cover) == "【NG】QA試験 AAA-111 S-LP999999"
        assert build_subject(settings(**{db.SETTING_MAIL_SUBJECT: "至急"}), cover) == "至急"

    def test_本文はVBA版と同じ並び(self):
        body, omitted = build_body(make_cover(result_a="NG"), 2, EXCEL, PDF)
        assert omitted == 0
        assert body == (
            "QA試験で NG の検査がありました。\n\n品名：AAA-111\nロット番号：S-LP999999\n状態：量産\n"
            "日付：2026/09/01\nNG 回数：2回目\n\n■ NG の検査\n・耐熱テスト（検査員：田中）\n　No.2：320\n\n"
            "■ 保存したファイル\n【NG】AAA-111_S-LP999999_20260901.xlsx\n"
            "【NG】AAA-111_S-LP999999_20260901.pdf（添付）\n")

    def test_PDFが無ければ添付の行も無い(self):
        body, _ = build_body(make_cover(result_a="NG"), 1, EXCEL, None)
        assert "（添付）" not in body and EXCEL.name in body


class TestUrl:
    def test_URLの中身(self):
        s = settings(**{db.SETTING_MAIL_CC: ADDR_CC, db.SETTING_MAIL_ACCOUNT: ADDR_ME})
        url, full, omitted = build_compose_url(s, make_cover(result_a="NG"), 1, EXCEL, PDF)
        assert url.startswith(mail.GMAIL_COMPOSE_URL + "&to=")
        p = params(url)
        assert (p["to"], p["cc"], p["authuser"]) == (ADDR_TO, ADDR_CC, ADDR_ME)
        assert p["su"] == "【NG】QA試験 AAA-111 S-LP999999"
        assert p["body"] == full and omitted == 0

    def test_空のCCとアカウントは付けない(self):
        url, _, _ = build_compose_url(settings(), make_cover(result_a="NG"), 1, EXCEL, PDF)
        assert "&cc=" not in url and "&authuser=" not in url

    def test_長すぎるときはNGの項目を減らす_Q1(self):
        cover = make_cover(result_a="NG")
        cover.details[0] = DetailInput("耐熱テスト", [f"不合格の値{i}" for i in range(50)], ["NG"] * 50,
                                       "", "NG", "田中")
        url, full, omitted = build_compose_url(settings(), cover, 1, EXCEL, PDF)
        assert len(url) <= mail.URL_MAX_LENGTH
        assert 0 < omitted < 50
        body = params(url)["body"]
        assert f"ほか {omitted} 件" in body and "No.50" not in body
        assert "No.50：不合格の値49" in full                     # 全文には全部ある


class TestOpen:
    def test_開いてPDFを選んで本文をコピー(self, opened):
        copied = []
        result = open_ng_draft(settings(), make_cover(result_a="NG"), 1, EXCEL, PDF, copy_text=copied.append)
        assert result.opened and result.to == ADDR_TO and result.copied
        assert len(opened["urls"]) == 1 and opened["files"] == [PDF]
        assert copied[0].startswith("QA試験で NG の検査がありました。")

    def test_宛先が空なら開かず設定の場所を伝える_提案1(self, opened):
        result = open_ng_draft(settings(**{db.SETTING_MAIL_TO: " "}), make_cover(result_a="NG"), 1, EXCEL, PDF)
        assert not result.opened and result.error == mail.MSG_NO_TO
        assert "「管理」→「設定」" in result.error
        assert opened["urls"] == [] and opened["files"] == []

    def test_PDFが無ければフォルダは開かない(self, opened):
        result = open_ng_draft(settings(), make_cover(result_a="NG"), 1, EXCEL, None)
        assert result.opened and opened["files"] == []
        assert "添付するファイルがありません" in "\n".join(result_lines(result, 1, pdf_saved=False))

    def test_ブラウザを開けない(self):
        def fail(url):
            raise OSError("既定のブラウザがありません")

        result = open_ng_draft(settings(), make_cover(result_a="NG"), 1, EXCEL, PDF, open_url=fail)
        assert not result.opened and mail.MSG_BROWSER_FAILED in result.error
        assert result_lines(result, 1, True)[0] == "※ NG メールの下書きを作れませんでした（ファイルは保存済み）。"

    def test_コピーできなくても下書きは開く(self, opened):
        def fail(text):
            raise RuntimeError("クリップボードが使用中")

        result = open_ng_draft(settings(), make_cover(result_a="NG"), 1, EXCEL, PDF, copy_text=fail)
        assert result.opened and not result.copied and "クリップボードが使用中" in result.copy_error


class TestMessage:
    def test_いつもの文(self):
        lines = result_lines(mail.MailResult(True, ADDR_TO, copied=True), 1, True)
        assert lines[0] == f"NG メール（1回目）の下書きを Gmail で開きました。（宛先：{ADDR_TO}）"
        assert "ドラッグして添付" in lines[1]
        assert "クリップボードにもコピーしました" in lines[2]

    def test_短くしたときは全文がクリップボードにある_提案2(self):
        text = "\n".join(result_lines(mail.MailResult(True, ADDR_TO, omitted=7, copied=True), 1, True))
        assert "ほか 7 件" in text and "全文はクリップボードにコピーしました" in text


# ---------------------------------------------------------------
# 保存の流れとのつながり（段階6 Q2）
# ---------------------------------------------------------------
def fake_converter(xlsx, pdf):
    Path(pdf).write_bytes(b"%PDF-1.4 test")


def run_save(conn, cover, folder, copy_text=None):
    plan = save.plan_save(conn, cover, folder, True, True, datetime(2026, 11, 22, 10, 0, 0))
    return save.execute_save(conn, plan, cover, db_path=Path("test.db"), converter=fake_converter,
                             copy_text=copy_text)


def test_NGで保存すると下書きを開いて保存履歴に残す(conn, tmp_path, opened):
    db.save_settings(conn, {db.SETTING_MAIL_TO: ADDR_TO})
    copied = []
    result = run_save(conn, make_cover(result_a="NG"), tmp_path, copied.append)
    assert result.mail.opened and len(opened["urls"]) == 1
    assert opened["files"] == [tmp_path / "PDF" / "【NG】AAA-111_S-LP999999_20260901.pdf"]
    kinds = [(r["種類"], r["保存先"]) for r in db.list_history(conn)]
    assert kinds[-1] == (db.HIST_TYPE_MAIL, ADDR_TO)
    message = save.build_result_message(result)
    assert "NG メール（1回目）の下書きを Gmail で開きました" in message
    assert copied and "クリップボードにもコピーしました" in message


def test_OKなら下書きは開かない(conn, tmp_path, opened):
    db.save_settings(conn, {db.SETTING_MAIL_TO: ADDR_TO})
    result = run_save(conn, make_cover(), tmp_path)
    assert result.mail is None and opened["urls"] == []
    assert db.HIST_TYPE_MAIL not in [r["種類"] for r in db.list_history(conn)]


def test_宛先が空なら開かずメッセージ(conn, tmp_path, opened):
    result = run_save(conn, make_cover(result_a="NG"), tmp_path)
    assert not result.mail.opened and opened["urls"] == []
    assert mail.MSG_NO_TO in save.build_result_message(result)
    assert db.HIST_TYPE_MAIL not in [r["種類"] for r in db.list_history(conn)]


def test_PDFに失敗しても下書きは開く(conn, tmp_path, opened):
    db.save_settings(conn, {db.SETTING_MAIL_TO: ADDR_TO})
    cover = make_cover(result_a="NG")
    plan = save.plan_save(conn, cover, tmp_path, True, True, datetime(2026, 11, 22, 10, 0, 0))

    def fail(xlsx, pdf):
        raise save.pdf_out.PdfError("LibreOffice を起動できません")

    result = save.execute_save(conn, plan, cover, converter=fail)
    assert result.mail.opened and opened["files"] == []
    assert "添付するファイルがありません" in save.build_result_message(result)
