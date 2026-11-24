"""save.py のテスト。DB・保存先は一時フォルダ。PDF 変換は差し替える。"""

from datetime import date, datetime
from pathlib import Path

import pytest

from app import db, save
from app.save import (
    CoverInput, DetailInput, build_file_name, build_result_message, check_file_name_parts,
    check_ready_to_save, execute_save, ng_suffix, plan_save,
)
from tests.conftest import make_cover

NOW = datetime(2026, 11, 22, 10, 30, 0, 123456)


def fake_converter(xlsx, pdf):
    assert Path(xlsx).exists()
    Path(pdf).write_bytes(b"%PDF-1.4 test")


def failing_converter(xlsx, pdf):
    raise save.pdf_out.PdfError("LibreOffice を起動できません。インストールを確認してください")


def run_save(conn, cover, folder, want_excel=True, want_pdf=True, converter=fake_converter, now=NOW):
    plan = plan_save(conn, cover, folder, want_excel, want_pdf, now)
    return execute_save(conn, plan, cover, db_path=Path("test.db"), converter=converter)


def history(conn):
    return [(r["種類"], Path(r["保存先"]).name, r["NG回数"]) for r in db.list_history(conn)]


# ---------------------------------------------------------------
# ファイル名
# ---------------------------------------------------------------
class TestFileName:
    def test_OKとNGと回数(self, cover):
        assert build_file_name(cover, ".xlsx", 0) == "AAA-111_S-LP999999_20260901.xlsx"
        assert build_file_name(cover, ".pdf", 1) == "【NG】AAA-111_S-LP999999_20260901.pdf"
        assert build_file_name(cover, ".xlsx", 2) == "【NG】AAA-111_S-LP999999_20260901_2回目.xlsx"
        assert ng_suffix(0) == ng_suffix(1) == "" and ng_suffix(3) == "_3回目"

    def test_ファイル名のチェック(self):
        cover = make_cover(product="", lot="A/B", day=None)
        assert check_file_name_parts(cover) == [
            "・品名が入力されていません", "・日付が入力されていません",
            '・ロットに使用できない文字（\\ / : * ? " < > | や改行など）が含まれています']

    @pytest.mark.parametrize("bad", ['A"B', "A<B", "A|B", "A\tB", "A\nB"])
    def test_使えない文字と改行(self, bad):
        assert len(check_file_name_parts(make_cover(product=bad))) == 1

    def test_問題なし(self, cover):
        assert check_file_name_parts(cover) == []


class TestReady:
    def test_不足なし(self, cover):
        assert check_ready_to_save(cover) == []

    def test_不足の一覧(self):
        cover = make_cover(approver="", charge="")
        cover.details[1].result = ""
        cover.details[1].inspector = ""
        assert check_ready_to_save(cover) == [
            "・判定が済んでいない検査があります", "・承認者印がありません", "・担当者印がありません",
            "・検査担当者印がありません：抜き取りテスト"]


# ---------------------------------------------------------------
# 保存の準備
# ---------------------------------------------------------------
class TestPlan:
    def test_OKはえらんだ形式だけ(self, conn, cover, tmp_path):
        plan = plan_save(conn, cover, tmp_path, False, True, NOW)
        assert (plan.excel_path, plan.pdf_path.name) == (None, "AAA-111_S-LP999999_20260901.pdf")
        assert plan.pdf_path.parent == tmp_path / "PDF"
        assert plan.ng_count == 0 and not plan.is_ng
        assert plan.saved_at == datetime(2026, 11, 22, 10, 30, 0)
        assert plan.db_errors == [] and not plan.db_overwrite

    def test_NGは両方_回数は保存履歴で数える(self, conn, tmp_path):
        cover = make_cover(result_a="NG")
        db.add_history(conn, db.HIST_TYPE_EXCEL, "AAA-111", "S-LP999999", "", "x.xlsx", 1)
        plan = plan_save(conn, cover, tmp_path, False, False, NOW)
        assert plan.want_excel and plan.want_pdf and plan.is_ng
        assert plan.ng_count == 2
        assert plan.excel_path == tmp_path / "Excel" / "【NG】AAA-111_S-LP999999_20260901_2回目.xlsx"

    @pytest.mark.parametrize("cover, message", [
        (CoverInput("AAA", "L", "", date(2026, 9, 1)), "明細がありません"),
        (make_cover(lot="A:B"), "ロットに使用できない文字"),
    ])
    def test_始められない(self, conn, tmp_path, cover, message):
        with pytest.raises(save.SaveError, match=message):
            plan_save(conn, cover, tmp_path, True, True, NOW)

    def test_形式を選んでいない(self, conn, cover, tmp_path):
        with pytest.raises(save.SaveError, match="形式"):
            plan_save(conn, cover, tmp_path, False, False, NOW)

    def test_シート名に使えない検査名(self, conn, cover, tmp_path):
        cover.details[0].name = "耐熱/テスト"
        with pytest.raises(save.SaveError, match="耐熱/テスト"):
            plan_save(conn, cover, tmp_path, True, False, NOW)

    def test_DBが使用中なら何も保存しない(self, conn, cover, tmp_path, monkeypatch):
        def busy(c):
            raise db.DbBusyError(db.MSG_DB_BUSY)

        monkeypatch.setattr(db, "check_writable", busy)
        with pytest.raises(db.DbBusyError):
            plan_save(conn, cover, tmp_path, True, True, NOW)
        assert not (tmp_path / "Excel").exists() and not (tmp_path / "PDF").exists()

    def test_上書きになるファイルとDB(self, conn, cover, tmp_path):
        run_save(conn, cover, tmp_path)
        plan = plan_save(conn, cover, tmp_path, True, True, NOW)
        assert [p.name for p in plan.existing_files] == [
            "AAA-111_S-LP999999_20260901.xlsx", "AAA-111_S-LP999999_20260901.pdf"]
        assert plan.db_overwrite

    def test_DBに登録できない内容(self, conn, tmp_path):
        cover = make_cover()
        cover.details[0].inspector = ""
        plan = plan_save(conn, cover, tmp_path, True, False, NOW)
        assert plan.db_errors == ["・「耐熱テスト」に検査者印がありません"]
        assert not plan.db_overwrite


