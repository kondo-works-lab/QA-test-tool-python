"""画面のテスト。ウィンドウは表示せずに組み立て、確認・選択の画面は差し替える。
保存先は一時フォルダ、PDF 変換は差し替える（ブラウザ・エクスプローラーは開かない）。
"""

from datetime import date
from pathlib import Path

import pytest

tk = pytest.importorskip("tkinter")

from app import db, inspection  # noqa: E402
from app.gui_cover import ICON_PATH, App, set_icon  # noqa: E402
from tests.test_inspection import add_master  # noqa: E402

TODAY = date(2026, 9, 2)
TK_START_TRIES = 3          # Tk の起動を試す回数（失敗したら2回までやり直す）


class FakeDialogs:
    """答えを決めておくダイアログ。出したメッセージは messages に残す。"""

    def __init__(self, folder: Path):
        self.folder = folder
        self.messages: list[tuple[str, str, str]] = []
        self.yes = True
        self.person = "田中"
        self.save_types = (True, True)

    def info(self, title, text):
        self.messages.append(("info", title, text))

    def warning(self, title, text):
        self.messages.append(("warning", title, text))

    def error(self, title, text):
        self.messages.append(("error", title, text))

    def ask_yes_no(self, title, text):
        self.messages.append(("ask", title, text))
        return self.yes

    def ask_directory(self, initial):
        return str(self.folder)

    def choose_person(self, title, names):
        return self.person if self.person in names else None

    def choose_save_types(self):
        return self.save_types

    def choose_candidate(self, product, candidates):
        self.messages.append(("candidates", product, "、".join(candidates)))
        return self.candidate if self.candidate in candidates else None

    candidate = None


def fake_converter(xlsx, pdf):
    Path(pdf).write_bytes(b"%PDF-1.4 test")


@pytest.fixture(scope="session")
def tk_root():
    """Tk はテスト全体で1回だけ作る（何度も作り直すと Tcl の読み込みに失敗することがあるため）。

    まれに tk.tcl の読み込みに失敗するので、TK_START_TRIES 回まで試す。
    """
    error = None
    for _ in range(TK_START_TRIES):
        try:
            r = tk.Tk()
            break
        except tk.TclError as e:
            error = e
    else:
        pytest.skip(f"画面を作れない環境です：{error}")
    r.withdraw()
    yield r
    r.destroy()


@pytest.fixture
def root(tk_root):
    """テストごとのウィンドウ（表示しない）。"""
    top = tk.Toplevel(tk_root)
    top.withdraw()
    yield top
    try:
        top.destroy()
    except tk.TclError:
        pass


@pytest.fixture
def app(root, conn, tmp_path):
    add_master(conn, "AAA-111", "耐熱テスト", 2, "以上", "300")
    add_master(conn, "AAA-111", "抜き取りテスト", 1, "一致", "C,F")
    db.add_stamp(conn, "田中", "品質保証課")
    dialogs = FakeDialogs(tmp_path / "out")
    (tmp_path / "out").mkdir()
    return App(root, conn, tmp_path / "test.db", dialogs=dialogs, converter=fake_converter, today=lambda: TODAY)


def enter_cover(app, product="AAA-111", lot="L-1", day="2026/09/01"):
    app.product_var.set(product)
    app.commit_product()
    app.lot_var.set(lot)
    app.commit_lot()
    app.date_var.set(day)
    app.commit_date()


def enter_detail(frame, values, ok_values):
    for i, (v, ok) in enumerate(zip(values, ok_values)):
        frame.value_vars[i].set(v)
        frame.ok_vars[i].set(ok)
        frame.commit(i)


def test_品名を入れると明細タブができる(app):
    enter_cover(app)
    tabs = [app.notebook.tab(t, "text") for t in app.notebook.tabs()]
    assert tabs == ["表紙", "明細_耐熱テスト", "明細_抜き取りテスト"]
    assert len(app.detail_frames[0].value_entries) == 2
    assert app.root.title() == "QA試験　検査表 - AAA-111 / L-1"     # 提案4


