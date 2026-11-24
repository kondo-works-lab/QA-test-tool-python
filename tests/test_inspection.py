"""inspection.py のテスト（VBA版 modTest の品名変更・ロット変更・削除・押印の動きを含む）。"""

from datetime import date

import pytest

from app import db, inspection, stamp
from app.inspection import (
    INFO, WARNING, apply_approver_stamp, apply_charge_stamp, apply_inspector_stamp, change_lot,
    change_product, clear_all, clear_cover, clear_detail, find_product_candidates, has_unsaved_input,
    on_detail_changed, parse_date, problem_rows, snapshot, validate_product_master,
)
from app.save import CoverInput

TODAY = date(2026, 9, 2)


def add_master(conn, product, inspection_name, count, rule="以上", std1="300", std2="", display=""):
    db.add_master(conn, {"品名": product, "検査名": inspection_name, "数": count, "検査のルール": rule,
                         "基準値1": std1, "基準値2": std2, "単位": "℃", "基準の表示": display})


@pytest.fixture
def master(conn):
    """VBA版 modTest の AddTestMaster と同じマスタ。"""
    add_master(conn, "ZZTEST-1", "検査A", 3, "以上", "300")
    add_master(conn, "ZZTEST-1", "検査Z", 0, "以上", "1")
    add_master(conn, "ZZTEST-1", "検査B", 2, "一致", "C,F", display="A~GのうちC，Fが合格")
    add_master(conn, "ZZTEST-2", "検査C", 1, "範囲", "50", "100")
    conn.execute('INSERT INTO "マスタ" ("品名", "検査名", "数", "検査のルール", "基準値1") VALUES (?, ?, ?, ?, ?)',
                 ("ZZTEST-BAD", "検査X", 1, "大きい", "1"))    # Base で入った誤った行
    db.add_stamp(conn, "田中", "品質保証課")
    db.add_stamp(conn, "佐藤", "製造課")
    return conn


def new_cover():
    return CoverInput("", "", "", None)


def fill(cover, index, values, ok_values):
    cover.details[index].values = list(values)
    cover.details[index].ok_values = list(ok_values)


def stamp_all_ok(conn, cover):
    fill(cover, 0, ["310", "320", "330"], ["OK"] * 3)
    fill(cover, 1, ["C", "f"], ["OK", "OK"])
    assert apply_inspector_stamp(conn, cover, 0, "田中", TODAY).ok
    assert apply_inspector_stamp(conn, cover, 1, "佐藤", TODAY).ok


# ---------------------------------------------------------------
# 品名
# ---------------------------------------------------------------
class TestProduct:
    def test_品名で明細を作る_数0は除く(self, master):
        cover = new_cover()
        assert change_product(master, cover, "zztest-1") == inspection.Notice()
        assert [(d.name, len(d.values), d.standard) for d in cover.details] == [
            ("検査A", 3, "300℃以上で合格"), ("検査B", 2, "A~GのうちC，Fが合格")]

    def test_マスタに無い品名は候補を出す(self, master):
        cover = new_cover()
        notice = change_product(master, cover, "ZZTEST")
        assert notice.kind == WARNING
        assert "品名「ZZTEST」がマスタにありません" in notice.text
        assert "ZZTEST-1、ZZTEST-2、ZZTEST-BAD" in notice.text
        assert cover.details == [] and cover.product == "ZZTEST"

    def test_候補は最大10件(self, conn):
        for i in range(12):
            add_master(conn, f"ABC-{i:02}", "検査", 1)
        assert len(find_product_candidates(conn, "ABC")) == 10
        assert find_product_candidates(conn, "") == []
        assert find_product_candidates(conn, "XYZ") == []

    def test_マスタに誤りがあれば作らない(self, master):
        cover = new_cover()
        notice = change_product(master, cover, "ZZTEST-BAD")
        assert notice.kind == WARNING
        assert "検査のルールは「以上」「以下」「範囲」「一致」のどれか" in notice.text
        assert cover.details == []

    def test_数1以上の検査が無い(self, conn):
        add_master(conn, "P0", "検査", 0)
        assert validate_product_master(conn, "P0") == ["・品名「P0」の検査（数が1以上）がマスタにありません"]

    def test_品名を変えたら作り直してお知らせ(self, master):
        cover = new_cover()
        change_product(master, cover, "ZZTEST-1")
        stamp_all_ok(master, cover)
        apply_approver_stamp(cover, "田中")
        notice = change_product(master, cover, "ZZTEST-2")
        assert notice == inspection.Notice(INFO, inspection.MSG_REBUILT)
        assert [d.name for d in cover.details] == ["検査C"]
        assert cover.approver == "" and cover.details[0].inspector == ""

    def test_入力が無ければお知らせしない(self, master):
        cover = new_cover()
        change_product(master, cover, "ZZTEST-1")
        assert change_product(master, cover, "ZZTEST-2").kind == ""

    def test_品名を消したら明細も消える(self, master):
        cover = new_cover()
        change_product(master, cover, "ZZTEST-1")
        assert change_product(master, cover, " ").kind == ""
        assert cover.details == [] and cover.product == ""


