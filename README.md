# sub-overlay · 屏幕字幕翻译悬浮窗 · Dịch phụ đề trên màn hình

看中文视频（网页短剧、直播、本地播放器都行）时，框住画面里的中文字幕，软件在本机离线识别（PP-OCRv6），交给你自己的大模型翻译，译文显示在置顶悬浮窗里。

![演示](assets/demo.png)

## 使用（Windows 10 2004 及以上 / Windows 11，64 位）

下载 [Releases](../../releases/latest) 里的 `SubOverlay.zip`，解压后双击 `SubOverlay.exe`，不用安装
（`lib` 文件夹是依赖，要和 exe 放在一起）。

| 步骤 | 中文 | Tiếng Việt |
|---|---|---|
| 1 | 鼠标移到字幕窗上，点 ⚙，填翻译接口地址 | Đưa chuột vào cửa sổ, bấm ⚙, nhập địa chỉ máy chủ dịch |
| 2 | 点「框选」，框住中文字幕 | Bấm «Chọn vùng», khoanh phụ đề tiếng Trung |
| 3 | 点「开始」 | Bấm «Bắt đầu» |

- 鼠标移到字幕窗上会出现工具条：字号 A-/A+、文字颜色、背景颜色、背景不透明度、是否显示中文原文、翻译设置、关闭。
- 字幕窗可拖动、拖边角改大小；始终置顶。
- 中英双语字幕只识别、翻译中文行，纯英文行丢掉。
- 设置保存在 exe 旁边的 `settings.json`，请解压到可写的文件夹（例如桌面）。
- exe 没有代码签名，第一次运行如果 SmartScreen 拦截：「更多信息」→「仍要运行」。

## 翻译接口

任何 OpenAI 兼容接口都行：LM Studio（默认 `http://127.0.0.1:1234/v1`）、Ollama（`http://127.0.0.1:11434/v1`）或云端服务。

- 模型名留空时自动用服务器上的第一个对话模型。
- 每次请求都带 `reasoning_effort: "none"`，让思考型模型不思考、直接出译文（实测同一句：带参数 0.3 秒，不带 5.7 秒）。接口不认这个字段时自动去掉重试。
- 翻译时会带上前几句原文和译文作上下文，越南语人称（anh/em/mẹ/con）尽量前后一致。
- 识别在本机完成，只有识别出的文字发给你填写的接口。

## 识别与速度

- OCR：PP-OCRv6 small（RapidOCR，onnxruntime），模型在程序包里，断网可用。单帧 40~100 毫秒。
- 翻译（Mac mini，gemma4 26B）：每句 0.3~0.6 秒；从字幕出现到译文显示约 1 秒。
- 画面没变就不重复识别；同一句不重复翻译；过时的翻译结果丢弃。

## 常见问题

| 现象 | 处理 |
|---|---|
| 连不上翻译模型 | 检查 ⚙ 里的地址，以及翻译服务是否已启动 |
| 「拉取模型列表」里只有一个 phonon 或列表是空的 | LM Studio 只列出已加载的模型；phonon 是它自带的语音模型，不能翻译，列表已自动跳过。先在 LM Studio 加载 gemma 再用 |
| LM Studio 提示资源不足不给加载 | 它默认的资源守卫太严。在 LM Studio 设置里把 model loading guardrails 调成 off（或 relaxed） |
| 模型没有给出译文 | 已自动重试一次；仍失败请看 exe 旁边的 `app.log` 最后几行 |
| 识别不到字幕 | 确认「框选」只框住中文字幕那一行，字要清楚 |
| 字幕窗不见了 | 任务栏点图标 |
| 挪不动 / 没有工具条 | 鼠标移到字幕窗上；背景透明度拉到最左（全透明）也能唤出工具条 |

## 从源码打包

```powershell
powershell -ExecutionPolicy Bypass -File build.ps1
```

脚本自动下载 uv、Python 3.12 和全部依赖（OCR 模型在 `rapidocr` 包里），产物是 `dist\SubOverlay\` 和 `dist\SubOverlay.zip`。
不写系统目录、不改 PATH。测试：`uv run pytest`。图标：`python scripts/make_icon.py`。

推 `v*` 标签时 GitHub Actions 会自动打包并发布 Release。

## License

MIT。依赖各自的许可：PySide6 (LGPL-3.0)、RapidOCR / PP-OCR (Apache-2.0)、ONNX Runtime (MIT)、mss (MIT)。
