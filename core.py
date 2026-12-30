"""不依赖界面的部分：设置、文字去重、OCR、翻译接口。"""
import json
import os
import re
import socket
import urllib.error
import urllib.request
from difflib import SequenceMatcher

DEFAULTS = {
    "region": None,  # [x, y, w, h] 物理像素，虚拟桌面坐标
    "overlay_rect": None,  # [x, y, w, h] Qt 逻辑坐标
    "font_size": 26,
    "text_color": "#ffffff",
    "bg_color": "#000000",
    "bg_opacity": 60,  # 0-100
    "show_original": False,
    "base_url": "http://127.0.0.1:1234/v1",  # LM Studio 默认端口
    "api_key": "",
    "model": "",  # 空 = 用服务器列表里的第一个对话模型
    "target_lang": "Tiếng Việt / 越南语",
}


# ---------- 设置 ----------
def load_settings(path):
    settings = dict(DEFAULTS)
    try:
        with open(path, encoding="utf-8") as f:
            saved = json.load(f)
        for key, default in DEFAULTS.items():
            value = saved.get(key)
            if default is None:
                ok = isinstance(value, list) and len(value) == 4 and all(type(v) is int for v in value)
            else:
                ok = type(value) is type(default)
            if ok:
                settings[key] = value
    except (OSError, ValueError, AttributeError):
        pass  # 没有文件或文件坏了：用默认值
    return settings


