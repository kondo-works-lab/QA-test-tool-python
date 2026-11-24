"""基準での判定（以上／以下／範囲／一致）と OK欄との照合。

VBA版 modDetail の JudgeValue・CheckAgainstStandard・CheckOkColumn、
modMaster の FormatStandard・StandardTextAt・ValidateProductMaster、
modCover の CalcOverall と同じルールで判定する（SPEC_DB登録.md 6.7）。
画面を使わないので、そのままテストできる。
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

# ---------------------------------------------------------------
# 定数
# ---------------------------------------------------------------
RULE_MIN = "以上"
RULE_MAX = "以下"
RULE_RANGE = "範囲"
RULE_MATCH = "一致"
RULES = (RULE_MIN, RULE_MAX, RULE_RANGE, RULE_MATCH)
NUMERIC_RULES = (RULE_MIN, RULE_MAX, RULE_RANGE)

RESULT_OK = "OK"
RESULT_NG = "NG"

MATCH_SEPARATOR = ","
MATCH_OTHER_SEPARATORS = ("，", "、")   # NFKC で「，」は「,」になるが、念のため置き換える

MAX_SAMPLES = 50        # 1検査あたりの数の上限（マスタの「数」）

# 数値とみなす文字（決定#20）：符号・数字・小数点だけ
_NUMBER_PATTERN = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)")

# マスタの列名
COL_PRODUCT = "品名"
COL_INSPECTION = "検査名"
COL_COUNT = "数"
COL_RULE = "検査のルール"
COL_STD1 = "基準値1"
COL_STD2 = "基準値2"
COL_UNIT = "単位"
COL_DISPLAY = "基準の表示"


@dataclass(frozen=True)
class JudgeResult:
    """1つの検査値の判定結果。

    result：判定できたら "OK"／"NG"、できなければ ""
    reason：判定できなかった理由（判定できたら ""）
    """

    result: str
    reason: str = ""

    @property
    def judged(self) -> bool:
        """判定できたかどうか。"""
        return self.result != ""


# ---------------------------------------------------------------
# 文字・数値をそろえる
# ---------------------------------------------------------------
def to_text(value: Any) -> str:
    """値を前後の空白を除いた文字列にする（None は ""）。"""
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def normalize_text(value: Any) -> str:
    """全角半角・大文字小文字・前後の空白をそろえる（品名・一致の比較用）。"""
    return unicodedata.normalize("NFKC", to_text(value)).strip().upper()


def parse_number(value: Any) -> float | None:
    """数値に変える。数値でなければ None。

    全角数字も数値として扱う。符号・数字・小数点以外を含むもの
    （「1,000」「1e3」「inf」など）は数値ではない（決定#20）。
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = unicodedata.normalize("NFKC", to_text(value)).strip()
    if not _NUMBER_PATTERN.fullmatch(s):
        return None
    return float(s)


def normalize_ok_ng(value: Any) -> str:
    """OK欄の値を "OK"／"NG" にそろえる（全角・小文字も可）。それ以外は ""。"""
    s = normalize_text(value)
    return s if s in (RESULT_OK, RESULT_NG) else ""


def split_match_values(std1: Any) -> list[str]:
    """一致の基準値1を、合格の文字の一覧にする（区切りは , ， 、）。"""
    s = to_text(std1)
    for sep in MATCH_OTHER_SEPARATORS:
        s = s.replace(sep, MATCH_SEPARATOR)
    items = (normalize_text(item) for item in s.split(MATCH_SEPARATOR))
    return [item for item in items if item != ""]


