<p align="center">
    <img alt="AdGuardHome iOS deb Builder" src="image/AdGuard.png" width="150px" height="150px">
</p>

# AdGuardHome iOS deb Builder

AdGuard Home を脱獄 iOS 向けの .deb パッケージに組み上げる、単一ファイルのビルドスクリプトです。
公式バイナリの流用と、ソースからの Go ビルドの両方に対応します。

[English](README.md)

## 特徴

- Mach-O のプラットフォーム書き換え (macOS → iOS) と ad-hoc 再署名を内蔵し、`ldid` なしで組めます
- 脱獄 iOS で `os.Executable()` が失敗する問題への回避パッチを内蔵し、未適用のソースツリーには自動で当てます
  - スクリプトの横に `ios-fixes.patch` を置くと、そちらが優先されます
- 版・チャンネル・コミット時刻を、公式ビルドスクリプトと同じ ldflags でバイナリに刻みます
- rootless / RootHide / rootful の3形式、パッケージ ID・名前、アイコンをオプションで変更できます。デーモンの引数はパッケージ内の `daemon.args` ファイルにあり、端末上で編集できます
- パッケージのバージョンは `2.<上流タグ>` (例: AGH v1.0.1 → 2.1.0.1) になります
- 脱獄 iOS 端末上でも実行可能: node がプラットフォームを `ios` と報告する場合、フロントエンドビルドはツールチェーン向けに `darwin` を詐称し、`--ignore-scripts` でインストールし、`node_modules` 内のネイティブバイナリ (esbuild、rollup 等) を自動で iOS 向けに変換します
- iOS ホストでは、Go ツールチェーンが無い／古い場合も自動で用意します: `go.mod` が要求する版の公式 darwin/arm64 配布物をダウンロードし、バイナリを iOS 向けに変換して、スクリプト横の `go-tc/` にキャッシュします
- git が無い場合も対応します: iOS ホストでは apt で自動インストールを試み、それでも無ければ `--clean-build` は clone の代わりにソースの zip をダウンロードして展開し、iOS パッチは内蔵の diff 適用器で当てます (タグ解決は CHANGELOG にフォールバックします)

## 動作環境

