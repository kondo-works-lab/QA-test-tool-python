"""テストで使う共通のデータ。"""

from datetime import date

import pytest

from app import db
from app.save import CoverInput, DetailInput


def make_cover(result_a="OK", result_b="OK", **kwargs):
    """2検査（耐熱テスト・抜き取りテスト）の表紙。"""
    cover = CoverInput(
        product="AAA-111", lot="S-LP999999", state="量産", day=date(2026, 9, 1),
        details=[
            DetailInput("耐熱テスト", ["310", "320"], ["OK", "OK" if result_a == "OK" else "NG"],
                        "300℃以上で合格", result_a, "田中", "品質保証課", date(2026, 9, 1)),
            DetailInput("抜き取りテスト", ["C"], [result_b], "C,Fが合格", result_b, "佐藤", "品質保証課",
                        date(2026, 9, 1)),
        ],
        approver="田中" if result_a == result_b == "OK" else "", charge="佐藤",
    )
    for key, value in kwargs.items():
        setattr(cover, key, value)
    return cover


@pytest.fixture(autouse=True)
def opened(monkeypatch):
    """テスト中はブラウザ・エクスプローラーを開かず、PC のクリップボードにも書かない（CLAUDE.md）。

    開こうとした内容・コピーしようとした本文を記録する。
    """
    from app import gui_cover, mail

    record = {"urls": [], "files": [], "clipboard": []}
    monkeypatch.setattr(mail.webbrowser, "open", lambda url, *a, **k: record["urls"].append(url) or True)
    monkeypatch.setattr(mail, "select_in_explorer", lambda path: record["files"].append(path))
    monkeypatch.setattr(gui_cover.App, "copy_to_clipboard", lambda self, text: record["clipboard"].append(text))
    return record


@pytest.fixture
def cover():
    return make_cover()


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "test.db", timeout=0.1)
    db.init_db(c)
    yield c
    c.close()
