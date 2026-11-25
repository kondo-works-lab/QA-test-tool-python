"""表紙画面とウィンドウ全体：品名・ロット・状態・日付の入力、検査の一覧、総合判定、押印、保存、削除。

タブ「表紙」「明細_検査名」…を1つのウィンドウに並べる（段階4 Q2）。
保存は「保存」ボタンと Ctrl+S（どのタブからでも）の両方でできる。
"""

from __future__ import annotations

import sqlite3
import tkinter as tk
from collections.abc import Callable
from datetime import date
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from PIL import ImageTk

from app import db, excel_out, inspection, pdf_out, save, stamp
from app.gui_admin import AdminWindow
from app.gui_detail import COLOR_NG, COLOR_NORMAL, DetailFrame
from app.judge import RESULT_NG, normalize_ok_ng, to_text
from app.save import CoverInput

# ---------------------------------------------------------------
# 定数
# ---------------------------------------------------------------
APP_TITLE = "QA試験　検査表"
BASE_FONT = ("メイリオ", 10)
TITLE_FONT = ("メイリオ", 16, "bold")
OVERALL_FONT = ("メイリオ", 16, "bold")
LIST_RESULT_FONT = ("メイリオ", 14, "bold")
COVER_STAMP_PX = 72             # 表紙の承認者・担当者印の大きさ
LIST_STAMP_PX = 48              # 一覧の担当者印の大きさ
ENTRY_WIDTH = 30
SAVE_KEYS = ("<Control-s>", "<Control-S>")
MSG_CLOSE_UNSAVED = "保存していない入力があります。\n閉じると入力は消えます。閉じますか？"
MSG_NO_DETAILS = "明細がありません。表紙の品名を入力してください。"
MSG_NO_STAMPS = "電子印鑑が登録されていません。「管理」ボタンから氏名を登録してください。"
MSG_MASTER_CHANGED = ("今の品名のマスタが変わりました。\n"
                      "明細に反映するには、品名を入れ直してください（入力・判定・印鑑は消えます）。\n"
                      "検査者押印は、変わったマスタで判定します。")
ICON_PATH = Path(__file__).resolve().parent / "icon.ico"   # ウィンドウ左上とタスクバーのアイコン
CANDIDATE_TITLE = "品名確認"
MSG_CANDIDATES = "品名「{product}」がマスタにありません。\n似た品名をクリックすると、その品名が入ります。"


# ---------------------------------------------------------------
# ダイアログ（テストでは差し替える）
# ---------------------------------------------------------------
class Dialogs:
    """確認・お知らせ・フォルダ選択・押す人の選択・保存形式の選択。"""

    def __init__(self, root: tk.Misc) -> None:
        self.root = root

    def info(self, title: str, text: str) -> None:
        messagebox.showinfo(title, text, parent=self.root)

    def warning(self, title: str, text: str) -> None:
        messagebox.showwarning(title, text, parent=self.root)

    def error(self, title: str, text: str) -> None:
        messagebox.showerror(title, text, parent=self.root)

    def ask_yes_no(self, title: str, text: str) -> bool:
        return messagebox.askyesno(title, text, parent=self.root, default=messagebox.NO)

    def ask_directory(self, initial: Path | None) -> str:
        return filedialog.askdirectory(parent=self.root, title="保存先フォルダを選択してください",
                                       initialdir=str(initial) if initial else None, mustexist=True)

    def choose_person(self, title: str, names: list[str]) -> str | None:
        return _ListDialog(self.root, title, "押す人を選んでください", names).result

    def choose_save_types(self) -> tuple[bool, bool] | None:
        return _SaveTypeDialog(self.root).result

    def choose_candidate(self, product: str, candidates: list[str]) -> str | None:
        return _CandidateDialog(self.root, product, candidates).result