def save_settings(path, settings):
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(settings, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


# ---------- 去重 ----------
def has_chinese(text):
    return re.search(r"[\u4e00-\u9fff]", text) is not None


def normalize(text):
    """去掉标点空白，只留文字，用来比较和做缓存键。"""
    return re.sub(r"[\W_]+", "", text)


def is_same_line(a, b):
    """OCR 抖动（长句错一两个字）算同一句；短句和否定词变化必须当成新句。"""
    a, b = normalize(a), normalize(b)
    if a == b:
        return True
    if min(len(a), len(b)) < 8 or any(a.count(c) != b.count(c) for c in "不没别未无"):
        return False
    return SequenceMatcher(None, a, b, autojunk=False).ratio() >= 0.9


# ---------- OCR ----------
def chinese_lines(items):
    """items 是 [(四角坐标, 文字)]。同一行的框合并；丢掉没有中文的行，中文行里夹的英文词保留。"""
    rows = []  # [中线 y, 行高, [(x, 文字)]]
    for box, text in items:
        ys = [point[1] for point in box]
        middle, height = (min(ys) + max(ys)) / 2, max(ys) - min(ys)
        for row in rows:
            if abs(row[0] - middle) < min(row[1], height) / 2:
                row[2].append((box[0][0], text))
                break
        else:
            rows.append([middle, height, [(box[0][0], text)]])
    lines = [" ".join(text for _, text in sorted(row[2])) for row in sorted(rows, key=lambda row: row[0])]
    return " ".join(line for line in lines if has_chinese(line))


class Ocr:
    """PP-OCRv6 small（rapidocr 包自带模型，离线可用）。"""

    def __init__(self):
        from rapidocr import RapidOCR

        # limit_type=max：不把细长的字幕条放大到 736 高，否则慢好几倍
        self.engine = RapidOCR(params={
            "Global.log_level": "error", "Det.limit_type": "max", "Det.limit_side_len": 960,
            "EngineConfig.onnxruntime.intra_op_num_threads": 4,
        })

    def read(self, bgr):
        import cv2

        width = bgr.shape[1]
        if width > 1280:
            bgr = cv2.resize(bgr, None, fx=1280 / width, fy=1280 / width, interpolation=cv2.INTER_AREA)
        result = self.engine(bgr, use_cls=False)
        if result.txts is None:
            return ""
        return chinese_lines([(box, text) for box, text, score in zip(result.boxes, result.txts, result.scores)
                              if float(score) >= 0.6])


def frame_changed(old, new):
    import cv2

    if old is None or old.shape != new.shape:
        return True
    diff = cv2.absdiff(old, new).max(axis=2)
    return (diff > 30).mean() > 0.0005


# ---------- 翻译 ----------
NOT_CHAT_WORDS = ("embed", "whisper", "phonon", "rerank", "tts", "audio")


def is_chat_model(name):
    """语音识别、向量、语音合成这类模型不能翻译；LM Studio 自带一个 phonon 会常驻在模型列表里。"""
    lower = name.lower()
    return not any(word in lower for word in NOT_CHAT_WORDS)



class TranslateError(Exception):
    """str(e) 就是给使用者看的双语提示。"""


def strip_thinking(text):
    text = text or ""
    text = re.sub(r"<(think|thinking|thought)>.*?(</\1>|$)", "", text, flags=re.S | re.I)
    text = re.sub(r"^.*</(think|thinking|thought)>", "", text, flags=re.S | re.I)
    text = re.sub(r"<\|channel>.*?(<channel\|>|$)", "", text, flags=re.S)
    text = re.sub(r"^.*<\|channel\|>final<\|message\|>", "", text, flags=re.S)
    return re.sub(r"<\|[^<>]*\|>", "", text).strip()


class EmptyReply(TranslateError):
    """模型回了话，但内容剥掉思考标记后什么都不剩。"""


def reply_texts(data):
    """模型正文的候选：有的服务把思考单独放在 reasoning_content 字段里。"""
    try:
        message = data["choices"][0]["message"]
    except (KeyError, IndexError, TypeError):
        raise TranslateError("模型返回的内容看不懂 / Mô hình trả về dữ liệu lạ") from None
    if not isinstance(message, dict):
        raise TranslateError("模型返回的内容看不懂 / Mô hình trả về dữ liệu lạ")
    return [message.get(name) or "" for name in ("content", "reasoning_content", "reasoning")]


def parse_reply(data):
    texts = reply_texts(data)
    for raw in texts:
        text = strip_thinking(raw)
        if text:
            return " ".join(text.split())
    error = EmptyReply("模型没有给出译文，请再试一次或换一个模型 / Mô hình không trả lời, hãy thử lại hoặc đổi mô hình")
    error.raw = " | ".join(repr(t[:200]) for t in texts) + f" | {str(data)[:200]}"
    raise error


class Translator:
    def __init__(self, settings):
        self.base = settings["base_url"].strip().rstrip("/")
        self.key = settings["api_key"].strip()
        self.model = settings["model"].strip()
        self.lang = settings["target_lang"].strip()
        self.reasoning = True
        self.cache = {}
        self.history = []

    def _request(self, path, body=None):
        headers = {"Content-Type": "application/json"}
        if self.key:
            headers["Authorization"] = f"Bearer {self.key}"
        data = json.dumps(body).encode() if body is not None else None
        try:
            request = urllib.request.Request(self.base + path, data, headers)
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.load(response)
        except urllib.error.HTTPError as e:
            if e.code == 400:
                raise
            if e.code in (401, 403):
                raise TranslateError("API key 不对 / API key không đúng") from None
            if e.code == 404:
                raise TranslateError("地址或模型名不对 / Sai địa chỉ hoặc tên mô hình") from None
            raise TranslateError(f"翻译服务出错 ({e.code}) / Dịch vụ dịch bị lỗi ({e.code})") from None
        except (TimeoutError, socket.timeout):
            raise TranslateError("翻译模型太久没有回应 / Mô hình dịch phản hồi quá lâu") from None
        except (OSError, ValueError):
            raise TranslateError(
                "连不上翻译模型，请检查网络和地址 / Không kết nối được mô hình dịch, hãy kiểm tra mạng và địa chỉ"
            ) from None

    def models(self):
        try:
            return [m["id"] for m in self._request("/models")["data"]]
        except (urllib.error.HTTPError, KeyError, TypeError):
            raise TranslateError("拉取不到模型列表 / Không lấy được danh sách mô hình") from None

    def _chat(self, messages):
        if not self.model:
            chat = [name for name in self.models() if is_chat_model(name)]
            if not chat:
                raise TranslateError("服务器上没有模型 / Máy chủ không có mô hình nào")
            self.model = chat[0]
        body = {"model": self.model, "messages": messages, "temperature": 0.2, "max_tokens": 1024}
        if self.reasoning:
            try:
                return self._request("/chat/completions", {**body, "reasoning_effort": "none"})
            except urllib.error.HTTPError:
                self.reasoning = False  # 不认识这个字段：去掉后重试一次，以后也不再带
        try:
            return self._request("/chat/completions", body)
        except urllib.error.HTTPError:
            raise TranslateError("模型拒绝了请求，请检查模型名 / Mô hình từ chối, hãy kiểm tra tên mô hình") from None

    def translate(self, text):
        key = normalize(text)
        if key in self.cache:
            return self.cache[key]
        system = (
            f"You translate subtitles of a Chinese short drama into {self.lang}. Each user message is one "
            "subtitle read by OCR and may contain small mistakes. Reply with ONLY the translation, in natural "
            "spoken style, on one line, without notes. Keep forms of address and pronouns consistent with the "
            "earlier lines (for Vietnamese: anh/em/mẹ/con...)."
        )
        messages = [{"role": "system", "content": system}]
        for source, translated in self.history[-6:]:
            messages += [{"role": "user", "content": source}, {"role": "assistant", "content": translated}]
        messages.append({"role": "user", "content": text})
        try:
            translated = parse_reply(self._chat(messages))
        except EmptyReply:
            # 带上上下文时模型偶尔只回思考不说话：去掉历史、放宽长度再问一次
            retry = [messages[0], {"role": "user", "content": text}]
            try:
                translated = parse_reply(self._chat(retry))
            except EmptyReply as e:
                raise TranslateError(str(e)) from None
        self.cache[key] = translated
        self.history.append((text, translated))
        return translated
