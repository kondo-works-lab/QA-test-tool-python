"""管理画面：マスタ／電子印鑑／設定 の追加・変更・削除、保存履歴の表示（仕様 6.2）。

表紙の「管理」ボタンから開く。閉じるまで表紙は操作できない（段階5 Q1）。
上に一覧、下に入力欄（段階5 Q2）。一覧の行をクリックすると入力欄に入る。
Base で入った正しくない値の行は、薄い赤にして「問題」の列に理由を出す（細部 l）。
"""

from __future__ import annotations

import sqlite3
import tkinter as tk
from collections.abc import Callable
from tkinter import ttk
from typing import Any

from app import db
from app.judge import (
    MAX_SAMPLES, RULE_RANGE, RULES, find_master_problems, normalize_text, standard_text, to_text,
    validate_master_row,
)

# ---------------------------------------------------------------
# 定数
# ---------------------------------------------------------------
WINDOW_TITLE = "管理"
COLOR_PROBLEM = "#FFD7D7"
TAG_PROBLEM = "problem"
LIST_HEIGHT = 12
FORM_ENTRY_WIDTH = 24

MASTER_COLUMNS = (("品名", 110), ("検査名", 120), ("数", 40), ("検査のルール", 80), ("基準値1", 70),
                  ("基準値2", 70), ("単位", 50), ("基準の表示", 170), ("備考", 110), ("問題", 260))
STAMP_COLUMNS = (("氏名", 150), ("部署", 150), ("問題", 200))
HISTORY_COLUMNS = (("保存日時", 160), ("種類", 80), ("品名", 100), ("ロット", 100), ("承認者", 90),
                   ("保存先", 360), ("NG回数", 60))
SETTING_LABELS = {
    db.SETTING_MAIL_ACCOUNT: "NGメール Gmailアカウント",
    db.SETTING_MAIL_TO: "NGメール 宛先（複数は , 区切り）",
    db.SETTING_MAIL_CC: "NGメール CC",
    db.SETTING_MAIL_SUBJECT: "NGメール 件名",
}
MAIL_ADDRESS_KEYS = (db.SETTING_MAIL_ACCOUNT, db.SETTING_MAIL_TO, db.SETTING_MAIL_CC)

MSG_SELECT_ROW = "変更・削除する行を、一覧から選んでください。"
MSG_STAMP_BLANK = "氏名が空です"
MSG_NO_AT = "次の欄に @ の無いメールアドレスがあります。\n{items}\n\nこのまま保存しますか？"
MSG_SAVED = "保存しました。"


def _text(value: Any) -> str:
    return "" if value is None else str(value)


def _problem_tag(problems: list[str]) -> tuple[str, ...]:
    return (TAG_PROBLEM,) if problems else ()


def _make_tree(parent: tk.Misc, columns: tuple[tuple[str, int], ...]) -> ttk.Treeview:
    """一覧（Treeview）とスクロールバー。"""
    frame = ttk.Frame(parent)
    frame.pack(fill="both", expand=True)
    tree = ttk.Treeview(frame, columns=[c for c, _ in columns], show="headings", height=LIST_HEIGHT,
                        selectmode="browse")
    for name, width in columns:
        tree.heading(name, text=name)
        tree.column(name, width=width, stretch=name in ("問題", "保存先", "基準の表示"))
    tree.tag_configure(TAG_PROBLEM, background=COLOR_PROBLEM)
    ybar = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
    xbar = ttk.Scrollbar(frame, orient="horizontal", command=tree.xview)
    tree.configure(yscrollcommand=ybar.set, xscrollcommand=xbar.set)
    tree.grid(row=0, column=0, sticky="nsew")
    ybar.grid(row=0, column=1, sticky="ns")
    xbar.grid(row=1, column=0, sticky="ew")
    frame.rowconfigure(0, weight=1)
    frame.columnconfigure(0, weight=1)
    return tree


class _Tab(ttk.Frame):
    """タブの共通部分（DB の操作とメッセージ）。"""

    title = ""

    def __init__(self, parent: tk.Misc, conn: sqlite3.Connection, dialogs: Any) -> None:
        super().__init__(parent, padding=8)
        self.conn = conn
        self.dialogs = dialogs

    def run_db(self, action: Callable[[], Any]) -> bool:
        """DB の書き込み。失敗したらメッセージを出して False（書き込みはロールバック済み）。"""
        try:
            action()
        except (ValueError, db.DbError, sqlite3.Error) as e:
            self.dialogs.warning(self.title, str(e))
            return False
        return True