class _CandidateDialog(tk.Toplevel):
    """品名がマスタに無いとき、似た品名の一覧を出す。1回クリック（またはキーで選んで Enter）で決まる。"""

    def __init__(self, parent: tk.Misc, product: str, candidates: list[str]) -> None:
        super().__init__(parent)
        self.title(CANDIDATE_TITLE)
        self.result: str | None = None
        self.transient(parent)
        ttk.Label(self, text=MSG_CANDIDATES.format(product=product), justify="left").pack(
            padx=12, pady=(12, 4), anchor="w")
        self.listbox = tk.Listbox(self, height=min(len(candidates), 10), exportselection=False,
                                  activestyle="dotbox", cursor="hand2")
        for name in candidates:
            self.listbox.insert("end", name)
        self.listbox.selection_set(0)
        self.listbox.activate(0)
        self.listbox.pack(padx=12, fill="both", expand=True)
        self.listbox.bind("<ButtonRelease-1>", self._on_click)
        self.listbox.bind("<Return>", lambda e: self._choose(self.listbox.index("active")))
        ttk.Button(self, text="キャンセル", command=self.destroy).pack(pady=10)
        self.bind("<Escape>", lambda e: self.destroy())
        self.grab_set()
        self.listbox.focus_set()
        self.wait_window()

    def _on_click(self, event: tk.Event) -> None:
        if self.listbox.size():
            self._choose(self.listbox.nearest(event.y))

    def _choose(self, index: int) -> None:
        self.result = self.listbox.get(index)
        self.destroy()


class _ListDialog(tk.Toplevel):
    """一覧から1つ選ぶ（VBA版 frmApprover）。"""

    def __init__(self, parent: tk.Misc, title: str, prompt: str, names: list[str]) -> None:
        super().__init__(parent)
        self.title(title)
        self.result: str | None = None
        self.transient(parent)
        ttk.Label(self, text=prompt).pack(padx=12, pady=(12, 4), anchor="w")
        self.listbox = tk.Listbox(self, height=min(max(len(names), 3), 12), exportselection=False)
        for name in names:
            self.listbox.insert("end", name)
        if names:
            self.listbox.selection_set(0)
        self.listbox.pack(padx=12, fill="both", expand=True)
        self.listbox.bind("<Double-Button-1>", lambda e: self._ok())
        buttons = ttk.Frame(self)
        buttons.pack(pady=10)
        ttk.Button(buttons, text="OK", command=self._ok).pack(side="left", padx=4)
        ttk.Button(buttons, text="キャンセル", command=self.destroy).pack(side="left", padx=4)
        self.bind("<Return>", lambda e: self._ok())
        self.bind("<Escape>", lambda e: self.destroy())
        self.grab_set()
        self.listbox.focus_set()
        self.wait_window()

    def _ok(self) -> None:
        selection = self.listbox.curselection()
        if selection:
            self.result = self.listbox.get(selection[0])
            self.destroy()


class _SaveTypeDialog(tk.Toplevel):
    """保存形式を選ぶ（VBA版 frmSaveType）。最初はどちらもチェックなし。1つも選ばないと OK できない。"""

    def __init__(self, parent: tk.Misc) -> None:
        super().__init__(parent)
        self.title("保存")
        self.result: tuple[bool, bool] | None = None
        self.transient(parent)
        self.excel = tk.BooleanVar(value=False)
        self.pdf = tk.BooleanVar(value=False)
        ttk.Label(self, text="保存する形式を選んでください（両方選べます）").pack(padx=12, pady=(12, 4))
        ttk.Checkbutton(self, text="Excel", variable=self.excel, command=self._update).pack(anchor="w", padx=24)
        ttk.Checkbutton(self, text="PDF", variable=self.pdf, command=self._update).pack(anchor="w", padx=24)
        buttons = ttk.Frame(self)
        buttons.pack(pady=10)
        self.ok_button = ttk.Button(buttons, text="OK", command=self._ok, state="disabled")
        self.ok_button.pack(side="left", padx=4)
        ttk.Button(buttons, text="キャンセル", command=self.destroy).pack(side="left", padx=4)
        self.bind("<Escape>", lambda e: self.destroy())
        self.grab_set()
        self.wait_window()

    def _update(self) -> None:
        self.ok_button.configure(state="normal" if self.excel.get() or self.pdf.get() else "disabled")

    def _ok(self) -> None:
        if self.excel.get() or self.pdf.get():
            self.result = (self.excel.get(), self.pdf.get())
            self.destroy()


