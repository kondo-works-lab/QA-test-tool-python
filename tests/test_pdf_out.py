"""pdf_out.py のテスト。LibreOffice の起動は差し替える（実際の変換は1件だけ。無ければスキップ）。"""

import subprocess
from pathlib import Path

import pytest

from app import excel_out, pdf_out
from tests.conftest import make_cover

FAKE_SOFFICE = Path(r"C:\LibreOffice\soffice.exe")


def fake_runner(code=0, write=True, output=""):
    """変換したふりをする runner。呼ばれたコマンドを calls に残す。"""
    calls = []

    def run(args, timeout):
        calls.append((list(args), timeout))
        if write:
            outdir = Path(args[args.index("--outdir") + 1])
            (outdir / (Path(args[-1]).stem + ".pdf")).write_bytes(b"%PDF-1.4 test")
        return code, output

    run.calls = calls
    return run


def test_コマンド(tmp_path):
    args = pdf_out.build_command(FAKE_SOFFICE, tmp_path / "a.xlsx", tmp_path / "out", tmp_path / "profile")
    assert args[0] == str(FAKE_SOFFICE)
    assert args[1].startswith("-env:UserInstallation=file:///")
    assert "--headless" in args
    assert args[args.index("--convert-to") + 1] == "pdf"
    assert args[args.index("--outdir") + 1] == str(tmp_path / "out")
    assert args[-1] == str(tmp_path / "a.xlsx")


def test_変換して指定の名前に置く(tmp_path):
    xlsx = tmp_path / "in.xlsx"
    xlsx.write_bytes(b"x")
    pdf = tmp_path / "【NG】AAA_L_20260901.pdf"
    runner = fake_runner()
    pdf_out.convert_to_pdf(xlsx, pdf, soffice=FAKE_SOFFICE, runner=runner)
    assert pdf.read_bytes() == b"%PDF-1.4 test"
    assert runner.calls[0][1] == pdf_out.CONVERT_TIMEOUT_SEC
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted([xlsx.name, pdf.name])


def test_LibreOfficeが無い(tmp_path, monkeypatch):
    monkeypatch.setattr(pdf_out, "find_soffice", lambda: None)
    with pytest.raises(pdf_out.PdfError, match=pdf_out.MSG_NO_LIBREOFFICE):
        pdf_out.convert_to_pdf(tmp_path / "a.xlsx", tmp_path / "a.pdf")


def test_起動できない(tmp_path):
    def run(args, timeout):
        raise FileNotFoundError("無い")

    with pytest.raises(pdf_out.PdfError, match=pdf_out.MSG_NO_LIBREOFFICE):
        pdf_out.convert_to_pdf(tmp_path / "a.xlsx", tmp_path / "a.pdf", soffice=FAKE_SOFFICE, runner=run)


def test_時間切れ(tmp_path):
    def run(args, timeout):
        raise subprocess.TimeoutExpired(args, timeout)

    with pytest.raises(pdf_out.PdfError, match="5 秒で終わらなかった"):
        pdf_out.convert_to_pdf(tmp_path / "a.xlsx", tmp_path / "a.pdf", soffice=FAKE_SOFFICE, runner=run, timeout=5)


@pytest.mark.parametrize("code, write", [(1, True), (0, False)])
def test_変換に失敗(tmp_path, code, write):
    with pytest.raises(pdf_out.PdfError, match="PDF に変換できませんでした"):
        pdf_out.convert_to_pdf(tmp_path / "a.xlsx", tmp_path / "a.pdf", soffice=FAKE_SOFFICE,
                               runner=fake_runner(code, write, "Error: source file could not be loaded"))
    assert not (tmp_path / "a.pdf").exists()


def test_時間切れのときプロセスを子プロセスごと終わらせる(monkeypatch):
    killed = []

    class FakeProc:
        pid = 1234
        returncode = None

        def __init__(self, *a, **k):
            self.n = 0

        def communicate(self, timeout=None):
            self.n += 1
            if self.n == 1:
                raise subprocess.TimeoutExpired("soffice", timeout)
            return b"", None

    monkeypatch.setattr(pdf_out.subprocess, "Popen", FakeProc)
    monkeypatch.setattr(pdf_out, "_kill_tree", killed.append)
    with pytest.raises(subprocess.TimeoutExpired):
        pdf_out.run_soffice(["soffice"], 1)
    assert killed == [1234]


@pytest.mark.skipif(pdf_out.find_soffice() is None, reason="LibreOffice が入っていない")
def test_実際のLibreOfficeで変換する(tmp_path):
    xlsx = tmp_path / "in.xlsx"
    excel_out.save_excel(make_cover(), xlsx, for_pdf=True)
    pdf = tmp_path / "out.pdf"
    pdf_out.convert_to_pdf(xlsx, pdf)
    assert pdf.read_bytes()[:4] == b"%PDF"
