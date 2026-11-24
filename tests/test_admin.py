"""管理画面のテスト。画面は表示せずに組み立て、確認の画面は差し替える。"""

import pytest

tk = pytest.importorskip("tkinter")

from app import db, gui_admin, gui_cover  # noqa: E402
from app.gui_admin import AdminWindow, addresses_without_at  # noqa: E402
from tests.test_gui import FakeDialogs, enter_cover  # noqa: E402
from tests.test_gui import app, root, tk_root  # noqa: E402,F401  （画面のフィクスチャを使う）
from tests.test_inspection import add_master  # noqa: E402

AT = "@"                                     # 架空のアドレスを組み立てる（アドレスをそのまま書かない）
ADDR_QA = "qa" + AT + "example.test"
ADDR_LEAD = "lead" + AT + "example.test"


@pytest.fixture
def admin(root, conn, tmp_path):
    window = AdminWindow(root, conn, FakeDialogs(tmp_path))
    window.withdraw()
    yield window
    try:
        window.destroy()
    except tk.TclError:
        pass


def rows(tree):
    return [tree.item(i, "values") for i in tree.get_children()]


def set_form(tab, **values):
    for name, value in values.items():
        tab.vars[name].set(value)


# ---------------------------------------------------------------
# マスタ
# ---------------------------------------------------------------
class TestMaster:
    def test_追加_変更_削除(self, admin, conn):
        tab = admin.master_tab
        set_form(tab, 品名="AAA-111", 検査名="耐熱テスト", 数="3", 検査のルール="以上", 基準値1="300", 単位="℃")
        tab.on_add()
        assert [r["検査名"] for r in db.list_master(conn)] == ["耐熱テスト"]
        assert rows(tab.tree)[0][:5] == ("AAA-111", "耐熱テスト", "3", "以上", "300")

        set_form(tab, 数="5")
        tab.on_update()
        assert db.list_master(conn)[0]["数"] == 5

        tab.on_delete()
        assert db.list_master(conn) == []
        assert tab.selected_id is None
        assert "削除します" in tab.dialogs.messages[-1][2]

    def test_一覧の行を選ぶと入力欄に入る(self, admin, conn):
        add_master(conn, "AAA-111", "耐熱テスト", 3, "範囲", "200", "300")
        tab = admin.master_tab
        tab.load()
        tab.tree.selection_set(tab.tree.get_children()[0])
        tab.on_select()
        assert (tab.vars["品名"].get(), tab.vars["検査のルール"].get(), tab.vars["基準値2"].get()) == (
            "AAA-111", "範囲", "300")

    def test_入力の誤りは登録しない(self, admin, conn):
        tab = admin.master_tab
        set_form(tab, 品名="AAA", 検査名="耐熱/テスト", 数="60", 検査のルール="以上", 基準値1="abc")
        tab.on_add()
        kind, title, text = tab.dialogs.messages[-1]
        assert (kind, title) == ("warning", "マスタ")
        assert "検査名に使えない文字" in text and "数が 0〜50 の整数ではありません" in text
        assert db.list_master(conn) == []

    def test_重複はメッセージ(self, admin, conn):
        add_master(conn, "AAA-111", "abc", 1)
        tab = admin.master_tab
        set_form(tab, 品名="ａａａ－１１１", 検査名="ABC", 数="1", 検査のルール="以上", 基準値1="1")
        tab.on_add()
        assert "すでにあります" in tab.dialogs.messages[-1][2]

    def test_選ばずに変更削除(self, admin):
        admin.master_tab.on_update()
        admin.master_tab.on_delete()
        assert [m[2] for m in admin.master_tab.dialogs.messages] == [gui_admin.MSG_SELECT_ROW] * 2

    def test_Baseで入った誤りの行は薄い赤と理由(self, admin, conn):
        conn.execute('INSERT INTO "マスタ" ("品名", "検査名", "数", "検査のルール", "基準値1") VALUES (?,?,?,?,?)',
                     ("AAA", "X", 1, "大きい", "1"))
        add_master(conn, "AAA", "Y", 1)
        tab = admin.master_tab
        tab.load()
        bad, good = tab.tree.get_children()
        assert list(tab.tree.item(bad, "tags")) == [gui_admin.TAG_PROBLEM]
        assert "検査のルールは" in tab.tree.item(bad, "values")[-1]
        assert tab.tree.item(good, "tags") == ""

    def test_基準値2は範囲のときだけ_提案1(self, admin):
        tab = admin.master_tab
        set_form(tab, 検査のルール="以上", 基準値2="999")
        assert str(tab.widgets["基準値2"].cget("state")) == "disabled"
        assert tab.form_row()["基準値2"] == ""
        set_form(tab, 検査のルール="範囲")
        assert str(tab.widgets["基準値2"].cget("state")) == "normal"
        assert tab.form_row()["基準値2"] == "999"

    def test_明細での表示_提案2(self, admin):
        tab = admin.master_tab
        set_form(tab, 検査のルール="範囲", 基準値1="200", 基準値2="300", 単位="℃")
        assert tab.preview.cget("text") == "200℃以上300℃以下で合格"
        set_form(tab, 基準の表示="A~GのうちC，Fが合格")
        assert tab.preview.cget("text") == "A~GのうちC，Fが合格"

    def test_DBが使用中ならメッセージ(self, admin, tmp_path):
        other = db.connect(tmp_path / "test.db", timeout=0.1)
        other.execute("BEGIN IMMEDIATE")
        tab = admin.master_tab
        set_form(tab, 品名="AAA", 検査名="耐熱", 数="1", 検査のルール="以上", 基準値1="1")
        tab.on_add()
        other.execute("ROLLBACK")
        other.close()
        assert tab.dialogs.messages[-1][2] == db.MSG_DB_BUSY