# ---------------------------------------------------------------
# マスタ
# ---------------------------------------------------------------
class MasterTab(_Tab):
    title = "マスタ"
    FIELDS = ("品名", "検査名", "数", "検査のルール", "基準値1", "基準値2", "単位", "基準の表示", "備考")

    def __init__(self, parent: tk.Misc, conn: sqlite3.Connection, dialogs: Any) -> None:
        super().__init__(parent, conn, dialogs)
        self.selected_id: int | None = None
        self.tree = _make_tree(self, MASTER_COLUMNS)
        self.tree.bind("<<TreeviewSelect>>", self.on_select)

        form = ttk.Frame(self)
        form.pack(fill="x", pady=(8, 0))
        self.vars = {name: tk.StringVar() for name in self.FIELDS}
        self.widgets: dict[str, tk.Widget] = {}
        for i, name in enumerate(self.FIELDS):
            r, c = divmod(i, 3)
            ttk.Label(form, text=name).grid(row=r, column=c * 2, sticky="e", padx=(8, 4), pady=2)
            if name == "数":
                w = ttk.Spinbox(form, from_=0, to=MAX_SAMPLES, textvariable=self.vars[name], width=8)
            elif name == "検査のルール":
                w = ttk.Combobox(form, values=("",) + RULES, textvariable=self.vars[name], width=10, state="readonly")
            else:
                w = ttk.Entry(form, textvariable=self.vars[name], width=FORM_ENTRY_WIDTH)
            w.grid(row=r, column=c * 2 + 1, sticky="w", pady=2)
            self.widgets[name] = w
        for var in self.vars.values():
            var.trace_add("write", lambda *a: self.update_form())

        ttk.Label(form, text="明細での表示").grid(row=3, column=0, sticky="e", padx=(8, 4), pady=(6, 2))
        self.preview = ttk.Label(form, foreground="#C00000")       # 提案2
        self.preview.grid(row=3, column=1, columnspan=5, sticky="w", pady=(6, 2))

        buttons = ttk.Frame(self)
        buttons.pack(fill="x", pady=(8, 0))
        for text, command in (("追加", self.on_add), ("変更", self.on_update), ("削除", self.on_delete),
                              ("入力欄を空にする", self.clear_form)):
            ttk.Button(buttons, text=text, command=command).pack(side="left", padx=4)
        self.load()
        self.update_form()

    def load(self) -> None:
        """一覧を DB から読み直す。問題のある行は薄い赤（細部 l）。"""
        self.tree.delete(*self.tree.get_children())
        rows = db.list_master(self.conn)
        problems = find_master_problems(rows)
        for row in rows:
            errs = problems.get(row["ID"], [])
            values = [_text(row[name]) for name in self.FIELDS] + ["／".join(errs)]
            self.tree.insert("", "end", iid=str(row["ID"]), values=values, tags=_problem_tag(errs))
        if self.selected_id is not None and self.tree.exists(str(self.selected_id)):
            self.tree.selection_set(str(self.selected_id))
        else:
            self.selected_id = None

    def on_select(self, event: Any = None) -> None:
        selection = self.tree.selection()
        if not selection:
            return
        self.selected_id = int(selection[0])
        row = dict(zip(self.FIELDS, self.tree.item(selection[0], "values")))
        for name in self.FIELDS:
            self.vars[name].set(row.get(name, ""))

    def form_row(self) -> dict[str, str]:
        row = {name: to_text(var.get()) for name, var in self.vars.items()}
        if row["検査のルール"] != RULE_RANGE:
            row["基準値2"] = ""                       # 範囲以外では使わない（提案1）
        return row

    def update_form(self) -> None:
        """基準値2は「範囲」のときだけ入力できる（提案1）。明細での表示を出す（提案2）。"""
        is_range = self.vars["検査のルール"].get() == RULE_RANGE
        self.widgets["基準値2"].configure(state="normal" if is_range else "disabled")
        self.preview.configure(text=standard_text(self.form_row()))

    def clear_form(self) -> None:
        self.selected_id = None
        self.tree.selection_remove(*self.tree.selection())
        for var in self.vars.values():
            var.set("")

    def _check(self, row: dict[str, str]) -> bool:
        errors = validate_master_row(row)
        if errors:
            self.dialogs.warning(self.title, "入力に誤りがあります。\n" + "\n".join(f"・{e}" for e in errors))
            return False
        return True

    def on_add(self) -> None:
        row = self.form_row()
        if not self._check(row):
            return
        new_id: list[int] = []
        if self.run_db(lambda: new_id.append(db.add_master(self.conn, row))):
            self.selected_id = new_id[0]
            self.load()

    def on_update(self) -> None:
        if self.selected_id is None:
            self.dialogs.warning(self.title, MSG_SELECT_ROW)
            return
        row = self.form_row()
        if self._check(row) and self.run_db(lambda: db.update_master(self.conn, self.selected_id, row)):
            self.load()

    def on_delete(self) -> None:
        if self.selected_id is None:
            self.dialogs.warning(self.title, MSG_SELECT_ROW)
            return
        values = dict(zip(self.FIELDS, self.tree.item(str(self.selected_id), "values")))
        if not self.dialogs.ask_yes_no(
                self.title, f"品名「{values['品名']}」の検査「{values['検査名']}」を削除します。よろしいですか？"):
            return
        if self.run_db(lambda: db.delete_master(self.conn, self.selected_id)):
            self.clear_form()
            self.load()