- Python 3.9 以降 (追加モジュール不要)
- ソースビルド時: Go、Node.js / npm、git
- ネットワーク接続 (上流のタグ確認・リリース取得・npm ci 用)
- 脱獄 iOS 端末上でビルダーを動かす場合は、修正版の Node.js パッケージを使ってください。本家の nodejs-ios は起動スクリプトが zsh で V8 フラグを1つの引数として渡してしまい、node が起動しません: [nodejs-ios-fix](https://github.com/CrossDarkrix/nodejs-ios-fix/releases/tag/0.0.1)。node が入っていない場合は、root で実行 (または sudo が使える) ならビルダーがこのパッケージを自動で入れてから進みます。このパッケージは node 単体なので、npm はその後に apt で入れます (apt の npm は nodejs が先に無いと入りません)。

## 使い方

```sh
# 上流の最新リリースを確認し、新版があれば公式バイナリで組む
python3 build_AdGuardHome_deb.py

# 手元のソースツリーから組む
python3 build_AdGuardHome_deb.py --src <AdGuardHome source tree>

# 公式リリース zip から組む
python3 build_AdGuardHome_deb.py --zip AdGuardHome_darwin_arm64.zip [--tag vX.Y.Z]

# ローカルの tar.gz から組む
python3 build_AdGuardHome_deb.py --tarball <file> [--tag vX.Y.Z]

# 専用クローンを最新タグへ進め、パッチを当て直してソースから組む (cron 用)
python3 build_AdGuardHome_deb.py --update-src <clone dir>
```

Mac では `build.sh` (更地 clone → `--src ADG_HOME --frontend --force`) から叩く運用です。
組み上がった .deb は `dist/` に置かれます。

## オプション一覧

### ビルドモード

| オプション | 説明 |
|---|---|
| `--src <dir>` | 指定したソースツリーから Go ビルドして組む |
| `--update-src <dir>` | 専用クローンを最新タグへ移動し、パッチを当て直してソースから組む |
| `--clean-build [dir]` | ディレクトリを消して上流を新規 clone し、ソースから組む (build.sh の流れ `--src <dir> --frontend --force` を1オプション化。dir 省略時は今のディレクトリの `build/` フォルダへ clone。消すのは空ディレクトリか既存 clone のみ。deb の出力先は今のディレクトリの `dist/`) |
| `--dist <dir>` | deb の出力先フォルダを指定する (既定の出力先より優先) |
| `--zip <file>` | 公式リリース zip から組む |
| `--tarball <file>` | ローカルの tar.gz から組む |
| `--force` | 記録済みのタグでも組み直す |
| `--tag vX.Y.Z` | タグを明示する (ツリーやアーカイブから取れない場合) |
| `--frontend` | `--src` 時、Web UI を必ず作り直す (通常は資産が無い時だけ作る) |
| `--go <path>` | Go バイナリの場所 (通常は自動検出) |
| `--patch <file>` | iOS パッチの場所 (通常は横の `ios-fixes.patch`、無ければ内蔵コピー) |

### パッケージ

| オプション | 既定値 | 説明 |
|---|---|---|
| `--jailbreak <形式>[,<形式>...]` | rootless | パッケージ形式 (下記)。カンマ区切りで複数指定すると (例: `rootless,roothide`)、同じバイナリから複数形式の .deb を一回の実行で組み立てる |
| `--package-id <id>` | com.crossdarkrix.adguardhome | Package フィールドとデーモンの Label |
| `--package-name <name>` | AdGuardHome (<形式>) | Name フィールド |
| `--icon <png>` | 内蔵アイコン | 組み込むアイコンの PNG を指定して差し替え |

### パッケージ形式

| 形式 | 配置 | Architecture |
|---|---|---|
| rootless | `/var/jb` 配下 | iphoneos-arm64 |
| roothide | `/var/jb` 配下 (中身は rootless と同じ) | iphoneos-arm64e |
| rootful | プレフィックスなし | iphoneos-arm |

### デーモン引数について

デーモンの引数は、スーパーバイザーの横に置かれる `daemon.args` (`<prefix>/opt/ADG/daemon.args`) に1行1引数で書かれています。
スーパーバイザーが起動のたびに読み込むので、端末上でファイルを編集してデーモンを再起動すれば、パッケージを作り直さずに引数を変えられます。
ファイルが無い／空の場合は既定値 (`--no-check-update -w <prefix>/var/mobile/agh`) が使われます。パッケージ管理の外で自己更新しないことと、起動条件に左右されない固定の作業ディレクトリのための指定です。

## 状態ファイル

スクリプトと同じフォルダに置かれます。

- `last_tag.txt` — 最後に組んだ上流タグ
- `dist/` — 組み上がった .deb の置き場
- `auto-src/` — `--update-src` 用の専用クローン
- `fetch-failures.log` — 取得失敗の記録 (cron 運用時)

## FAQ

**YouTube の広告は消えますか？**
消えません。
YouTube は広告も動画と同じドメインから配信するので、DNS フィルタでは区別がつきません。
これはこの iOS パッケージ固有の制約ではなく、どのプラットフォームの AdGuard Home でも同じです。
YouTube 対策には uYou のような tweak が別途必要です。

## 将来案: 設定アプリ連携

theos + PreferenceLoader で設定アプリに項目 (デーモンのオン/オフ、自動更新チェックの有無など) を足す案があります。
ビルドには theos と iOS SDK が要るため Mac 側での作業になります。
やる場合は、設定バンドルを同梱する `--with-settings` オプションとして足す想定です。
デーモンの引数は編集可能な `daemon.args` ファイルに既にあるので、設定バンドルはそのファイルを書き換える形にできます。
