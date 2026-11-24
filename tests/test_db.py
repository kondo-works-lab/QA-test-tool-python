"""db.py のテスト。一時フォルダの DB を使う（本番の QA試験DB.db は使わない）。"""

import sqlite3
from datetime import date, datetime

import pytest

from app import db

FIXED_NOW = datetime(2026, 11, 22, 10, 30, 0)


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "test.db", timeout=0.1)
    db.init_db(c)
    yield c
    c.close()


def header(**kwargs):
    h = {"品名": "AAA-111", "ロット番号": "S-LP999999", "状態": "量産",
         "日付": date(2026, 9, 1), "検査日時": datetime(2026, 9, 1, 13, 0, 5)}
    h.update(kwargs)
    return h


def detail(name="耐熱テスト", result="OK", items=("310", "320"), inspector="田中"):
    return {"検査名": name, "判定結果": result, "検査項目": list(items), "検査員": inspector}


def count_rows(conn, table):
    return conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]


# ---------------------------------------------------------------
# 作成
# ---------------------------------------------------------------
class TestInit:
    def test_5つのテーブルができる(self, conn):
        names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert set(db.TABLES) <= names

    def test_全テーブルに主キーがある(self, conn):
        for table in db.TABLES:
            pks = [r["name"] for r in conn.execute(f'PRAGMA table_info("{table}")') if r["pk"]]
            assert pks, table

    def test_検査データの列(self, conn):
        cols = [r["name"] for r in conn.execute('PRAGMA table_info("検査データ")')]
        assert cols == ["ID", "品名", "ロット番号", "状態", "日付", "検査日時", "NG回数", "検査名", "判定結果",
                        *db.ITEM_COLUMNS, "検査員", "登録日時"]

    def test_2回作っても壊れない(self, conn):
        db.add_stamp(conn, "田中", "品質保証課")
        db.save_settings(conn, {db.SETTING_MAIL_TO: "qa@example.com"})
        db.init_db(conn)
        assert len(db.list_stamps(conn)) == 1
        assert db.get_settings(conn)[db.SETTING_MAIL_TO] == "qa@example.com"

    def test_設定の5行が用意される(self, conn):
        assert count_rows(conn, db.T_SETTING) == 5
        assert db.get_settings(conn) == {key: "" for key in db.SETTING_KEYS}


# ---------------------------------------------------------------
# DB が使用中のとき（6.3）
# ---------------------------------------------------------------
class TestBusy:
    def test_書ける(self, conn):
        db.check_writable(conn, sleep=lambda s: pytest.fail("待たないはず"))

    def test_使用中なら5秒待ってやり直しそれでもだめなら例外(self, conn, tmp_path):
        other = db.connect(tmp_path / "test.db", timeout=0.1)
        other.execute("BEGIN IMMEDIATE")
        waits = []
        with pytest.raises(db.DbBusyError) as e:
            db.check_writable(conn, sleep=waits.append)
        assert waits == [db.BUSY_RETRY_WAIT_SEC] == [5]
        assert str(e.value) == db.MSG_DB_BUSY
        other.execute("ROLLBACK")
        other.close()

    def test_待つ間に空けばそのまま進む(self, conn, tmp_path):
        other = db.connect(tmp_path / "test.db", timeout=0.1)
        other.execute("BEGIN IMMEDIATE")
        db.check_writable(conn, sleep=lambda s: other.execute("ROLLBACK"))
        other.close()

    def test_使用中の登録は使用中の例外(self, conn, tmp_path):
        other = db.connect(tmp_path / "test.db", timeout=0.1)
        other.execute("BEGIN IMMEDIATE")
        with pytest.raises(db.DbBusyError):
            db.register_inspections(conn, header(), [detail()], 0)
        other.execute("ROLLBACK")
        other.close()
        assert count_rows(conn, db.T_INSPECTION) == 0


# ---------------------------------------------------------------
# マスタ
# ---------------------------------------------------------------
def master(product="AAA-111", inspection="耐熱テスト", **kwargs):
    row = {"品名": product, "検査名": inspection, "数": 3, "検査のルール": "以上", "基準値1": "300",
           "基準値2": "", "単位": "℃", "基準の表示": "", "備考": ""}
    row.update(kwargs)
    return row