# ---------------------------------------------------------------
# 電子印鑑
# ---------------------------------------------------------------
class StampTab(_Tab):
    title = "電子印鑑"

    def __init__(self, parent: tk.Misc, conn: sqlite3.Connection, dialogs: Any) -> None:
        super().__init__(parent, conn, dialogs)
        self.selected_id: int | None = None
        self.tree = _make_tree(self, STAMP_COLUMNS)
        self.tree.bind("<<TreeviewSelect>>", self.on_select)
        form = ttk.Frame(self)
        form.pack(fill="x", pady=(8, 0))
        self.name_var = tk.StringVar()
        self.dept_var = tk.StringVar()
        for c, (label, var) in enumerate((("氏名", self.name_var), ("部署", self.dept_var))):
            ttk.Label(form, text=label).grid(row=0, column=c * 2, sticky="e", padx=(8, 4))
            ttk.Entry(form, textvariable=var, width=FORM_ENTRY_WIDTH).grid(row=0, column=c * 2 + 1, sticky="w")
        ttk.Label(form, text="丸印は苗字だけを使います。苗字と名前の間は空白で区切ってください。").grid(
            row=1, column=0, columnspan=4, sticky="w", padx=8, pady=(4, 0))
        buttons = ttk.Frame(self)
        buttons.pack(fill="x", pady=(8, 0))
        for text, command in (("追加", self.on_add), ("変更", self.on_update), ("削除", self.on_delete),
                              ("入力欄を空にする", self.clear_form)):
            ttk.Button(buttons, text=text, command=command).pack(side="left", padx=4)
        self.load()

    def load(self) -> None:
        self.tree.delete(*self.tree.get_children())
        for row in db.list_stamps(self.conn):
            errs = [MSG_STAMP_BLANK] if to_text(row["氏名"]) == "" else []
            self.tree.insert("", "end", iid=str(row["ID"]),
                             values=(_text(row["氏名"]), _text(row["部署"]), "／".join(errs)),
                             tags=_problem_tag(errs))
        if self.selected_id is not None and self.tree.exists(str(self.selected_id)):
            self.tree.selection_set(str(self.selected_id))
        else:
            self.selected_id = None

    def on_select(self, event: Any = None) -> None:
        selection = self.tree.selection()
        if selection:
            self.selected_id = int(selection[0])
            name, dept, _ = self.tree.item(selection[0], "values")
            self.name_var.set(name)
            self.dept_var.set(dept)

    def clear_form(self) -> None:
        self.selected_id = None
        self.tree.selection_remove(*self.tree.selection())
        self.name_var.set("")
        self.dept_var.set("")

    def on_add(self) -> None:
        new_id: list[int] = []
        if self.run_db(lambda: new_id.append(db.add_stamp(self.conn, self.name_var.get(), self.dept_var.get()))):
            self.selected_id = new_id[0]
            self.load()

    def on_update(self) -> None:
        if self.selected_id is None:
            self.dialogs.warning(self.title, MSG_SELECT_ROW)
            return
        if self.run_db(lambda: db.update_stamp(self.conn, self.selected_id, self.name_var.get(),
                                               self.dept_var.get())):
            self.load()

    def on_delete(self) -> None:
        if self.selected_id is None:
            self.dialogs.warning(self.title, MSG_SELECT_ROW)
            return
        name = self.tree.item(str(self.selected_id), "values")[0]
        if not self.dialogs.ask_yes_no(self.title, f"「{name}」を削除します。よろしいですか？"):
            return
        if self.run_db(lambda: db.delete_stamp(self.conn, self.selected_id)):
            self.clear_form()
            self.load()


# ---------------------------------------------------------------
# 設定
# ---------------------------------------------------------------
def addresses_without_at(values: dict[str, str]) -> list[str]:
    """Gmail アカウント・宛先・CC で @ の無いアドレスの一覧（「欄：値」。提案4）。"""
    found = []
    for key in MAIL_ADDRESS_KEYS:
        for address in to_text(values.get(key)).split(","):
            address = address.strip()
            if address and "@" not in address:
                found.append(f"・{SETTING_LABELS[key]}：{address}")
    return found