# ---------------------------------------------------------------
# 判定
# ---------------------------------------------------------------
def judge_value(rule: Any, std1: Any, std2: Any, value: Any) -> JudgeResult:
    """検査値を、マスタのルールと基準値で判定する。

    境界の値は OK。空欄は、ルールに関係なく判定できない（決定#17）。
    """
    raw = to_text(value)
    if unicodedata.normalize("NFKC", raw).strip() == "":
        return JudgeResult("", "空欄です")

    rule_text = to_text(rule)
    if rule_text in NUMERIC_RULES:
        v = parse_number(value)
        if v is None:
            return JudgeResult("", f"数値ではありません（{raw}）")
        lo = parse_number(std1)
        if lo is None:
            return JudgeResult("", "マスタの基準値1が数値ではありません")
        if rule_text == RULE_MIN:
            passed = v >= lo
        elif rule_text == RULE_MAX:
            passed = v <= lo
        else:
            hi = parse_number(std2)
            if hi is None:
                return JudgeResult("", "マスタの基準値2が数値ではありません")
            passed = lo <= v <= hi
    elif rule_text == RULE_MATCH:
        passed = normalize_text(value) in split_match_values(std1)
    else:
        return JudgeResult("", f"マスタのルール「{rule_text}」で判定できません")

    return JudgeResult(RESULT_OK if passed else RESULT_NG)


def check_ok_column(ok_values: Sequence[Any]) -> list[str]:
    """OK欄がすべて OK か NG になっているか調べ、問題の一覧を返す（問題なしなら空）。"""
    if len(ok_values) == 0:
        return ["・判定する項目がありません。表紙の品名を確認してください。"]

    blanks: list[str] = []
    wrongs: list[str] = []
    for no, value in enumerate(ok_values, start=1):
        if normalize_text(value) == "":
            blanks.append(f"No.{no}")
        elif normalize_ok_ng(value) == "":
            wrongs.append(f"No.{no}")

    errors: list[str] = []
    if blanks:
        errors.append("・OK欄が空欄です：" + ", ".join(blanks))
    if wrongs:
        errors.append("・OK欄に OK／NG 以外が入っています：" + ", ".join(wrongs))
    return errors


def check_against_standard(
    master_row: Mapping[str, Any] | None,
    values: Sequence[Any],
    ok_values: Sequence[Any],
    product: str = "",
    inspection: str = "",
) -> list[str]:
    """検査値を基準で判定し、OK欄と合っているか調べる。問題の一覧を返す（問題なしなら空）。

    master_row：マスタの行（無ければ None）
    values：検査値（No.1 から順）／ok_values：OK欄（values と同じ数）
    """
    if len(values) != len(ok_values):
        raise ValueError("検査値と OK欄の数が違います")
    if master_row is None:
        return [f"・マスタに「{product}」の「{inspection}」がありません。"]

    rule = master_row.get(COL_RULE)
    std1 = master_row.get(COL_STD1)
    std2 = master_row.get(COL_STD2)

    bad: list[str] = []
    mismatch: list[str] = []
    for no, (value, ok_value) in enumerate(zip(values, ok_values), start=1):
        judged = judge_value(rule, std1, std2, value)
        if not judged.judged:
            bad.append(f"　No.{no}：{judged.reason}")
            continue
        ok_text = normalize_ok_ng(ok_value)
        if ok_text != judged.result:
            mismatch.append(
                f"　No.{no}：検査値「{to_text(value)}」は基準では {judged.result}、OK欄は {ok_text}"
            )

    errors: list[str] = []
    if bad:
        errors.append("・基準で判定できない検査項目があります")
        errors.extend(bad)
    if mismatch:
        standard = format_standard(rule, std1, std2, "")
        errors.append(f"・OK欄が基準と合いません（基準：{standard}）")
        errors.extend(mismatch)
    return errors


def calc_overall(results: Iterable[Any]) -> str:
    """総合判定。NG が1つでもあれば NG、全部 OK なら OK、未判定があるか空なら ""。"""
    normalized = [normalize_ok_ng(r) for r in results]
    if not normalized:
        return ""
    if RESULT_NG in normalized:
        return RESULT_NG
    if all(r == RESULT_OK for r in normalized):
        return RESULT_OK
    return ""


# ---------------------------------------------------------------
# 基準の文
# ---------------------------------------------------------------
def format_standard(rule: Any, std1: Any, std2: Any, unit: Any) -> str:
    """ルールと基準値から基準の文を作る（例：300℃以上で合格）。知らないルールは ""。"""
    r, s1, s2, u = to_text(rule), to_text(std1), to_text(std2), to_text(unit)
    if r == RULE_MIN:
        return f"{s1}{u}以上で合格"
    if r == RULE_MAX:
        return f"{s1}{u}以下で合格"
    if r == RULE_RANGE:
        return f"{s1}{u}以上{s2}{u}以下で合格"
    if r == RULE_MATCH:
        return f"{s1}が合格"
    return ""