class TestMaster:
    def test_追加と一覧はIDの順(self, conn):
        db.add_master(conn, master(inspection="耐熱テスト"))
        db.add_master(conn, master(inspection="溶融性テスト", 検査のルール="範囲", 基準値1="200", 基準値2="300"))
        rows = db.list_master(conn)
        assert [r["検査名"] for r in rows] == ["耐熱テスト", "溶融性テスト"]
        assert rows[0]["数"] == 3
        assert rows[0]["基準値2"] is None   # 空欄は NULL

    def test_品名はそろえて探す(self, conn):
        db.add_master(conn, master(product="AAA-111"))
        db.add_master(conn, master(product="BBB-222"))
        assert len(db.get_master_for_product(conn, " ａａａ－１１１ ")) == 1
        assert db.get_master_row(conn, "aaa-111", "耐熱テスト")["品名"] == "AAA-111"
        assert db.get_master_row(conn, "AAA-111", "無い検査") is None
        assert db.get_master_for_product(conn, "") == []

    def test_同じ品名と検査名は追加できない(self, conn):
        db.add_master(conn, master(product="AAA-111"))
        with pytest.raises(db.DuplicateError):
            db.add_master(conn, master(product="ａａａ－１１１"))   # そろえると同じ
        with pytest.raises(db.DuplicateError):
            db.add_master(conn, master(product="AAA-111"))
        assert count_rows(conn, db.T_MASTER) == 1

    def test_必須がなければ例外(self, conn):
        with pytest.raises(ValueError):
            db.add_master(conn, master(product=""))
        with pytest.raises(ValueError):
            db.add_master(conn, master(数=""))

    def test_変更と削除(self, conn):
        mid = db.add_master(conn, master())
        db.update_master(conn, mid, master(数="５", 基準値1="310"))
        row = db.list_master(conn)[0]
        assert row["数"] == 5 and row["基準値1"] == "310"
        db.delete_master(conn, mid)
        assert db.list_master(conn) == []

    def test_自分自身との重複にはしない_他の行とは重複(self, conn):
        a = db.add_master(conn, master(inspection="A"))
        db.add_master(conn, master(inspection="B"))
        db.update_master(conn, a, master(inspection="A", 数=4))
        with pytest.raises(db.DuplicateError):
            db.update_master(conn, a, master(inspection="B"))

    def test_無いIDは例外(self, conn):
        with pytest.raises(db.NotFoundError):
            db.update_master(conn, 999, master())
        with pytest.raises(db.NotFoundError):
            db.delete_master(conn, 999)

    def test_Baseで入った正しくない値も読める(self, conn):
        conn.execute('INSERT INTO "マスタ" ("品名", "検査名", "数", "検査のルール") VALUES (?, ?, ?, ?)',
                     ("AAA-111", "X", "abc", "大きい"))
        row = db.get_master_row(conn, "AAA-111", "X")
        assert row["数"] == "abc" and row["検査のルール"] == "大きい"


# ---------------------------------------------------------------
# 電子印鑑
# ---------------------------------------------------------------
class TestStamp:
    def test_追加変更削除(self, conn):
        a = db.add_stamp(conn, " 田中 ", "品質保証課")
        db.add_stamp(conn, "佐藤")
        assert [(r["氏名"], r["部署"]) for r in db.list_stamps(conn)] == [("田中", "品質保証課"), ("佐藤", None)]
        db.update_stamp(conn, a, "田中 一郎", "製造課")
        assert db.list_stamps(conn)[0]["氏名"] == "田中 一郎"
        db.delete_stamp(conn, a)
        assert [r["氏名"] for r in db.list_stamps(conn)] == ["佐藤"]

    def test_同じ氏名と空の氏名(self, conn):
        db.add_stamp(conn, "田中")
        with pytest.raises(db.DuplicateError):
            db.add_stamp(conn, "田中")
        with pytest.raises(ValueError):
            db.add_stamp(conn, "  ")

    def test_人数の上限なし(self, conn):
        for i in range(20):
            db.add_stamp(conn, f"検査員{i}")
        assert len(db.list_stamps(conn)) == 20

    def test_無いIDは例外(self, conn):
        with pytest.raises(db.NotFoundError):
            db.delete_stamp(conn, 1)