def test_押印から保存まで(app, tmp_path):
    enter_cover(app)
    enter_detail(app.detail_frames[0], ["310", "320"], ["OK", "OK"])
    enter_detail(app.detail_frames[1], ["C"], ["OK"])
    app.detail_frames[0].on_inspector_stamp()
    app.detail_frames[1].on_inspector_stamp()
    assert app.cover.overall == "OK"
    app.on_approver_stamp()
    app.on_charge_stamp()
    assert app.cover.approver == app.cover.charge == "田中"

    app.save()
    kind, title, text = app.dialogs.messages[-1]
    assert (kind, title) == ("info", "保存") and "DB に登録しました（2件、判定 OK）" in text
    assert (tmp_path / "out" / "Excel" / "AAA-111_L-1_20260901.xlsx").exists()
    assert (tmp_path / "out" / "PDF" / "AAA-111_L-1_20260901.pdf").exists()
    assert not inspection.has_unsaved_input(app.cover, app.saved)


def test_Ctrl_Sで保存できる(app, tmp_path, opened):
    db.save_settings(app.conn, {db.SETTING_MAIL_TO: "qa" + "@" + "example.test"})    # NG メールの宛先
    copied = []
    app.copy_to_clipboard = copied.append      # PC のクリップボードには書かない
    enter_cover(app)
    enter_detail(app.detail_frames[0], ["310", "290"], ["OK", "NG"])
    enter_detail(app.detail_frames[1], ["C"], ["OK"])
    app.detail_frames[0].on_inspector_stamp()
    app.detail_frames[1].on_inspector_stamp()
    assert app.cover.overall == "NG"
    app.on_charge_stamp()
    # 表示していないウィンドウにはキーが届かないので、登録を確かめてから、呼ばれる処理を直接呼ぶ
    for key in ("<Control-s>", "<Control-S>"):
        assert "on_save_key" in app.root.bind_all(key)
    assert app.on_save_key() == "break"
    kind, title, text = app.dialogs.messages[-1]
    assert (kind, title) == ("info", "保存") and "DB に登録しました（2件、NG 1回目）" in text
    assert (tmp_path / "out" / "Excel" / "【NG】AAA-111_L-1_20260901.xlsx").exists()   # NG は両方
    # NG メールの下書き（段階6）：ブラウザは開かず、開こうとしたことと、本文のコピーを確かめる
    assert len(opened["urls"]) == 1 and "クリップボードにもコピーしました" in text
    assert copied[0].startswith("QA試験で NG の検査がありました。")


def test_基準と合わなければ押さず行に色が付く(app):
    enter_cover(app)
    frame = app.detail_frames[0]
    enter_detail(frame, ["290", "310"], ["OK", "OK"])
    frame.on_inspector_stamp()
    kind, title, text = app.dialogs.messages[-1]
    assert (kind, title) == ("warning", "検査者押印") and "OK欄が基準と合いません" in text
    assert frame.value_entries[0].cget("bg").upper() == "#FFD7D7"
    assert frame.value_entries[1].cget("bg").upper() == "#FFFFFF"
    assert app.cover.details[0].inspector == ""


def test_押印の後に変えるとお知らせして消す(app):
    enter_cover(app)
    frame = app.detail_frames[0]
    enter_detail(frame, ["310", "320"], ["OK", "OK"])
    frame.on_inspector_stamp()
    frame.value_vars[0].set("330")
    frame.commit(0)
    assert app.dialogs.messages[-1][2] == inspection.MSG_INPUT_CHANGED
    assert app.cover.details[0].inspector == ""


def test_Enterで次の行へ_提案2(app):
    enter_cover(app)
    frame = app.detail_frames[0]
    frame.value_vars[0].set("310")
    assert frame._on_return(0) == "break"
    assert app.cover.details[0].values[0] == "310"


def test_読めない日付はお知らせ(app):
    app.date_var.set("2026/02/30")
    assert not app.commit_date()
    assert app.dialogs.messages[-1][1] == "日付"


def test_保存していなければ閉じる前に確認(app):
    enter_cover(app)
    app.dialogs.yes = False
    app.on_close()
    assert app.dialogs.messages[-1][2].startswith("保存していない入力があります")
    assert app.root.winfo_exists()


def test_一括削除(app):
    enter_cover(app)
    app.on_clear_all()
    assert app.cover.product == "" and app.detail_frames == []
    assert app.date_var.get() == ""


def test_ほかをクリックすると入力欄を離れたことになる(app):
    """Tab を押さずに、ラベルなどをクリックしても入力が確定する（段階4の確認で見つかった不具合）。"""
    assert "focus_clicked" in app.root.bind_all("<Button-1>")

    class Click:
        widget = app.list_frame

    app.product_entry.focus_set()
    App.focus_clicked(Click())
    app.root.update()
    assert app.root.focus_get() in (app.list_frame, None)    # 表示していないウィンドウでは None のこともある


