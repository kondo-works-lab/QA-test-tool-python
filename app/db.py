"""SQLite（QA試験DB.db）の全テーブルの作成・読み書き。

テーブル：検査データ・マスタ・電子印鑑・設定・保存履歴（SPEC_Python版.md 7章）。
書き込みはトランザクションで行い、失敗したらロールバックする。
すでにトランザクションの中で呼ばれたときは、呼び出し側の commit／rollback に任せる。
"""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Any

from app.judge import normalize_ok_ng, normalize_text, to_text

# ---------------------------------------------------------------
# 定数
# ---------------------------------------------------------------
DB_FILE_NAME = "QA試験DB.db"
DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / DB_FILE_NAME   # qa_test.py と同じフォルダ（決定#18）

SQLITE_TIMEOUT_SEC = 1.0        # ロックが外れるのを SQLite が待つ時間
BUSY_RETRY_WAIT_SEC = 5         # 使用中のとき、やり直すまで待つ時間（6.3）
JOURNAL_MODE = "wal"            # Base が読んでいる間もアプリが書けるように WAL 方式にする（段階7 Q1）
MSG_DB_BUSY = ("DB が使用中です。Base で編集中のデータを保存するか、Base を閉じてから、"
               "もう一度保存してください")

DATETIME_FORMAT = "%Y-%m-%d %H:%M:%S"
DATE_FORMAT = "%Y-%m-%d"

TEXT_MAX = 100          # 品名・ロット番号・状態・検査名・判定結果・検査員の文字数
ITEM_TEXT_MAX = 20      # 検査項目1つの文字数
DB_MAX_ITEMS = 10       # 検査項目の列の数（検査項目1〜10）

T_INSPECTION = "検査データ"
T_MASTER = "マスタ"
T_STAMP = "電子印鑑"
T_SETTING = "設定"
T_HISTORY = "保存履歴"
TABLES = (T_INSPECTION, T_MASTER, T_STAMP, T_SETTING, T_HISTORY)

# 設定の項目（起動時に5行を用意する）
SETTING_MAIL_ACCOUNT = "Gmailアカウント"
SETTING_MAIL_TO = "宛先"
SETTING_MAIL_CC = "CC"
SETTING_MAIL_SUBJECT = "件名"
SETTING_LAST_FOLDER = "前回の保存先"     # 保存のたびに自動で書く（管理画面には出さない）
MAIL_SETTING_KEYS = (SETTING_MAIL_ACCOUNT, SETTING_MAIL_TO, SETTING_MAIL_CC, SETTING_MAIL_SUBJECT)
SETTING_KEYS = MAIL_SETTING_KEYS + (SETTING_LAST_FOLDER,)

# 保存履歴の種類
HIST_TYPE_EXCEL = "Excel"
HIST_TYPE_PDF = "PDF"
HIST_TYPE_MAIL = "メール下書き"
HIST_TYPE_DB = "DB"
HIST_TYPES = (HIST_TYPE_EXCEL, HIST_TYPE_PDF, HIST_TYPE_MAIL, HIST_TYPE_DB)
NO_APPROVER = "（なし）"

# マスタの列（ID を除く）
MASTER_COLUMNS = ("品名", "検査名", "数", "検査のルール", "基準値1", "基準値2", "単位", "基準の表示", "備考")
ITEM_COLUMNS = tuple(f"検査項目{i}" for i in range(1, DB_MAX_ITEMS + 1))

# 明細（検査1つ）の dict のキー
DETAIL_NAME = "検査名"
DETAIL_RESULT = "判定結果"
DETAIL_ITEMS = "検査項目"       # 検査値のリスト（No.1 から順）
DETAIL_INSPECTOR = "検査員"

