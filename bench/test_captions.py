# Offline check of the YouTube-style roll-up: lines fill up, scroll off the top, and lines already on screen
# never re-wrap when new text arrives. usage: python bench/test_captions.py
import importlib.util, os, sys, time, types

sys.modules["Plugins"] = types.SimpleNamespace(Base=object)
path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "Plugins", "subtitle_display_plugin.py")
spec = importlib.util.spec_from_file_location("sdp", path)
sdp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sdp)

measure = len  # 1 px per character
roll = lambda finals, live, anchor: sdp.roll_up(finals, live, anchor, 2, 20, measure)

lines, a = roll(["Now"], "come on", None)
assert lines == ["Now come on"], lines                      # short sentences share a line (no line per sentence)
lines, a = roll(["Now", "Come on"], "this is my specialty", a)
assert lines == ["Now Come on this is", "my specialty"], lines
f = ["Now", "Come on", "This is my specialty, the dribbling kick."]
lines, a = roll(f, "", a)
assert lines == ["my specialty, the", "dribbling kick."], lines  # scrolled up; earlier breaks kept
assert a == (f[2], f[2].index("my")), a                     # the letter the top row starts at
lines, a = roll(f[1:], "", a)                               # an old final expiring doesn't move the lines
assert lines == ["my specialty, the", "dribbling kick."], lines
lines, a = roll(f[1:], "Let's go", a)                       # new speech scrolls one line up
assert lines == ["dribbling kick.", "Let's go"], lines
lines, a = roll(f[1:], "A very long live line that keeps going on", a)
assert len(lines) == 2 and lines[-1].endswith("going on"), lines  # live text longer than 2 lines: newest shown
lines, a = roll([], "", None)
assert lines == [] and a is None
print("roll-up ok")

# Japanese, Chinese and Thai write a sentence without spaces: one "word", often wider than the window. It goes over
# rows that fit, with every letter on them and no space added
said = "今日はとても天気がいいので、みんなで近くの公園まで散歩に行きました。"
lines, a = roll([said], "", None)
assert "".join(lines) == said and max(map(len, lines)) <= 20, f"a line without spaces: {lines}"
long = "昨日の夜は友だちと駅前の店で晩ご飯を食べてから、映画を見に行って、終電で家に帰りました。"
kept, a = roll([long], "", None)
assert len(kept) == 2 and long.endswith("".join(kept)), f"three rows: {kept}"  # its end, as in English
assert a[0] == long and long[a[1]:].startswith(kept[0]), f"the anchor isn't where the top row starts: {a}"
lines, a = roll([long, "はい。"], "", a)
assert lines == [kept[0], kept[1] + " はい。"], f"the next line moved the rows on screen: {lines}"
lines, _ = sdp.roll_up([long], "", a, 9, 12, measure)          # a larger font: on from the same letter
assert "".join(lines) == long[a[1]:] and max(map(len, lines)) <= 12, f"a larger font: {lines}"
full = {rows[0] for n in range(1, 40) for rows in [roll([], long[:n], None)[0]] if len(rows) == 2}
assert len(full) == 1, f"live text, letter by letter, changed a full row: {full}"
lines, _ = sdp.roll_up(["x" * 50 + " end"], "", None, 9, 20, measure)
assert lines == ["x" * 20, "x" * 20, "x" * 10 + " end"], f"an endless Latin word: {lines}"
lines, _ = sdp.roll_up(["広い字"], "", None, 9, 1, lambda t: 2 * len(t))
assert lines == list("広い字"), f"a font wider than the window: {lines}"
# Where a row may end (|): not before end punctuation, a small letter or a mark, not after an opening bracket or a sign
# that belongs to the next letter, not inside an English word or a number, unless half the row would stay empty
ah, k, kh, lao, my = "あ", "ก", "ក", "ກ", "က"
for want in (ah * 19 + "|い。そ", ah * 19 + "|い」そ", ah * 19 + "|い”そ", ah * 19 + "|カーで", ah * 19 + "|あっとね",
             ah * 19 + "|「はい」", ah * 19 + "|“はい”", ah * 18 + "|iPhoneです", ah * 17 + "|2026年です",
             "今" + "x" * 19 + "|" + "x" * 11, k * 19 + "|กาน้ำ", k * 19 + "|ไทย", k * 19 + "|ที่ดี", kh * 18 + "|ក្តា",
             lao * 19 + "|ກາກ", lao * 19 + "|ໄກ", my * 18 + "|က္က"):
    lines, _ = sdp.roll_up([want.replace("|", "")], "", None, 9, 20, measure)
    assert "|".join(lines) == want, f"a row ends in the wrong place: {'|'.join(lines)}, not {want}"
print("no spaces ok")

