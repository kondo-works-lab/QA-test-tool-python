# QA試験 Python版（検査表ツール）

製品の検査値を入力し、基準で判定して電子印鑑を押し、検査表を Excel・PDF で保存するデスクトップアプリです。
保存と同時に結果を SQLite の DB に登録し、NG のときは報告メールの下書き（Gmail）を開きます。

Excel VBA で作った [QA試験（VBA版）](https://github.com/kondo-works-lab/QA-test-tool) を、同じ機能のまま Python で作り直しました。

---

## スクリーンショット

| 表紙 | 明細と押印 |
|---|---|
| ![表紙の画面](docs/images/cover.png) | ![明細の画面](docs/images/detail.png) |

| 管理画面 | 出力した PDF |
|---|---|
| ![管理画面](docs/images/admin.png) | ![出力した PDF](docs/images/pdf.png) |

| NG メールの下書き |
|---|
| ![NG メールの下書き](docs/images/ng_mail.png) |

※ 画面の氏名・品名・メールアドレスは架空のものです。

---

## 主な機能

- **判定と押印**：検査値を基準（以上／以下／範囲／一致）で判定し、OK欄と食い違いがなければ検査者印を押す。食い違う行・判定できない行は薄い赤で示し、押印しない
- **入力を変えたら印鑑を消す**：押印した後に検査値を書き換えると、判定と印鑑を消して押し直しを求める
- **電子印鑑**：丸印（承認者・担当者）とデータ印（検査者。日付・部署入り）の画像を Pillow で作る
- **Excel・PDF の保存**：テンプレートに書き込んで Excel を作り、LibreOffice で PDF に変換する。保存先の「Excel」「PDF」フォルダに分けて置く
- **NG のとき**：Excel・PDF の両方を `【NG】` 付きの名前で保存し（2回目からは `_2回目` …）、Gmail の作成画面を開く。**送信はしない**
- **DB への登録**：保存と同時に SQLite の「検査データ」に登録する。NG は回数ごとに別の行で残す
- **管理画面**：マスタ（品名ごとの検査と基準）・電子印鑑・設定の追加・変更・削除と、保存履歴の表示
- **LibreOffice Base との連携**：Base から DB に接続し、検査データを含む全テーブルを検索・印刷・編集できる

---

## 使った技術

| 用途 | 技術 |
|---|---|
| 言語 | Python 3.12 以上（3.13 で確認） |
| 画面 | tkinter |
| DB | SQLite（標準ライブラリの `sqlite3`、WAL 方式） |
| Excel | openpyxl |
| 印鑑の画像 | Pillow |
| PDF 変換 | LibreOffice（`soffice --headless --convert-to pdf`） |
| DB の検索・編集 | LibreOffice Base ＋ JDBC（sqlite-jdbc） |
| テスト | pytest |

---

## 動かす環境

- Windows（Windows 11 で確認）
- Python 3.12 以上
- LibreOffice（PDF の保存と Base を使うとき）
- Gmail をブラウザで使えること（NG メールの下書きを開くとき）

---

## セットアップと起動

```powershell
git clone <このリポジトリの URL>
cd qa-test-tool-python

# 仮想環境を作り、ライブラリを入れる
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt

# 起動
.venv\Scripts\python qa_test.py
```

初めて起動すると、`qa_test.py` と同じフォルダに DB（`QA試験DB.db`）が作られます。

`powershell -ExecutionPolicy Bypass -File tools\make_shortcut.ps1` を実行すると、アプリのアイコン付きのショートカットがデスクトップにでき、ダブルクリックで起動できます。

---

## 使い方の流れ

1. **準備**：表紙の「管理」を開き、電子印鑑（検査者・承認者・担当者）、マスタ（品名ごとの検査と基準）、設定（NG メールの宛先など）を登録する
2. **入力**：表紙で品名・ロット番号・状態・日付を入れる。品名に合わせて明細のタブができる
3. **押印**：明細ごとに検査値と OK欄を入れて「検査者押印」。表紙で「承認者 押印」「担当者 押印」
4. **保存**：「保存」ボタンか Ctrl+S。Excel・PDF を選び、保存先を選ぶ。DB への登録は自動で行われる

人の目で確かめた操作と結果の一覧は [docs/動作確認.md](docs/動作確認.md) にあります。

---

## LibreOffice Base との連携

Base から JDBC（sqlite-jdbc）で `QA試験DB.db` に接続すると、全テーブルを表示・検索（クエリ）・印刷・編集できます。
アプリは Base が DB を開いている間も保存できます（WAL 方式。DB が使用中のときは5秒待ってやり直します）。

接続の手順は [docs/Base接続手順.md](docs/Base接続手順.md) を見てください。

---

## テスト

```powershell
.venv\Scripts\python -m pytest
```

295件のテストがあります。テストは一時フォルダの DB とファイルを使い、ブラウザ・エクスプローラー・クリップボードは差し替えて動かします（本物の Gmail やフォルダは開きません）。

---

## フォルダ構成

```
qa-test-tool-python/
 qa_test.py         起動
 app/
  gui_cover.py      表紙画面
  gui_detail.py     明細画面
  gui_admin.py      管理画面（マスタ・電子印鑑・設定・保存履歴）
  inspection.py     表紙・明細の入力の操作（画面を使わない）
  judge.py          基準での判定（以上／以下／範囲／一致）
  stamp.py          電子印鑑の画像
  excel_out.py      Excel 出力
  pdf_out.py        PDF 変換（LibreOffice）
  save.py           保存・ファイル名（【NG】・_n回目）
  db.py             SQLite（全テーブル）
  mail.py           Gmail の下書き
  icon.ico          アプリのアイコン
 templates/検査表テンプレート.xlsx
 tools/make_shortcut.ps1  デスクトップのショートカットを作る
 tools/take_screenshots.py  README のスクリーンショットを撮る（架空のデータ・一時 DB）
 tests/             pytest
 docs/              仕様書・手順書・動作確認・スクリーンショット
 requirements.txt
```

---

## 設計で気をつけたこと

- **画面と処理を分けた**：判定・押印の条件・入力の操作・保存は画面を使わない関数にし、画面はそれを呼んで表示するだけにした。画面なしでテストできる
- **保存の途中で失敗しても壊さない**：Excel・PDF は一時ファイルに書いてから置き換える。DB への書き込みはトランザクションで行い、失敗したら元に戻す
- **保存の前に DB に書けるか確かめる**：Base が使っていて書けなければ、ファイルも保存せずに知らせる
- **メールは送らない**：下書きを開くところまでにし、送るかどうかは人が決める
- **VBA版と同じ動きにする**：判定のルール・メッセージ・ファイル名の付け方は VBA版に合わせた。変えたところは仕様書に理由と一緒に書いた

---

## ドキュメント

| ファイル | 内容 |
|---|---|
| [docs/SPEC_Python版.md](docs/SPEC_Python版.md) | Python版の仕様書（決定事項・DB の列・作る順番） |
| [docs/SPEC_DB登録.md](docs/SPEC_DB登録.md) | 元にした VBA版の仕様書 |
| [docs/Base接続手順.md](docs/Base接続手順.md) | LibreOffice Base から DB に接続する手順 |
| [docs/動作確認.md](docs/動作確認.md) | 全体の動作確認の項目と結果 |

---

## ライセンス

[MIT License](LICENSE)

作者：[kondo-works-lab](https://github.com/kondo-works-lab)