# ---------------------------------------------------------------
# テーブル作成の SQL
# ---------------------------------------------------------------
_CREATE_SQL = (
    """
    CREATE TABLE IF NOT EXISTS "検査データ" (
        "ID" INTEGER PRIMARY KEY AUTOINCREMENT,
        "品名" TEXT NOT NULL,
        "ロット番号" TEXT NOT NULL,
        "状態" TEXT,
        "日付" TEXT NOT NULL,
        "検査日時" TEXT NOT NULL,
        "NG回数" INTEGER NOT NULL DEFAULT 0,
        "検査名" TEXT NOT NULL,
        "判定結果" TEXT NOT NULL,
        "検査項目1" TEXT, "検査項目2" TEXT, "検査項目3" TEXT, "検査項目4" TEXT, "検査項目5" TEXT,
        "検査項目6" TEXT, "検査項目7" TEXT, "検査項目8" TEXT, "検査項目9" TEXT, "検査項目10" TEXT,
        "検査員" TEXT NOT NULL,
        "登録日時" TEXT NOT NULL,
        CONSTRAINT "UQ_検査データ" UNIQUE ("品名", "ロット番号", "検査名", "NG回数")
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS "マスタ" (
        "ID" INTEGER PRIMARY KEY AUTOINCREMENT,
        "品名" TEXT NOT NULL,
        "検査名" TEXT NOT NULL,
        "数" INTEGER NOT NULL,
        "検査のルール" TEXT,
        "基準値1" TEXT,
        "基準値2" TEXT,
        "単位" TEXT,
        "基準の表示" TEXT,
        "備考" TEXT,
        CONSTRAINT "UQ_マスタ" UNIQUE ("品名", "検査名")
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS "電子印鑑" (
        "ID" INTEGER PRIMARY KEY AUTOINCREMENT,
        "氏名" TEXT NOT NULL,
        "部署" TEXT,
        CONSTRAINT "UQ_電子印鑑" UNIQUE ("氏名")
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS "設定" (
        "項目" TEXT PRIMARY KEY NOT NULL,
        "値" TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS "保存履歴" (
        "ID" INTEGER PRIMARY KEY AUTOINCREMENT,
        "保存日時" TEXT NOT NULL,
        "種類" TEXT NOT NULL,
        "品名" TEXT NOT NULL,
        "ロット" TEXT NOT NULL,
        "承認者" TEXT NOT NULL,
        "保存先" TEXT NOT NULL,
        "NG回数" INTEGER NOT NULL DEFAULT 0
    )
    """,
)

_INSERT_INSPECTION_SQL = """
    INSERT INTO "検査データ" (
        "品名", "ロット番号", "状態", "日付", "検査日時", "NG回数", "検査名", "判定結果",
        "検査項目1", "検査項目2", "検査項目3", "検査項目4", "検査項目5",
        "検査項目6", "検査項目7", "検査項目8", "検査項目9", "検査項目10",
        "検査員", "登録日時"
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""

_INSERT_MASTER_SQL = """
    INSERT INTO "マスタ" ("品名", "検査名", "数", "検査のルール", "基準値1", "基準値2",
                         "単位", "基準の表示", "備考")
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
"""

_UPDATE_MASTER_SQL = """
    UPDATE "マスタ" SET "品名" = ?, "検査名" = ?, "数" = ?, "検査のルール" = ?, "基準値1" = ?,
                       "基準値2" = ?, "単位" = ?, "基準の表示" = ?, "備考" = ?
    WHERE "ID" = ?