# Right-to-left lines are drawn piece by piece in shown order: words reversed, end punctuation on their left, vowel
# marks kept on their letter; other lines are one piece
for line, want in {"שלום עולם, מה שלומך?": "?שלומך|מה|,עולם|שלום", "בשנת 2017 נפתח הנמל.": ".הנמל|נפתח|2017|בשנת",
                   "הוא אמר: Hello World 123": "Hello World 123|:אמר|הוא", "Hello שלום world": "Hello שלום world",
                   "2017 مرحبا بالعالم": "بالعالم|مرحبا|2017", "مرحبا كتبَ.": ".كتبَ|مرحبا",
                   "Hello, world.": "Hello, world.", "": "",
                   "iPhone חדש בחנות": "בחנות|חדש|iPhone",      # a wrapped row of a Hebrew caption, Latin first
                   "עלה ב 50%": "50%|ב|עלה", "המחיר $5.": ".$5|המחיר",  # a number keeps its % and $
                   "שלום Hello - עולם": "עולם|-|Hello|שלום"}.items():  # a lone dash stays its own piece
    assert "|".join(sdp.visual_order(line)) == want, (line, sdp.visual_order(line))
print("right-to-left ok")

# Whisper's YouTube-outro hallucination is dropped whole, opener included; real speech before it is kept.
for raw, want in {"それでは、ご視聴ありがとうございました。": "", "はい、最後までご視聴ありがとうございました!": "",
                  "今日はゲームをしました。ご視聴ありがとうございました。": "今日はゲームをしました",
                  "この動画は、ご覧いただきありがとうございます。": "", "動画を最後までご覧くださりありがとうございました": "",
                  "ご覧ください": "ご覧ください", "ありがとうございます": "ありがとうございます",
                  "それでは始めます": "それでは始めます"}.items():
    assert sdp.strip_outro(raw) == want, (raw, sdp.strip_outro(raw))
print("outro ok")
assert sdp.sound_tag("8888") == sdp.sound_tag("（拍手）") == "[applause]"
t = time.time()
assert sdp.sound_tag("8" * 60 + "。") is None and time.time() - t < 1  # took minutes when a long run of 8s didn't match
for line in ("Thank you for watching this video!", "  THANKS for watching this video", "ご視聴ありがとうございました。", "You.",
             "字幕をご覧いただきましてありがとうございました。"):
    assert sdp.is_fake(line), line                             # fake-lines.txt: any case, spacing or punctuation
for line in ("Subtítulos realizados por la comunidad de Amara.org", "Субтитры сделал DimaTorzok",
             "请不吝点赞 订阅 转发 打赏支持明镜与点点栏目", "시청해주셔서 감사합니다"):
    assert sdp.is_fake(line), line                             # subtitle credits, in a line of any length
for line in ("Thank you for watching, now the agenda.", "ありがとうございました、先生", "", "...", "Thank you for the amazing demo"):
    assert not sdp.is_fake(line), line                         # only whole lines
print("fake lines ok")

# Spoken "Auto": translate from the language Whisper heard; a line already in the captions' language shows as said.
opts = {"current_language": "auto", "src_lang": "jpn_Jpan", "trg_lang": "eng_Latn"}
sys.modules["settings"] = types.SimpleNamespace(GetOption=opts.get)
p = sdp.SubtitleDisplayPlugin()
p.translator = types.SimpleNamespace(spoken=None)
p.translator._languages = lambda: sdp.PluginTranslator._languages(p.translator)
assert p._source_language({"language": "ko"}) == "kor_Hang" == p.translator.spoken
assert p._source_language({"language": "en"}) == "eng_Latn"  # English speech, English captions: shown as said
assert p._source_language({"language": "xx"}) == "eng_Latn"  # unknown: the last language heard
for heard, text, want in [("ko", "そこの上流から丸太を組んで", "jpn_Jpan"), ("ja", "안녕하세요", "kor_Hang"),  # Whisper's wrong name for it
                          ("zh", "センターレフト。", "jpn_Jpan"), ("xx", "ありがとう", "jpn_Jpan"), ("en", "ありがとう", "jpn_Jpan"),
                          ("en", "They call it ラーメン there", "eng_Latn"), ("ko", "NHK 뉴스 です", "kor_Hang"),
                          ("ko", "NHKのニュースです", "jpn_Jpan"),
                          ("zh", "我喜欢の奶茶", "zho_Hans"), ("zh", "한국어の", "kor_Hang"), ("zh", "안녕하세요", "kor_Hang"),
                          ("zh", "我最喜欢的歌手是あいみょん", "zho_Hans"), ("zh", "韩国的김치很好吃", "zho_Hans"),
                          ("ru", "Это ラーメン", "rus_Cyrl"),
                          ("xx", "Dit is ラーメン", "rus_Cyrl"), ("ja", "안녕하세요は挨拶です", "jpn_Jpan"),  # xx: the last one heard
                          ("zh", "卫生", "zho_Hans"), ("de", "Guten Tag", "deu_Latn")]:
    assert p._source_language({"language": heard, "text": text}) == want == p.translator.spoken, ("letters", heard, text)
opts["current_language"] = "ja"                               # a picked language: never detected
assert p._source_language({"language": "en", "text": "안녕하세요"}) == "jpn_Jpan"
print("auto language ok")