@pytest.mark.parametrize("day", ["2026/11/22", "2026/02/30"])
def test_日付だけ入れて閉じても確認する(app, day):
    """閉じるときに日付も確定する。読めない日付も「入力あり」（段階4の確認で見つかった抜け）。"""
    app.date_var.set(day)
    app.dialogs.yes = False
    app.on_close()
    assert app.dialogs.messages[-1][2].startswith("保存していない入力があります")
    assert app.root.winfo_exists()


class TestCandidates:
    """品名がマスタに無いとき、似た品名を一覧から選ぶ（決定#33）。"""

    def test_候補を選ぶと品名が入って明細が出る(self, app):
        app.dialogs.candidate = "AAA-111"
        app.product_var.set("aaa")
        app.commit_product()
        assert ("candidates", "aaa", "AAA-111") in app.dialogs.messages
        assert app.cover.product == app.product_var.get() == "AAA-111"
        assert [app.notebook.tab(t, "text") for t in app.notebook.tabs()] == [
            "表紙", "明細_耐熱テスト", "明細_抜き取りテスト"]
        assert not [m for m in app.dialogs.messages if m[0] == "warning"]

    def test_キャンセルなら入れた品名のまま(self, app):
        app.product_var.set("AAA")
        app.commit_product()
        assert app.cover.product == "AAA" and app.detail_frames == []
        assert app.dialogs.messages[-1][0] == "candidates"

    def test_候補が無ければ今までどおりのメッセージ(self, app):
        app.product_var.set("XYZ")
        app.commit_product()
        kind, title, text = app.dialogs.messages[-1]
        assert (kind, title) == ("warning", "品名確認") and "品名を確認してください" in text


def test_候補の画面は1回クリックで決まる(tk_root):
    """実際の一覧の画面：クリックした品名が結果になる（画面は表示しない）。"""
    from app import gui_cover

    chosen = {}

    def fake_wait(self):
        self.wm_transient("")                             # 親を隠しているので、親子を外して表示する
        self.update()                                     # 描画を進めて行の位置を決める
        bbox = self.listbox.bbox(1)                       # 2行目をクリック
        self._on_click(type("E", (), {"y": bbox[1] + 2})())
        chosen["result"] = self.result

    original = gui_cover._CandidateDialog.wait_window
    gui_cover._CandidateDialog.wait_window = fake_wait
    try:
        result = gui_cover.Dialogs(tk_root).choose_candidate("AAA", ["AAA-111", "AAA-222"])
    finally:
        gui_cover._CandidateDialog.wait_window = original
    assert result == chosen["result"] == "AAA-222"


class TestLateMaster:
    """品名を入れてからマスタを登録したとき（段階5の確認で見つかった抜け）。"""

    def test_管理画面を閉じたら明細を作る(self, app, conn):
        app.product_var.set("CCC-333")
        app.commit_product()
        assert app.detail_frames == []
        before = app.master_snapshot()
        add_master(conn, "CCC-333", "耐熱テスト", 2)        # 管理画面で登録したのと同じ
        app.after_admin(before)
        assert [f.shape[0] for f in app.detail_frames] == ["耐熱テスト"]

    def test_品名でEnterを押すと作る(self, app, conn):
        app.product_var.set("CCC-333")
        app.commit_product()
        add_master(conn, "CCC-333", "耐熱テスト", 2)
        app.commit_product()                                  # 欄を離れただけでは作らない（同じ品名）
        assert app.detail_frames == []
        app.commit_product(retry=True)                        # Enter
        assert len(app.detail_frames) == 1

    def test_小文字で入れても品名はマスタの書き方(self, app):
        app.product_var.set("aaa-111")
        app.commit_product()
        assert app.product_var.get() == "AAA-111" and app.cover.product == "AAA-111"
        app.commit_product()                                  # もう一度確定しても作り直さない
        assert len(app.detail_frames) == 2

class Testアイコン:
    def test_アイコンのファイルがある(self):
        assert ICON_PATH.is_file()

    def test_アイコンを付けられる(self, root):
        set_icon(root)                                        # エラーにならない

    def test_ファイルが無くても起動を止めない(self, root, tmp_path):
        set_icon(root, tmp_path / "none.ico")                # 標準のアイコンのまま
