"""excel_out.py のテスト。テンプレートは templates/ のものを使い、出力は一時フォルダに書く。"""

from datetime import date

import pytest
from openpyxl import load_workbook

from app import excel_out
from app.excel_out import check_sheet_names, detail_sheet_name, sheet_name_error
from app.save import DetailInput
from tests.conftest import make_cover


class TestSheetName:
    def test_シート名(self):
        assert detail_sheet_name(" 耐熱テスト ") == "明細_耐熱テスト"

    def test_使える名前(self):
        assert sheet_name_error("耐熱テスト") == ""
        assert sheet_name_error("あ" * 28) == ""           # 明細_ を付けて31文字

    @pytest.mark.parametrize("name, reason", [
        ("", "検査名が空です"),
        ("あ" * 29, "検査名が 28 文字を超えています"),
        ("A/B", "検査名に使えない文字（\\ / : * ? [ ]）があります"),
        ("A[1]", "検査名に使えない文字（\\ / : * ? [ ]）があります"),
        ("A?", "検査名に使えない文字（\\ / : * ? [ ]）があります"),
        ("'A", "検査名の先頭・末尾に ' は使えません"),
        ("A'", "検査名の先頭・末尾に ' は使えません"),
    ])
    def test_使えない名前(self, name, reason):
        assert sheet_name_error(name) == reason

    def test_途中のアポストロフィは使える(self):
        assert sheet_name_error("A'B") == ""

    def test_大文字小文字だけ違う名前は重複(self):
        assert check_sheet_names(["abc", "ABC", "x/y"]) == [
            "・「abc」と「ABC」は Excel で同じシート名になります",
            "・「x/y」：検査名に使えない文字（\\ / : * ? [ ]）があります",
        ]
        assert check_sheet_names(["耐熱", "溶融"]) == []


class TestWorkbook:
    def test_表紙と明細(self, tmp_path):
        path = tmp_path / "out.xlsx"
        excel_out.save_excel(make_cover(result_a="NG"), path)
        wb = load_workbook(path)
        assert wb.sheetnames == ["表紙", "明細_耐熱テスト", "明細_抜き取りテスト"]

        cs = wb["表紙"]
        assert (cs["C4"].value, cs["C5"].value, cs["C6"].value) == ("AAA-111", "S-LP999999", "量産")
        assert cs["C7"].value.date() == date(2026, 9, 1)
        assert cs["F4"].value == "NG"
        assert cs["F4"].font.color.rgb.endswith("C00000")
        assert [(cs.cell(r, 2).value, cs.cell(r, 3).value, cs.cell(r, 4).value) for r in (10, 11)] == [
            (1, "耐熱テスト", "NG"), (2, "抜き取りテスト", "OK")]
        assert cs.row_dimensions[10].height == excel_out.STAMP_ROW_HEIGHT
        assert (cs["C10"].alignment.horizontal, cs["C10"].alignment.indent) == ("left", 1)   # 検査名の余白
        assert cs["C4"].alignment.indent == 1                                               # 品名の余白（テンプレート）

        ws = wb["明細_耐熱テスト"]
        assert ws["B2"].value == "１．耐熱テスト"
        assert (ws["C3"].value, ws["C4"].value) == ("AAA-111", "S-LP999999")
        assert ws["B7"].value == "300℃以上で合格"
        assert "B7:B8" in [str(m) for m in ws.merged_cells.ranges]
        assert [(ws.cell(r, 3).value, ws.cell(r, 4).value, ws.cell(r, 5).value) for r in (7, 8)] == [
            (1, "310", "OK"), (2, "320", "NG")]
        assert ws["H7"].value == "NG"
        assert wb["明細_抜き取りテスト"]["B2"].value == "２．抜き取りテスト"

    def test_OK欄はそろえて書く(self, tmp_path):
        cover = make_cover()
        cover.details[0].ok_values = ["ｏｋ", "ok"]
        path = tmp_path / "out.xlsx"
        excel_out.save_excel(cover, path)
        ws = load_workbook(path)["明細_耐熱テスト"]
        assert (ws["E7"].value, ws["E8"].value) == ("OK", "OK")

    def test_印刷設定はPDF用だけ(self, tmp_path):
        excel_out.save_excel(make_cover(), tmp_path / "x.xlsx")
        excel_out.save_excel(make_cover(), tmp_path / "p.xlsx", for_pdf=True)
        normal = load_workbook(tmp_path / "x.xlsx")["表紙"]
        pdf = load_workbook(tmp_path / "p.xlsx")["表紙"]
        assert normal.page_setup.orientation != "landscape"
        assert pdf.page_setup.orientation == "landscape"
        assert pdf.page_setup.fitToWidth == 1 and pdf.page_setup.fitToHeight == 1
        assert pdf.sheet_properties.pageSetUpPr.fitToPage

    def test_シート名に使えない検査名なら作らない(self, tmp_path):
        cover = make_cover()
        cover.details.append(DetailInput("A/B", ["1"], ["OK"], "", "OK", "田中"))
        with pytest.raises(excel_out.ExcelOutError, match="使えない検査名"):
            excel_out.save_excel(cover, tmp_path / "x.xlsx")
        assert not (tmp_path / "x.xlsx").exists()

    def test_テンプレートが無い(self, tmp_path):
        with pytest.raises(excel_out.ExcelOutError, match="テンプレートを開けません"):
            excel_out.save_excel(make_cover(), tmp_path / "x.xlsx", template_path=tmp_path / "none.xlsx")

    def test_上書きしても一時ファイルが残らない(self, tmp_path):
        path = tmp_path / "x.xlsx"
        excel_out.save_excel(make_cover(), path)
        excel_out.save_excel(make_cover(result_a="NG"), path)
        assert load_workbook(path)["表紙"]["F4"].value == "NG"
        assert [p.name for p in tmp_path.iterdir()] == ["x.xlsx"]

    def test_置き換えに失敗したら前のファイルは残る(self, tmp_path, monkeypatch):
        path = tmp_path / "x.xlsx"
        excel_out.save_excel(make_cover(), path)

        def deny(src, dst):
            raise PermissionError("開かれています")

        monkeypatch.setattr(excel_out.os, "replace", deny)
        with pytest.raises(excel_out.ExcelOutError, match="開かれていないか"):
            excel_out.save_excel(make_cover(result_a="NG"), path)
        assert load_workbook(path)["表紙"]["F4"].value == "OK"
        assert [p.name for p in tmp_path.iterdir()] == ["x.xlsx"]


