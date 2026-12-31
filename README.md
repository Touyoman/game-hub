# HIDEOUT（ゲームハブ）

陽塔のためのゲーム情報まとめサイト。開けば知りたい情報が一画面で見れる。

## 名前

サイト名は **HIDEOUT**。背景はシンプルなネイビー地で、ネオンカラーのラインアイコン（コントローラー・マウス・モニター・PCタワー・エナドリ缶・○・×・△・□・＋）が開くたびランダムに散らばる。パネルは半透明ネイビーで、上端に水色→ピンクのネオンライン。

## レイアウト

- 上段：左40%に配信ランキング、右60%にSteam新着ゲーム
- 下段：左40%にゲームニュース、右60%を無料配布ゲームとクラファンで半分ずつ
- 各項目に下だけのページ送り（1〜5ページ）。めくるとその項目だけが変わる。

## 5つのセクション

1. **配信ランキング**（メイン）：YouTubeとTwitchの日本の配信者を、ikioi-ranking.comから取って視聴者数順に混ぜて表示。配信者名・タイトル・ゲーム名・配信者の画像（アバター）と配信サムネ・経過時間・視聴者数付き。「全部／YouTube／Twitch」の切替タブあり。5分ごとに自動更新。**Twitch・YouTubeのAPIキーは不要。**
2. **Steam新着ゲーム**：8件表示。各件に説明文・ジャンル・シングル／マルチ／協力プレイの情報・対応言語（日本語対応バッジ付き）・発売日・開発元。「全部／シングル／マルチ」の切替タブあり。シングル／マルチはSteamストアのカテゴリで判定。1時間ごとに更新。
3. **ゲームニュース**：4Gamer / AUTOMATON / Game*Spark / IGN Japan の新着記事をサムネ付きで12件。1時間ごとに更新。
4. **無料配布ゲーム**：GamerPowerからEpic・GOG・itch.io等の配布中ゲームを、終了が近い順に表示。画像・通常価格・終了日付き。「全部／シングル／マルチ」の切替タブあり。シングル／マルチ判定はSteamでタイトルが完全一致したゲームだけ行い、各行の終了日の横にも表示する。判定できないものは「全部」にだけ出す。1時間ごとに更新。
5. **ゲーミング・PC周りクラファン**：CAMPFIRE・GREEN FUNDING・Makuake・きびだんごから、PC周りガジェットを基本にPCデスクやチェアも交えて集める。達成率・現在額・支援者数・残り日数付き。1時間ごとに更新。

## PC情報について（保留中）

PC情報は画面から外して一旦保留。取得コード（`fetch_pc` など）とデータは `app.py` に残してあり、復活可能。`/api/pc` も残っているが、画面からは呼ばない。復活させるときは `templates/index.html` にセクションを戻す。

## 仕組み

- Python + FlaskのWebアプリ（`app.py`）。Railwayで動かす。
- **APIキーは一切不要。** 配信は ikioi-ranking.com（`https://ikioi-ranking.com/v/youtube` と `https://ikioi-ranking.com/v/twitch`）のページを読み取って取得する。各ページ200件の `div.livebox` から、タイトル・配信者名・アバター・配信サムネ・視聴者数・経過時間（`title` 属性の合計分数）・ゲーム名（タグの2番目）を取る。
- Steam新着：`https://store.steampowered.com/api/featuredcategories?cc=JP&l=japanese` の `new_releases`（30件）から `appdetails` で補完。カテゴリは日本語（シングルプレイヤー、マルチプレイヤー、協力プレイ、オンライン協力プレイ、PvPなど）。`supported_languages` に「日本」を含むかで日本語対応を判定。
  - ※ `https://store.steampowered.com/feeds/newreleases/`（RSS）は実測したところSteamのニュース記事フィードで、新作ゲームの一覧ではなかったため使っていない。
- ニュース：各媒体のRSSを直接読む（4Gamer、AUTOMATON、Game*Spark、IGN Japan）。ファミ通のRSSは実測で404だったため使っていない。サムネがない記事は記事ページのog:imageで補う。1媒体が死んでも他は表示される。
- 無料配布：`https://www.gamerpower.com/api/giveaways`（APIキー不要）。type=Gameだけ、終了が近い順。タイトルは「 (出所) Giveaway」の接尾辞を外す。シングル／マルチ判定はSteamの `storesearch` でタイトルが完全一致したものだけ `appdetails` で判定する。一致しないものは判定なし（「全部」にだけ出す）。
- クラファン：キーワード「ゲーミング／キーボード／マウス／ヘッドセット／コントローラー／デスク／チェア」で4情報源を並行検索し、タイトルでの関連性フィルターと除外フィルター（「ゲーミングPCを買うための支援」系など）を適用。終了したものは除外し、URLで重複除去して残り日数順に並べる。
  - CAMPFIRE：`https://camp-fire.jp/projects/search?word=キーワード` を読む。
  - GREEN FUNDING：`https://greenfunding.jp/lab/projects/search?q[title_or_planner_name_cont]=キーワード` を読む。
  - Makuake：`https://www.makuake.com/api/projects?type=keyword&keyword=キーワード&page=1&per_page=30`（JSON API）。
  - きびだんご：`https://kibidango.com/projects?keyword=キーワード` を読む。
- キャッシュ：配信5分、Steam新着・ニュース・無料配布・クラファン1時間。取得失敗時はそのセクションだけ「取得できませんでした」と出し、他のセクションは表示する。ページ全体は落ちない。偽のサンプルデータは出さない。

## ローカルでの動かし方

```bash
pip install -r requirements.txt
python app.py
# http://localhost:5000 を開く
```

APIキーは要らない。Discordのトークンも要らない。

## Railwayへの載せ方

1. このフォルダの中身をGitHubのリポジトリに上げる。
2. Railwayで新しいプロジェクトを作り、GitHubのリポジトリを選ぶ。
3. Variablesに入れるものはない（APIキー不要のため）。
4. デプロイされると公開URLができる。`railway.json` のstartコマンドでgunicornが起動する。

BarのサイトとDOORKEEPERを止めて空いたRailwayを使う予定。このアプリはDiscordと無関係。
