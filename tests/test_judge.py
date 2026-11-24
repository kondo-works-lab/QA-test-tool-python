"""judge.py のテスト。VBA版 modTest（TestJudge・TestFunctions）と同じケースを含む。"""

import pytest

from app import judge
from app.judge import (
    RESULT_NG, RESULT_OK, RULE_MATCH, RULE_MAX, RULE_MIN, RULE_RANGE,
    calc_overall, check_against_standard, check_ok_column, find_master_problems, format_standard,
    judge_value, normalize_ok_ng, normalize_text, parse_number, standard_text,
    validate_master_row,
)


def judge_text(rule, std1, std2, value):
    """VBA版の JudgeText と同じ：判定できたら OK／NG、できなければ「判定不可：理由」。"""
    r = judge_value(rule, std1, std2, value)
    return r.result if r.judged else "判定不可：" + r.reason


# ---------------------------------------------------------------
# VBA版 modTest と同じケース
# ---------------------------------------------------------------
class TestSameAsVba:
    def test_以上_境界はOK(self):
        assert judge_text(RULE_MIN, "300", "", 300) == RESULT_OK
        assert judge_text(RULE_MIN, "300", "", 299.9) == RESULT_NG

    def test_以下_境界はOK(self):
        assert judge_text(RULE_MAX, "0.5", "", 0.5) == RESULT_OK
        assert judge_text(RULE_MAX, "0.5", "", 0.7) == RESULT_NG

    def test_範囲_両端はOK(self):
        assert judge_text(RULE_RANGE, "50", "100", 50) == RESULT_OK
        assert judge_text(RULE_RANGE, "50", "100", 100) == RESULT_OK
        assert judge_text(RULE_RANGE, "50", "100", 101) == RESULT_NG

    def test_全角の数字も数値(self):
        assert judge_text(RULE_MIN, "300", "", "３１０") == RESULT_OK

    def test_一致_大文字小文字全角空白を区別しない(self):
        assert judge_text(RULE_MATCH, "C,F", "", "f") == RESULT_OK
        assert judge_text(RULE_MATCH, "C,F", "", "Ｆ") == RESULT_OK
        assert judge_text(RULE_MATCH, "C,F", "", " C ") == RESULT_OK
        assert judge_text(RULE_MATCH, "C,F", "", "B") == RESULT_NG
        assert judge_text(RULE_MATCH, "C,F", "", "ｃ") == RESULT_OK

    def test_一致_区切りは全角カンマ読点も可(self):
        assert judge_text(RULE_MATCH, "C，F、G", "", "G") == RESULT_OK

    def test_数値のルールで文字空欄は判定できない(self):
        assert "数値ではありません" in judge_text(RULE_MIN, "300", "", "abc")
        assert "空欄" in judge_text(RULE_MIN, "300", "", "")

    def test_知らないルールは判定できない(self):
        assert "判定できません" in judge_text("大きい", "1", "", 2)

    def test_OK欄_全角小文字も受け付ける(self):
        assert normalize_ok_ng("ｏｋ") == RESULT_OK
        assert normalize_ok_ng("ng") == RESULT_NG
        assert normalize_ok_ng("x") == ""

    def test_基準の表示_範囲単位あり(self):
        assert format_standard(RULE_RANGE, "200", "300", "℃") == "200℃以上300℃以下で合格"

    def test_押印_数値がNGなのにOK欄がOKなら食い違い(self):
        master = {"検査のルール": RULE_MIN, "基準値1": "300", "基準値2": None}
        errors = check_against_standard(master, ["290"], ["OK"])
        assert "・OK欄が基準と合いません（基準：300以上で合格）" in errors
        assert "　No.1：検査値「290」は基準では NG、OK欄は OK" in errors

    def test_押印_数値でなければ判定できない(self):
        master = {"検査のルール": RULE_MIN, "基準値1": "300"}
        errors = check_against_standard(master, ["abc"], ["OK"])
        assert errors[0] == "・基準で判定できない検査項目があります"
        assert "数値ではありません" in errors[1]

    def test_押印_合っていれば問題なし(self):
        master = {"検査のルール": RULE_MIN, "基準値1": "300"}
        assert check_against_standard(master, ["290"], ["NG"]) == []


