"""QA試験 Python版の起動。

使い方：.venv\\Scripts\\python qa_test.py
DB（QA試験DB.db）はこのファイルと同じフォルダに置く（無ければ起動時に作る）。
"""

import ctypes

from app.gui_cover import run

DPI_AWARENESS_SYSTEM = 1    # Windows の表示倍率に合わせて描く（文字がぼやけないように）
APP_USER_MODEL_ID = "QATestTool.Python"    # タスクバーで Python と別のアプリとして扱い、アプリのアイコンを出す


def enable_dpi_awareness() -> None:
    """表示倍率に合わせて描くよう Windows に伝える。できない Windows ではそのまま。"""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(DPI_AWARENESS_SYSTEM)
    except (AttributeError, OSError):
        pass


def set_app_id() -> None:
    """タスクバーにアプリのアイコンを出すよう Windows に伝える。できない Windows ではそのまま。"""
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
    except (AttributeError, OSError):
        pass


if __name__ == "__main__":
    enable_dpi_awareness()
    set_app_id()
    run()