# ---------------------------------------------------------------
# 電子印鑑
# ---------------------------------------------------------------
class TestStamp:
    def test_追加_変更_削除(self, admin, conn):
        tab = admin.stamp_tab
        tab.name_var.set("田中 一郎")
        tab.dept_var.set("品質保証課")
        tab.on_add()
        assert rows(tab.tree) == [("田中 一郎", "品質保証課", "")]
        tab.dept_var.set("製造課")
        tab.on_update()
        assert db.get_stamp(conn, "田中 一郎")["部署"] == "製造課"
        tab.on_delete()
        assert db.list_stamps(conn) == []

    def test_同じ氏名と空の氏名(self, admin, conn):
        db.add_stamp(conn, "田中")
        tab = admin.stamp_tab
        tab.name_var.set("田中")
        tab.on_add()
        assert "すでにあります" in tab.dialogs.messages[-1][2]
        tab.name_var.set(" ")
        tab.on_add()
        assert tab.dialogs.messages[-1][2] == "氏名は必須です"

    def test_Baseで入った空の氏名は薄い赤(self, admin, conn):
        conn.execute('INSERT INTO "電子印鑑" ("氏名") VALUES (?)', ("",))
        admin.stamp_tab.load()
        (item,) = admin.stamp_tab.tree.get_children()
        assert admin.stamp_tab.tree.item(item, "values")[-1] == gui_admin.MSG_STAMP_BLANK


