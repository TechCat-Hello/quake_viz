# 都道府県別　地震可視化アプリ

[![Tests](https://github.com/TechCat-Hello/quake_viz/actions/workflows/test.yml/badge.svg)](https://github.com/TechCat-Hello/quake_viz/actions/workflows/test.yml)

## プロジェクト概要
日本全国・都道府県別の地震データを検索・可視化できるDjango製Webアプリです。  
USGS Earthquake API（アメリカ地質調査所の地震データAPI）を利用し、  
ユーザー登録・検索履歴管理機能も搭載しています。  
マップ表示とCSV/Excel形式でのダウンロードが可能です。


## 特徴
- ユーザー登録 / ログイン / ログアウト
- 地震データを条件（年・地域・マグニチュード値）で検索
- 地図上へのプロット（Leaflet.js）
- 結果一覧のテーブル表示
- ページネーション対応
- CSV / Excelファイルでのデータ出力
- 過去の検索履歴表示・削除
- レスポンシブ対応（スマートフォンでも快適利用）
- USGS Earthquake APIから最新データ取得

## デプロイ先URL
https://quake-viz.onrender.com

## デモユーザーでのログイン方法

このアプリでは**新規登録機能は無効化されています**。

以下のデモユーザー情報を使用してログインしてください：

- **ユーザー名**: `demo_user`
- **パスワード**: `Demo2025!`

> ※ セキュリティ対策のため、閲覧権限はこのデモユーザーのみに限定されています。

## 使用技術
- Python / Django
- HTML / CSS / Bootstrap
- JavaScript / Leaflet.js / SheetJS
- SQLite3（デフォルトDB）
- Render（デプロイ）

## 画面イメージ
### ログイン画面
![login](screenshots/login.png)
<br><br>
### 検索フォーム
![form](screenshots/form.png)
<br><br>
### 検索結果（地図 + 表）
![results](screenshots/results.png)
<br><br>
### マイページ（検索履歴）
![results](screenshots/mypage.png)
<br><br>
## 開発環境
- Python 3.11.2
- Django 5.2
- Bootstrap 5
- requests

## 環境変数の設定
このアプリでは、秘密情報や接続設定を .env ファイルで管理しています。  
プロジェクトルートに .env ファイルを作成し、以下のように記述してください： 

```bash
DEBUG=True  # 本番では必ず False にしてください
SECRET_KEY=your-secret-key-here
ALLOWED_HOSTS=127.0.0.1,localhost
DATABASE_URL=sqlite:///db.sqlite3  # 開発用

# メール送信設定（本番環境で使用する場合）
EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend
EMAIL_HOST=smtp.gmail.com
EMAIL_PORT=587
EMAIL_USE_TLS=True
EMAIL_HOST_USER=your_email@gmail.com
EMAIL_HOST_PASSWORD=your_app_password  # Gmailのアプリパスワードなど
DEFAULT_FROM_EMAIL=your_email@gmail.com
```
※ .env ファイルはセキュリティのため Git に含まれていません。  
必要に応じて .env.example を参考にしてください（同梱されています）。


## セットアップ方法
1.リポジトリをクローン
```bash
git clone https://github.com/TechCat-Hello/quake_viz.git
cd quake_viz
```

2.仮想環境を作成・有効化
```bash
python -m venv venv
source venv/bin/activate  # Windowsの場合: venv\Scripts\activate
```

3.依存パッケージをインストール
```bash
pip install -r requirements.txt
```

4.マイグレーション実行
```bash
python manage.py migrate
```

5.開発サーバー起動
```bash
python manage.py runserver
```

6.ブラウザでアクセス  
http://127.0.0.1:8000/ にアクセス  
  
## 工夫した点
- **リアルタイム性の重視**：地震データを自前のDBに保存せず、検索のたびにUSGS Earthquake APIから直接取得する設計にした。データの二重管理を避けつつ、常に最新の地震情報を表示できる。
- **セキュリティを考慮した公開範囲の制限**：ポートフォリオとして誰でもアクセスできる状態で公開するため、新規登録機能をあえて無効化し、閲覧用のデモアカウントのみでログインできるようにした。
- **依存パッケージの継続的なアップデート**：GitHubのDependabotセキュリティアラートのメール通知をきっかけに、Django・requests・sqlparse等でCVEが報告されるたびにバージョンアップ対応を実施（コミット履歴参照）。
- **都道府県の絞り込みをポリゴン判定に置き換え**：当初は都道府県ごとに手入力した緯度経度の矩形で絞り込んでいたが、矩形が県の形とずれるため取りこぼしや隣接県の混入があった（例：旧「大阪府」の矩形は lat 34.6-34.8 / lon 135.4-135.6 しかなく、2018年大阪府北部地震の震源がどの県の矩形にも入らなかった）。境界ポリゴン（約240KB）を同梱し、レイキャスティング法による point-in-polygon 判定に置き換えた。**APIに渡す矩形もポリゴンから計算するようにして、手入力の座標表そのものを無くした**（＝同種のずれが構造的に起きない）。新しい依存パッケージは追加していない。
- **「○○県沖」を取りこぼさない判定ルール**：日本の地震は海域で起きるものが多く、陸地ポリゴン内だけに絞ると千葉県東方沖・宮城県沖などが丸ごと消える（千葉県は10年分で396件→160件）。一方、単純に距離で30km広げると隣接県の内陸まで吸い込む。そこで「**どれかの県の陸地ポリゴン内ならその県。どの県にも入らない（＝海上）場合のみ、最も近い県が30km以内ならその県の沖とみなす**」という2段階の判定にした。陸上判定を先に行うので内陸のはみ出しは構造的にゼロで、かつ各震源は最大1県にしか属さない。
- **件数上限による「静かな取りこぼし」を可視化した**：USGS APIへのリクエストは1回2,000件が上限で、取得順が時刻順だったため、件数の多い年（2011年は該当5,776件）では**新しい2,000件しか残らず1〜3月が丸ごと欠落**していた。本震とその余震群が表示されないのに、画面上は正常に見えてしまう状態だった。取得順をマグニチュード順に変えて重要な地震が残るようにし、**表示は取得後に時刻順へ並べ直して従来の見え方を維持**。さらにマグニチュード順にすると今度は「利用者が指定した最小マグニチュードが黙って切り上がる」（M3.0指定に対し実際はM4.7以上のみ）という別の分かりにくさが生じるため、打ち切りが起きたときだけ総件数を問い合わせて「約5,776件のうちマグニチュードの大きい2,000件（M4.7以上）を表示中」と画面に明示するようにした。総件数の問い合わせは打ち切り時のみ行うので、通常の検索で余分なリクエストは発生しない。
- **初期値がM7超の地震を隠していた問題を修正**：マグニチュード上限の初期値が7.0だったため、**2011年東北地方太平洋沖地震（M9.1）や2024年能登半島地震（M7.5）など、過去25年で34件あるM7超の地震が初期状態ではひとつも表示されなかった**。しかも件数を抑える効果はほぼ無く（2011年で5,776件→5,771件）、デメリットだけが残っていたため初期値を10.0に変更。フォームとビューで初期値を二重に持っていたのも定数へ統合した。
- **外部データを鵜呑みにせず検証した**：境界データを入れ替えたあと、県庁所在地47件に加えて主要な離島47件が正しい都道府県に判定されるかを検証した。その結果、採用した Natural Earth が**奄美群島（人口約6万人）を沖縄県として収録している誤り**を発見し、該当する6つのリングを鹿児島県へ移す補正を入れた。県庁所在地だけの検証では気づけない誤りだった。
- **回帰防止の仕組み化**：検索・履歴保存まわりの挙動と、上記のポリゴン判定・データ補正をテストコードで担保し、GitHub Actionsで push / PR 時に自動実行する体制を整備。

## 苦労した点
- 地図タイル（Leaflet.jsの表示元）が本番運用中に複数回アクセスブロックされ、OpenStreetMap → CartoDB → OpenStreetMap → Esri と表示元を切り替える対応に追われた（コミット履歴参照）。

## 今後の課題
- **小さな離島の判定**：境界データは 1:10m 解像度のため、面積の小さい離島は収録されていません。収録されていない島の震源は「海上」として扱われ、最も近い県に寄せられます。検証した47島のうち3島がこれに該当しました（神島→愛知県と判定、直島→岡山県と判定、見島→どの県にも属さないと判定）。本土から30km以上離れた小島を正しく扱うには、より高解像度の境界データが必要です。
- **海岸線の簡略化**：同じ理由で海岸線も数百メートル単位で簡略化されているため、海岸ぎりぎりの震源はまれに海域側として判定されます（海域マージン30kmの範囲内なら結果には含まれます）。

## データの出典
- **地震データ**：[USGS Earthquake Catalog API](https://earthquake.usgs.gov/fdsnws/event/1/)（アメリカ地質調査所）
- **都道府県境界データ**：[Natural Earth](https://www.naturalearthdata.com/) 1:10m Admin 1 – States, Provinces（パブリックドメイン）より日本の47都道府県を抽出し、座標を小数第4位（約11m）に丸めて `quake/data/prefectures.json` として同梱（約240KB / 約12,700頂点）
  - 元データは**奄美群島（喜界島・奄美大島・加計呂麻島・徳之島・沖永良部島・与論島）を沖縄県として収録している**ため、同梱時に鹿児島県へ移す補正を入れています。27N以北でも硫黄鳥島・伊平屋島は実際に沖縄県なので移していません。この補正は `quake/tests.py` のテストで固定しています。
- **地図タイル**：Esri / OpenStreetMap contributors

## License
This project is licensed under the MIT License.    
See the [LICENSE](LICENSE) file for details.
  
## Author
- TechCat (GitHub: [TechCat](https://github.com/TechCat-Hello))




