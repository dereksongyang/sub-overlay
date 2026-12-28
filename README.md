# sub-overlay · 屏幕字幕翻译悬浮窗 · Dịch phụ đề trên màn hình

看中文视频时，框住画面里的中文字幕，软件离线识别（PP-OCRv6），交给你自己的大模型翻译，译文显示在置顶悬浮窗里。

## 使用（Windows 10 2004 及以上 / Windows 11，64 位）

下载 [Releases](../../releases/latest) 里的 `SubOverlay.zip`，解压后双击 `SubOverlay.exe`，不用安装（`lib` 文件夹是依赖，要和 exe 放在一起）。

| 步骤 | 中文 | Tiếng Việt |
|---|---|---|
| 1 | 鼠标移到字幕窗上，点 ⚙，填翻译接口地址 | Đưa chuột vào cửa sổ, bấm ⚙, nhập địa chỉ máy chủ dịch |
| 2 | 点「框选」，框住中文字幕 | Bấm «Chọn vùng», khoanh phụ đề tiếng Trung |
| 3 | 点「开始」 | Bấm «Bắt đầu» |

- 工具条还能调字号、文字颜色、背景颜色和不透明度、是否显示原文。
- 中英双语字幕只翻译中文行。
- 设置保存在 exe 旁边的 `settings.json`，请解压到可写的文件夹（例如桌面）。
- exe 没有代码签名，第一次运行如果 SmartScreen 拦截：「更多信息」→「仍要运行」。

## 翻译接口

任何 OpenAI 兼容接口：LM Studio、Ollama（`http://127.0.0.1:11434/v1`）或云端服务。
默认 `http://127.0.0.1:1234/v1`；模型名留空时自动使用服务器上的第一个模型。
识别在本机完成，只有识别出的文字发给你填写的接口。

## 从源码打包

```powershell
powershell -ExecutionPolicy Bypass -File build.ps1
```

脚本自动下载 uv、Python 3.12 和全部依赖（OCR 模型包含在 `rapidocr` 包里），产物是 `dist\SubOverlay\` 和 `dist\SubOverlay.zip`。
不写系统目录、不改 PATH。测试：`uv run pytest`。

## License

MIT。依赖各自的许可：PySide6 (LGPL-3.0)、RapidOCR / PP-OCR (Apache-2.0)、ONNX Runtime (MIT)、mss (MIT)。