# ---------------------------------------------------------------
# 保存
# ---------------------------------------------------------------
class TestExecute:
    def test_OKで両方保存(self, conn, cover, tmp_path):
        result = run_save(conn, cover, tmp_path)
        assert [p.name for p in result.saved] == ["AAA-111_S-LP999999_20260901.xlsx", "AAA-111_S-LP999999_20260901.pdf"]
        assert (tmp_path / "Excel" / "AAA-111_S-LP999999_20260901.xlsx").exists()
        assert (tmp_path / "PDF" / "AAA-111_S-LP999999_20260901.pdf").exists()
        assert history(conn) == [("Excel", "AAA-111_S-LP999999_20260901.xlsx", 0),
                                 ("PDF", "AAA-111_S-LP999999_20260901.pdf", 0), ("DB", "test.db", 0)]
        assert db.list_history(conn)[0]["承認者"] == "田中"
        assert db.list_history(conn)[0]["保存日時"] == "2026-11-22 10:30:00"
        assert result.db_registered == 2
        row = conn.execute('SELECT * FROM "検査データ" ORDER BY "ID"').fetchone()
        assert (row["検査日時"], row["NG回数"], row["検査員"]) == ("2026-11-22 10:30:00", 0, "田中")
        assert db.get_settings(conn)[db.SETTING_LAST_FOLDER] == str(tmp_path)
        assert save.last_folder(conn) == tmp_path
        assert build_result_message(result).splitlines()[0] == "保存しました。"
        assert "DB に登録しました（2件、判定 OK）" in build_result_message(result)

    def test_PDFだけでも登録し_Excelは残さない(self, conn, cover, tmp_path):
        result = run_save(conn, cover, tmp_path, want_excel=False)
        assert not (tmp_path / "Excel").exists()
        assert [p.name for p in (tmp_path / "PDF").iterdir()] == ["AAA-111_S-LP999999_20260901.pdf"]
        assert result.db_registered == 2   # 決定#14：Excel を保存しない回も登録する

    def test_NGを2回保存すると回数ごとに残る(self, conn, tmp_path):
        cover = make_cover(result_a="NG")
        r1 = run_save(conn, cover, tmp_path)
        r2 = run_save(conn, cover, tmp_path, want_excel=False, want_pdf=False)
        assert (r1.plan.ng_count, r2.plan.ng_count) == (1, 2)
        assert sorted(p.name for p in (tmp_path / "Excel").iterdir()) == [
            "【NG】AAA-111_S-LP999999_20260901.xlsx", "【NG】AAA-111_S-LP999999_20260901_2回目.xlsx"]
        counts = [r[0] for r in conn.execute('SELECT "NG回数" FROM "検査データ" ORDER BY "ID"')]
        assert counts == [1, 1, 2, 2]
        assert "DB に登録しました（2件、NG 2回目）" in build_result_message(r2)

    def test_OKの保存し直しは上書き(self, conn, cover, tmp_path):
        run_save(conn, cover, tmp_path)
        cover.details[0].values = ["400", "410"]
        plan = plan_save(conn, cover, tmp_path, True, False, NOW)
        assert plan.db_overwrite
        execute_save(conn, plan, cover, converter=fake_converter)
        items = [r[0] for r in conn.execute('SELECT "検査項目1" FROM "検査データ" ORDER BY "ID"')]
        assert items == ["400", "C"]

    def test_PDFに失敗してもExcelは保存しDBに登録(self, conn, cover, tmp_path):
        result = run_save(conn, cover, tmp_path, converter=failing_converter)
        assert [p.suffix for p in result.saved] == [".xlsx"]
        assert "PDF" in result.failed
        assert result.db_registered == 2
        message = build_result_message(result)
        assert message.startswith("一部だけ保存しました。（保存できなかった形式：PDF）")
        assert [h[0] for h in history(conn)] == ["Excel", "DB"]

    def test_1つも保存できなければDBに登録しない_Q2(self, conn, cover, tmp_path, monkeypatch):
        def fail_excel(*a, **k):
            raise save.excel_out.ExcelOutError("Excel を保存できません。")

        monkeypatch.setattr(save.excel_out, "save_excel", fail_excel)
        result = run_save(conn, cover, tmp_path)
        assert result.saved == [] and result.db_registered == 0
        assert result.db_skipped == ["・ファイルを保存できなかったため、DB に登録していません"]
        assert history(conn) == []
        assert db.get_settings(conn)[db.SETTING_LAST_FOLDER] == ""
        assert build_result_message(result).startswith("保存できませんでした。")

    def test_登録できない内容はファイルだけ保存_決定15(self, conn, tmp_path):
        cover = make_cover()
        cover.details[0].values = [str(i) for i in range(11)]
        cover.details[0].ok_values = ["OK"] * 11
        result = run_save(conn, cover, tmp_path, want_pdf=False)
        assert len(result.saved) == 1 and result.db_registered == 0
        assert "・「耐熱テスト」の項目が 10 を超えています（DB の検査項目は10まで）" in build_result_message(result)
        assert "DB には登録していません。" in build_result_message(result)
        assert [h[0] for h in history(conn)] == ["Excel"]

    def test_DB登録に失敗したらファイルは残す_細部f(self, conn, cover, tmp_path, monkeypatch):
        def fail(*a, **k):
            raise db.DbError("登録に失敗しました（何も登録されていません）")

        monkeypatch.setattr(db, "register_inspections", fail)
        result = run_save(conn, cover, tmp_path, want_pdf=False)
        assert result.saved and result.db_error
        assert "ファイルは保存しました。DB 登録に失敗しました" in build_result_message(result)
        assert [h[0] for h in history(conn)] == ["Excel"]

    def test_フォルダを作れなければ何も保存しない(self, conn, cover, tmp_path):
        (tmp_path / "Excel").write_text("フォルダと同じ名前のファイル")
        plan = plan_save(conn, cover, tmp_path, True, True, NOW)
        with pytest.raises(save.SaveError, match="保存用のフォルダを作れませんでした"):
            execute_save(conn, plan, cover, converter=fake_converter)
        assert history(conn) == []

    def test_前回の保存先が消えていればNone(self, conn, tmp_path):
        db.save_settings(conn, {db.SETTING_LAST_FOLDER: str(tmp_path / "消えた")})
        assert save.last_folder(conn) is None