"""


# ---------------------------------------------------------------
# 例外
# ---------------------------------------------------------------
class DbError(Exception):
    """DB の操作に失敗した。"""


class DbBusyError(DbError):
    """DB が使用中（Base などがロックしている）で書き込めない。"""


class DuplicateError(DbError):
    """同じ内容の行がすでにある。"""


class NotFoundError(DbError):
    """指定した行が無い。"""


# ---------------------------------------------------------------
# 接続・作成
# ---------------------------------------------------------------
def connect(db_path: str | Path = DEFAULT_DB_PATH, timeout: float = SQLITE_TIMEOUT_SEC) -> sqlite3.Connection:
    """DB に接続する。トランザクションはこのモジュールで明示的に始める。"""
    conn = sqlite3.connect(str(db_path), timeout=timeout, isolation_level=None)
    conn.row_factory = sqlite3.Row
    return conn


def _is_busy(error: sqlite3.Error) -> bool:
    message = str(error).lower()
    return "locked" in message or "busy" in message


@contextmanager
def _transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """書き込みのトランザクション。失敗したらロールバックする。

    すでにトランザクションの中なら、何もせず呼び出し側に任せる。
    """
    if conn.in_transaction:
        yield conn
        return
    try:
        conn.execute("BEGIN IMMEDIATE")
    except sqlite3.OperationalError as e:
        if _is_busy(e):
            raise DbBusyError(MSG_DB_BUSY) from e
        raise
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")


def init_db(conn: sqlite3.Connection) -> None:
    """DB を WAL 方式にし、テーブルが無ければ作り、設定の5行を用意する。

    WAL 方式は DB ファイルに残るので、一度設定すれば Base（JDBC）から使うときも WAL のまま。
    読む側（Base の表示・検索）が、書く側（アプリの保存）を止めなくなる。
    """
    try:
        # PRAGMA は値をプレースホルダで渡せないため、定数（入力の値ではない）をつなげる
        mode = conn.execute(f"PRAGMA journal_mode={JOURNAL_MODE}").fetchone()[0]
    except sqlite3.OperationalError as e:
        if _is_busy(e):
            raise DbBusyError(MSG_DB_BUSY) from e
        raise
    if str(mode).lower() != JOURNAL_MODE:
        raise DbError(f"DB を WAL 方式にできませんでした（今の方式：{mode}）")
    with _transaction(conn):
        for sql in _CREATE_SQL:
            conn.execute(sql)
        conn.executemany(
            'INSERT OR IGNORE INTO "設定" ("項目", "値") VALUES (?, ?)',
            [(key, "") for key in SETTING_KEYS],
        )


def check_writable(
    conn: sqlite3.Connection,
    wait_sec: float = BUSY_RETRY_WAIT_SEC,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """DB に書けるか確かめる（書き込みのロックを取って、すぐに離す）。

    使用中なら wait_sec 秒待ってからもう一度試し、それでも書けなければ DbBusyError。
    """
    for attempt in range(2):
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("ROLLBACK")
            return
        except sqlite3.OperationalError as e:
            if not _is_busy(e):
                raise
            if attempt == 0:
                sleep(wait_sec)
    raise DbBusyError(MSG_DB_BUSY)


# ---------------------------------------------------------------
# 値をそろえる
# ---------------------------------------------------------------
def format_datetime(value: datetime | str) -> str:
    """日時を 'YYYY-MM-DD HH:MM:SS' にする。"""
    if isinstance(value, datetime):
        return value.strftime(DATETIME_FORMAT)
    return datetime.strptime(to_text(value), DATETIME_FORMAT).strftime(DATETIME_FORMAT)


def format_date(value: date | str) -> str:
    """日付を 'YYYY-MM-DD' にする。"""
    if isinstance(value, datetime):
        return value.date().strftime(DATE_FORMAT)
    if isinstance(value, date):
        return value.strftime(DATE_FORMAT)
    return datetime.strptime(to_text(value), DATE_FORMAT).strftime(DATE_FORMAT)


def _optional_text(value: Any) -> str | None:
    """空欄は NULL にする。"""
    s = to_text(value)
    return s if s != "" else None


def _count_value(value: Any) -> Any:
    """マスタの「数」：整数にできれば整数、できなければそのまま（判定できない扱いは judge で）。"""
    s = to_text(value)
    return int(s) if s.isdigit() else s


def _rows(cursor: sqlite3.Cursor) -> list[dict[str, Any]]:
    return [dict(row) for row in cursor.fetchall()]


# ---------------------------------------------------------------
# マスタ
# ---------------------------------------------------------------
def list_master(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """マスタの全行を ID の順（追加した順）に返す。"""
    return _rows(conn.execute('SELECT * FROM "マスタ" ORDER BY "ID"'))


def get_master_for_product(conn: sqlite3.Connection, product: str) -> list[dict[str, Any]]:
    """品名のマスタの行を ID の順に返す（品名は全角半角・大文字小文字をそろえて比べる）。"""
    key = normalize_text(product)
    if key == "":
        return []
    return [row for row in list_master(conn) if normalize_text(row["品名"]) == key]


def get_master_row(conn: sqlite3.Connection, product: str, inspection: str) -> dict[str, Any] | None:
    """品名＋検査名のマスタの行。無ければ None。"""
    name = to_text(inspection)
    for row in get_master_for_product(conn, product):
        if to_text(row["検査名"]) == name:
            return row
    return None


def _master_params(row: Mapping[str, Any]) -> list[Any]:
    product = to_text(row.get("品名"))
    inspection = to_text(row.get("検査名"))
    if product == "" or inspection == "":
        raise ValueError("品名と検査名は必須です")
    count = _count_value(row.get("数"))
    if count == "":
        raise ValueError("数は必須です")
    return [product, inspection, count] + [_optional_text(row.get(col)) for col in MASTER_COLUMNS[3:]]


def _check_master_duplicate(conn: sqlite3.Connection, product: str, inspection: str,
                            exclude_id: int | None) -> None:
    # 大文字小文字だけが違う検査名も、Excel では同じシート名になるので重複とする
    key = inspection.casefold()
    for other in get_master_for_product(conn, product):
        if other["ID"] != exclude_id and to_text(other["検査名"]).casefold() == key:
            raise DuplicateError(f"品名「{product}」の検査「{inspection}」はすでにあります")


def add_master(conn: sqlite3.Connection, row: Mapping[str, Any]) -> int:
    """マスタに1行追加し、ID を返す。同じ品名（そろえて比べる）＋検査名があれば DuplicateError。"""
    params = _master_params(row)
    with _transaction(conn):
        _check_master_duplicate(conn, params[0], params[1], None)
        try:
            cur = conn.execute(_INSERT_MASTER_SQL, params)
        except sqlite3.IntegrityError as e:
            raise DuplicateError(f"品名「{params[0]}」の検査「{params[1]}」はすでにあります") from e
        return int(cur.lastrowid)


def update_master(conn: sqlite3.Connection, master_id: int, row: Mapping[str, Any]) -> None:
    """マスタの1行を変更する。"""
    params = _master_params(row)
    with _transaction(conn):
        _check_master_duplicate(conn, params[0], params[1], master_id)
        try:
            cur = conn.execute(_UPDATE_MASTER_SQL, params + [master_id])
        except sqlite3.IntegrityError as e:
            raise DuplicateError(f"品名「{params[0]}」の検査「{params[1]}」はすでにあります") from e
        if cur.rowcount == 0:
            raise NotFoundError(f"マスタの ID {master_id} がありません")


def delete_master(conn: sqlite3.Connection, master_id: int) -> None:
    """マスタの1行を削除する（確認は画面で行う）。"""
    with _transaction(conn):
        cur = conn.execute('DELETE FROM "マスタ" WHERE "ID" = ?', (master_id,))
        if cur.rowcount == 0:
            raise NotFoundError(f"マスタの ID {master_id} がありません")


# ---------------------------------------------------------------
# 電子印鑑
# ---------------------------------------------------------------
def list_stamps(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """電子印鑑の全行を ID の順に返す。"""
    return _rows(conn.execute('SELECT * FROM "電子印鑑" ORDER BY "ID"'))


def get_stamp(conn: sqlite3.Connection, name: str) -> dict[str, Any] | None:
    """氏名の電子印鑑の行（部署を使う）。無ければ None。押すたびに読み直す（細部 k）。"""
    row = conn.execute('SELECT * FROM "電子印鑑" WHERE "氏名" = ?', (to_text(name),)).fetchone()
    return dict(row) if row else None


def _stamp_name(name: Any) -> str:
    s = to_text(name)
    if s == "":
        raise ValueError("氏名は必須です")
    return s


def add_stamp(conn: sqlite3.Connection, name: str, dept: str | None = None) -> int:
    """電子印鑑に1人追加し、ID を返す。同じ氏名があれば DuplicateError。"""
    s = _stamp_name(name)
    with _transaction(conn):
        try:
            cur = conn.execute('INSERT INTO "電子印鑑" ("氏名", "部署") VALUES (?, ?)', (s, _optional_text(dept)))
        except sqlite3.IntegrityError as e:
            raise DuplicateError(f"氏名「{s}」はすでにあります") from e
        return int(cur.lastrowid)


def update_stamp(conn: sqlite3.Connection, stamp_id: int, name: str, dept: str | None = None) -> None:
    """電子印鑑の1人を変更する。"""
    s = _stamp_name(name)
    with _transaction(conn):
        try:
            cur = conn.execute('UPDATE "電子印鑑" SET "氏名" = ?, "部署" = ? WHERE "ID" = ?',
                               (s, _optional_text(dept), stamp_id))
        except sqlite3.IntegrityError as e:
            raise DuplicateError(f"氏名「{s}」はすでにあります") from e
        if cur.rowcount == 0:
            raise NotFoundError(f"電子印鑑の ID {stamp_id} がありません")


def delete_stamp(conn: sqlite3.Connection, stamp_id: int) -> None:
    """電子印鑑の1人を削除する（確認は画面で行う）。"""
    with _transaction(conn):
        cur = conn.execute('DELETE FROM "電子印鑑" WHERE "ID" = ?', (stamp_id,))
        if cur.rowcount == 0:
            raise NotFoundError(f"電子印鑑の ID {stamp_id} がありません")


# ---------------------------------------------------------------
# 設定
# ---------------------------------------------------------------
def get_settings(conn: sqlite3.Connection) -> dict[str, str]:
    """設定を {項目: 値} で返す。全項目は必ず入る（行が無い・NULL なら ""）。"""
    values = {key: "" for key in SETTING_KEYS}
    for row in conn.execute('SELECT "項目", "値" FROM "設定"'):
        if row["項目"] in values:
            values[row["項目"]] = to_text(row["値"])
    return values


def save_settings(conn: sqlite3.Connection, values: Mapping[str, Any]) -> None:
    """設定をまとめて保存する。知らない項目があれば ValueError（何も保存しない）。"""
    unknown = [key for key in values if key not in SETTING_KEYS]
    if unknown:
        raise ValueError("知らない設定の項目です：" + "、".join(unknown))
    with _transaction(conn):
        for key, value in values.items():
            conn.execute(
                'INSERT INTO "設定" ("項目", "値") VALUES (?, ?) '
                'ON CONFLICT("項目") DO UPDATE SET "値" = excluded."値"',
                (key, to_text(value)),
            )


# ---------------------------------------------------------------
# 保存履歴
# ---------------------------------------------------------------
def add_history(
    conn: sqlite3.Connection,
    kind: str,
    product: str,
    lot: str,
    approver: str,
    path: str,
    ng_count: int = 0,
    when: datetime | None = None,
) -> int:
    """保存履歴に1行追加し、ID を返す。承認者が空なら「（なし）」。"""
    if kind not in HIST_TYPES:
        raise ValueError(f"保存履歴の種類「{kind}」は使えません")
    saved_at = format_datetime(when or datetime.now())
    with _transaction(conn):
        cur = conn.execute(
            'INSERT INTO "保存履歴" ("保存日時", "種類", "品名", "ロット", "承認者", "保存先", "NG回数") '
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (saved_at, kind, to_text(product), to_text(lot), to_text(approver) or NO_APPROVER,
             to_text(path), int(ng_count)),
        )
        return int(cur.lastrowid)


def list_history(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """保存履歴の全行を ID の順（記録した順）に返す。"""
    return _rows(conn.execute('SELECT * FROM "保存履歴" ORDER BY "ID"'))


def count_ng_saves(conn: sqlite3.Connection, product: str, lot: str) -> int:
    """同じ品名・ロットの、NG の Excel 保存（NG回数が1以上）の数。"""
    row = conn.execute(
        'SELECT COUNT(*) FROM "保存履歴" '
        'WHERE "種類" = ? AND "品名" = ? AND "ロット" = ? AND "NG回数" >= 1',
        (HIST_TYPE_EXCEL, to_text(product), to_text(lot)),
    ).fetchone()
    return int(row[0])


# ---------------------------------------------------------------
# 検査データ
# ---------------------------------------------------------------
def inspection_exists(conn: sqlite3.Connection, product: str, lot: str, ng_count: int) -> bool:
    """同じ品名＋ロット番号＋NG回数の行があるか（上書きの確認に使う）。"""
    row = conn.execute(
        'SELECT 1 FROM "検査データ" WHERE "品名" = ? AND "ロット番号" = ? AND "NG回数" = ? LIMIT 1',
        (to_text(product), to_text(lot), int(ng_count)),
    ).fetchone()
    return row is not None


def validate_registration(header: Mapping[str, Any], details: Sequence[Mapping[str, Any]]) -> list[str]:
    """DB に登録できる内容か調べ、問題の一覧を返す（問題なしなら空。細部 x）。

    header：品名・ロット番号・状態・日付・検査日時
    details：明細ごとに 検査名・判定結果・検査項目（検査値のリスト）・検査員
    """
    errors: list[str] = []
    for key in ("品名", "ロット番号"):
        value = to_text(header.get(key))
        if value == "":
            errors.append(f"・{key}が空です")
        elif len(value) > TEXT_MAX:
            errors.append(f"・{key}が {TEXT_MAX} 文字を超えています")
    if len(to_text(header.get("状態"))) > TEXT_MAX:
        errors.append(f"・状態が {TEXT_MAX} 文字を超えています")
    try:
        format_date(header.get("日付"))
    except (TypeError, ValueError):
        errors.append("・日付が正しくありません")
    try:
        format_datetime(header.get("検査日時"))
    except (TypeError, ValueError):
        errors.append("・検査日時が正しくありません")

    if not details:
        errors.append("・明細（検査）がありません")
    seen: set[str] = set()
    for detail in details:
        name = to_text(detail.get(DETAIL_NAME))
        label = name or "（検査名なし）"
        if name == "":
            errors.append("・検査名が空の明細があります")
        elif len(name) > TEXT_MAX:
            errors.append(f"・検査名「{label}」が {TEXT_MAX} 文字を超えています")
        elif name in seen:
            errors.append(f"・検査「{label}」が2つあります")
        seen.add(name)
        if normalize_ok_ng(detail.get(DETAIL_RESULT)) == "":
            errors.append(f"・「{label}」の判定が済んでいません")
        inspector = to_text(detail.get(DETAIL_INSPECTOR))
        if inspector == "":
            errors.append(f"・「{label}」に検査者印がありません")
        elif len(inspector) > TEXT_MAX:
            errors.append(f"・「{label}」の検査員が {TEXT_MAX} 文字を超えています")
        items = list(detail.get(DETAIL_ITEMS) or [])
        if len(items) > DB_MAX_ITEMS:
            errors.append(f"・「{label}」の項目が {DB_MAX_ITEMS} を超えています（DB の検査項目は{DB_MAX_ITEMS}まで）")
        for no, item in enumerate(items, start=1):
            if len(to_text(item)) > ITEM_TEXT_MAX:
                errors.append(f"・「{label}」の No.{no} が {ITEM_TEXT_MAX} 文字を超えています")
    return errors


def register_inspections(
    conn: sqlite3.Connection,
    header: Mapping[str, Any],
    details: Sequence[Mapping[str, Any]],
    ng_count: int,
    overwrite: bool = False,
    now: datetime | None = None,
) -> int:
    """明細1つを1行として登録し、登録した件数を返す。

    同じ品名＋ロット番号＋NG回数の行があるとき、overwrite が False なら DuplicateError、
    True ならその回数の行を消して登録し直す（違う NG回数の行には触れない）。
    途中で失敗したらロールバックし、何も登録しない。
    """
    errors = validate_registration(header, details)
    if errors:
        raise ValueError("DB に登録できません\n" + "\n".join(errors))

    product = to_text(header.get("品名"))
    lot = to_text(header.get("ロット番号"))
    state = _optional_text(header.get("状態"))
    day = format_date(header.get("日付"))
    inspected_at = format_datetime(header.get("検査日時"))
    registered_at = format_datetime(now or datetime.now())
    ng = int(ng_count)

    try:
        with _transaction(conn):
            if inspection_exists(conn, product, lot, ng):
                if not overwrite:
                    raise DuplicateError(
                        f"品名「{product}」ロット「{lot}」（NG回数 {ng}）はすでに登録されています")
                conn.execute(
                    'DELETE FROM "検査データ" WHERE "品名" = ? AND "ロット番号" = ? AND "NG回数" = ?',
                    (product, lot, ng),
                )
            for detail in details:
                items = [to_text(v) for v in (detail.get(DETAIL_ITEMS) or [])]
                items += [None] * (DB_MAX_ITEMS - len(items))
                conn.execute(_INSERT_INSPECTION_SQL, [
                    product, lot, state, day, inspected_at, ng,
                    to_text(detail.get(DETAIL_NAME)), normalize_ok_ng(detail.get(DETAIL_RESULT)),
                    *items,
                    to_text(detail.get(DETAIL_INSPECTOR)), registered_at,
                ])
            count = conn.execute(
                'SELECT COUNT(*) FROM "検査データ" WHERE "品名" = ? AND "ロット番号" = ? AND "NG回数" = ?',
                (product, lot, ng),
            ).fetchone()[0]
            if count != len(details):
                raise DbError(f"登録した件数が合いません（{len(details)} 件のはずが {count} 件）")
    except sqlite3.OperationalError as e:
        if _is_busy(e):
            raise DbBusyError(MSG_DB_BUSY) from e
        raise DbError(f"登録に失敗しました（何も登録されていません）\n{e}") from e
    except sqlite3.IntegrityError as e:
        raise DbError(f"登録に失敗しました（何も登録されていません）\n{e}") from e
    return len(details)
