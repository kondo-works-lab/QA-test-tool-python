"""stamp.py のテスト。VBA版 modTest（SurnameOf）と同じケースを含む。"""

from datetime import date

import pytest

from app import stamp
from app.save import DetailInput
from app.stamp import (
    check_approver_stamp, check_charge_stamp, check_inspector_stamp, data_font_size,
    make_data_stamp, make_round_stamp, round_font_size, surname_of,
)
from tests.conftest import make_cover

N = stamp.STAMP_SIZE_PT * stamp.RENDER_PX_PER_PT
RED = stamp.STAMP_COLOR


def _pixels(img, box):
    region = img.crop(box) if box else img
    raw = region.tobytes()                      # RGBA が4バイトずつ並ぶ
    return [tuple(raw[i:i + 4]) for i in range(0, len(raw), 4)]


def red_pixels(img, box=None):
    return sum(1 for px in _pixels(img, box) if px[3] > 0 and px[:3] == RED[:3])


def visible_pixels(img, box=None):
    return sum(1 for px in _pixels(img, box) if px[3] > 0)


class TestSurname:
    def test_VBAと同じ(self):
        assert surname_of("山田　太郎") == "山田"
        assert surname_of("田中") == "田中"

    def test_半角空白と前後の空白(self):
        assert surname_of(" 佐藤 一郎 ") == "佐藤"
        assert surname_of("") == ""
        assert surname_of(None) == ""


class TestFontSize:
    @pytest.mark.parametrize("surname, expected", [
        ("田", 16), ("田中", 16), ("長谷川", 14.0), ("勅使河原", 10.5), ("あ" * 10, 6), ("あ" * 30, 6),
    ])
    def test_丸印_VBAの式(self, surname, expected):
        assert round_font_size(surname) == expected

    def test_データ印_VBAの式(self):
        assert data_font_size("品質保証課", 56 * 0.7, 8) == 7.0          # 39.2 ÷ 5.25 = 7.46 → 0.5刻みで切り捨て
        assert data_font_size("2026.09.01", 56 * 0.92, 8) == 8
        assert data_font_size("田中", 56 * 0.7, 10) == 10
        assert data_font_size("あ" * 30, 56 * 0.7, 10) == stamp.DATA_FONT_FLOOR_PT

    def test_収まるまで小さくする_Q3(self):
        long_name = "あ" * 15
        size = stamp.fit_font_size(long_name, round_font_size(long_name), 56 * stamp.ROUND_TEXT_WIDTH_RATIO)
        assert size < stamp.ROUND_FONT_FLOOR_PT
        assert stamp._font(size).getlength(long_name) <= stamp._px(56 * stamp.ROUND_TEXT_WIDTH_RATIO)