# The caption window stays where it was dragged, also on a second monitor; pulled back only when off the desktop.
two = (0, 0, 3840, 1080)                                       # two 1920x1080 monitors side by side
assert sdp.on_screen(2500, 978, 800, 90, two) == (2500, 978)
assert sdp.on_screen(2500, 978, 800, 90, (0, 0, 1920, 1080)) == (1120, 978)  # that monitor unplugged
assert sdp.on_screen(-50, -9, 800, 90, (-1920, 0, 3840, 1080)) == (-50, 0)    # left monitor: negative x is fine
print("position ok")

# Fillers: "uh" goes, real words stay (Portuguese "um" = "one", "Uhura"), a line that is only "uh" stays as said.
for said, shown in [("For some reason, there was something at the left-hand corner too, uh, I think it was from NMI.",
                     "For some reason, there was something at the left-hand corner too, I think it was from NMI."),
                    ("Well, uh, well, it's NMI.", "Well, well, it's NMI."),
                    ("There was something on the left-hand side too, uh uh", "There was something on the left-hand side too"),
                    ("Uh, what?", "What?"), ("Uhm. Okay.", "Okay."), ("Eu tenho um carro.", "Eu tenho um carro."),
                    ("Uhura is here.", "Uhura is here."), ("Uh...", "Uh..."), ("Hmm, what kind?", "Hmm, what kind?"),
                    ("- The staff...", "The staff..."), ("-5 degrees.", "-5 degrees."),  # NLLB's subtitle dash goes
                    ("first, first, first, first", "first"), ("Go! Go! Go! Go!", "Go!"), ("10, 10, 10, 10", "10"),
                    ("5x,5x,5x", "5x"), (",".join(["20"] * 30), "20"), ("0 " * 30, "0"),
                    ("1,000,000,000,000,000,000", "1,000,000,000,000,000,000"),
                    ("1,000,000,000 yen", "1,000,000,000 yen"), ("1.000.000.000", "1.000.000.000"),  # numbers, not loops
                    ("1 000 000 000 euros", "1 000 000 000 euros"), ("Section 3.3.3", "Section 3.3.3"),
                    ("...and then he left.", "...and then he left."), ("I think ...", "I think..."),
                    ("Uh-uh.", "Uh-uh."), ("It grew .5 percent", "It grew .5 percent"), (".5 percent", ".5 percent"),
                    (".NET is here", ".NET is here"), ("a .NET app", "a .NET app"), (".The staff , too", "The staff, too")]:
    assert sdp.collapse_repeats(said) == shown, (said, sdp.collapse_repeats(said))
for said, shown in [("-5 degrees.", "-5 degrees."), ("- i know.", "I know."), (" \u2013 -i know", "I know")]:  # LFM2's answers
    assert sdp.tidy_english(said) == shown, (said, sdp.tidy_english(said))
for said, filler in [("うーん", True), ("えーっと、あの…", True), ("まあ、うーん。", True), ("なんか", True),
                     ("うーん、そうですね", False), ("", False), ("おーい", True), ("いいえ。", False), ("いえ", False),
                     ("いえいえ。", False), ("いい？", False), ("おい！", False), ("あの、いいえ", False), ("いいえ、いいえ。", False)]:
    assert sdp.is_filler(said) == filler, said
t = time.perf_counter()
assert not sdp.is_filler("うーん" * 2000 + "X")  # a looping hallucination: linear, not exponential
assert not sdp.is_filler("いい、" * 2000 + "X") and not sdp.is_filler("、" * 2000 + "X")
assert time.perf_counter() - t < 0.5
print("fillers ok")

# Whisper's text is untrusted (any audio can make it loop): no check takes seconds on a long line of junk.
n = 10000
for check, junk in [(sdp.strip_outro, "、" * n + "X"), (sdp.visual_order, "א" + "!" * n + "ב"),
                    (sdp.is_char_loop, "".join(map(chr, range(0x4E00, 0x4E00 + n))))]:  # n different characters
    t = time.perf_counter()
    check(junk)
    assert time.perf_counter() - t < 0.5, check.__name__  # each rescanned the line once per character
assert sdp.is_char_loop("顔顔顎顔顤顔") and not sdp.is_char_loop("顔顎顤顔")
for line in ("....", "顔顔顔顔。", "aaaa", "1.1" * 12, "アアア。", "アーーーーー", "I, I, I"):
    assert sdp.is_char_loop(line), ("a loop", line)
for line in ("So...", "No...", "OK...", "はい...", "はい。。。。", "行けーーーー！", "1000", "1,000", "10,000.", "$1,000,000", "5000円",
             "A1, A2, A3, A4", "", "Mm-hmm.", "Mmm-hmm.", "Woo-hoo!", "Too soon.", "नाना नानी", "いいえ、いいえ。"):
    assert not sdp.is_char_loop(line) and not sdp.is_filler(line), ("a real line", line)