# ---------------------------------------------------------------
# 設定
# ---------------------------------------------------------------
class TestSettings:
    def test_保存と読み込み(self, conn):
        db.save_settings(conn, {db.SETTING_MAIL_TO: " a@example.com,b@example.com ", db.SETTING_MAIL_SUBJECT: "件名"})
        s = db.get_settings(conn)
        assert s[db.SETTING_MAIL_TO] == "a@example.com,b@example.com"
        assert s[db.SETTING_MAIL_SUBJECT] == "件名"
        assert s[db.SETTING_MAIL_CC] == ""

    def test_知らない項目は何も保存しない(self, conn):
        with pytest.raises(ValueError):
            db.save_settings(conn, {db.SETTING_MAIL_TO: "x@example.com", "BaseDBファイル": "x"})
        assert db.get_settings(conn)[db.SETTING_MAIL_TO] == ""

    def test_Baseで行が消されても全項目を返す(self, conn):
        conn.execute('DELETE FROM "設定"')
        assert set(db.get_settings(conn)) == set(db.SETTING_KEYS)


# ---------------------------------------------------------------
# 保存履歴
# ---------------------------------------------------------------
class TestHistory:
    def test_追加と一覧(self, conn):
        db.add_history(conn, db.HIST_TYPE_EXCEL, "AAA-111", "L1", "", r"C:\out\Excel\a.xlsx", 0, FIXED_NOW)
        rows = db.list_history(conn)
        assert rows[0]["保存日時"] == "2026-11-22 10:30:00"
        assert rows[0]["承認者"] == db.NO_APPROVER
        assert rows[0]["NG回数"] == 0

    def test_知らない種類は例外(self, conn):
        with pytest.raises(ValueError):
            db.add_history(conn, "Word", "AAA", "L1", "", "x")

    def test_NGのExcel保存を数える(self, conn):
        add = db.add_history
        add(conn, db.HIST_TYPE_EXCEL, "AAA-111", "L1", "", "【NG】a.xlsx", 1)
        add(conn, db.HIST_TYPE_PDF, "AAA-111", "L1", "", "【NG】a.pdf", 1)       # PDF は数えない
        add(conn, db.HIST_TYPE_EXCEL, "AAA-111", "L1", "田中", "a.xlsx", 0)      # OK は数えない
        add(conn, db.HIST_TYPE_EXCEL, "AAA-111", "L1", "", "【NG】a_2回目.xlsx", 2)
        add(conn, db.HIST_TYPE_EXCEL, "AAA-111", "L2", "", "【NG】b.xlsx", 1)     # ロット違い
        assert db.count_ng_saves(conn, "AAA-111", "L1") == 2
        assert db.count_ng_saves(conn, "AAA-111", "L9") == 0


# ---------------------------------------------------------------
# 検査データ
# ---------------------------------------------------------------
class TestValidateRegistration:
    def test_問題なし(self):
        assert db.validate_registration(header(), [detail()]) == []
        assert db.validate_registration(header(日付="2026-09-01", 検査日時="2026-09-01 13:00:05"), [detail()]) == []

    def test_表紙の問題(self):
        errors = db.validate_registration(
            header(品名="", ロット番号="L" * 101, 状態="S" * 101, 日付="2026/13/01", 検査日時=None), [detail()])
        assert errors == ["・品名が空です", "・ロット番号が 100 文字を超えています", "・状態が 100 文字を超えています",
                          "・日付が正しくありません", "・検査日時が正しくありません"]

    def test_明細の問題(self):
        errors = db.validate_registration(header(), [
            detail(name="A", result="", inspector=""),
            detail(name="B", items=["1"] * 11),
            detail(name="C", items=["x" * 21]),
            detail(name="C"),
        ])
        assert errors == [
            "・「A」の判定が済んでいません",
            "・「A」に検査者印がありません",
            "・「B」の項目が 10 を超えています（DB の検査項目は10まで）",
            "・「C」の No.1 が 20 文字を超えています",
            "・検査「C」が2つあります",
        ]

    def test_明細なし(self):
        assert db.validate_registration(header(), []) == ["・明細（検査）がありません"]

    def test_境界の値はOK(self):
        assert db.validate_registration(
            header(品名="P" * 100), [detail(items=["x" * 20] * 10, inspector="N" * 100)]) == []