class TestImage:
    def test_丸印の画像(self):
        img = make_round_stamp("田中 一郎")
        assert img.size == (N, N) and img.mode == "RGBA"
        assert img.getpixel((0, 0))[3] == 0                       # 角は透明
        assert red_pixels(img) > 0
        assert visible_pixels(img, (N // 3, N // 3, N * 2 // 3, N * 2 // 3)) > 0   # 真ん中に文字

    def test_長い苗字も円の中に収まる_Q3(self):
        img = make_round_stamp("あ" * 15)
        ring = stamp._px(stamp.ROUND_LINE_PT)
        text_left = int(N * (1 - stamp.ROUND_TEXT_WIDTH_RATIO) / 2)
        # 中心の高さで、円の線のすぐ内側（文字に使う幅の外）には何も描かれていない＝文字がはみ出していない
        top, bottom = N // 2 - 10, N // 2 + 10
        for box in ((ring + 2, top, text_left - 2, bottom), (N - text_left + 2, top, N - ring - 2, bottom)):
            assert visible_pixels(img, box) == 0
        assert visible_pixels(img, (text_left, top, N - text_left, bottom)) > 0

    def test_データ印の画像_3段と線(self):
        img = make_data_stamp("品質保証課", date(2026, 9, 1), "田中")
        assert img.size == (N, N)
        assert img.getpixel((0, 0))[3] == 0
        assert img.getpixel((N // 2, N // 3))[3] > 0              # 1本目の線
        assert img.getpixel((N // 2, N * 2 // 3))[3] > 0          # 2本目の線
        for top, bottom in ((N * 0.1, N * 0.3), (N * 0.38, N * 0.62), (N * 0.7, N * 0.9)):
            assert visible_pixels(img, (int(N * 0.2), int(top), int(N * 0.8), int(bottom))) > 0

    def test_部署が空でも作れる(self):
        img = make_data_stamp("", date(2026, 9, 1), "田中")
        assert visible_pixels(img, (int(N * 0.25), int(N * 0.1), int(N * 0.75), int(N * 0.28))) == 0

    def test_氏名が空なら作らない(self):
        with pytest.raises(stamp.StampError):
            make_round_stamp(" ")
        with pytest.raises(stamp.StampError):
            make_data_stamp("課", date(2026, 9, 1), "")

    def test_PNGで同じ内容は作り直さない(self):
        a = stamp.round_stamp_png("田中")
        assert a[:8] == b"\x89PNG\r\n\x1a\n"
        assert stamp.round_stamp_png("田中") is a

    def test_書体が無ければメッセージ_Q2(self, monkeypatch, tmp_path):
        monkeypatch.setattr(stamp, "FONT_DIR", tmp_path)
        stamp.font_path.cache_clear()
        try:
            with pytest.raises(stamp.StampError, match="書体"):
                stamp.font_path()
        finally:
            stamp.font_path.cache_clear()

    def test_メイリオが無ければ游ゴシック_Q2(self, monkeypatch, tmp_path):
        (tmp_path / "YuGothB.ttc").write_bytes(b"x")
        monkeypatch.setattr(stamp, "FONT_DIR", tmp_path)
        stamp.font_path.cache_clear()
        try:
            assert stamp.font_path().name == "YuGothB.ttc"
        finally:
            stamp.font_path.cache_clear()


class TestRules:
    MASTER = {"検査のルール": "以上", "基準値1": "300", "基準値2": None}

    def detail(self, values, ok_values):
        return DetailInput("耐熱テスト", values, ok_values)

    def test_検査者印_押せる_結果はOK欄から(self):
        assert check_inspector_stamp(self.detail(["310", "290"], ["OK", "NG"]), self.MASTER).result == "NG"
        r = check_inspector_stamp(self.detail(["310"], ["ok"]), self.MASTER)
        assert r.ok and r.result == "OK"

    def test_検査者印_OK欄が先(self):
        r = check_inspector_stamp(self.detail(["abc"], [""]), self.MASTER)
        assert not r.ok and r.errors == ["・OK欄が空欄です：No.1"]

    def test_検査者印_基準と食い違えば押さない(self):
        r = check_inspector_stamp(self.detail(["290"], ["OK"]), self.MASTER)
        assert not r.ok and r.result == "" and "OK欄が基準と合いません" in r.errors[0]

    def test_検査者印_マスタが無い(self):
        r = check_inspector_stamp(self.detail(["1"], ["OK"]), None, "AAA-111")
        assert r.errors == ["・マスタに「AAA-111」の「耐熱テスト」がありません。"]

    def test_承認者印(self):
        assert check_approver_stamp(make_cover()) == ""
        assert check_approver_stamp(make_cover(result_a="NG")) == stamp.MSG_APPROVER_NG
        cover = make_cover()
        cover.details[0].result = ""
        assert check_approver_stamp(cover) == stamp.MSG_APPROVER_NOT_JUDGED
        assert check_approver_stamp(make_cover(details=[])) == stamp.MSG_APPROVER_NOT_JUDGED

    def test_担当者印はNGでも押せる(self):
        assert check_charge_stamp(make_cover(result_a="NG")) == ""
        cover = make_cover()
        cover.details[1].result = ""
        assert check_charge_stamp(cover) == stamp.MSG_CHARGE_NOT_JUDGED