class SettingTab(_Tab):
    title = "設定"

    def __init__(self, parent: tk.Misc, conn: sqlite3.Connection, dialogs: Any) -> None:
        super().__init__(parent, conn, dialogs)
        self.vars = {key: tk.StringVar() for key in db.MAIL_SETTING_KEYS}
        for r, key in enumerate(db.MAIL_SETTING_KEYS):
            ttk.Label(self, text=SETTING_LABELS[key]).grid(row=r, column=0, sticky="e", padx=(0, 8), pady=4)
            ttk.Entry(self, textvariable=self.vars[key], width=60).grid(row=r, column=1, sticky="w", pady=4)
        notes = ("NG のとき、保存の後に Gmail の作成画面を開きます（送信はしません）。宛先が空欄の場合は開きません。",
                 "件名が空欄の場合は「【NG】QA試験 品名 ロット番号」にします。",
                 "Gmail アカウントが空欄の場合は、ブラウザでログイン中のアカウントで開きます。")
        for i, note in enumerate(notes):
            ttk.Label(self, text=note).grid(row=len(db.MAIL_SETTING_KEYS) + i, column=0, columnspan=2,
                                            sticky="w", pady=(8 if i == 0 else 0, 0))
        ttk.Button(self, text="保存", command=self.on_save).grid(
            row=len(db.MAIL_SETTING_KEYS) + len(notes), column=1, sticky="w", pady=12)
        self.load()

    def load(self) -> None:
        settings = db.get_settings(self.conn)
        for key, var in self.vars.items():
            var.set(settings.get(key, ""))

    def on_save(self) -> None:
        values = {key: to_text(var.get()) for key, var in self.vars.items()}
        bad = addresses_without_at(values)
        if bad and not self.dialogs.ask_yes_no(self.title, MSG_NO_AT.format(items="\n".join(bad))):
            return
        if self.run_db(lambda: db.save_settings(self.conn, values)):
            self.load()
            self.dialogs.info(self.title, MSG_SAVED)


# ---------------------------------------------------------------
# 保存履歴（見るだけ）
# ---------------------------------------------------------------
class HistoryTab(_Tab):
    title = "保存履歴"

    def __init__(self, parent: tk.Misc, conn: sqlite3.Connection, dialogs: Any) -> None:
        super().__init__(parent, conn, dialogs)
        bar = ttk.Frame(self)
        bar.pack(fill="x", pady=(0, 6))
        self.product_var = tk.StringVar()
        self.lot_var = tk.StringVar()
        for label, var in (("品名", self.product_var), ("ロット", self.lot_var)):       # 提案3
            ttk.Label(bar, text=label).pack(side="left", padx=(0, 4))
            entry = ttk.Entry(bar, textvariable=var, width=16)
            entry.pack(side="left", padx=(0, 12))
            var.trace_add("write", lambda *a: self.load())
        ttk.Button(bar, text="最新にする", command=self.load).pack(side="left")
        ttk.Label(bar, text="（見るだけです。追加・変更・削除はできません）").pack(side="left", padx=12)
        self.tree = _make_tree(self, HISTORY_COLUMNS)
        self.load()

    def load(self) -> None:
        """新しいものを上にして表示する（段階5 Q3）。品名・ロットは一部が合えば出す。"""
        self.tree.delete(*self.tree.get_children())
        product = normalize_text(self.product_var.get())
        lot = normalize_text(self.lot_var.get())
        for row in reversed(db.list_history(self.conn)):
            if product and product not in normalize_text(row["品名"]):
                continue
            if lot and lot not in normalize_text(row["ロット"]):
                continue
            self.tree.insert("", "end", iid=str(row["ID"]),
                             values=[_text(row[name]) for name, _ in HISTORY_COLUMNS])


# ---------------------------------------------------------------
# ウィンドウ
# ---------------------------------------------------------------
class AdminWindow(tk.Toplevel):
    """管理画面。閉じるまで表紙は操作できない（grab）。"""

    def __init__(self, parent: tk.Misc, conn: sqlite3.Connection, dialogs: Any = None) -> None:
        super().__init__(parent)
        self.title(WINDOW_TITLE)
        self.transient(parent)
        if dialogs is None:
            from app.gui_cover import Dialogs            # gui_cover が gui_admin を使うので、ここで読み込む
            dialogs = Dialogs(self)
        notebook = ttk.Notebook(self)
        notebook.pack(fill="both", expand=True, padx=6, pady=6)
        self.master_tab = MasterTab(notebook, conn, dialogs)
        self.stamp_tab = StampTab(notebook, conn, dialogs)
        self.setting_tab = SettingTab(notebook, conn, dialogs)
        self.history_tab = HistoryTab(notebook, conn, dialogs)
        for tab in (self.master_tab, self.stamp_tab, self.setting_tab, self.history_tab):
            notebook.add(tab, text=tab.title)
        ttk.Button(self, text="閉じる", command=self.destroy).pack(pady=(0, 8))
        self.bind("<Escape>", lambda e: self.destroy())
