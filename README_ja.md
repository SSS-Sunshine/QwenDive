<h1 align="center"><img src="assets/hero.svg" width="100%" alt="QwenDive · 千跃"></h1>

<p align="center">
  <a href="https://github.com/SSS-Sunshine/QwenDive/releases"><img src="https://img.shields.io/github/downloads/SSS-Sunshine/QwenDive/total?style=flat-square&label=Downloads&color=0284C7" height="24" alt="総ダウンロード数"></a>
  <a href="https://huggingface.co/Qwen/Qwen4-35B-A3B-FP8"><img src="assets/model-weights.svg" height="24" alt="Hugging Face · Qwen4-35B-A3B-FP8"></a>
  <a href="https://www.bilibili.com/video/BV19vSJz9ERh"><img src="assets/bilibili.svg" height="24" alt="Bilibili デモ"></a>
  <a href="README.md"><img src="assets/lang-en.svg" height="24" alt="English"></a>
  <a href="README_zh.md"><img src="assets/lang-zh.svg" height="24" alt="简体中文"></a>
  <img src="assets/lang-ja-active.svg" height="24" alt="日本語">
</p>

**QwenDive は、いつでも割り込める Windows コパイロットです。** `Alt+D` を押してボタンを丸で囲み、その機能を質問してください。QwenDive がボタンの横に説明を表示します。タスクの実行中でも、対象を訂正したり、停止を指示したり、次のステップをキューに追加したりできます。

| 特長 | 仕組み |
| --- | --- |
| 動作中も会話できる | オンデバイス認識が中国語と英語を常に聞き取り、発話途中の部分プリフィル、最大 8 本の並列推論レーンへの自動スケール（`QWENDIVE_MAX_LANES`）、レーン間の共有コンテキスト（`SharedDuplexContext`）に対応しています。そのため、別のタスクが操作やストリーミングを行っている間も新しい質問ができます。 |
| Windows パワーユーザー向け OS インターフェース | 高レベルのセマンティックプリミティブ（Windows 内蔵の WinRT OCR による `click_text`、`window_op`、`browser_op`、`system_op` / `ms-settings:*`）、ローカルのスタートメニューからのアプリ検出、アプリごとに動的に読み込まれる Windows スキルプレイブック、Alt+Tab 相当の前面アクティブ化、ワンクリックの UAC 昇格を備えた UIPI 検出により、無改変のオープンウェイト VLM が Windows を確実に操作できるようにします。 |
| 日常的な操作ではモデルを省略 | ローカルアプリや Web サイトの起動、電卓のキー入力、音量、設定 URI、スクロールなどのショートカットは、Windows がローカルで処理します。 |
| コントロールを指し示す | Qwen4 が 1080p 映像を、Windows UI Automation ツリーおよびネイティブ WinRT OCR の単語スパンによるグラウンディングと組み合わせます。映像と制御は、1 つの TCP ポート 8151 上で別々の WSS 接続を使用します。 |
| 連続入力とドラッグ | 時間制限付きのキーボード／マウスの長押し、滑らかなドラッグ、相対マウス移動に対応し、フォーカス喪失時、タイムアウト時、緊急時にはキーを自動的に解放します。 |

**フィードバックと回帰テストハーネス** オーブまたはトレイアイコンを右クリックして *Local Feedback* を開くと、失敗や音声による訂正を記録し、繰り返し発生する問題のカテゴリを確認し、ユーザーの生データを含まないサニタイズ済みの下書きをエクスポートできます。[docs/DESKTOP_FEEDBACK_zh.md](docs/DESKTOP_FEEDBACK_zh.md) を参照してください。

**プライバシー** クライアントはトレイ内でスリープ状態で起動します。起動中は、画面をあなたのゲートウェイにストリーミングします。`QWENDIVE_DEV_CAPTURE_MEDIA=1` を設定して生の診断データをゲートウェイと共有しない限り、マイク音声は PC 内に留まります。モデルへのリクエストには、文字起こし、ウィンドウとコントロールの詳細、話者スコア、最近のアクティビティの要約が含まれます。

[コールアウトのプレビュー](assets/callout_preview.png) · [アーキテクチャとベンチマーク（中国語）](docs/ARCHITECTURE.md) · [マルチレーン全二重](docs/FULL_DUPLEX.md) · [マルチユーザーベータのホスティングとポータブルクライアント（中国語）](docs/MULTI_USER_BETA_zh.md) · [時間指定入力と相対入力](docs/INPUT.md) · [MIT ライセンス](LICENSE)

