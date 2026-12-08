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
- rootless / RootHide / rootful の3形式、パッケージ ID・名前、アイコン、デーモン引数をオプションで変更できます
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

# ディレクトリを消して上流を新規 clone し、ソースから組む (build.sh の流れを内蔵。dir は省略可)
# 省略時は今のディレクトリの build/ へ clone し、deb は dist/ に出ます
python3 build_AdGuardHome_deb.py --clean-build [dir]
```

`build.sh` (更地 clone → `--src ADG_HOME --frontend --force`) の流れは `--clean-build` に内蔵されたので、ラッパーなしで同じことができます。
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
| `--jailbreak rootless\|roothide\|rootful` | rootless | パッケージ形式 (下記) |
| `--package-id <id>` | com.crossdarkrix.adguardhome | Package フィールドとデーモンの Label |
| `--package-name <name>` | AdGuardHome (`<形式>`) | Name フィールド |
| `--icon <png>` | 内蔵アイコン | 組み込むアイコンの PNG を指定して差し替え |
| `--daemon-args "<args>"` | `--no-check-update -w <作業dir>` | plist の ProgramArguments に焼き込む引数 |
| `--no-daemon-args` | — | 引数なし (バイナリのみ) の plist にする |

### パッケージ形式

| 形式 | 配置 | Architecture |
|---|---|---|
| rootless | `/var/jb` 配下 | iphoneos-arm64 |
| roothide | `/var/jb` 配下 (中身は rootless と同じ) | iphoneos-arm64e |
| rootful | プレフィックスなし | iphoneos-arm |

### デーモン引数について

- **iOS 16 以前 (Dopamine 等) では、引数は plist に組み込んだまま (既定) にしてください。** 作業ディレクトリの指定がないと、起動条件によっては設定の置き場が定まりません。
- 既定の引数には自己アップデートの無効化 (`--no-check-update`) が含まれます。パッケージ管理の外で勝手に更新されないためのものです。
- 引数なしの形は iOS 17 以降での実験用です。

## 状態ファイル

スクリプトと同じフォルダに置かれます。

- `last_tag.txt` — 最後に組んだ上流タグ
- `dist/` — 組み上がった .deb の置き場
- `go-tc/` — iOS ホストで自動調達した Go ツールチェーンのキャッシュ
- `auto-src/` — `--update-src` 用の専用クローン
- `fetch-failures.log` — 取得失敗の記録 (cron 運用時)