class TestRegister:
    def test_登録(self, conn):
        n = db.register_inspections(conn, header(), [detail(), detail(name="抜き取り", result="ok", items=["C"])],
                                    0, now=FIXED_NOW)
        assert n == 2
        rows = conn.execute('SELECT * FROM "検査データ" ORDER BY "ID"').fetchall()
        assert rows[0]["日付"] == "2026-09-01"
        assert rows[0]["検査日時"] == "2026-09-01 13:00:05"
        assert rows[0]["登録日時"] == "2026-11-22 10:30:00"
        assert [rows[0]["検査項目1"], rows[0]["検査項目2"], rows[0]["検査項目3"]] == ["310", "320", None]
        assert rows[1]["判定結果"] == "OK"
        assert rows[1]["検査員"] == "田中"
        assert db.inspection_exists(conn, "AAA-111", "S-LP999999", 0)
        assert not db.inspection_exists(conn, "AAA-111", "S-LP999999", 1)

    def test_登録できない内容なら何もしない(self, conn):
        with pytest.raises(ValueError, match="DB に登録できません"):
            db.register_inspections(conn, header(), [detail(inspector="")], 0)
        assert count_rows(conn, db.T_INSPECTION) == 0

    def test_同じ回数があれば上書き確認が必要(self, conn):
        db.register_inspections(conn, header(), [detail()], 0)
        with pytest.raises(db.DuplicateError):
            db.register_inspections(conn, header(), [detail(items=["999"])], 0)
        assert conn.execute('SELECT "検査項目1" FROM "検査データ"').fetchone()[0] == "310"

    def test_上書きは同じNG回数の行だけ(self, conn):
        db.register_inspections(conn, header(), [detail(result="NG"), detail(name="B", result="NG")], 1)
        db.register_inspections(conn, header(), [detail(result="NG")], 2)
        db.register_inspections(conn, header(), [detail(result="OK", items=["400"])], 1, overwrite=True)
        rows = conn.execute('SELECT "NG回数", "検査名", "検査項目1" FROM "検査データ" ORDER BY "NG回数", "ID"').fetchall()
        assert [tuple(r) for r in rows] == [(1, "耐熱テスト", "400"), (2, "耐熱テスト", "310")]

    def test_途中で失敗したらロールバックして元の行が残る(self, conn):
        db.register_inspections(conn, header(), [detail()], 0)
        conn.execute("""
            CREATE TRIGGER fail_insert BEFORE INSERT ON "検査データ"
            WHEN NEW."検査名" = 'FAIL' BEGIN SELECT RAISE(ABORT, 'テスト用の失敗'); END
        """)
        with pytest.raises(db.DbError, match="何も登録されていません"):
            db.register_inspections(conn, header(), [detail(items=["999"]), detail(name="FAIL")], 0, overwrite=True)
        rows = conn.execute('SELECT "検査名", "検査項目1" FROM "検査データ"').fetchall()
        assert [tuple(r) for r in rows] == [("耐熱テスト", "310")]
        assert not conn.in_transaction

    def test_呼び出し側のトランザクションの中なら任せる(self, conn):
        conn.execute("BEGIN IMMEDIATE")
        db.register_inspections(conn, header(), [detail()], 0)
        db.add_history(conn, db.HIST_TYPE_DB, "AAA-111", "S-LP999999", "", "x.db")
        conn.execute("ROLLBACK")
        assert count_rows(conn, db.T_INSPECTION) == 0
        assert count_rows(conn, db.T_HISTORY) == 0


def test_本番のDBパスはフォルダ直下():
    assert db.DEFAULT_DB_PATH.name == "QA試験DB.db"
    assert db.DEFAULT_DB_PATH.parent.joinpath("app", "db.py").exists()


def test_大文字小文字だけ違う検査名は重複_段階2(tmp_path):
    c = db.connect(tmp_path / "t.db", timeout=0.1)
    db.init_db(c)
    db.add_master(c, master(inspection="abc"))
    with pytest.raises(db.DuplicateError):
        db.add_master(c, master(inspection="ABC"))
    other = db.add_master(c, master(product="BBB", inspection="ABC"))   # 品名が違えば良い
    assert other > 0
    c.close()


def test_氏名から電子印鑑を探す_段階3(tmp_path):
    c = db.connect(tmp_path / "t.db", timeout=0.1)
    db.init_db(c)
    db.add_stamp(c, "田中", "品質保証課")
    assert db.get_stamp(c, " 田中 ")["部署"] == "品質保証課"
    assert db.get_stamp(c, "佐藤") is None
    c.close()
