import io
import json
import urllib.error

import numpy as np
import pytest

import core


def test_dedupe():
    assert core.is_same_line("你怎么来了？", "你怎么来了")
    assert core.is_same_line("我已经等了你整整三年了", "我己经等了你整整三年了")  # OCR 错一个字
    assert not core.is_same_line("我爱你", "我不爱你")
    assert not core.is_same_line("他真的喜欢你这样的女人吗", "他真的不喜欢你这样的女人吗")
    assert not core.is_same_line("今天我去找他", "明天我去找他")
    assert not core.has_chinese("Hello 123")
    assert core.has_chinese("OK 好的")


def box(x, y, w=100, h=30):
    return [[x, y], [x + w, y], [x + w, y + h], [x, y + h]]


def test_chinese_lines_drops_english_lines():
    assert core.chinese_lines([(box(0, 0), "妈，您怎么来了？"), (box(0, 40, h=18), "Mom, what are you doing here?")]) \
        == "妈，您怎么来了？"
    assert core.chinese_lines([(box(0, 0), "English only")]) == ""
    assert core.chinese_lines([]) == ""


def test_chinese_lines_keeps_english_inside_chinese():
    assert core.chinese_lines([(box(0, 0), "我是公司的CEO")]) == "我是公司的CEO"
    # 一句被 OCR 拆成同一行的三个框，顺序还是乱的
    assert core.chinese_lines([(box(240, 2), "唱歌"), (box(0, 0), "我们去"), (box(120, 1), "KTV")]) == "我们去 KTV 唱歌"
    assert core.chinese_lines([(box(0, 40), "第二行"), (box(0, 0), "第一行")]) == "第一行 第二行"


def test_frame_changed():
    a = np.zeros((100, 400, 3), np.uint8)
    b = a.copy()
    assert core.frame_changed(None, a)
    assert not core.frame_changed(a, b)
    b[40:60, 100:120] = 255
    assert core.frame_changed(a, b)


def test_settings(tmp_path):
    path = tmp_path / "settings.json"
    assert core.load_settings(path) == core.DEFAULTS
    changed = {**core.DEFAULTS, "region": [-1920, 5, 800, 90], "font_size": 40, "target_lang": "English"}
    core.save_settings(path, changed)
    assert core.load_settings(path) == changed
    path.write_text('{"font_size": "big", "region": [1, 2], "bg_opacity": 0}', encoding="utf-8")
    assert core.load_settings(path) == {**core.DEFAULTS, "bg_opacity": 0}
    for broken in ("{oops", "[]"):
        path.write_text(broken, encoding="utf-8")
        assert core.load_settings(path) == core.DEFAULTS


def reply(text):
    return {"choices": [{"message": {"content": text}}]}


@pytest.mark.parametrize("raw", [
    "Xin chào",
    " Xin\nchào ",
    "<think>hmm\n</think>\nXin chào",
    "hmm</think>Xin chào",
    "<|channel>thought\nhmm<channel|>Xin chào",
    "<|channel|>analysis<|message|>hmm<|end|><|channel|>final<|message|>Xin chào",
])
def test_parse_reply(raw):
    assert core.parse_reply(reply(raw)) == "Xin chào"


@pytest.mark.parametrize("bad", [{}, {"choices": []}, reply(None), reply("<think>never ends"), []])
def test_parse_bad_reply(bad):
    with pytest.raises(core.TranslateError):
        core.parse_reply(bad)


def test_translate_retry_cache_context(monkeypatch):
    bodies = []

    def urlopen(request, timeout):
        body = json.loads(request.data)
        bodies.append(body)
        if "reasoning_effort" in body:
            raise urllib.error.HTTPError(request.full_url, 400, "bad", {}, None)
        return io.BytesIO(json.dumps(reply("Mẹ ơi")).encode())

    monkeypatch.setattr(core.urllib.request, "urlopen", urlopen)
    translator = core.Translator({**core.DEFAULTS, "model": "m"})
    assert translator.translate("妈妈") == "Mẹ ơi"
    assert ["reasoning_effort" in b for b in bodies] == [True, False]
    translator.translate("妈妈！")  # 缓存命中，不再请求
    assert len(bodies) == 2
    translator.translate("我回来了")
    assert len(bodies) == 3
    assert [m["content"] for m in bodies[2]["messages"][1:]] == ["妈妈", "Mẹ ơi", "我回来了"]


def test_unreachable_is_human_message():
    with pytest.raises(core.TranslateError, match="连不上"):
        core.Translator({**core.DEFAULTS, "model": "m", "base_url": "http://127.0.0.1:9/v1"}).translate("你好")
    with pytest.raises(core.TranslateError):
        core.Translator({**core.DEFAULTS, "base_url": "随便写的"}).models()


def test_parse_reply_uses_reasoning_field_when_content_empty():
    assert core.parse_reply({"choices": [{"message": {"content": "", "reasoning_content": "<think>x</think>Xin chào"}}]}) == "Xin chào"


def test_empty_reply_retries_once_without_history(monkeypatch):
    calls = []

    def fake_chat(self, messages):
        calls.append(messages)
        if len(calls) == 1:
            return {"choices": [{"message": {"content": "<think>hmm</think>"}}]}
        return reply("Xin chào")

    monkeypatch.setattr(core.Translator, "_chat", fake_chat)
    translator = core.Translator({**core.DEFAULTS, "model": "m"})
    translator.history = [("旧句", "Câu cũ")]
    assert translator.translate("你好") == "Xin chào"
    assert len(calls[0]) == 4 and len(calls[1]) == 2


def test_empty_reply_twice_is_translate_error(monkeypatch):
    monkeypatch.setattr(core.Translator, "_chat",
                        lambda self, messages: {"choices": [{"message": {"content": ""}}]})
    with pytest.raises(core.TranslateError, match="没有给出译文"):
        core.Translator({**core.DEFAULTS, "model": "m"}).translate("你好")


def test_is_chat_model():
    assert core.is_chat_model("google/gemma-4-26b-a4b-qat")
    assert not core.is_chat_model("phonon-40m-multilingual")
    assert not core.is_chat_model("text-embedding-nomic-embed-text-v1.5")
    assert not core.is_chat_model("whisper-large-v3")