# ---------------------------------------------------------------
# 決定#17・#20 と、そろえ方
# ---------------------------------------------------------------
class TestDecisions:
    def test_一致でも空欄は判定できない_決定17(self):
        assert judge_text(RULE_MATCH, "C,F", "", "") == "判定不可：空欄です"
        assert judge_text(RULE_MATCH, "C,F", "", "　") == "判定不可：空欄です"   # 全角空白だけ
        assert judge_text(RULE_MATCH, "C,F", "", None) == "判定不可：空欄です"

    @pytest.mark.parametrize("text, expected", [
        ("300", 300.0), ("-1.5", -1.5), ("+2", 2.0), (".5", 0.5), ("1.", 1.0),
        ("３１０", 310.0), ("－５", -5.0), (" 12 ", 12.0), ("１２．５", 12.5),
    ])
    def test_数値とみなす(self, text, expected):
        assert parse_number(text) == expected

    @pytest.mark.parametrize("text", [
        "1,000", "1e3", "inf", "nan", "abc", "", "1.2.3", "--1", "&H10", "(5)", None, True,
    ])
    def test_数値とみなさない_決定20(self, text):
        assert parse_number(text) is None

    def test_マスタの基準値が数値でなければ判定できない(self):
        assert judge_text(RULE_MIN, "abc", "", "1") == "判定不可：マスタの基準値1が数値ではありません"
        assert judge_text(RULE_RANGE, "1", "x", "1") == "判定不可：マスタの基準値2が数値ではありません"
        assert judge_text(RULE_MIN, "1,000", "", "1") == "判定不可：マスタの基準値1が数値ではありません"

    def test_ルールの前後の空白は除く(self):
        assert judge_text(" 以上 ", "1", "", "2") == RESULT_OK

    def test_一致_基準値が空ならNG(self):
        assert judge_text(RULE_MATCH, "", "", "A") == RESULT_NG

    def test_normalize_text(self):
        assert normalize_text(" ａａａ－１ ") == "AAA-1"
        assert normalize_text(None) == ""


# ---------------------------------------------------------------
# OK欄・照合・総合判定
# ---------------------------------------------------------------
class TestChecks:
    def test_OK欄_空欄と不正な値(self):
        errors = check_ok_column(["OK", "", "x", "ng", " "])
        assert errors == ["・OK欄が空欄です：No.2, No.5", "・OK欄に OK／NG 以外が入っています：No.3"]

    def test_OK欄_項目なし(self):
        assert check_ok_column([]) == ["・判定する項目がありません。表紙の品名を確認してください。"]

    def test_OK欄_問題なし(self):
        assert check_ok_column(["OK", "ＮＧ"]) == []

    def test_照合_マスタが無い(self):
        assert check_against_standard(None, [], [], "AAA", "耐熱") == ["・マスタに「AAA」の「耐熱」がありません。"]

    def test_照合_数が違えば例外(self):
        with pytest.raises(ValueError):
            check_against_standard({"検査のルール": RULE_MIN, "基準値1": "1"}, ["1"], [])

    def test_照合_判定できない行と食い違う行の両方(self):
        master = {"検査のルール": RULE_RANGE, "基準値1": "50", "基準値2": "100"}
        errors = check_against_standard(master, ["60", "", "120"], ["OK", "OK", "OK"])
        assert errors == [
            "・基準で判定できない検査項目があります",
            "　No.2：空欄です",
            "・OK欄が基準と合いません（基準：50以上100以下で合格）",
            "　No.3：検査値「120」は基準では NG、OK欄は OK",
        ]

    @pytest.mark.parametrize("results, expected", [
        (["OK", "OK"], RESULT_OK),
        (["OK", "NG"], RESULT_NG),
        (["", "NG"], RESULT_NG),      # NG があれば NG（VBA版と同じ）
        (["OK", ""], ""),
        ([], ""),
        (["ok", "ＯＫ"], RESULT_OK),
    ])
    def test_総合判定(self, results, expected):
        assert calc_overall(results) == expected


# ---------------------------------------------------------------
# 基準の文
# ---------------------------------------------------------------
class TestStandardText:
    @pytest.mark.parametrize("rule, s1, s2, unit, expected", [
        (RULE_MIN, "300", "", "℃", "300℃以上で合格"),
        (RULE_MAX, "0.5", "", "mm", "0.5mm以下で合格"),
        (RULE_MATCH, "C,F", "", "", "C,Fが合格"),
        ("大きい", "1", "", "", ""),
        (RULE_MIN, "300", None, None, "300以上で合格"),
    ])
    def test_format_standard(self, rule, s1, s2, unit, expected):
        assert format_standard(rule, s1, s2, unit) == expected

    def test_基準の表示があればそれを使う(self):
        row = {"検査のルール": RULE_MATCH, "基準値1": "C,F", "基準の表示": "A~GのうちC，Fが合格"}
        assert standard_text(row) == "A~GのうちC，Fが合格"

    def test_基準の表示が空ならルールから作る(self):
        row = {"検査のルール": RULE_MIN, "基準値1": "300", "単位": "℃", "基準の表示": None}
        assert standard_text(row) == "300℃以上で合格"