# ---------------------------------------------------------------
# 設定
# ---------------------------------------------------------------
class TestSetting:
    def test_保存(self, admin, conn):
        tab = admin.setting_tab
        tab.vars[db.SETTING_MAIL_TO].set(f" {ADDR_QA}, {ADDR_LEAD} ")
        tab.vars[db.SETTING_MAIL_SUBJECT].set("NG のお知らせ")
        tab.on_save()
        settings = db.get_settings(conn)
        assert settings[db.SETTING_MAIL_TO] == f"{ADDR_QA}, {ADDR_LEAD}"
        assert settings[db.SETTING_MAIL_SUBJECT] == "NG のお知らせ"
        assert tab.dialogs.messages[-1] == ("info", "設定", gui_admin.MSG_SAVED)

    def test_前回の保存先は出さず消さない(self, admin, conn):
        db.save_settings(conn, {db.SETTING_LAST_FOLDER: "C:\\out"})
        assert db.SETTING_LAST_FOLDER not in admin.setting_tab.vars
        admin.setting_tab.on_save()
        assert db.get_settings(conn)[db.SETTING_LAST_FOLDER] == "C:\\out"

    def test_アットの無いアドレスは確認_提案4(self, admin, conn):
        tab = admin.setting_tab
        tab.dialogs.yes = False
        tab.vars[db.SETTING_MAIL_TO].set(f"{ADDR_QA},leadexample.test")
        tab.on_save()
        kind, title, text = tab.dialogs.messages[-1]
        assert kind == "ask" and "leadexample.test" in text
        assert db.get_settings(conn)[db.SETTING_MAIL_TO] == ""

    def test_アットの判定(self):
        assert addresses_without_at({db.SETTING_MAIL_ACCOUNT: "me", db.SETTING_MAIL_CC: f"{ADDR_QA}, ,b",
                                     db.SETTING_MAIL_SUBJECT: "件名には無くてよい"}) == [
            "・NGメール Gmailアカウント：me", "・NGメール CC：b"]


# ---------------------------------------------------------------
# 保存履歴
# ---------------------------------------------------------------
class TestHistory:
    @staticmethod
    def add(conn):
        db.add_history(conn, db.HIST_TYPE_EXCEL, "AAA-111", "L1", "", r"C:\out\a.xlsx")
        db.add_history(conn, db.HIST_TYPE_PDF, "AAA-111", "L2", "", r"C:\out\a.pdf")
        db.add_history(conn, db.HIST_TYPE_EXCEL, "BBB-222", "L1", "田中", r"C:\out\b.xlsx", 1)

    def test_新しいものが上(self, admin, conn):
        self.add(conn)
        admin.history_tab.load()
        assert [r[2] for r in rows(admin.history_tab.tree)] == ["BBB-222", "AAA-111", "AAA-111"]

    def test_品名とロットで絞り込む_提案3(self, admin, conn):
        self.add(conn)
        tab = admin.history_tab
        tab.product_var.set("aaa")
        assert [(r[2], r[3]) for r in rows(tab.tree)] == [("AAA-111", "L2"), ("AAA-111", "L1")]
        tab.lot_var.set("l1")
        assert [(r[2], r[3]) for r in rows(tab.tree)] == [("AAA-111", "L1")]

    def test_見るだけ(self, admin):
        tab = admin.history_tab
        assert not hasattr(tab, "on_add") and not hasattr(tab, "on_delete")


# ---------------------------------------------------------------
# 表紙との関係
# ---------------------------------------------------------------
def test_管理画面を開いている間はCtrl_Sで保存しない(app):
    app.admin_open = True
    called = []
    app.save = lambda: called.append(1)
    assert app.on_save_key() == "break"
    assert called == []


def test_今の品名のマスタが変わったら知らせる_提案5(app, conn):
    enter_cover(app)
    before = app.master_snapshot()
    app.after_admin(before)
    assert not [m for m in app.dialogs.messages if m[1] == "管理"]
    db.update_master(conn, before[0]["ID"], {**before[0], "基準値1": "310"})
    app.after_admin(before)
    assert app.dialogs.messages[-1] == ("info", "管理", gui_cover.MSG_MASTER_CHANGED)


def test_管理ボタンがある(app):
    texts = []

    def walk(widget):
        for child in widget.winfo_children():
            try:
                texts.append(child.cget("text"))
            except tk.TclError:
                pass
            walk(child)

    walk(app.cover_tab)
    assert "管理" in texts