class TestStampImages:
    """段階3：印鑑の画像を VBA版と同じ位置に貼る。"""

    @staticmethod
    def anchors(ws):
        return [(img.anchor._from.col, img.anchor._from.row) for img in ws._images]

    def test_貼る場所と数(self, tmp_path):
        path = tmp_path / "out.xlsx"
        excel_out.save_excel(make_cover(), path)
        wb = load_workbook(path)
        cs = wb["表紙"]
        # 承認者 G列（0始まりで6）・担当者 H列（7）は4〜7行目の中、一覧の担当者印は E列（4）の10・11行目
        cover_anchors = self.anchors(cs)
        assert len(cover_anchors) == 4
        assert {c for c, r in cover_anchors[:2]} == {6, 7}
        assert all(3 <= r <= 6 for c, r in cover_anchors[:2])
        assert cover_anchors[2:] == [(4, 9), (4, 10)]
        for name in ("明細_耐熱テスト", "明細_抜き取りテスト"):
            (col, row), = self.anchors(wb[name])
            assert col == 6 and 6 <= row <= 9     # G7:G10 の中

    def test_真ん中に貼る(self, tmp_path):
        excel_out.save_excel(make_cover(), tmp_path / "out.xlsx")
        img = load_workbook(tmp_path / "out.xlsx")["表紙"]._images[2]   # E10（幅 12 → 89px、高さ 64pt → 85px）
        assert img.anchor._from.colOff == excel_out.pixels_to_EMU((89 - excel_out.STAMP_DISPLAY_PX) // 2)
        assert img.anchor._from.rowOff == excel_out.pixels_to_EMU((85 - excel_out.STAMP_DISPLAY_PX) // 2)

    def test_押していない印は貼らない(self, tmp_path):
        cover = make_cover(result_a="NG")      # NG なので承認者なし
        cover.details[1].inspector = ""
        excel_out.save_excel(cover, tmp_path / "out.xlsx")
        wb = load_workbook(tmp_path / "out.xlsx")
        assert len(wb["表紙"]._images) == 2     # 担当者・耐熱テストの担当者印
        assert wb["明細_抜き取りテスト"]._images == []

    def test_PDF用にも貼る(self, tmp_path):
        excel_out.save_excel(make_cover(), tmp_path / "p.xlsx", for_pdf=True)
        assert len(load_workbook(tmp_path / "p.xlsx")["表紙"]._images) == 4

    def test_書体が無ければ作らない(self, tmp_path, monkeypatch):
        from app import stamp

        def no_font(*a, **k):
            raise stamp.StampError(stamp.MSG_NO_FONT)

        monkeypatch.setattr(stamp, "round_stamp_png", no_font)
        with pytest.raises(excel_out.ExcelOutError, match="電子印鑑を作れませんでした"):
            excel_out.save_excel(make_cover(), tmp_path / "x.xlsx")
        assert list(tmp_path.iterdir()) == []