# ---------------------------------------------------------------
# マスタの行のチェック
# ---------------------------------------------------------------
def master(**kwargs):
    row = {"品名": "AAA-111", "検査名": "耐熱テスト", "数": 3, "検査のルール": RULE_MIN,
           "基準値1": "300", "基準値2": None}
    row.update(kwargs)
    return row


class TestValidateMaster:
    def test_正しい行(self):
        assert validate_master_row(master()) == []
        assert validate_master_row(master(検査のルール=RULE_RANGE, 基準値1="50", 基準値2="100")) == []
        assert validate_master_row(master(検査のルール=RULE_MATCH, 基準値1="C,F")) == []

    def test_必須(self):
        errors = validate_master_row(master(品名="", 検査名=" "))
        assert "品名が空です" in errors and "検査名が空です" in errors

    @pytest.mark.parametrize("count", [-1, 51, 1.5, "abc", None, ""])
    def test_数が範囲外(self, count):
        assert validate_master_row(master(数=count)) == [f"数が 0〜{judge.MAX_SAMPLES} の整数ではありません"]

    def test_数が0ならルールは見ない(self):
        assert validate_master_row(master(数=0, 検査のルール="大きい", 基準値1="")) == []

    def test_数は文字の整数も可(self):
        assert validate_master_row(master(数="３")) == []

    def test_知らないルール(self):
        assert validate_master_row(master(検査のルール="大きい")) == [
            "検査のルールは「以上」「以下」「範囲」「一致」のどれかにしてください"]

    def test_基準値(self):
        assert validate_master_row(master(基準値1="")) == ["基準値1が空です"]
        assert validate_master_row(master(基準値1="abc")) == ["基準値1が数値ではありません"]
        assert validate_master_row(master(検査のルール=RULE_RANGE, 基準値1="", 基準値2="")) == [
            "基準値1（下限）が空です", "基準値2（上限）が空です"]
        assert validate_master_row(master(検査のルール=RULE_RANGE, 基準値1="1", 基準値2="x")) == [
            "基準値2が数値ではありません"]
        assert validate_master_row(master(検査のルール=RULE_MATCH, 基準値1=" , 、")) == [
            "基準値1に合格の文字がありません"]


class TestValidateMasterSheetName:
    """段階2で追加：検査名がシート名に使えるか。"""

    def test_使えない文字(self):
        assert validate_master_row(master(検査名="耐熱/テスト")) == [
            "検査名に使えない文字（\\ / : * ? [ ]）があります"]

    def test_長さ(self):
        assert validate_master_row(master(検査名="あ" * 28)) == []
        assert validate_master_row(master(検査名="あ" * 29)) == ["検査名が 28 文字を超えています"]

    def test_先頭のアポストロフィ(self):
        assert validate_master_row(master(検査名="'耐熱")) == ["検査名の先頭・末尾に ' は使えません"]


class TestFindMasterProblems:
    """段階5：管理画面で問題のある行を表示する。"""

    def test_行ごとの問題(self):
        rows = [
            {"ID": 1, "品名": "AAA", "検査名": "X", "数": 1, "検査のルール": "大きい", "基準値1": "1"},
            {"ID": 2, "品名": "AAA", "検査名": "Y", "数": 1, "検査のルール": "以上", "基準値1": "1"},
        ]
        assert find_master_problems(rows) == {
            1: ["検査のルールは「以上」「以下」「範囲」「一致」のどれかにしてください"]}

    def test_大文字小文字だけ違う検査名(self):
        rows = [
            {"ID": 1, "品名": "AAA", "検査名": "abc", "数": 1, "検査のルール": "以上", "基準値1": "1"},
            {"ID": 2, "品名": "ａａａ", "検査名": "ABC", "数": 1, "検査のルール": "以上", "基準値1": "1"},
            {"ID": 3, "品名": "BBB", "検査名": "abc", "数": 1, "検査のルール": "以上", "基準値1": "1"},
        ]
        problems = find_master_problems(rows)
        assert set(problems) == {1, 2}
        assert "大文字小文字の違いだけ" in problems[1][0]
