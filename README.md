# MYHP — Haruki Yasui Personal Website

https://harupen26.github.io/MYHP/ (GitHub Pages, main ブランチから自動デプロイ)

## 構成

| パス | 内容 |
|---|---|
| `index.html` | トップページ（プロフィール写真・Career & Milestones・連絡先） |
| `publications.html` / `portfolio.html` / `aboutme.html` / `hobby.html` | 各ページ |
| `css/style.css` | 全ページ共通スタイル |
| `images/profile.jpg` | プロフィール写真（800×800、円形200pxで表示） |
| `docs/CV.pdf` | CV（**直接編集しない** — `cv/cv.tex` から自動生成） |
| `cv/cv.tex` | CV の LaTeX ソース（編集して push すると Actions が docs/CV.pdf を自動更新） |

## 更新の仕方

- **CV**: `cv/cv.tex` を編集して push（詳細は [cv/README.md](cv/README.md)）
- **経歴 (トップページ)**: `index.html` の Career & Milestones の `<li class="career-item">` を追加・編集。
  CV を更新したら、対応する項目をこちらにも反映するのを忘れずに
- **プロフィール写真**: 正方形にトリミングした画像を 800×800 に縮小して `images/profile.jpg` に上書き
- **Portfolio**: `portfolio.html` の `.portfolio-grid` の先頭に新しいカードを追加。新しいプロジェクトほど左上に表示する
- push すれば GitHub Pages が数分で自動反映

## Private Lab

- `/lab/` は試作一覧。`/lab/#<slug>` は解除後に指定した試作を開く。ページを離れるか Lock を押すと再ロック。公開されているのはロック画面と暗号化ファイルで、サーバーによる本人認証はない。パスワードはリポジトリに保存しない。機密情報・認証情報を入れないこと。
- リポジトリ直下で Node.js 20 以降を使う。現在の一覧は `node tools/lab.mjs list`。パスワードは端末のプロンプトに入力。
- 追加・差し替えはリポジトリの**外**に自己完結したHTML、任意の16:9 PNG、以下のような project.json を用意。信頼できる自作アプリだけを入れる。同じ id は更新、新しい id は先頭に追加。

```json
{"id":"my-demo","title":"My Demo","description":"Short summary.","tags":["Textiles"],"app":"index.html","cover":"cover.png"}
```

`node tools/lab.mjs add ../my-demo/project.json` を実行し、変更された `lab/vault.json` だけを確認して commit / push。秘密の元ファイルは追跡対象にしない。

### 完成したカードを一般公開する場合だけ

作業ツリーをクリーンにし、公開許可と HTML に含まれる全データを確認。次のコマンドはカードを公開Portfolioの先頭に移し、同じ slug の予告枠を置き換え、**平文のアプリ**を生成する。自動 push はしない。

```sh
node tools/lab.mjs publish my-demo --make-public
git status --short
git add portfolio.html lab/vault.json my-demo/index.html
git diff --cached --stat
```

my-demo を対象の id に置換。差分を確認してから commit し main に push すると Pages に反映される。