def standard_text(master_row: Mapping[str, Any]) -> str:
    """明細の基準値欄に出す文。「基準の表示」があればそれ、空欄ならルールと基準値から作る。"""
    display = to_text(master_row.get(COL_DISPLAY))
    if display:
        return display
    return format_standard(
        master_row.get(COL_RULE), master_row.get(COL_STD1),
        master_row.get(COL_STD2), master_row.get(COL_UNIT),
    )


# ---------------------------------------------------------------
# マスタの行のチェック（管理画面の入力チェック・Base で入った値の表示に使う）
# ---------------------------------------------------------------
def parse_count(value: Any) -> int | None:
    """マスタの「数」を 0〜MAX_SAMPLES の整数にする。そうでなければ None。"""
    n = parse_number(value)
    if n is None or not n.is_integer():
        return None
    n_int = int(n)
    return n_int if 0 <= n_int <= MAX_SAMPLES else None


def validate_master_row(row: Mapping[str, Any]) -> list[str]:
    """マスタの1行を調べ、問題の一覧を返す（問題なしなら空）。

    必須：品名・検査名・数。数が1以上なら、ルールと基準値1（範囲は基準値2も）。
    数値のルールの基準値は数値（細部 s）。
    """
    errors: list[str] = []
    if to_text(row.get(COL_PRODUCT)) == "":
        errors.append("品名が空です")
    inspection = to_text(row.get(COL_INSPECTION))
    if inspection == "":
        errors.append("検査名が空です")
    else:
        from app.excel_out import sheet_name_error   # excel_out も judge を使うため、ここで読み込む
        reason = sheet_name_error(inspection)
        if reason:
            errors.append(reason)

    count = parse_count(row.get(COL_COUNT))
    if count is None:
        errors.append(f"数が 0〜{MAX_SAMPLES} の整数ではありません")
        return errors
    if count == 0:
        return errors

    rule = to_text(row.get(COL_RULE))
    std1 = to_text(row.get(COL_STD1))
    std2 = to_text(row.get(COL_STD2))
    if rule not in RULES:
        errors.append("検査のルールは「以上」「以下」「範囲」「一致」のどれかにしてください")
        return errors

    if std1 == "":
        errors.append("基準値1（下限）が空です" if rule == RULE_RANGE else "基準値1が空です")
    elif rule in NUMERIC_RULES and parse_number(std1) is None:
        errors.append("基準値1が数値ではありません")
    elif rule == RULE_MATCH and not split_match_values(std1):
        errors.append("基準値1に合格の文字がありません")

    if rule == RULE_RANGE:
        if std2 == "":
            errors.append("基準値2（上限）が空です")
        elif parse_number(std2) is None:
            errors.append("基準値2が数値ではありません")
    return errors


def find_master_problems(rows: Iterable[Mapping[str, Any]]) -> dict[Any, list[str]]:
    """マスタの全行を調べ、{ID: 問題の一覧} を返す（問題の無い行は入れない）。

    1行ずつのチェック（validate_master_row）に加えて、同じ品名（そろえて比べる）に
    大文字小文字だけが違う同じ検査名がある行も問題とする（Base で入った場合。Excel では同じシート名になる）。
    """
    rows = list(rows)
    problems: dict[Any, list[str]] = {}
    groups: dict[tuple[str, str], list[Any]] = {}
    for row in rows:
        errors = validate_master_row(row)
        if errors:
            problems[row["ID"]] = errors
        name = to_text(row.get(COL_INSPECTION))
        if name:
            groups.setdefault((normalize_text(row.get(COL_PRODUCT)), name.casefold()), []).append(row["ID"])
    for ids in groups.values():
        if len(ids) > 1:
            for row_id in ids:
                problems.setdefault(row_id, []).append("同じ品名に同じ検査名（大文字小文字の違いだけ）の行があります")
    return problems