# ---------------------------------------------------------------
# ウィンドウ全体
# ---------------------------------------------------------------
class App:
    """表紙タブと明細タブを持つウィンドウ。"""

    def __init__(
        self,
        root: tk.Tk,
        conn: sqlite3.Connection,
        db_path: Path = db.DEFAULT_DB_PATH,
        dialogs: Dialogs | None = None,
        converter: Callable[[Path, Path], None] = pdf_out.convert_to_pdf,
        template_path: Path = excel_out.TEMPLATE_PATH,
        today: Callable[[], date] = date.today,
    ) -> None:
        self.root = root
        self.conn = conn
        self.db_path = Path(db_path)
        self.dialogs = dialogs or Dialogs(root)
        self.converter = converter
        self.template_path = template_path
        self.today = today
        self.cover = CoverInput("", "", "", None)
        self.saved = inspection.snapshot(self.cover)
        self.detail_frames: list[DetailFrame] = []
        self._photos: list[ImageTk.PhotoImage] = []
        self.admin_open = False

        root.option_add("*Font", BASE_FONT)
        root.title(APP_TITLE)
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        for key in SAVE_KEYS:
            root.bind_all(key, self.on_save_key)
        # どこをクリックしても、そこにフォーカスを移す（入力欄を離れたことになり、入力が確定する）
        root.bind_all("<Button-1>", self.focus_clicked, add="+")

        self.notebook = ttk.Notebook(root)
        self.notebook.pack(fill="both", expand=True)
        self.cover_tab = ttk.Frame(self.notebook, padding=12)
        self.notebook.add(self.cover_tab, text="表紙")
        self._build_cover()
        self.refresh()

    # -----------------------------------------------------------
    # 表紙の組み立て
    # -----------------------------------------------------------
    def _build_cover(self) -> None:
        tab = self.cover_tab
        ttk.Label(tab, text=APP_TITLE, font=TITLE_FONT).grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 8))

        form = ttk.Frame(tab)
        form.grid(row=1, column=0, sticky="nw")
        self.product_var = tk.StringVar()
        self.lot_var = tk.StringVar()
        self.state_var = tk.StringVar()
        self.date_var = tk.StringVar()
        fields = (("品名", self.product_var, self.commit_product), ("ロット番号", self.lot_var, self.commit_lot),
                  ("状態", self.state_var, self.commit_state), ("日付", self.date_var, self.commit_date))
        for r, (label, var, commit) in enumerate(fields):
            ttk.Label(form, text=label, width=10, anchor="center", relief="solid").grid(row=r, column=0, sticky="nsew")
            entry = ttk.Entry(form, textvariable=var, width=ENTRY_WIDTH)
            entry.grid(row=r, column=1, sticky="ew", padx=(4, 0), pady=1)
            entry.bind("<FocusOut>", lambda e, c=commit: c())
            if label == "品名":
                self.product_entry = entry
                # Enter は、明細が無ければ同じ品名でも作り直す（マスタを後から登録したとき）
                entry.bind("<Return>", lambda e: self.commit_product(retry=True))
            else:
                entry.bind("<Return>", lambda e, c=commit: c())
        ttk.Button(form, text="今日", width=5, command=self.set_today).grid(row=3, column=2, padx=4)

        # 総合判定・承認者・担当者
        right = ttk.Frame(tab)
        right.grid(row=1, column=1, sticky="ne", padx=(24, 0))
        for c, text in enumerate(("総合判定", "承認者", "担当者")):
            # 3列を同じ幅にし、見出しと下の欄の幅をそろえる
            right.columnconfigure(c, uniform="cover_box", minsize=COVER_STAMP_PX + 8)
            ttk.Label(right, text=text, anchor="center", relief="solid").grid(row=0, column=c, sticky="ew")
        self.overall_label = tk.Label(right, font=OVERALL_FONT, bg="white", relief="solid", bd=1)
        self.overall_label.grid(row=1, column=0, sticky="nsew")
        self.approver_label = self._stamp_box(right, COVER_STAMP_PX, 1, 1)
        self.charge_label = self._stamp_box(right, COVER_STAMP_PX, 1, 2)

        # ボタン
        buttons = ttk.Frame(tab)
        buttons.grid(row=1, column=2, rowspan=2, sticky="n", padx=(24, 0))
        for text, command in (("承認者 押印", self.on_approver_stamp), ("担当者 押印", self.on_charge_stamp),
                              ("保存（Ctrl+S）", self.save), ("一括削除", self.on_clear_all),
                              ("管理", self.on_admin)):
            ttk.Button(buttons, text=text, command=command, width=16).pack(pady=3)

        # 検査の一覧
        self.list_frame = ttk.Frame(tab)
        self.list_frame.grid(row=2, column=0, columnspan=2, sticky="nw", pady=(16, 0))

    @staticmethod
    def _stamp_box(parent: tk.Misc, size: int, row: int, column: int) -> tk.Label:
        box = tk.Frame(parent, width=size + 8, height=size + 8, bg="white", relief="solid", bd=1)
        box.grid(row=row, column=column, sticky="nsew")      # 列の幅いっぱいに広げ、見出しとそろえる
        box.pack_propagate(False)
        label = tk.Label(box, bg="white")
        label.pack(expand=True)
        return label

    def _photo(self, image, size: int) -> ImageTk.PhotoImage:
        photo = ImageTk.PhotoImage(image.resize((size, size)), master=self.root)
        self._photos.append(photo)
        return photo

    # -----------------------------------------------------------
    # 表示
    # -----------------------------------------------------------
    def refresh(self) -> None:
        """入力の内容を、表紙・一覧・明細タブ・タイトルに出す。"""
        cover = self.cover
        self._photos = []
        self.product_var.set(cover.product)
        self.lot_var.set(cover.lot)
        self.state_var.set(cover.state)
        if cover.day is not None or not self.date_var.get().strip():
            self.date_var.set(inspection.format_date(cover.day))

        overall = cover.overall
        self.overall_label.configure(text=overall, fg=COLOR_NG if overall == RESULT_NG else COLOR_NORMAL)
        for label, name in ((self.approver_label, cover.approver), (self.charge_label, cover.charge)):
            if name:
                label.configure(image=self._photo(stamp.make_round_stamp(name), COVER_STAMP_PX))
            else:
                label.configure(image="")

        for child in self.list_frame.winfo_children():
            child.destroy()
        for c, text in enumerate(("No.", "検査名", "判定結果", "担当者印")):
            ttk.Label(self.list_frame, text=text, anchor="center", relief="solid", width=(6, 24, 10, 10)[c]).grid(
                row=0, column=c, sticky="ew")
        for i, detail in enumerate(cover.details, start=1):
            result = normalize_ok_ng(detail.result)
            ttk.Label(self.list_frame, text=str(i), anchor="center").grid(row=i, column=0)
            ttk.Label(self.list_frame, text=detail.name).grid(row=i, column=1, sticky="w")
            tk.Label(self.list_frame, text=result, font=LIST_RESULT_FONT,
                     fg=COLOR_NG if result == RESULT_NG else COLOR_NORMAL).grid(row=i, column=2)
            cell = tk.Label(self.list_frame)
            if detail.inspector:
                cell.configure(image=self._photo(
                    stamp.make_data_stamp(detail.inspector_dept, detail.stamped_on, detail.inspector), LIST_STAMP_PX))
            cell.grid(row=i, column=3, pady=2)

        self._sync_detail_tabs()
        title = APP_TITLE
        if cover.product or cover.lot:
            title += f" - {cover.product} / {cover.lot}"     # 提案4
        self.root.title(title)

    def _sync_detail_tabs(self) -> None:
        """明細タブを、入力の明細に合わせる（検査名・項目の数・基準の文が変わったら作り直す）。"""
        shapes = [(d.name, len(d.values), d.standard) for d in self.cover.details]
        if shapes != [f.shape for f in self.detail_frames]:
            for frame in self.detail_frames:
                self.notebook.forget(frame)
                frame.destroy()
            self.detail_frames = []
            for i, shape in enumerate(shapes):
                frame = DetailFrame(self.notebook, self, i)
                frame.shape = shape
                self.notebook.add(frame, text=excel_out.detail_sheet_name(shape[0]))
                self.detail_frames.append(frame)
        else:
            for frame in self.detail_frames:
                frame.load()

    @staticmethod
    def focus_clicked(event: tk.Event) -> None:
        """クリックした場所にフォーカスを移す。何もない所・ラベルをクリックしても入力欄を離れたことになる。"""
        widget = event.widget
        if isinstance(widget, tk.Misc):
            try:
                widget.focus_set()
            except tk.TclError:
                pass

    def show_notice(self, notice: inspection.Notice, title: str) -> None:
        if notice.kind == inspection.INFO:
            self.dialogs.info(title, notice.text)
        elif notice.kind == inspection.WARNING:
            self.dialogs.warning(title, notice.text)

    # -----------------------------------------------------------
    # 表紙の入力の確定
    # -----------------------------------------------------------
    def commit_product(self, retry: bool = False) -> None:
        """品名の確定。変わっていれば明細を作り直す。

        retry：品名が同じでも、明細が無ければ作り直す（マスタを後から登録したとき）。
        """
        product = to_text(self.product_var.get())
        if product == self.cover.product and not (retry and product and not self.cover.details):
            return
        notice = inspection.change_product(self.conn, self.cover, product)
        self.refresh()
        if notice.candidates:
            # 似た品名があれば一覧を出し、選ばれた品名で確定し直す（キャンセルなら入れた品名のまま）
            chosen = self.dialogs.choose_candidate(product, list(notice.candidates))
            if chosen:
                self.product_var.set(chosen)
                self.commit_product()
            return
        title = "明細の作り直し" if notice.kind == inspection.INFO else "品名確認"
        self.show_notice(notice, title)

    def commit_lot(self) -> None:
        lot = to_text(self.lot_var.get())
        if lot != self.cover.lot:
            inspection.change_lot(self.cover, lot)
            self.refresh()

    def commit_state(self) -> None:
        self.cover.state = to_text(self.state_var.get())

    def commit_date(self) -> bool:
        """日付の確定。読めなければメッセージを出して False。"""
        try:
            day = inspection.parse_date(self.date_var.get())
        except ValueError as e:
            self.cover.day = None
            self.dialogs.warning("日付", str(e))
            return False
        self.cover.day = day
        self.date_var.set(inspection.format_date(day))
        self.refresh()
        return True

    def set_today(self) -> None:
        self.date_var.set(inspection.format_date(self.today()))
        self.commit_date()

    def commit_all(self) -> bool:
        """入力中の欄をすべて確定する（保存・閉じる前）。日付が読めなければ False。"""
        self.commit_product()
        self.commit_lot()
        self.commit_state()
        ok = self.commit_date()
        for frame in self.detail_frames:
            frame.commit_all()
        return ok

    # -----------------------------------------------------------
    # 押印
    # -----------------------------------------------------------
    def choose_person(self, title: str) -> str | None:
        """押す人を選ぶ（電子印鑑は DB から読み直す。細部 k）。"""
        names = [to_text(r["氏名"]) for r in db.list_stamps(self.conn)]
        if not names:
            self.dialogs.warning(title, MSG_NO_STAMPS)
            return None
        return self.dialogs.choose_person(title, names)

    def _round_stamp(self, title: str, check: Callable[[CoverInput], str],
                     apply: Callable[[CoverInput, str], str]) -> None:
        self.commit_all()
        reason = check(self.cover)
        if reason:
            self.dialogs.warning(title, reason)
            return
        person = self.choose_person(title)
        if person:
            apply(self.cover, person)
            self.refresh()

    def on_approver_stamp(self) -> None:
        self._round_stamp("承認者押印", stamp.check_approver_stamp, inspection.apply_approver_stamp)

    def on_charge_stamp(self) -> None:
        self._round_stamp("担当者押印", stamp.check_charge_stamp, inspection.apply_charge_stamp)

    # -----------------------------------------------------------
    # 削除
    # -----------------------------------------------------------
    def on_clear_all(self) -> None:
        if self.dialogs.ask_yes_no("一括削除", inspection.CONFIRM_CLEAR_ALL):
            inspection.clear_all(self.cover)
            self.date_var.set("")
            self.refresh()
            self.notebook.select(self.cover_tab)
            self.product_entry.focus_set()

    # -----------------------------------------------------------
    # 保存（ボタン・Ctrl+S）
    # -----------------------------------------------------------
    def on_save_key(self, event: tk.Event | None = None) -> str:
        """Ctrl+S（どのタブからでも）。保存ボタンと同じ流れ。管理画面を開いている間は何もしない。"""
        if not self.admin_open:
            self.save()
        return "break"

    # -----------------------------------------------------------
    # 管理画面
    # -----------------------------------------------------------
    def master_snapshot(self) -> list[dict]:
        """今の品名のマスタの行（管理画面の前後で比べる）。"""
        return db.get_master_for_product(self.conn, self.cover.product) if self.cover.product else []

    def on_admin(self) -> None:
        """管理画面を開く。閉じるまで表紙は操作できない（段階5 Q1）。"""
        self.commit_all()
        before = self.master_snapshot()
        window = AdminWindow(self.root, self.conn)
        self.admin_open = True
        try:
            window.grab_set()
            self.root.wait_window(window)
        finally:
            self.admin_open = False
        self.after_admin(before)

    def after_admin(self, before: list[dict]) -> None:
        """今の品名のマスタが変わっていれば知らせる（提案5）。明細はそのまま（VBA版と同じ）。

        品名が入っているのに明細が無ければ（マスタを後から登録したとき）、その品名で明細を作る。
        """
        if self.cover.product and not self.cover.details:
            self.commit_product(retry=True)
        elif self.cover.details and self.master_snapshot() != before:
            self.dialogs.info("管理", MSG_MASTER_CHANGED)

    def save(self) -> None:
        """保存の流れ：形式 → 不足の確認 → ファイル名の確認 → 保存先 → 準備 → 上書きの確認 → 保存 → 結果。"""
        title = "保存"
        if not self.commit_all():
            return
        cover, dialogs = self.cover, self.dialogs
        if not cover.details:
            dialogs.warning(title, MSG_NO_DETAILS)
            return

        want_excel = want_pdf = True            # NG は両方
        if not cover.is_ng:
            types = dialogs.choose_save_types()
            if types is None:
                return
            want_excel, want_pdf = types
        missing = save.check_ready_to_save(cover)
        if missing and not dialogs.ask_yes_no(title, "\n".join(missing) + "\n\nこのまま保存しますか？"):
            return
        errors = save.check_file_name_parts(cover)
        if errors:
            dialogs.warning(title, "保存できません。\n" + "\n".join(errors))
            return
        folder = dialogs.ask_directory(save.last_folder(self.conn))
        if not folder:
            return

        self.root.configure(cursor="watch")
        self.root.update_idletasks()
        try:
            plan = save.plan_save(self.conn, cover, Path(folder), want_excel, want_pdf)
        except (save.SaveError, db.DbError) as e:
            self.root.configure(cursor="")
            dialogs.warning(title, str(e))
            return
        self.root.configure(cursor="")

        if plan.existing_files and not dialogs.ask_yes_no(
                title, "同じ名前のファイルが既にあります。上書きしますか？\n" + "\n".join(map(str, plan.existing_files))):
            return
        if plan.db_overwrite:
            ng = f"NG {plan.ng_count}回目" if plan.ng_count else "判定 OK"
            if not dialogs.ask_yes_no(title, f"同じ品名・ロット（{ng}）は DB に登録済みです。上書きしますか？\n"
                                             "（「いいえ」なら Excel・PDF も保存しません）"):
                return

        self.root.configure(cursor="watch")
        self.root.update_idletasks()
        try:
            result = save.execute_save(self.conn, plan, cover, self.db_path, self.template_path, self.converter,
                                       copy_text=self.copy_to_clipboard)
        except save.SaveError as e:
            dialogs.warning(title, str(e))
            return
        finally:
            self.root.configure(cursor="")

        if result.saved:
            self.saved = inspection.snapshot(cover)
        message = save.build_result_message(result)
        mail_problem = result.mail is not None and (
            not result.mail.opened or result.mail.folder_error or result.mail.copy_error)
        if result.failed or result.db_error or result.history_errors or result.db_skipped or mail_problem:
            dialogs.warning(title, message)
        else:
            dialogs.info(title, message)

    def copy_to_clipboard(self, text: str) -> None:
        """NG メールの本文をクリップボードにコピーする（段階6 提案2）。"""
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
            self.root.update()
        except tk.TclError as e:
            raise RuntimeError(str(e)) from e

    # -----------------------------------------------------------
    # 閉じる
    # -----------------------------------------------------------
    def on_close(self) -> None:
        """保存していない入力があれば、閉じてよいか確認する（段階4 Q4）。"""
        self.commit_product()
        self.commit_lot()
        self.commit_state()
        for frame in self.detail_frames:
            frame.commit_all()
        # 日付も確定する（読めない日付はメッセージを出さず、「入力あり」として扱う）
        bad_date = False
        try:
            self.cover.day = inspection.parse_date(self.date_var.get())
        except ValueError:
            bad_date = True
        unsaved = bad_date or inspection.has_unsaved_input(self.cover, self.saved)
        if unsaved and not self.dialogs.ask_yes_no(APP_TITLE, MSG_CLOSE_UNSAVED):
            return
        self.root.destroy()


def set_icon(root: tk.Tk, icon_path: Path = ICON_PATH) -> None:
    """どの画面にも同じアイコンを出す。ファイルが無い・読めないときは標準のアイコンのまま。"""
    try:
        root.iconbitmap(default=str(icon_path))
    except tk.TclError:
        pass


def run(db_path: Path = db.DEFAULT_DB_PATH) -> None:
    """アプリを起動する。DB を開けなければメッセージを出して終わる。"""
    root = tk.Tk()
    set_icon(root)
    try:
        conn = db.connect(db_path)
        db.init_db(conn)
    except (sqlite3.Error, db.DbError) as e:
        root.withdraw()
        messagebox.showerror(APP_TITLE, f"DB を開けませんでした。\n{db_path}\n{e}")
        root.destroy()
        return
    try:
        App(root, conn, db_path)
        root.mainloop()
    finally:
        conn.close()