print("long junk ok")

# Every language the app lists has a Whisper code the plugin maps (spoken Auto) and a name MiLMMT knows.
import re
app = open(os.path.join(os.path.dirname(path), "..", "CaptionsApp.ps1"), encoding="ascii").read()
listed = re.findall(r'= "([a-z]{2})", "([a-z]{3}_[A-Z][a-z]{3})"', app.split("$languages = [ordered]@{", 1)[1].split("}", 1)[0])
assert len(listed) == 30, listed
for whisper, nllb in listed:
    assert whisper in sdp.WHISPER_TO_NLLB and nllb in sdp._LANGUAGE_NAMES, (whisper, nllb)
print("languages ok")

# A finished sentence stays on screen while its final translates: the live line's draft text becomes the finished
# line at once, the next sentence's live line goes below it, and the final's translation replaces it in place.
import threading
from collections import deque
p = sdp.SubtitleDisplayPlugin()
p.transcriptions, p.transcription_times, p._pending, p._display_lock = deque(maxlen=3), {}, {}, threading.RLock()
p._sources, p.originals = {}, {}
p.update_intermediate_label_text = lambda: None
sent = []
p.translator = types.SimpleNamespace(submit=lambda seq, text, final, src: sent.append(seq))
p._submit_translation("draft", False, "jpn_Jpan"); p._show_live(sent[-1], "The works of Kato")
p._submit_translation("final", True, "jpn_Jpan"); fin = sent[-1]
assert list(p.transcriptions) == ["The works of Kato"] and p.current_intermediate_transcription is None
p._submit_translation("next", False, "jpn_Jpan"); p._show_live(sent[-1], "It became")
p._show_final(fin, "The works of store manager Kato.")
assert list(p.transcriptions) == ["The works of store manager Kato."], p.transcriptions
assert p.current_intermediate_transcription == "It became" and not p._pending  # the next sentence's live line stays
p._submit_translation("short", True, "jpn_Jpan"); p._show_final(sent[-1], "Now.")  # replaces its draft "It became"
p._submit_translation("d", False, "jpn_Jpan"); p._show_live(sent[-1], "Come on")
p._submit_translation("f", True, "jpn_Jpan")
p._show_final(sent[-1], "Come on!")                                # from the good pass (Fast mode): in place too
assert list(p.transcriptions) == ["The works of store manager Kato.", "Now.", "Come on!"], p.transcriptions
shown = {t: p.originals.get(t) for t in p.transcriptions}  # Show original: each line's spoken text
assert shown == {"The works of store manager Kato.": "final", "Now.": "short", "Come on!": "f"}, shown
p._append_final("Four.")  # pushes the first line off the screen; scrolling back still has it, translated
assert list(p.history) == ["The works of store manager Kato.", "Now.", "Come on!", "Four."], p.history
p._submit_translation("g", True, "jpn_Jpan"); late = sent[-1]      # still translating when Stop is pressed
p._final_cut = p._drop_seq = p._seq; p._pending.clear(); p.originals.clear()  # what Stop does (set_paused)
p._submit_translation("h", False, "jpn_Jpan"); p._show_live(sent[-1], "After")
p._submit_translation("i", True, "jpn_Jpan"); new = sent[-1]
p._show_final(late, "Said before Stop.")                         # finishes after Start: never shown
p._show_final(new, "After Start.")                               # and doesn't take the new line's place
assert list(p.transcriptions)[-1] == "After Start." and "Said before Stop." not in p.history, p.history
assert "Said before Stop." not in p.originals and not p._sources, "a dropped line leaves nothing behind"
print("pending final ok")

# Live line off: drafts still translate (a final that matches reuses it) but never show, and no draft's English
# stands in for a finished line, so a caption never changes once it shows.
import queue
p.cc_live, p.update_queue = False, queue.Queue()
p.get_plugin_setting = {"transcription_keep_last": True, "transcription_display_time": 15}.get
p._submit_translation("j", False, "jpn_Jpan"); p._show_live(sent[-1], "Hidden draft")
p._submit_translation("k", True, "jpn_Jpan"); fin = sent[-1]
assert "Hidden draft" not in p.transcriptions and not p._pending, p.transcriptions
p._submit_translation("l", False, "jpn_Jpan"); p._show_live(sent[-1], "Next draft")
p._update_intermediate_label_text()
assert p.update_queue.get_nowait()[1] == "", "the live line stays hidden"
p._show_final(fin, "Shown once.")
assert list(p.transcriptions)[-1] == "Shown once." and "Hidden draft" not in p.history
p.cc_live = True
print("live line off ok")

# VRChat chatbox: each finished line goes to VRChat on this PC, never a draft, only with the switch on. In the app the
# engine's VRC_OSCLib sends it; here a stand-in puts each call on a local UDP socket.
import json, socket
rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
rx.bind(("127.0.0.1", 0))
rx.settimeout(2)
gaps = []
def chunks(data, chunk_size, delay, initial_delay, address, ip, port, **kw):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as tx:
        tx.sendto(json.dumps([data, chunk_size, delay, address]).encode(), (ip, port))