def test_ロットを変えても判定と印鑑はそのまま(master):
    cover = new_cover()
    change_product(master, cover, "ZZTEST-1")
    stamp_all_ok(master, cover)
    change_lot(cover, " L-2 ")
    assert cover.lot == "L-2"
    assert cover.details[0].inspector == "田中" and cover.details[0].result == "OK"


# ---------------------------------------------------------------
# 押印
# ---------------------------------------------------------------
class TestStamp:
    def test_検査者印_部署と押した日と結果(self, master):
        cover = new_cover()
        change_product(master, cover, "ZZTEST-1")
        fill(cover, 0, ["310", "290", "300"], ["OK", "NG", "OK"])
        check = apply_inspector_stamp(master, cover, 0, "田中", TODAY)
        assert check.ok
        d = cover.details[0]
        assert (d.result, d.inspector, d.inspector_dept, d.stamped_on) == ("NG", "田中", "品質保証課", TODAY)

    def test_検査者印_食い違いは押さず原因の行が分かる_提案1(self, master):
        cover = new_cover()
        change_product(master, cover, "ZZTEST-1")
        fill(cover, 0, ["290", "abc", "310"], ["OK", "OK", ""])
        check = apply_inspector_stamp(master, cover, 0, "田中", TODAY)
        assert not check.ok and cover.details[0].inspector == ""
        assert problem_rows(master, cover, 0) == {0, 1, 2}
        fill(cover, 0, ["290", "310", "310"], ["OK", "OK", "OK"])
        assert problem_rows(master, cover, 0) == {0}

    def test_押す直前にマスタを読み直す(self, master):
        cover = new_cover()
        change_product(master, cover, "ZZTEST-1")
        fill(cover, 0, ["310", "320", "330"], ["OK"] * 3)
        master.execute('UPDATE "マスタ" SET "基準値1" = ? WHERE "検査名" = ?', ("315", "検査A"))   # Base で変えた
        assert not apply_inspector_stamp(master, cover, 0, "田中", TODAY).ok

    def test_電子印鑑に無い人は部署なし(self, master):
        cover = new_cover()
        change_product(master, cover, "ZZTEST-2")
        fill(cover, 0, ["60"], ["OK"])
        assert apply_inspector_stamp(master, cover, 0, "鈴木", TODAY).ok
        assert cover.details[0].inspector_dept == ""

    def test_承認者印と担当者印(self, master):
        cover = new_cover()
        change_product(master, cover, "ZZTEST-1")
        assert apply_approver_stamp(cover, "田中") == stamp.MSG_APPROVER_NOT_JUDGED
        assert apply_charge_stamp(cover, "佐藤") == stamp.MSG_CHARGE_NOT_JUDGED
        stamp_all_ok(master, cover)
        assert apply_approver_stamp(cover, "田中") == "" and cover.approver == "田中"
        assert apply_charge_stamp(cover, "佐藤") == "" and cover.charge == "佐藤"