## 無料ベータトライアルとコミュニティグループ（セットアップ不要のインストーラー）

Python のインストールや GPU のレンタルなしで **QwenDive** を試してみませんか？ [**GitHub Releases（最新版）**](https://github.com/SSS-Sunshine/QwenDive/releases/latest)からパッケージ済みのインストーラーをダウンロードし（独立した Python 3.11 ランタイム、オンデバイスの SenseVoice/Silero ONNX モデル、FFmpeg、8 スレッドの高速インストール、内蔵の自動アップデーターを同梱）、初回起動時に下記の**定期更新される公開トライアルコード**のいずれかを貼り付けてください。または、**⚙️ Advanced Settings** をクリックして、ご自身の Alibaba Cloud DashScope / OpenAI 互換 API キーを使用することもできます。

- **Windows 10/11 (x64)**: `QwenDive-Beta-Setup-v*-Win64.exe` をダウンロードします（8 スレッドの高速な単一ファイルウィザード、管理者 UAC 不要、今後のリリースに自動更新）。
- **Ubuntu (x64, X11)**: `qwendive-beta_*_amd64.deb` をダウンロードします（`sudo apt install ./qwendive-beta_*_amd64.deb`）。
- **macOS 14+ (Apple Silicon)**: Releases ページと [macOS ガイド](macos/qt/README.md)を参照してください（スタンドアロン `.dmg` のビルダーは `scripts/build_beta_macos.sh` にあります）。

### 🎫 定期更新される公開トライアルコード（`2027-01-13` まで有効、使用量無制限）

> コードは定期的に更新されます。各コードは最大 4 台の同時接続デバイスと 3 本の並列レーンに対応しています。あるコードの枠が埋まっている場合は、下記の別のコードをお試しください。
>
> | 枠 | 公開トライアルコード | 有効期限 | 利用枠 |
> | :--- | :--- | :---: | :---: |
> | `pub-01` | `qd-pub-bJJ3zRBIxBOXnNEP` | `2027-01-13` | トライアル期間中は無制限 |
> | `pub-02` | `qd-pub-At-V8pXlY9vmaZre` | `2027-01-13` | トライアル期間中は無制限 |
> | `pub-03` | `qd-pub-x_ZrSBxvtRUll4FR` | `2027-01-13` | トライアル期間中は無制限 |
> | `pub-04` | `qd-pub-ZHlwkoC7_Sf-z65Y` | `2027-01-13` | トライアル期間中は無制限 |
> | `pub-05` | `qd-pub-QQkUKOs_2Ucskeqk` | `2027-01-13` | トライアル期間中は無制限 |

### ✉️ 継続利用 / お問い合わせとコミュニティ

- **更新、個人用招待コード、フィードバック**: **[yangguang.sun@outlook.com](mailto:yangguang.sun@outlook.com)** までメールでご連絡ください（件名: `[QwenDive Trial]`）。
- **QQ コミュニティグループ**: **`1135886453`**（QR コードをスキャンするかグループ番号を検索すると、最新のトライアルコードの入手やフィードバックができます）:

<p align="center"><img src="assets/qq-group-qr.jpg" width="240" alt="QwenDive オープンソーストライアル QQ グループ 1135886453"></p>

## [v0.5.0](https://github.com/SSS-Sunshine/QwenDive/releases/tag/v0.5.0) の新機能

- **マルチユーザー対応ホスト型ゲートウェイと招待コード管理**: `server/access_control.py` と `server/beta_admin.py` を追加しました（ホットリロードされる `invites.json`、有効期限／1 日あたりの利用枠／RPM／最大デバイス数／レーン数を設定できるユーザーごとの招待コード、コマンド 1 つでの無制限モードと即時失効）。`server/gateway.py`（`v5.4.0`）を、**32 の同時セッション**、**同時実行数 16 の公平な VLM セマフォスケジューリング**、128 接続のプーリング、アイドルセッションの回収（`4408`）、ユーザー間の厳格なセッション／映像の分離に対応させ、`/api/beta/verify` と `/api/admin/*` エンドポイントも追加しました。
- **セットアップ不要のクロスプラットフォーム版ベータパッケージとオンボーディング**: 初回起動時の招待コード有効化ダイアログ `client/beta_onboarding.py` と、読み取り専用のインストールディレクトリに対応する `~/.qwendive/.env` を追加しました。単一ファイルの Windows セットアップ `.exe` インストーラー（コンソールを表示しないネイティブの `QwenDive.exe` と `QwenDive配置中心.exe` を含む `QwenDive-Beta-Setup-Win64.exe`）、Ubuntu 用 `.deb`/`.tar.gz` ビルダー（`scripts/build_beta_ubuntu.sh`）、再配置可能な Apple Silicon macOS 用 `.dmg` ビルダー（`scripts/build_beta_macos.sh`）、3 つの OS に対応した GitHub Actions ワークフローテンプレート（`scripts/ci/build-beta-installers.yml`）を提供します。[docs/MULTI_USER_BETA_zh.md](docs/MULTI_USER_BETA_zh.md) を参照してください。

> 過去のリリースのハイライト: [v0.4.0](https://github.com/SSS-Sunshine/QwenDive/releases/tag/v0.4.0)（ビジュアル設定センター、プラグイン可能な ASR/VAD、サーバー側ニューラル TTS、macOS MLX/16:10 の精度） · [v0.3.1](https://github.com/SSS-Sunshine/QwenDive/releases/tag/v0.3.1)（「名前を付けて保存」と長期タスクの信頼性、macOS ローカルモードと Ubuntu X11 クライアント） · [v0.3.0](https://github.com/SSS-Sunshine/QwenDive/releases/tag/v0.3.0)（GPU 不要のクラウド API、BBox による丸囲みと自己検証） · [v0.2.0](https://github.com/SSS-Sunshine/QwenDive/releases/tag/v0.2.0)（自動 8 レーン全二重と Windows OS インターフェース）。

## パフォーマンス

プロジェクトのテストでは、Windows ノート PC の CPU での文字起こしに **80～240 ms** かかりました。ウォーム状態での 1080p の計画ステップは、48 GB の RTX 4090 GPU 2 基で **550～1,100 ms** でした。これらは段階ごとの測定値です。ネットワークやタスクの複雑さも応答時間に影響します。

## クイックスタート

両方のマシンにリポジトリをクローンし、Python 3.10～3.12 を使ってプロジェクトのルートから以下の手順を実行してください。

```bash
git clone https://github.com/SSS-Sunshine/QwenDive.git
cd QwenDive
```

### Linux サーバー

Qwen4 に対応した vLLM を別途インストールしてください。ランチャーはデフォルトで [Hugging Face](https://huggingface.co/Qwen/Qwen4-35B-A3B-FP8) から重みを読み込みます。ローカルのコピーを使用するには `MODEL_PATH` を設定します。

```bash
cp .env.example .env
# Set a strong random QWENDIVE_TOKEN in .env
pip install -r requirements-server.txt
./server/scripts/serve_qwen4_vlm.sh 0,1 8145 2 32768
# Start the gateway in a second terminal from the repository root
./server/scripts/start_gateway.sh 8151 0.0.0.0
```

### Windows 10 / 11 · PowerShell

```powershell
Copy-Item .env.example .env
# In .env, replace YOUR_SERVER_HOST and set the same QWENDIVE_TOKEN
pip install -r requirements-client.txt
winget install Gyan.FFmpeg
python scripts/download_models.py
.\client\start_qwendive.bat
```

トレイアイコンをクリックすると、起動またはスリープを切り替えられます。右クリックすると、聞き取りと承認の設定が表示されます。`.env` を手動で編集したくない場合は、`.\client\open_settings.bat` をダブルクリックするか（またはトレイメニュー／コンソール／`python -m client.settings_ui` から **⚙️ Visual Settings Center** を開いて）、プリセットの選択、入力項目の検証、接続テストを手軽に行えます。`Esc` を押すと注釈の消去や操作の停止ができます。ポインターを画面の左上隅に移動しても停止できます。

Windows でデモを録画するには、トレイアイコンまたはフローティングオーブを右クリックし、**Show QwenDive in screenshots and recordings** を有効にします。これにより、ビジョンモデルからもオーブ、注釈、コンソール、更新バナーが見えるようになります。このオプションはデフォルトでオフになっており、設定は再起動後も保持されます。

### GPU 不要のクイックスタート · クラウド API（Alibaba Cloud Bailian / DashScope および OpenAI 互換）

GPU サーバーがない場合は、`.env` の接続先を DashScope（`qwen3.8-flash`、`qwen3-vl-plus`）または任意の OpenAI 互換ビジョン API に直接設定し、1 台の Windows マシンですべてを実行できます。

```powershell
copy .env.example .env
# In .env, set:
#   QWENDIVE_SERVER=ws://127.0.0.1:8151/ws/skydive-native
#   QWENDIVE_VLLM_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
#   QWENDIVE_VLLM_MODEL=qwen3.8-flash
#   QWENDIVE_API_KEY=sk-your-dashscope-api-key
pip install -r requirements-client.txt -r requirements-server.txt
python scripts/download_models.py
.\server\scripts\start_gateway_win.bat   # Start local 0-GPU gateway
.\client\start_qwendive.bat              # Start tray client
```

### プラグイン可能なエッジ ASR / VAD バックエンド（`.env` で切り替え、コード変更不要）

Windows クライアントの音声フロントエンドは、以前は SenseVoice-Small int8 + Silero VAD に固定されていました。
現在はプラグイン可能なバックエンド層（issue #8）になり、すべて `.env` で切り替えられます。

| `QWENDIVE_ASR_BACKEND` | エンジン | ハードウェア | 備考 |
|---|---|---|---|
| `sherpa`（デフォルト） | SenseVoice-Small int8 (sherpa-onnx) | CPU、VRAM 不要 | 1 発話あたり約 40～140 ms、完全オフライン。`TECH_HOMOPHONE_MAP` による同音異義語の補正を、このバックエンド専用の補助として維持 |
| `faster-whisper` | faster-whisper `large-v3`（デフォルト） | CPU int8 または GPU fp16 | ローカルのスナップショットには `QWENDIVE_WHISPER_MODEL_DIR` を使用。それ以外の場合は重みを自動ダウンロード |
| `qwen3-asr` | Qwen3-ASR-0.6B / 1.7B | GPU (bf16) | 中国語／英語のコードスイッチングと技術用語に最適。独立した `pip install -U qwen-asr` 環境と重みが必要（`huggingface-cli` / ModelScope、`scripts/download_models.py` の出力を参照） |
| `cloud` | OpenAI 互換の `/audio/transcriptions`（DashScope を含む） | 不要 | `QWENDIVE_API_KEY` を再利用。GPU のないユーザーもすぐに高精度の ASR を利用可能 |
| `funasr` / `firered` | Fun-ASR-Nano / FireRedASR2 | — | 予約枠: コードパスとドキュメントのみで、重みは未同梱 |

```powershell
# Example: Qwen3-ASR on a local GPU
# .env:
#   QWENDIVE_ASR_BACKEND=qwen3-asr
#   QWENDIVE_QWEN3_ASR_MODEL_DIR=client/models/Qwen3-ASR-1.7B
#   QWENDIVE_QWEN3_ASR_DEVICE=cuda:0
python scripts/asr_backend_smoke.py --backend qwen3-asr --audio some_sample.wav   # verify before use
```

VAD も同様に分離されています。`QWENDIVE_VAD_BACKEND=silero`（デフォルト、280 ms 級の低レイテンシ、
`QWENDIVE_VAD_THRESHOLD` / `QWENDIVE_VAD_MIN_SILENCE` で調整可能）または `energy`（依存関係のない
RMS フォールバック）を選択できます。適応型の声紋ロックと AED ゲーティングは、すべての ASR バックエンドで動作します。

### macOS 14+ · Apple Silicon（実験的）

```bash
cp .env.example .env
# In .env, replace YOUR_SERVER_HOST and set the same QWENDIVE_TOKEN
pip install -r requirements-macos.txt
python scripts/download_models.py
bash macos/qt/build.sh --native-only
python -m client.qwendive_app
```

インターフェースと音声操作の流れは Windows クライアントと同じです。初回使用時は、起動する前に 仅画圈指路（指し示すだけで、操作は行わない）にチェックを入れてください。権限、相違点、パッケージ化については [macOS ガイド](macos/qt/README.md)を参照してください。

## 謝辞

Qwen · vLLM · XGrammar · sherpa-onnx · SenseVoice · Silero VAD · 3D-Speaker · OpenAI Skydive · MiniSkydive · OpenSkydive · FlashCUA · Agent S2 · StructAgent

## Star 履歴

<a href="https://star-history.com/#SSS-Sunshine/QwenDive&Date">
 <picture>
   <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/svg?repos=SSS-Sunshine/QwenDive&type=Date&theme=dark" />
   <source media="(prefers-color-scheme: light)" srcset="https://api.star-history.com/svg?repos=SSS-Sunshine/QwenDive&type=Date" />
   <img alt="Star 履歴チャート" src="https://api.star-history.com/svg?repos=SSS-Sunshine/QwenDive&type=Date" />
 </picture>
</a>