sys.modules["VRC_OSCLib"] = types.SimpleNamespace(Chat_chunks=chunks, set_min_time_between_messages=gaps.append)
osc = {"osc_ip": "0", "osc_port": rx.getsockname()[1], "osc_address": "/chatbox/input", "osc_chat_limit": 144,
       "osc_min_time_between_messages": 1.5,  # the profiles' values; osc_ip 0 = the engine's own sending is off
       "audio_input_process": "VRChat.exe", "audio_input_device": ""}  # as captions.ps1 writes them for VRChat
sys.modules["settings"] = types.SimpleNamespace(GetOption=osc.get)
def final(text):
    p._submit_translation(text, True, "jpn_Jpan")
    p._show_final(sent[-1], text)
final("Switch off.")
p.chatbox = True
p._submit_translation("b", False, "jpn_Jpan"); p._show_live(sent[-1], "Hello th")  # a draft
final("Hello there.")
final("Hello there.")  # a looping segment: shown once, sent once
p._submit_translation("c", False, "jpn_Jpan"); p._show_live(sent[-1], "Hello")  # and again, after another draft
p._submit_translation("loop", True, "jpn_Jpan"); loop = sent[-1]  # its draft stands in below the line...
p._submit_translation("next", True, "jpn_Jpan"); p._show_final(sent[-1], "Next.")
p._show_final(loop, "Hello there.")  # ...and goes when the final is that same line
assert list(p.transcriptions) == list(p.history)[-2:] == ["Hello there.", "Next."], (p.transcriptions, p.history)
assert list(p.history)[-3] == "Switch off."
p._submit_translation("older", True, "jpn_Jpan"); older = sent[-1]
final("Newer.")
p._show_final(older, "Older.")  # finished after a newer line: the chatbox keeps the newest
osc["audio_input_process"] = "chrome.exe"; final("From a video.")  # Listen to changed, the engine not restarted yet
osc["audio_input_process"], osc["audio_input_device"] = "", "Speakers (Realtek) [Loopback]"; final("All PC sound.")
osc["audio_input_device"] = "Microphone (USB)"; final("Into the mic.")
p._chat("[music]")  # a sound tag: shown in the captions, never sent
p.cc_paused = True; p._chat("Said before Stop."); p.cc_paused = False  # finished after Stop: not sent either
got = []
rx.settimeout(0.3)
try:
    while True:
        got.append(json.loads(rx.recv(4096)))
except socket.timeout:
    pass
assert [g[0] for g in got] == ["Hello there.", "Next.", "Newer.", "Into the mic."], got
assert got[0][1:] == [144, 1.5, "/chatbox/input"] and set(gaps) == {1.5}, (got, gaps)
p.chatbox = False
rx.close()
print("chatbox ok")

# Lines show in the order they were said, also when one needs no translation (spoken Auto: English among Japanese; a
# sound) while an earlier one is still being translated.
JA, EN = "jpn_Jpan", "eng_Latn"
osc.update(audio_input_process="VRChat.exe", current_language="auto", src_lang=JA, trg_lang=EN)
chats = []
sys.modules["VRC_OSCLib"].Chat_chunks = lambda text, **kw: chats.append(text)


def fresh():
    q = sdp.SubtitleDisplayPlugin()
    q.transcriptions, q.transcription_times, q._pending, q._display_lock = deque(maxlen=9), {}, {}, threading.RLock()
    q._sources, q.originals, q.update_queue = {}, {}, queue.Queue()
    q.get_plugin_setting = lambda name, default=None: {"extra_intermediate_line": True, "transcription_keep_last": True,
                                                       "transcription_display_time": 8}.get(name, default)
    q.is_enabled, q.chatbox = lambda default: True, True
    q.jobs = []
    q.translator = types.SimpleNamespace(ready=True, submit=lambda *job: q.jobs.append(job), spoken=None, _languages=lambda: (JA, EN))
    chats.clear()
    return q


def english(q, text, is_final):
    q.update_label(text, {"text": text, "language": "en"}, is_final)


q = fresh()
q._submit_translation("older", True, JA)                                 # no draft of it showed
english(q, "Hi all.", True)
assert not q.transcriptions, f"shown above an earlier line: {q.transcriptions}"
assert q.jobs[-1][1:] == ("Hi all.", True, sdp.AS_SAID), q.jobs
for (seq, *_), text in zip(q.jobs, ("Older.", "Hi all.")):
    q._show_final(seq, text)
assert list(q.transcriptions) == chats == ["Older.", "Hi all."], (q.transcriptions, chats)
english(q, "And now this.", True)                                        # nothing before it is on its way: at once
assert q.transcriptions[-1] == chats[-1] == "And now this." and len(q.jobs) == 2, (q.transcriptions, q.jobs)

