"""PDF 変換（LibreOffice の soffice --headless --convert-to pdf）。

開いている LibreOffice（Base など）とぶつからないよう、変換のたびに一時フォルダを
LibreOffice の設定フォルダにして起動する（-env:UserInstallation）。
時間の上限を過ぎたら、LibreOffice のプロセスを子プロセスごと終わらせる。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path

# ---------------------------------------------------------------
# 定数
# ---------------------------------------------------------------
SOFFICE_CANDIDATES = (
    Path(r"C:\Program Files\LibreOffice\program\soffice.exe"),
    Path(r"C:\Program Files (x86)\LibreOffice\program\soffice.exe"),
)
SOFFICE_COMMAND = "soffice"
CONVERT_TIMEOUT_SEC = 120
MSG_NO_LIBREOFFICE = "LibreOffice を起動できません。インストールを確認してください"

# runner(args, timeout) -> (終了コード, 出力)。時間切れなら subprocess.TimeoutExpired
Runner = Callable[[Sequence[str], float], tuple[int, str]]


class PdfError(Exception):
    """PDF に変換できなかった。"""


def find_soffice() -> Path | None:
    """soffice.exe を探す（決まった場所 → PATH）。無ければ None。"""
    for candidate in SOFFICE_CANDIDATES:
        if candidate.is_file():
            return candidate
    found = shutil.which(SOFFICE_COMMAND)
    return Path(found) if found else None


def _kill_tree(pid: int) -> None:
    """プロセスを子プロセスごと終わらせる（soffice.exe は soffice.bin を起動するため）。"""
    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)


def run_soffice(args: Sequence[str], timeout: float) -> tuple[int, str]:
    """soffice を起動して終わるまで待つ。時間切れならプロセスを終わらせて TimeoutExpired。"""
    proc = subprocess.Popen(
        list(args), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        out, _ = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_tree(proc.pid)
        proc.communicate()
        raise
    return proc.returncode, (out or b"").decode("utf-8", errors="replace")


def build_command(soffice: Path, xlsx: Path, outdir: Path, profile_dir: Path) -> list[str]:
    """変換のコマンド。"""
    return [
        str(soffice),
        f"-env:UserInstallation={profile_dir.resolve().as_uri()}",
        "--headless", "--norestore", "--nologo", "--nodefault",
        "--convert-to", "pdf",
        "--outdir", str(outdir),
        str(xlsx),
    ]


def convert_to_pdf(
    xlsx_path: Path,
    pdf_path: Path,
    soffice: Path | None = None,
    runner: Runner = run_soffice,
    timeout: float = CONVERT_TIMEOUT_SEC,
) -> None:
    """Excel を PDF に変換して pdf_path に保存する。失敗したら PdfError。

    一時フォルダに変換してから置き換えるので、途中で失敗しても前のファイルは壊れない。
    """
    xlsx_path = Path(xlsx_path)
    pdf_path = Path(pdf_path)
    soffice = soffice or find_soffice()
    if soffice is None:
        raise PdfError(MSG_NO_LIBREOFFICE)

    with tempfile.TemporaryDirectory(prefix="qa_pdf_") as work:
        work_dir = Path(work)
        outdir = work_dir / "out"
        outdir.mkdir()
        args = build_command(soffice, xlsx_path, outdir, work_dir / "profile")
        try:
            code, output = runner(args, timeout)
        except subprocess.TimeoutExpired as e:
            raise PdfError(f"PDF への変換が {int(timeout)} 秒で終わらなかったため、止めました") from e
        except OSError as e:
            raise PdfError(f"{MSG_NO_LIBREOFFICE}\n{e}") from e

        produced = outdir / (xlsx_path.stem + ".pdf")
        if code != 0 or not produced.is_file():
            raise PdfError(f"PDF に変換できませんでした（終了コード {code}）\n{output.strip()}")

        tmp = pdf_path.with_name(f"~保存中_{pdf_path.name}")
        try:
            shutil.copyfile(produced, tmp)
            os.replace(tmp, pdf_path)
        except PermissionError as e:
            raise PdfError(f"PDF を保存できません。同じ名前のファイルが開かれていないか確認してください。\n{pdf_path}") from e
        except OSError as e:
            raise PdfError(f"PDF を保存できません。\n{pdf_path}\n{e}") from e
        finally:
            if tmp.exists():
                tmp.unlink()
