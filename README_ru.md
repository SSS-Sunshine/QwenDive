<h1 align="center"><img src="assets/hero.svg" width="100%" alt="QwenDive · 千跃"></h1>

<p align="center">
  <a href="https://github.com/SSS-Sunshine/QwenDive/releases"><img src="https://img.shields.io/github/downloads/SSS-Sunshine/QwenDive/total?style=flat-square&label=Downloads&color=0284C7" height="24" alt="Всего загрузок"></a>
  <a href="https://huggingface.co/Qwen/Qwen4-35B-A3B-FP8"><img src="assets/model-weights.svg" height="24" alt="Hugging Face · Qwen4-35B-A3B-FP8"></a>
  <a href="https://www.bilibili.com/video/BV19vSJz9ERh"><img src="assets/bilibili.svg" height="24" alt="Демо на Bilibili"></a>
  <a href="README.md"><img src="assets/lang-en-active.svg" height="24" alt="English"></a>
  <a href="README_zh.md"><img src="assets/lang-zh.svg" height="24" alt="简体中文"></a>
  <b>Русский</b>
</p>

**QwenDive — это Windows-копилот, которого можно перебивать.** Нажмите `Alt+D`, обведите кнопку и спросите, что она делает. QwenDive покажет пояснение рядом с ней. Пока выполняется задача, вы можете уточнить цель, сказать «стоп» или поставить в очередь следующий шаг.

| Преимущество | Как это работает |
| --- | --- |
| Говорите, пока он работает | Распознавание речи на устройстве непрерывно слушает на китайском и английском с частичным префиллом на полуслове, автоматически масштабируется до 8 параллельных линий инференса (`QWENDIVE_MAX_LANES`) и использует общий контекст между линиями (`SharedDuplexContext`), так что вы можете задавать новые вопросы, пока другая задача выполняет действия или стримит ответ. |
| Интерфейс ОС для опытных пользователей Windows | Высокоуровневые семантические примитивы (`click_text` через встроенный Windows WinRT OCR, `window_op`, `browser_op`, `system_op` / `ms-settings:*`), локальное обнаружение приложений в меню «Пуск», динамические сценарии работы с отдельными приложениями Windows, активация окна переднего плана на уровне Alt+Tab, а также определение UIPI с повышением прав через UAC в один клик — всё это учит немодифицированные VLM с открытыми весами надёжно управлять Windows. |
| Повседневные действия без модели | Быстрые действия Windows выполняет сама, без обращения к модели: открытие локальных приложений и сайтов, ввод на клавиатуре Калькулятора, регулировка громкости, переход по URI настроек и прокрутка. |
| Указание на элемент управления | Qwen4 объединяет видео 1080p с деревом Windows UI Automation и пословной привязкой через встроенный WinRT OCR. Видео и управление используют отдельные WSS-соединения на одном TCP-порту 8151. |
| Непрерывный ввод и перетаскивание | Удержание клавиш и кнопок мыши с ограничением по времени, плавное перетаскивание и относительное перемещение мыши; удерживаемые клавиши автоматически отпускаются при потере фокуса, по тайм-ауту и по аварийной клавише. |

**Обратная связь и регрессионные тесты** Щёлкните правой кнопкой мыши по сфере или значку в трее и откройте *Local Feedback*, чтобы записывать сбои или устные исправления, просматривать повторяющиеся категории проблем и экспортировать очищенные черновики без исходных пользовательских данных. См. [docs/DESKTOP_FEEDBACK_zh.md](docs/DESKTOP_FEEDBACK_zh.md).

**Конфиденциальность** Клиент запускается в спящем режиме в трее. В активном состоянии он передаёт экран на ваш шлюз. Звук с микрофона остаётся на вашем ПК. Запросы к модели включают транскрипты, сведения об окнах и элементах управления, оценки говорящего и сводку недавней активности.