q = fresh()
q.translator.ready = False                                               # still loading, for minutes the first time
q._submit_translation("older", True, JA)
english(q, "Hi all.", True)
assert list(q.transcriptions) == ["Hi all."], f"a line waits for a translator that still loads: {q.transcriptions}"

q = fresh()
q._submit_translation("older", True, JA)
q.update_label("\u62cd\u624b", {"text": "\u62cd\u624b", "language": "ja"}, True)    # "applause" in Japanese: a sound
for (seq, *_), text in zip(q.jobs, ("Older.", q.jobs[1][1])):
    q._show_final(seq, text)
assert q.originals.get(q.transcriptions[1]) == "\u62cd\u624b", f"Show original lost what was said: {q.originals}"


class Locked(dict):  # the lines on their way: a translator thread takes them out under the lock
    def __iter__(self):
        assert q._display_lock._is_owned(), "read without the lock: the line is lost when one finishes just then"
        return super().__iter__()


q = fresh()
q._sources = Locked()
q._submit_translation("older", True, JA)
english(q, "Hi all.", True)
assert len(q.jobs) == 2, q.jobs

q = fresh()
q._submit_translation("d", False, JA); q._show_live(q.jobs[-1][0], "Its draft")
q._submit_translation("older", True, JA); older = q.jobs[-1][0]          # its draft stands in for it
english(q, "Hi all.", True)
assert list(q.transcriptions) == ["Its draft", "Hi all."], f"waited for a line that is on the screen: {q.transcriptions}"
q._show_final(older, "Older.")
assert list(q.transcriptions) == ["Older.", "Hi all."], q.transcriptions
assert chats == ["Hi all."], f"the chatbox ends on an older line: {chats}"

q = fresh()
q._submit_translation("one", True, JA); one = q.jobs[-1][0]              # too short for a draft
q._submit_translation("d", False, JA); q._show_live(q.jobs[-1][0], "Two, dra")
q._submit_translation("two", True, JA); two = q.jobs[-1][0]
assert not q.transcriptions, f"a draft stood in above an earlier line: {q.transcriptions}"
q._show_final(one, "One.")
assert q.current_intermediate_transcription == "Two, dra", "the earlier line took the live line down"
q._show_final(two, "Two.")
assert list(q.transcriptions) == ["One.", "Two."] and q.current_intermediate_transcription is None, q.transcriptions

for nothing in ("", "um"):                                                # a cough while both still translate
    q = fresh()
    q._submit_translation("one", True, JA)
    q._submit_translation("d", False, JA); q._show_live(q.jobs[-1][0], "Two, dra")
    q._submit_translation("two", True, JA)
    q.stt(nothing, {"text": nothing, "language": "en"})
    assert q.current_intermediate_transcription == "Two, dra", f"{nothing!r} took an earlier sentence down"

q = fresh()
q._submit_translation("d", False, JA); old = q.jobs[-1][0]               # a Japanese draft, still translating
english(q, "Hello every", False)                                         # it turns out to be English
q._show_live(old, "Good afternoon")
assert q.current_intermediate_transcription == "Hello every", "an older draft took the live line back"
q._submit_translation("before", True, JA); fin = q.jobs[-1][0]
english(q, "Next one", False)
q._show_final(fin, "The line before.")
assert q.current_intermediate_transcription == "Next one", "an earlier line's final wiped the new live line"
print("order ok")

# Drafts whose final pass hears nothing, or never comes, don't stay on the live line.
q = fresh()
q._submit_translation("d", False, JA); q._show_live(q.jobs[-1][0], "Thank you")
q._submit_translation("d2", False, JA); late = q.jobs[-1][0]             # still translating
q.stt("", {"audio_source_id": "second"})
assert q.current_intermediate_transcription == "Thank you", "another audio route's empty line cleared the live line"
q.stt("", {})
assert q.current_intermediate_transcription is None, "a draft stayed after an empty final"
q._show_live(late, "Thank you all")
assert q.current_intermediate_transcription is None, "a late draft came back after an empty final"
q.stt_intermediate("Stuck here now", {"text": "Stuck here now", "language": "en"})
assert q.current_intermediate_transcription == "Stuck here"
q._live_at = time.time() - 12                                            # a slow final pass, longer than a line shows (8 s)
q.stt_intermediate("Stuck here now", {"text": "Stuck here now", "language": "en"})
q._update_intermediate_label_text()
assert time.time() - q._live_at < 5, "a draft that says the same doesn't count as speech"
q._live_at = time.time() - 12
q._update_intermediate_label_text()
assert q.current_intermediate_transcription, "a live line went while its final may still come"
q._live_at = time.time() - 16
q._update_intermediate_label_text()
assert q.current_intermediate_transcription is None, "a live line whose final never came stayed"
q.stt_intermediate("Stuck here now", {"text": "Stuck here now", "language": "en"})
assert q.current_intermediate_transcription, "the next sentence, with the same words, stayed hidden"
q._submit_translation("d", False, JA); q._live_at = time.time() - 60; q._show_live(q.jobs[-1][0], "Slow")
q._update_intermediate_label_text()
assert q.current_intermediate_transcription == "Slow", "a slow translation went as it came"
print("stuck live line ok")

