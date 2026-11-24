"""明細画面（タブ1つ分）：検査値・OK欄の入力、検査者押印、明細削除。

VBA版の明細シートと同じ並び（見出し・品名・ロット・基準値・No.・検査項目・OK欄・検査者・総合判定）。
入力の変更は、欄を離れたとき・Enter・OK欄を選んだときに確定する（VBA版のセルの確定と同じ）。
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import TYPE_CHECKING

from PIL import ImageTk

from app import inspection, stamp
from app.judge import RESULT_NG, RESULT_OK, normalize_ok_ng

if TYPE_CHECKING:
    from app.gui_cover import App

# ---------------------------------------------------------------
# 定数
# ---------------------------------------------------------------
OK_CHOICES = ("", RESULT_OK, RESULT_NG)
COLOR_NG = "#C00000"
COLOR_NORMAL = "#000000"
COLOR_PROBLEM = "#FFD7D7"       # 押印できない原因の行（提案1）
COLOR_INPUT = "#FFFFFF"
STAMP_VIEW_PX = 72              # 画面に出す印鑑の大きさ
VALUE_WIDTH = 16
STANDARD_WRAP_PX = 220
TITLE_FONT = ("メイリオ", 14, "bold")
RESULT_FONT = ("メイリオ", 16, "bold")
_FULL_WIDTH_DIGITS = str.maketrans("0123456789", "０１２３４５６７８９")


class DetailFrame(ttk.Frame):
    """明細1つ分のタブ。"""

    def __init__(self, parent: tk.Misc, app: App, index: int) -> None:
        super().__init__(parent, padding=8)
        self.app = app
        self.index = index
        self.value_vars: list[tk.StringVar] = []
        self.ok_vars: list[tk.StringVar] = []
        self.value_entries: list[tk.Entry] = []
        self.no_labels: list[tk.Label] = []
        self.ok_boxes: list[ttk.Combobox] = []
        self._stamp_photo: ImageTk.PhotoImage | None = None
        self._label_bg = ""
        self._build()
        self.load()

    @property
    def detail(self):
        return self.app.cover.details[self.index]

    # -----------------------------------------------------------
    # 組み立て
    # -----------------------------------------------------------
    def _build(self) -> None:
        detail = self.detail
        no = str(self.index + 1).translate(_FULL_WIDTH_DIGITS)
        ttk.Label(self, text=f"{no}．{detail.name}", font=TITLE_FONT).grid(row=0, column=0, columnspan=2, sticky="w")
        self.product_label = ttk.Label(self)
        self.product_label.grid(row=1, column=0, columnspan=2, sticky="w")
        self.lot_label = ttk.Label(self)
        self.lot_label.grid(row=2, column=0, columnspan=2, sticky="w", pady=(0, 6))

        # 左：基準値と表（スクロールできる）
        table_area = ttk.Frame(self)
        table_area.grid(row=3, column=0, sticky="nsew")
        self.rowconfigure(3, weight=1)
        self.columnconfigure(0, weight=1)

        ttk.Label(table_area, text="基準値", font=("メイリオ", 10, "bold")).grid(row=0, column=0, sticky="w")
        ttk.Label(table_area, text=detail.standard, wraplength=STANDARD_WRAP_PX, justify="left").grid(
            row=1, column=0, sticky="nw", padx=(0, 12))

        canvas = tk.Canvas(table_area, highlightthickness=0, width=320, height=360)
        bar = ttk.Scrollbar(table_area, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=bar.set)
        canvas.grid(row=0, column=1, rowspan=2, sticky="nsew")
        bar.grid(row=0, column=2, rowspan=2, sticky="ns")
        table_area.rowconfigure(1, weight=1)
        table = ttk.Frame(canvas)
        canvas.create_window((0, 0), window=table, anchor="nw")
        table.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Enter>", lambda e: canvas.bind_all("<MouseWheel>", self._on_wheel(canvas)))
        canvas.bind("<Leave>", lambda e: canvas.unbind_all("<MouseWheel>"))

        for col, text in enumerate(("No.", "検査項目", "OK欄")):
            ttk.Label(table, text=text, font=("メイリオ", 10, "bold")).grid(row=0, column=col, padx=4)
        for i in range(len(detail.values)):
            no_label = tk.Label(table, text=str(i + 1), width=4)
            no_label.grid(row=i + 1, column=0, padx=2, pady=1)
            self._label_bg = no_label.cget("bg")
            value_var = tk.StringVar()
            entry = tk.Entry(table, textvariable=value_var, width=VALUE_WIDTH, justify="center", bg=COLOR_INPUT)
            entry.grid(row=i + 1, column=1, padx=2, pady=1)
            entry.bind("<FocusOut>", lambda e, i=i: self.commit(i))
            entry.bind("<Return>", lambda e, i=i: self._on_return(i))
            ok_var = tk.StringVar()
            box = ttk.Combobox(table, textvariable=ok_var, values=OK_CHOICES, width=5, state="readonly",
                               justify="center")
            box.grid(row=i + 1, column=2, padx=2, pady=1)
            box.bind("<<ComboboxSelected>>", lambda e, i=i: self.commit(i))
            self.no_labels.append(no_label)
            self.value_vars.append(value_var)
            self.ok_vars.append(ok_var)
            self.value_entries.append(entry)
            self.ok_boxes.append(box)

        # 右：検査者・総合判定・ボタン
        side = ttk.Frame(self)
        side.grid(row=3, column=1, sticky="n", padx=(12, 0))
        ttk.Button(side, text="検査者押印", command=self.on_inspector_stamp).grid(row=0, column=0, sticky="ew", pady=2)
        ttk.Button(side, text="明細削除", command=self.on_clear).grid(row=0, column=1, sticky="ew", pady=2)
        ttk.Label(side, text="検査者").grid(row=1, column=0, pady=(8, 0))
        ttk.Label(side, text="総合判定").grid(row=1, column=1, pady=(8, 0))
        stamp_box = tk.Frame(side, width=STAMP_VIEW_PX + 8, height=STAMP_VIEW_PX + 8, relief="solid", bd=1,
                             bg="white")
        stamp_box.grid(row=2, column=0, padx=4)
        stamp_box.pack_propagate(False)
        self.stamp_label = tk.Label(stamp_box, bg="white")
        self.stamp_label.pack(expand=True)
        self.result_label = tk.Label(side, font=RESULT_FONT, width=4, relief="solid", bd=1, bg="white")
        self.result_label.grid(row=2, column=1, padx=4, sticky="ns")

    @staticmethod
    def _on_wheel(canvas: tk.Canvas):
        return lambda e: canvas.yview_scroll(int(-e.delta / 120), "units")

    # -----------------------------------------------------------
    # 表示
    # -----------------------------------------------------------
    def load(self) -> None:
        """入力の内容を画面に出す。"""
        detail = self.detail
        cover = self.app.cover
        self.product_label.configure(text=f"品名：{cover.product}")
        self.lot_label.configure(text=f"ロット番号：{cover.lot}")
        for i, (value, ok_value) in enumerate(zip(detail.values, detail.ok_values)):
            self.value_vars[i].set(value)
            self.ok_vars[i].set(normalize_ok_ng(ok_value) or ok_value)
        result = normalize_ok_ng(detail.result)
        self.result_label.configure(text=result, fg=COLOR_NG if result == RESULT_NG else COLOR_NORMAL)
        if detail.inspector:
            image = stamp.make_data_stamp(detail.inspector_dept, detail.stamped_on, detail.inspector)
            self._stamp_photo = ImageTk.PhotoImage(image.resize((STAMP_VIEW_PX, STAMP_VIEW_PX)), master=self)
            self.stamp_label.configure(image=self._stamp_photo)
        else:
            self._stamp_photo = None
            self.stamp_label.configure(image="")

    def mark_rows(self, rows: set[int]) -> None:
        """押印できない原因の行に色を付ける（それ以外の行は戻す。提案1）。"""
        for i, (label, entry) in enumerate(zip(self.no_labels, self.value_entries)):
            entry.configure(bg=COLOR_PROBLEM if i in rows else COLOR_INPUT)
            label.configure(bg=COLOR_PROBLEM if i in rows else self._label_bg)

    # -----------------------------------------------------------
    # 入力
    # -----------------------------------------------------------
    def commit(self, i: int) -> None:
        """1行の入力を確定する。変わっていれば判定・印鑑を消す。"""
        detail = self.detail
        value, ok_value = self.value_vars[i].get(), self.ok_vars[i].get()
        if value == detail.values[i] and ok_value == detail.ok_values[i]:
            return
        detail.values[i] = value
        detail.ok_values[i] = ok_value
        self.mark_rows(set())
        notice = inspection.on_detail_changed(self.app.cover, self.index)
        self.app.refresh()
        self.app.show_notice(notice, "判定結果の消去")

    def commit_all(self) -> None:
        for i in range(len(self.value_vars)):
            self.commit(i)

    def _on_return(self, i: int) -> str:
        """Enter：確定して次の行へ（提案2）。"""
        self.commit(i)
        if i + 1 < len(self.value_entries):
            self.value_entries[i + 1].focus_set()
            self.value_entries[i + 1].select_range(0, "end")
        return "break"

    # -----------------------------------------------------------
    # ボタン
    # -----------------------------------------------------------
    def on_inspector_stamp(self) -> None:
        """検査者押印：OK欄のチェック・基準との照合 → 押す人を選ぶ → 押す直前にもう一度確かめて押す。"""
        self.commit_all()
        conn, cover, dialogs = self.app.conn, self.app.cover, self.app.dialogs
        title = "検査者押印"
        check = inspection.check_inspector(conn, cover, self.index)
        if not check.ok:
            self.mark_rows(inspection.problem_rows(conn, cover, self.index))
            dialogs.warning(title, "\n".join(check.errors) + "\n" + stamp.MSG_FIX_AND_RETRY)
            return
        person = self.app.choose_person(title)
        if not person:
            return
        check = inspection.apply_inspector_stamp(conn, cover, self.index, person, self.app.today())
        if not check.ok:
            self.mark_rows(inspection.problem_rows(conn, cover, self.index))
            dialogs.warning(title, "\n".join(check.errors) + "\n" + stamp.MSG_FIX_AND_RETRY)
            return
        self.mark_rows(set())
        self.app.refresh()

    def on_clear(self) -> None:
        """明細削除（確認してから）。"""
        if not self.app.dialogs.ask_yes_no("明細削除", inspection.CONFIRM_CLEAR_DETAIL.format(name=self.detail.name)):
            return
        inspection.clear_detail(self.app.cover, self.index)
        self.mark_rows(set())
        self.app.refresh()