[Пример пояснения](assets/callout_preview.png) · [Архитектура и бенчмарки (на китайском)](docs/ARCHITECTURE.md) · [Многолинейный полный дуплекс (на английском)](docs/FULL_DUPLEX.md) · [Многопользовательский бета-хостинг и портативный клиент (на китайском)](docs/MULTI_USER_BETA_zh.md) · [Ввод с удержанием и относительным перемещением (на английском)](docs/INPUT.md) · [Лицензия MIT](LICENSE)

## Бесплатная бета-версия и сообщество (установщики, готовые к работе)

Хотите попробовать **QwenDive** без установки Python и аренды GPU? Скачайте готовый установщик со страницы [**GitHub Releases (Latest)**](https://github.com/SSS-Sunshine/QwenDive/releases/latest) (включает изолированную среду выполнения Python 3.11, локальные ONNX-модели SenseVoice/Silero, FFmpeg, быструю 8-поточную установку и встроенное автообновление) и при первом запуске вставьте любой **публичный ротируемый пробный код** ниже — либо нажмите **⚙️ Advanced Settings**, чтобы использовать собственный API-ключ Alibaba Cloud DashScope или совместимый с OpenAI.

- **Windows 10/11 (x64)**: скачайте `QwenDive-Beta-Setup-v*-Win64.exe` (быстрый 8-поточный мастер установки в одном файле, без запроса прав администратора (UAC), сам обновляется при выходе новых релизов).
- **Ubuntu (x64, X11)**: скачайте `qwendive-beta_*_amd64.deb` (`sudo apt install ./qwendive-beta_*_amd64.deb`).
- **macOS 14+ (Apple Silicon)**: см. страницу Releases и [руководство для macOS](macos/qt/README.md) (сборщик автономного `.dmg` находится в `scripts/build_beta_macos.sh`).

### 🎫 Публичные ротируемые пробные коды (действительны до `2027-01-13`, без ограничений по использованию)

> Коды периодически меняются; каждый код поддерживает до 4 одновременно подключённых устройств и 3 параллельных линий. Если слоты одного кода заняты, попробуйте другой из списка ниже:
>
> | Слот | Публичный пробный код | Действителен до | Квота |
> | :--- | :--- | :---: | :---: |
> | `pub-01` | `qd-pub-bJJ3zRBIxBOXnNEP` | `2027-01-13` | Без ограничений на время пробного периода |
> | `pub-02` | `qd-pub-At-V8pXlY9vmaZre` | `2027-01-13` | Без ограничений на время пробного периода |
> | `pub-03` | `qd-pub-x_ZrSBxvtRUll4FR` | `2027-01-13` | Без ограничений на время пробного периода |
> | `pub-04` | `qd-pub-ZHlwkoC7_Sf-z65Y` | `2027-01-13` | Без ограничений на время пробного периода |
> | `pub-05` | `qd-pub-QQkUKOs_2Ucskeqk` | `2027-01-13` | Без ограничений на время пробного периода |

### ✉️ Продление доступа, контакты и сообщество

- **Продление, персональные пригласительные коды или обратная связь**: напишите на **[yangguang.sun@outlook.com](mailto:yangguang.sun@outlook.com)** (тема письма: `[QwenDive Trial]`);
- **QQ-группа сообщества**: **`1135886453`** (отсканируйте код или найдите группу по номеру, чтобы получить новые пробные коды и оставить отзыв):

<p align="center"><img src="assets/qq-group-qr.jpg" width="240" alt="QQ-группа открытого пробного тестирования QwenDive 1135886453"></p>

## Что нового в [v0.5.0](https://github.com/SSS-Sunshine/QwenDive/releases/tag/v0.5.0)

- **Многопользовательский хостируемый шлюз и управление пригласительными кодами**: добавлены `server/access_control.py` и `server/beta_admin.py` (горячая перезагрузка `invites.json`, персональные пригласительные коды с настраиваемым сроком действия, дневной квотой, RPM, максимальным числом устройств и линий, режимом без ограничений и мгновенным отзывом одной командой); `server/gateway.py` (`v5.4.0`) теперь поддерживает **32 одновременные сессии**, **справедливое планирование через семафор на 16 одновременных VLM-запросов**, пул на 128 соединений, освобождение простаивающих сессий (`4408`), строгую изоляцию сессий и видео между пользователями, а также эндпоинты `/api/beta/verify` и `/api/admin/*`.
- **Кроссплатформенные бета-установщики и первый запуск без настройки**: добавлен диалог активации по пригласительному коду при первом запуске `client/beta_onboarding.py` и поддержка `~/.qwendive/.env` для установки в каталог только для чтения; поставляются однофайловый установщик для Windows (`QwenDive-Beta-Setup-Win64.exe` с нативными приложениями без консоли `QwenDive.exe` и `QwenDive配置中心.exe`), сборщик `.deb`/`.tar.gz` для Ubuntu (`scripts/build_beta_ubuntu.sh`), переносимый сборщик `.dmg` для macOS на Apple Silicon (`scripts/build_beta_macos.sh`) и шаблон рабочего процесса GitHub Actions для трёх ОС (`scripts/ci/build-beta-installers.yml`). См. [docs/MULTI_USER_BETA_zh.md](docs/MULTI_USER_BETA_zh.md).

> Основные моменты предыдущих релизов: [v0.4.0](https://github.com/SSS-Sunshine/QwenDive/releases/tag/v0.4.0) (визуальный центр настроек, подключаемые ASR/VAD, серверный нейросетевой TTS, MLX на macOS и точность на экранах 16:10) · [v0.3.1](https://github.com/SSS-Sunshine/QwenDive/releases/tag/v0.3.1) (надёжность «Сохранить как» и длинных сценариев, локальный режим macOS и клиент для Ubuntu X11) · [v0.3.0](https://github.com/SSS-Sunshine/QwenDive/releases/tag/v0.3.0) (облачные API без GPU, обводка рамками BBox и самопроверка) · [v0.2.0](https://github.com/SSS-Sunshine/QwenDive/releases/tag/v0.2.0) (полнодуплексный режим с автоматическими 8 линиями и интерфейс ОС Windows).

## Производительность

В проектных тестах транскрибация на процессоре ноутбука с Windows занимала **80–240 мс**. Прогретый шаг планирования на 1080p занимал **550–1100 мс** на двух GPU RTX 4090 по 48 ГБ. Это измерения по отдельным этапам. На время отклика также влияют сеть и сложность задачи.

## Быстрый старт

Клонируйте репозиторий на обеих машинах и выполняйте следующие шаги из корня проекта с Python 3.10–3.12.

```bash
git clone https://github.com/SSS-Sunshine/QwenDive.git
cd QwenDive
```

### Linux-сервер

Установите совместимый с Qwen4 vLLM отдельно. По умолчанию загрузчик берёт веса с [Hugging Face](https://huggingface.co/Qwen/Qwen4-35B-A3B-FP8). Чтобы использовать локальную копию, задайте `MODEL_PATH`.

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

Щёлкните значок в трее, чтобы разбудить клиент или перевести его в спящий режим. Правый клик открывает настройки прослушивания и подтверждений. Не хотите править `.env` вручную? Дважды щёлкните `.\client\open_settings.bat` (или откройте **⚙️ Visual Settings Center** из меню в трее / консоли / командой `python -m client.settings_ui`), чтобы выбрать пресеты, проверить поля и протестировать соединение. Нажмите `Esc`, чтобы убрать пометки или остановить действие, либо переместите указатель в левый верхний угол, чтобы остановить.

В Windows щёлкните правой кнопкой мыши по значку в трее или плавающей сфере и включите **Show QwenDive in screenshots and recordings**, чтобы записать демо. Тогда и VLM видит сферу, аннотации, консоль и баннер обновления. По умолчанию опция отключена, а её состояние сохраняется после перезапуска.

### Быстрый старт без GPU · облачный API (Alibaba Cloud Bailian / DashScope и OpenAI-совместимые)

Нет GPU-сервера? Укажите в `.env` напрямую DashScope (`qwen3.8-flash`, `qwen3-vl-plus`) или любой OpenAI-совместимый API с поддержкой изображений и запустите всё на одной машине с Windows:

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

### Подключаемые бэкенды ASR / VAD на устройстве (переключение в `.env`, без изменения кода)

Голосовой фронтенд клиента Windows раньше был жёстко привязан к SenseVoice-Small int8 + Silero VAD.
Теперь это подключаемый слой бэкендов (issue #8), который переключается полностью через `.env`:

| `QWENDIVE_ASR_BACKEND` | Движок | Оборудование | Примечания |
|---|---|---|---|
| `sherpa` (по умолчанию) | SenseVoice-Small int8 (sherpa-onnx) | CPU, без VRAM | ~40–140 мс на реплику, полностью офлайн; сохраняет исправления омофонов `TECH_HOMOPHONE_MAP` как собственный обходной приём |
| `faster-whisper` | faster-whisper `large-v3` (по умолчанию) | CPU int8 или GPU fp16 | `QWENDIVE_WHISPER_MODEL_DIR` для локального снапшота; иначе веса скачиваются автоматически |
| `qwen3-asr` | Qwen3-ASR-0.6B / 1.7B | GPU (bf16) | Лучшее качество при переключении китайского и английского и на технической лексике; нужно отдельное окружение с `pip install -U qwen-asr` и веса (`huggingface-cli` / ModelScope, см. вывод `scripts/download_models.py`) |
| `cloud` | OpenAI-совместимый `/audio/transcriptions` (включая DashScope) | не требуется | Использует `QWENDIVE_API_KEY`; пользователи без GPU сразу получают точное распознавание речи |
| `funasr` / `firered` | Fun-ASR-Nano / FireRedASR2 | — | Зарезервированные слоты: код и документация есть, веса пока не поставляются |

```powershell
# Example: Qwen3-ASR on a local GPU
# .env:
#   QWENDIVE_ASR_BACKEND=qwen3-asr
#   QWENDIVE_QWEN3_ASR_MODEL_DIR=client/models/Qwen3-ASR-1.7B
#   QWENDIVE_QWEN3_ASR_DEVICE=cuda:0
python scripts/asr_backend_smoke.py --backend qwen3-asr --audio some_sample.wav   # verify before use
```

VAD отделён так же: `QWENDIVE_VAD_BACKEND=silero` (по умолчанию, низкая задержка порядка 280 мс,
настраивается через `QWENDIVE_VAD_THRESHOLD` / `QWENDIVE_VAD_MIN_SILENCE`) или `energy` (резервный вариант
на основе RMS, без зависимостей). Адаптивная блокировка по голосовому отпечатку и AED-фильтрация работают с любым бэкендом ASR.

### macOS 14+ · Apple Silicon (экспериментально)

```bash
cp .env.example .env
# In .env, replace YOUR_SERVER_HOST and set the same QWENDIVE_TOKEN
pip install -r requirements-macos.txt
python scripts/download_models.py
bash macos/qt/build.sh --native-only
python -m client.qwendive_app
```

Интерфейс и голосовой сценарий такие же, как в клиенте Windows. При первом использовании перед пробуждением отметьте 仅画圈指路 (только указание, без управления). Подробности о разрешениях, отличиях и упаковке см. в [руководстве по macOS](macos/qt/README.md).

## Благодарности

Qwen · vLLM · XGrammar · sherpa-onnx · SenseVoice · Silero VAD · 3D-Speaker · OpenAI Skydive · MiniSkydive · OpenSkydive · FlashCUA · Agent S2 · StructAgent

## История звёзд

<a href="https://star-history.com/#SSS-Sunshine/QwenDive&Date">
 <picture>
   <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/svg?repos=SSS-Sunshine/QwenDive&type=Date&theme=dark" />
   <source media="(prefers-color-scheme: light)" srcset="https://api.star-history.com/svg?repos=SSS-Sunshine/QwenDive&type=Date" />
   <img alt="График истории звёзд" src="https://api.star-history.com/svg?repos=SSS-Sunshine/QwenDive&type=Date" />
 </picture>
</a>