# The live line shows only what two drafts in a row agree on, cut at a word's end (anywhere in CJK text).
assert sdp.agreed_start("I want to go", "I want to gather") == "I want to"
assert sdp.agreed_start("I want", "I wanted it") == "I"
assert sdp.agreed_start("今日は天気", "今日は電気") == "今日は"
assert sdp.agreed_start("", "first draft") == ""
assert sdp.agreed_start("good evening.", "Good evening, everyone.") == "Good evening"  # case, punctuation: the newest
assert sdp.agreed_start("I'm gonna...", "I'm gonna die.") == "I'm gonna"
assert sdp.agreed_start("I'm", "I am") == ""                                          # "I" of "I'm" isn't a word
assert sdp.agreed_start("12 people", "120 people") == ""
assert sdp.agreed_start("今日は、天気", "今日は天気が") == "今日は天気"
assert sdp.agreed_start("Let's look at it.", "Let's look at it.", 1) == "Let's look at"
assert sdp.agreed_start("Hi", "Hi", 1) == "" and sdp.agreed_start("I'm", "I'm", 2) == ""
p = sdp.SubtitleDisplayPlugin()
p.is_enabled = lambda default: True
shown = []
p.update_label = lambda text, result, is_final: shown.append((text, result["text"], is_final))
for draft in ("Look at", "Let's look at the", "Let's look at the cat", "Let's look at the cat", "Let's look at the cat"):
    p.stt_intermediate(draft, {"text": draft})
assert [t for t, _, _ in shown] == ["Look", "Let's look at", "Let's look at the", "Let's look at the cat"], shown
p.stt("Let's look at the cats.", {"text": "Let's look at the cats."})
p.stt_intermediate("Next", {"text": "Next"})  # a new sentence's first word waits for the next draft
for draft in ("今日はいい天気", "今日はいい天気です"):  # CJK on GPU: one draft less 3 characters
    p.stt_intermediate(draft, {"text": draft})
assert [t for t, _, _ in shown[-2:]] == ["今日はい", "今日はいい天気"], shown  # then two agree
p.stt("", {})
sys.modules["settings"] = types.SimpleNamespace(GetOption=lambda name: "cpu" if name == "ai_device" else None)
for draft in ("今日は", "今日は天気", "今日は天気です"):  # CJK on CPU: only what two drafts agree on
    p.stt_intermediate(draft, {"text": draft})
assert [t for t, _, _ in shown[-2:]] == ["今日は", "今日は天気"], shown
p.stt("", {})
p.cc_live = False  # Live line off: the hidden drafts go whole, once each, as only an exact match is reused
for draft in ("今日は", "今日は天気です", "Look at the cat", "Look at the cat"):
    p.stt_intermediate(draft, {"text": draft})
assert shown[-3:] == [(t, t, False) for t in ("今日は", "今日は天気です", "Look at the cat")], f"hidden drafts: {shown[-4:]}"
p.cc_live = True
del sys.modules["settings"]
p.stt("Let's look at the cats.", {"text": "Let's look at the cats."})
assert shown[-1] == ("Let's look at the cats.", "Let's look at the cats.", True), shown
print("live line agreement ok")

# Early final: after EARLY_FINAL_AFTER s of silence the plugin runs Whisper's final pass, and the engine's own final pass
# with the same audio takes that result (once). The CPU gets one only without drafts. Stand-ins for the engine's
# recorder and Whisper.
import numpy as np
calls = []
class FW:
    def transcribe(self, audio_sample, **kw):
        calls.append(len(audio_sample))
        return {"text": f"t{len(calls)}"}
class Rec:
    needs_sample_rate_conversion = False
    def __init__(self):
        self.frames, self.start_time = [], 0.0
    def _callback_locked(self):
        return "ok"
orig_fw, orig_cb = FW.transcribe, Rec._callback_locked
sys.modules["audio_processing_recording"] = types.SimpleNamespace(AudioProcessor=Rec)
sys.modules["Models.STT.faster_whisper"] = types.SimpleNamespace(FasterWhisper=FW)
sys.modules["audio_tools"] = types.SimpleNamespace()
dev = {"ai_device": "cpu", "stt_type": "faster_whisper", "realtime": True}
sys.modules["settings"] = types.SimpleNamespace(GetOption=dev.get)
sdp.early_final()
assert FW.transcribe is orig_fw, "no early pass on the CPU with drafts"
dev["realtime"] = False
sdp.early_final()
assert FW.transcribe is not orig_fw, "an early pass on the CPU without drafts"
FW.transcribe, Rec._callback_locked = orig_fw, orig_cb
dev["ai_device"], dev["realtime"] = "cuda", True  # the GPU always has drafts
sdp.early_final()
fw, r = FW(), Rec()
assert r._callback_locked() == "ok" and fw.transcribe(np.zeros(5, np.float32), language="ja") == {"text": "t1"}  # a draft
pcm = (np.arange(1600, dtype=np.int16) * 7).tobytes()
r.frames, r.start_time = [pcm], time.time() - 0.2  # 0.2 s of silence after speech
assert r._callback_locked() == "ok"
end = time.time() + 5
while len(calls) < 2 and time.time() < end:
    time.sleep(0.01)