# ---------------------------------------------------------------
# 入力の変更・削除
# ---------------------------------------------------------------
class TestChange:
    def test_押印の後に入力を変えたら判定と印鑑を消す(self, master):
        cover = new_cover()
        change_product(master, cover, "ZZTEST-1")
        stamp_all_ok(master, cover)
        apply_approver_stamp(cover, "田中")
        apply_charge_stamp(cover, "佐藤")
        cover.details[0].values[0] = "400"
        assert on_detail_changed(cover, 0) == inspection.Notice(INFO, inspection.MSG_INPUT_CHANGED)
        assert cover.details[0].result == "" and cover.details[0].inspector == ""
        assert cover.details[0].stamped_on is None
        assert cover.approver == cover.charge == ""
        assert cover.details[1].inspector == "佐藤"      # ほかの検査はそのまま

    def test_全部空にしたらお知らせしない(self, master):
        cover = new_cover()
        change_product(master, cover, "ZZTEST-2")
        fill(cover, 0, ["60"], ["OK"])
        apply_inspector_stamp(master, cover, 0, "田中", TODAY)
        fill(cover, 0, [""], [""])
        assert on_detail_changed(cover, 0).kind == ""
        assert cover.details[0].inspector == ""

    def test_押していなければお知らせしない(self, master):
        cover = new_cover()
        change_product(master, cover, "ZZTEST-2")
        fill(cover, 0, ["60"], [""])
        assert on_detail_changed(cover, 0).kind == ""

    def test_明細削除(self, master):
        cover = new_cover()
        change_product(master, cover, "ZZTEST-1")
        stamp_all_ok(master, cover)
        apply_approver_stamp(cover, "田中")
        clear_detail(cover, 1)
        assert cover.details[1].values == ["", ""] and cover.details[1].inspector == ""
        assert cover.approver == ""
        assert cover.details[0].inspector == "田中"

    def test_表紙削除と一括削除(self, master):
        for clear in (clear_cover, clear_all):
            cover = CoverInput("ZZTEST-1", "L1", "量産", date(2026, 9, 1))
            change_product(master, cover, "ZZTEST-1")
            stamp_all_ok(master, cover)
            clear(cover)
            assert (cover.product, cover.lot, cover.state, cover.day, cover.details) == ("", "", "", None, [])


# ---------------------------------------------------------------
# 日付・保存していない入力
# ---------------------------------------------------------------
@pytest.mark.parametrize("text, expected", [
    ("2026/09/01", date(2026, 9, 1)), ("2026-9-1", date(2026, 9, 1)), ("2026.12.31", date(2026, 12, 31)),
    ("２０２６／０９／０１", date(2026, 9, 1)), (" 2026/9/1 ", date(2026, 9, 1)), ("", None),
])
def test_日付を読む(text, expected):
    assert parse_date(text) == expected


@pytest.mark.parametrize("text", ["2026/02/30", "9/1", "20260901", "abc", "2026/13/01"])
def test_日付を読めない(text):
    with pytest.raises(ValueError, match="日付を読み取れません"):
        parse_date(text)


def test_保存していない入力(master):
    cover = new_cover()
    saved = snapshot(cover)
    assert not has_unsaved_input(cover, saved)          # 何も入っていない
    change_product(master, cover, "ZZTEST-1")
    assert has_unsaved_input(cover, saved)
    saved = snapshot(cover)
    assert not has_unsaved_input(cover, saved)          # 保存した時のまま
    cover.details[0].values[0] = "1"
    assert has_unsaved_input(cover, saved)


def test_マスタに無い品名は候補の一覧も返す_決定33(master):
    notice = change_product(master, new_cover(), "zztest")
    assert notice.candidates == ("ZZTEST-1", "ZZTEST-2", "ZZTEST-BAD")
    assert change_product(master, new_cover(), "XYZ").candidates == ()


def test_品名はマスタの書き方にそろえる(master):
    cover = new_cover()
    change_product(master, cover, " ｚｚtest-1 ")
    assert cover.product == "ZZTEST-1" and len(cover.details) == 2
    cover2 = new_cover()
    change_product(master, cover2, "zztest")                  # マスタに無ければ入れたまま
    assert cover2.product == "zztest"
