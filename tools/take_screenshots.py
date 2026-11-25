"""README のスクリーンショットを撮る（架空のデータ・一時フォルダの DB を使う。本番の DB は使わない）。

使い方（qa-test-tool-python フォルダで実行）：
    .venv\\Scripts\\python tools\\take_screenshots.py [出力フォルダ]
        cover.png・detail.png・admin.png・pdf.png を撮る（既定の出力先は docs/images）
    .venv\\Scripts\\python tools\\take_screenshots.py --ng
        NG の検査表を保存して、Gmail の作成画面を開く（ng_mail.png は自分で撮る。自分のアドレスは塗りつぶす）
        保存先は C:\\Users\\Public\\Documents\\QA試験_撮影用（本文に出るパスにユーザー名を出さないため）
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import tkinter as tk
from datetime import date
from pathlib import Path

from PIL import ImageGrab

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import db, gui_cover, pdf_out  # noqa: E402
from app.gui_admin import AdminWindow  # noqa: E402

DEFAULT_OUT = ROOT / "docs" / "images"
NG_FOLDER = Path(r"C:\Users\Public\Documents\QA試験_撮影用")
TODAY = date(2026, 11, 20)
PRODUCT, LOT, STATE, DAY_TEXT = "AAA-111", "L-001", "量産", "2026/11/20"
INSPECTOR, APPROVER, CHARGE = "鈴木 一郎", "山田 太郎", "佐藤 花子"

# （検査名, 数, ルール, 基準値1, 基準値2, 単位, 基準の表示）
MASTER = (
    ("耐熱テスト", 3, "以上", "300", "", "℃", ""),
    ("寸法検査", 3, "範囲", "9.8", "10.2", "mm", ""),
    ("外観検査", 2, "一致", "A,B", "", "", "A～DのうちA，Bが合格"),
    ("重量検査", 2, "以下", "50", "", "g", ""),
)
STAMPS = ((INSPECTOR, "品質保証部"), (APPROVER, "品質保証部"), (CHARGE, "製造部"))
SETTINGS = {db.SETTING_MAIL_TO: "qa-team@example.com", db.SETTING_MAIL_CC: "",
            db.SETTING_MAIL_SUBJECT: "【NG】検査結果のお知らせ"}
VALUES_OK = ((["312", "305", "318"], ["OK"] * 3), (["10.0", "9.9", "10.1"], ["OK"] * 3),
             (["A", "B"], ["OK"] * 2), (["48", "47"], ["OK"] * 2))
VALUES_NG = ((["312", "285", "318"], ["OK", "NG", "OK"]), (["10.0", "9.9", "10.3"], ["OK", "OK", "NG"]),
             (["A", "B"], ["OK"] * 2), (["48", "47"], ["OK"] * 2))

DWMWA_EXTENDED_FRAME_BOUNDS = 9
WAIT_SEC = 0.8


class AutoDialogs:
    """ダイアログに決まった答えを返す（撮影用）。"""

    def __init__(self, folder: Path) -> None:
        self.folder = folder

    def info(self, title, text):
        print(f"[{title}] {text}")

    warning = error = info

    def ask_yes_no(self, title, text):
        return True

    def ask_directory(self, initial):
        return str(self.folder)

    def choose_person(self, title, names):
        return APPROVER if "承認" in title else CHARGE if "担当" in title else INSPECTOR

    def choose_save_types(self):
        return (True, True)

    def choose_candidate(self, product, candidates):
        return None


def prepare_db(db_path: Path) -> sqlite3.Connection:
    conn = db.connect(db_path)
    db.init_db(conn)
    for name, count, rule, std1, std2, unit, display in MASTER:
        db.add_master(conn, {"品名": PRODUCT, "検査名": name, "数": count, "検査のルール": rule,
                             "基準値1": std1, "基準値2": std2, "単位": unit, "基準の表示": display})
    for name, dept in STAMPS:
        db.add_stamp(conn, name, dept)
    db.save_settings(conn, SETTINGS)
    return conn


def fill(app: gui_cover.App, values) -> None:
    app.product_var.set(PRODUCT)
    app.commit_product()
    app.lot_var.set(LOT)
    app.commit_lot()
    app.state_var.set(STATE)
    app.commit_state()
    app.date_var.set(DAY_TEXT)
    app.commit_date()
    for frame, (vals, oks) in zip(app.detail_frames, values):
        for i, (v, ok) in enumerate(zip(vals, oks)):
            frame.value_vars[i].set(v)
            frame.ok_vars[i].set(ok)
            frame.commit(i)
        frame.on_inspector_stamp()


def window_rect(win: tk.Misc) -> tuple[int, int, int, int]:
    """タイトルバーを含むウィンドウの位置（影を除く）。"""
    hwnd = ctypes.windll.user32.GetParent(win.winfo_id())
    rect = ctypes.wintypes.RECT()
    ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_EXTENDED_FRAME_BOUNDS,
                                               ctypes.byref(rect), ctypes.sizeof(rect))
    return rect.left, rect.top, rect.right, rect.bottom


def capture(win: tk.Misc, path: Path) -> None:
    win.deiconify()
    win.lift()
    win.attributes("-topmost", True)
    win.update()
    time.sleep(WAIT_SEC)
    win.update()
    ImageGrab.grab(bbox=window_rect(win), all_screens=True).save(path)
    win.attributes("-topmost", False)
    print(f"撮りました：{path}")


def pdf_to_png(pdf: Path, png: Path, work: Path) -> None:
    """PDF の1ページ目を LibreOffice（Draw）で PNG にする。"""
    soffice = pdf_out.find_soffice()
    if soffice is None:
        print("LibreOffice が見つからないため、pdf.png は撮れませんでした。")
        return
    profile = work / "lo_profile"
    code, out = pdf_out.run_soffice(
        [str(soffice), f"-env:UserInstallation={profile.resolve().as_uri()}", "--headless", "--norestore",
         "--nologo", "--nodefault", "--convert-to", "png", "--outdir", str(work), str(pdf)], timeout=120)
    made = work / (pdf.stem + ".png")
    if code != 0 or not made.is_file():
        print(f"pdf.png を作れませんでした。\n{out}")
        return
    shutil.copyfile(made, png)
    print(f"撮りました：{png}")


def shoot_ok(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "save").mkdir()
        conn = prepare_db(work / "screenshot.db")
        root = tk.Tk()
        gui_cover.set_icon(root)
        try:
            app = gui_cover.App(root, conn, work / "screenshot.db", dialogs=AutoDialogs(work / "save"),
                                today=lambda: TODAY)
            fill(app, VALUES_OK)
            app.on_approver_stamp()
            app.on_charge_stamp()
            capture(root, out / "cover.png")

            app.notebook.select(app.detail_frames[0])
            capture(root, out / "detail.png")
            app.notebook.select(app.cover_tab)

            admin = AdminWindow(root, conn)
            capture(admin, out / "admin.png")
            admin.destroy()

            app.save()
            pdfs = list((work / "save" / "PDF").glob("*.pdf"))
            if pdfs:
                pdf_to_png(pdfs[0], out / "pdf.png", work)
            else:
                print("PDF が保存されなかったため、pdf.png は撮れませんでした。")
        finally:
            root.destroy()
            conn.close()


def open_ng_mail() -> None:
    NG_FOLDER.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        conn = prepare_db(work / "screenshot.db")
        root = tk.Tk()
        gui_cover.set_icon(root)
        try:
            app = gui_cover.App(root, conn, work / "screenshot.db", dialogs=AutoDialogs(NG_FOLDER),
                                today=lambda: TODAY)
            fill(app, VALUES_NG)
            app.on_charge_stamp()
            app.save()
        finally:
            root.destroy()
            conn.close()
    print(f"Gmail の作成画面を開きました。撮り終わったら {NG_FOLDER} は消してかまいません。")


if __name__ == "__main__":
    ctypes.windll.shcore.SetProcessDpiAwareness(1)     # 表示倍率に合わせて、ウィンドウの位置を正しく取る
    if "--ng" in sys.argv[1:]:
        open_ng_mail()
    else:
        args = [a for a in sys.argv[1:] if not a.startswith("--")]
        shoot_ok(Path(args[0]) if args else DEFAULT_OUT)