audio = np.frombuffer(pcm, np.int16).astype(np.float32) / 32768.0
assert fw.transcribe(audio, language="ja") == {"text": "t2"} and len(calls) == 2, calls  # the early result, no new pass
assert fw.transcribe(audio, language="ja") == {"text": "t3"}, calls  # used once
r._callback_locked()
assert len(calls) == 3, "one early pass per pause"
del sys.modules["settings"]
print("early final ok")

# Short window on the CPU: Whisper's transcription pads a line to SHORT_WINDOW frames past its end, not to 30 s
# (3000 frames). Language detection, the GPU and other speech engines keep 30 s. A stand-in for faster-whisper.
def pad_or_trim(array, length=3000, *, axis=-1):
    return np.pad(array, ((0, 0), (0, max(0, length - array.shape[-1]))))[:, :length]
fwt = types.SimpleNamespace(pad_or_trim=pad_or_trim, WhisperModel=object)
sys.modules["faster_whisper.transcribe"] = fwt
def generate_segments(n):
    return fwt.pad_or_trim(np.zeros((80, n), np.float32)).shape[-1]
def detect_language(n):
    return fwt.pad_or_trim(np.zeros((80, n), np.float32)).shape[-1]
for device, stt in (("cuda", "faster_whisper"), ("cpu", "transformer_whisper")):
    sys.modules["settings"] = types.SimpleNamespace(GetOption={"ai_device": device, "stt_type": stt}.get)
    sdp.short_window()
    assert generate_segments(500) == 3000, (device, stt)
sys.modules["settings"] = types.SimpleNamespace(GetOption={"ai_device": "cpu", "stt_type": "faster_whisper"}.get)
sdp.short_window()
assert [generate_segments(n) for n in (500, 501, 2500)] == [1500, 1502, 3000], "line + 10 s, even, at most 30 s"
assert detect_language(500) == 3000, "language detection keeps 30 s"
del sys.modules["settings"], sys.modules["faster_whisper.transcribe"]
print("short window ok")

# A looping line: only its newest MAX_TEXT characters are translated and shown, from the mic or another audio route.
p = sdp.SubtitleDisplayPlugin()
p.transcriptions, p.transcription_times, p._pending, p._display_lock = deque(maxlen=3), {}, {}, threading.RLock()
p._sources, p.originals = {}, {}
p.update_intermediate_label_text = lambda: None
p.get_plugin_setting = {}.get
sys.modules["settings"] = types.SimpleNamespace(GetOption={"current_language": "ja", "src_lang": "jpn_Jpan",
                                                           "trg_lang": "eng_Latn"}.get)
asked = []
p.translator = types.SimpleNamespace(submit=lambda seq, text, final, src: asked.append(text))
long = " ".join(f"w{i}" for i in range(2000)) + " end."
p.update_label(long, {"text": long}, is_final=True)
assert len(asked[-1]) <= sdp.MAX_TEXT and asked[-1].endswith(" end."), ("translator input", len(asked[-1]))
p.translator = None
p.update_label(long, {"text": long, "audio_source_id": "desktop"}, is_final=True)
line = p.transcriptions[-1]
assert len(line) <= sdp.MAX_TEXT and line.endswith(" end."), ("shown", len(line))
print("long line ok")

# Your words (the app's list) also when nothing is translated: speech already in the captions' language.
import tempfile
words = os.path.join(tempfile.mkdtemp(), "words.txt")
with open(words, "w", encoding="utf-8") as f:
    f.write("cooper netties = Kubernetes\n")
p.glossary_file = words
for final in (False, True):
    p.get_plugin_setting = {"extra_intermediate_line": True}.get
    p.update_label("We run cooper netties", {"text": "We run cooper netties"}, is_final=final)
    line = p.transcriptions[-1] if final else p.current_intermediate_transcription
    assert line == "We run Kubernetes", ("your words", final, line)
assert "We run Kubernetes" not in p.originals, "no small copy of the line above itself"
sent = []
sys.modules["settings"] = types.SimpleNamespace(GetOption={"current_language": "auto", "trg_lang": "eng_Latn"}.get)
p.translator = types.SimpleNamespace(spoken=None)
p._plugin_translates, p._submit_translation =lambda r: True, lambda text, final, src: sent.append((text, src))
p.update_label("", {"text": "谢谢大家 ご視聴ありがとうございました", "language": "zh"}, is_final=True)
assert sent == [("谢谢大家", "zho_Hans")], ("the outro names the language", sent)
del sys.modules["settings"]
print("your words ok")