# ---------------------------------------------------------------
# Base が DB を使っているとき（段階7：WAL 方式・仕様 6.3）
# ---------------------------------------------------------------
class TestBaseUsingDb:
    def test_WAL方式になっている(self, conn):
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"

    def test_Baseが読んでいる最中でもファイルとDBの両方を保存できる(self, conn, cover, tmp_path):
        reader = db.connect(tmp_path / "test.db", timeout=0.1)
        reader.execute("BEGIN")
        reader.execute('SELECT * FROM "検査データ"').fetchall()        # Base で表を開いている
        try:
            result = run_save(conn, cover, tmp_path)
        finally:
            reader.execute("ROLLBACK")
            reader.close()
        assert len(result.saved) == 2 and result.db_registered == 2 and not result.db_error

    def test_Baseが書いている最中なら5秒待ってから何も保存しない(self, conn, cover, tmp_path, monkeypatch):
        writer = db.connect(tmp_path / "test.db", timeout=0.1)
        writer.execute("BEGIN IMMEDIATE")                               # Base で編集を保存している
        waits = []
        original = db.check_writable
        monkeypatch.setattr(db, "check_writable", lambda c: original(c, sleep=waits.append))
        try:
            with pytest.raises(db.DbBusyError, match="DB が使用中です"):
                plan_save(conn, cover, tmp_path, True, True, NOW)
        finally:
            writer.execute("ROLLBACK")
            writer.close()
        assert waits == [5]
        assert not (tmp_path / "Excel").exists() and not (tmp_path / "PDF").exists()
