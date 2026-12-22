"""AI answers checked by code (M3.3, docs/CONTRACTS.md §4.2–4.4).

1. The question becomes English search queries (the AI is asked only when the question is in
   Vietnamese, or always in "deep" mode).
2. find.search collects evidence; each item gets a number [#1], [#2], ...
3. The AI receives only these items and must return every sentence with item numbers.
4. Code checks every sentence (A1–A6). A sentence that fails is kept but struck, with the reason.

Views: "evidence4" (the four-part researcher format), "google" (legacy short summary),
"report5" (legacy five parts), and "table" (comparison table built by code from evidence units, no AI).
Speeds: "fast" (few items, one AI call for the answer) and "deep" (more queries, neighbouring
sentences added as extra items).

The API key lives in config/secrets.yaml (git-ignored). Nothing is sent anywhere unless a
provider is configured; only the question and the retrieved passages are sent, never whole PDFs.
"""

import html
import http.client
import json
import math
import os
import re
import signal
import shutil
import subprocess
import tempfile
import time
import unicodedata
import urllib.error
import urllib.request
from pathlib import Path

import yaml

from . import config, find, hedges, standard
from .db import paper_dir, read_jsonl
from .evidence import ATTRIBUTION, CONTRAST, DEFINITIVE, EFFECT_VERB, directions
from .notes import section_label
from . import sentences as sentence_utils
from .sentences import numbers

PROVIDERS = ("none", "deepseek", "gemini", "openai_compatible", "codex_cli",
             "anthropic", "ollama", "openrouter", "command", "mcp_agent")
DEFAULTS = {
    "provider": "none",
    "timeout_seconds": 300,
    "provider_timeouts": {
        "none": 300,
        "mcp_agent": 300,
        "deepseek": 300,
        "gemini": 300,
        "openai_compatible": 300,
        "anthropic": 300,
        "ollama": 300,
        "openrouter": 300,
        "codex_cli": 900,
        "command": 900,
    },
    "deepseek": {"base_url": "https://api.deepseek.com", "model": "deepseek-chat", "json_mode": True},
    "gemini": {"base_url": "https://generativelanguage.googleapis.com/v1beta/openai", "model": "gemini-2.5-flash",
               "json_mode": False},
    "openai_compatible": {"base_url": "http://127.0.0.1:20128/v1", "model": "", "json_mode": False},
    "codex_cli": {"command": "codex", "model": "gpt-5.6-luna", "reasoning": "low"},
    "anthropic": {"base_url": "https://api.anthropic.com/v1", "model": "claude-sonnet-5", "max_tokens": 4096},
    "ollama": {"base_url": "http://127.0.0.1:11434/v1", "model": "", "json_mode": True},
    "openrouter": {"base_url": "https://openrouter.ai/api/v1", "model": "", "json_mode": False},
    # Any command-line AI that reads the prompt on stdin and prints the reply, e.g. ["claude", "-p"] or ["gemini", "-p"].
    "command": {"run": [], "model": ""},
    "mcp_agent": {"model": ""},
    "tasks": {},
    "fast": {"max_items": 12, "queries": 1},
    "deep": {"max_items": 30, "queries": 3, "context_for_top": 8, "context_window": 2, "max_total_items": 45},
}
SECRETS = config.CONFIG_DIR / "secrets.yaml"
ANSWER_CACHE = config.CACHE_DIR / "answers"

# Vietnamese wording (the answers are written in Vietnamese); Vietnamese hedge words live in config/hedge_lexicon.yaml
VI_DEFINITIVE = re.compile(r"\b(gây ra|dẫn đến|dẫn tới|chứng minh|khẳng định|chắc chắn|là nguyên nhân|"
                           r"quyết định|xác nhận|do đó|khiến|gây nên|làm cho|chứng tỏ)\b", re.I)
# AN-04: a bare "theo" (theo thời gian) or the "dẫn" of "dẫn đến" attributes nothing; "theo" needs a study / author / year
# after it. "Author Year đề xuất / proposed ..." (the cited authors' own hypothesis) is attribution too.
_CAP = r"[A-Z\u0110\u0102\u01a0\u01af\u00c0-\u00d6\u00d8-\u00de]"   # an uppercase initial; Vietnamese Đ Ă Ơ Ư included
VI_ATTRIBUTION = re.compile(r"\b(theo (?:nghiên cứu|tác giả|báo cáo|(?:19|20)\d\d|(?-i:(?!Hình|Bảng|Figure|Table)" + _CAP + r"\w+))|trích|"
                            r"được báo cáo|báo cáo|cho rằng|nhắc lại|dẫn lại|dẫn(?!\s+(?:đến|tới))|mô tả|"
                            r"tổng quan|nghiên cứu trước|bài được trích|đã được chỉ ra)\b|"
                            r"(?-i:\b" + _CAP + r"\w+)(?: et al\.?| và cs\.?| và cộng sự)?,? \(?\d{4}\)?,? (?:đã )?"
                            r"(?:đề xuất|gợi ý|giả thuyết|đưa ra giả thuyết|proposed|suggested|hypothesi[sz]ed)\b", re.I)
# AN-11: an affirming result verb in a "cannot conclude" sentence. Reuses the definitive lexicons; a negator or modal in the
# 20 words before it (Vietnamese "Không thể kết luận rằng X ... gây ra" is long), inside its clause, is what a limits sentence says ("does not prove", "không chứng minh được").
_AFFIRM_EXTRA = re.compile(r"\bshow(?:s|ed)? that\b", re.I)
_NOT_AFFIRMING = re.compile(r"^(?:due to|because of|do đó)$", re.I)   # connectives that give the reason for a limit
_NEGATED = re.compile(r"\b(?:not|no|cannot|never|neither|nor|without|unable|may|might|could|"
                      r"possibly|whether|wrong|insufficient|lack\w*|fail\w*|nothing|rarely|không|chưa|chẳng|khó|có thể|liệu)\b|n't",
                      re.I)   # "can", "would", "should" hedge nothing ("we can prove")
_CLAUSE_END = re.compile(r"[;:,.()]|\b(?:and|but|however|therefore|though|although|whereas|while|so|và|nhưng|tuy nhiên|vì vậy|"
                         r"mặc dù|trong khi|song)\b", re.I)


def _affirms(text):
    for rx in (VI_DEFINITIVE, DEFINITIVE, _AFFIRM_EXTRA):
        for m in rx.finditer(text):
            before = " ".join(_CLAUSE_END.split(text[:m.start()])[-1].split()[-20:])
            if not _NOT_AFFIRMING.match(m.group(0)) and not _NEGATED.search(before):
                return True
    return False
VI_REVIEW = re.compile(r"\b(tổng quan|review|bài tổng hợp)\b", re.I)
# a noun use ("chất ức chế HDAC" = an inhibitor, "dấu ấn ức chế" = a repressive mark) states no direction;
# only those two words: "histone tăng", "dấu ấn giảm" are real directions; "hóa/hợp/hoạt chất ức chế X" can be a verb (W14)
_NOUN_CHAT = r"(?<!(?<!hóa )(?<!hợp )(?<!hoạt )chất )"
# ↑ / ↓ / "không đổi": the BS bullets write directions as arrows (NP step BS), so A6 reads them too
VI_UP = re.compile(rf"\b(tăng|cao hơn|nhiều hơn|cải thiện|thúc đẩy|{_NOUN_CHAT}kích thích)\b|↑", re.I)
VI_DOWN = re.compile(rf"\b(giảm|thấp hơn|ít hơn|{_NOUN_CHAT}(?<!dấu ấn )(?<!marks )ức chế|suy giảm|kém hơn)\b|↓", re.I)
VI_NOCHANGE = re.compile(r"\b(không (?:có )?(?:khác biệt|thay đổi|đổi|ảnh hưởng|liên quan|tương quan)|tương đương)\b", re.I)
NON_SIGNIFICANCE = hedges.Finder({"non_significance"})   # EV-22: "không đáng kể", "không có ý nghĩa" ... live in config/hedge_lexicon.yaml only
# AN-12: an item is written [#n]; a plain [n] / [n-m] / [40-42] is a literature reference, never an item
_MARKERS = re.compile(r"\[#(\d{1,9})\]", re.ASCII)  # ASCII digits only: "٣" / fullwidth "１" are not item numbers
_LITERATURE = re.compile(r"\[\s*#?\d+(?:\s*[,–-]\s*#?\d+)*\s*\]")
_ITEM_REF = re.compile(r"\[#(\d{1,9})\]|(\d{1,9})", re.ASCII)


def _item_number(value):
    """An item number: an int or its digit string / "[#n]" form. bool, float (NaN, Infinity) and the rest -> None."""
    if type(value) is int:
        return value
    match = _ITEM_REF.fullmatch(value.strip()) if isinstance(value, str) else None
    return int(match.group(1) or match.group(2)) if match else None


CHECK_TEXT = {
    "A1": "không dẫn mục bằng chứng nào có trong danh sách",
    "A2": "có con số không có trong các mục được dẫn",
    "A3": "câu trả lời nói chắc chắn hoặc nhân quả hơn mức nguồn nói (nguồn chỉ ở mức có thể/liên quan)",
    "A4": "ý của bài khác (câu trích dẫn) bị viết như kết quả gốc, thiếu “theo …”",
    "A5": "chỉ dựa trên bài tổng quan (review) mà không ghi rõ",
    "A6": "chiều thay đổi (tăng/giảm) ngược với nguồn",
    "A7": "bỏ mất từ chỉ sự không chắc chắn hoặc mức độ yếu trong nguồn",
    "A8": "tham chiếu ghi chú không có trong danh sách được máy chủ cho phép",
}
CHECK_TEXT["A9"] = "câu Phần 2 mở đầu bằng verdict trần; nêu điều các mục được dẫn báo cáo"
CHECK_TEXT["A10"] = "câu nêu mốc/định danh hoặc điều kiện (vd. thủy tinh hóa) mà không mục nào được dẫn có"
CHECK_TEXT["A11"] = ("câu không có đúng một loại cơ sở: Phần 3 cần mục [#n] hoặc note của máy chủ, hoặc chỉ riêng "
                     "'ai_knowledge'; kiến thức của AI không được dùng ngoài Phần 3")
CHECK_TEXT["A12"] = "câu trích mục chưa được đọc toàn văn (chỉ thấy trong mục lục)"
CHECK_TEXT["A13"] = ("câu của AI dùng chữ chỉ tần suất (đa số, thường, most, usually): tần suất chỉ có trong dòng "
                     "đếm của code (AN-21)")
STRIKE = {"A1", "A2", "A3", "A4", "A6", "A7", "A8", "A10", "A11"}   # A5, A9, A12 and A13 are warnings
AI_KNOWLEDGE = "ai_knowledge"   # AN-15: the one basis value of a Part 3 sentence that rests on model knowledge
REASONING_NOTE = "Suy luận của AI — không phải nội dung tài liệu."   # AN-15: the Part 3 line of both renderers
AI_KNOWLEDGE_LABEL = "kiến thức của AI (không phải bằng chứng trong thư viện)"   # one label: renderer, MCP INSTRUCTIONS, protocol


# ---------------------------------------------------------------- settings

def settings(task=None):
    """config/ai.yaml merged over the defaults; the key comes from config/secrets.yaml.

    `task` (answer | synthesis | enrichment | crosscheck) applies `ai.tasks.<task>`, which is either a provider
    name or {provider: ..., model: ...}; unset tasks use the main `ai.provider`."""
    path = config.CONFIG_DIR / "ai.yaml"
    s = json.loads(json.dumps(DEFAULTS))
    user, error = {}, None
    if path.is_file():
        try:  # the researcher edits this file by hand: a typo must give a message, not a crash
            user = (yaml.safe_load(path.read_text(encoding="utf-8-sig")) or {}).get("ai") or {}
        except (yaml.YAMLError, AttributeError, UnicodeDecodeError) as e:
            error = f"config/ai.yaml viết sai (sửa lại rồi mở lại trang): {str(e).splitlines()[0][:160]}"
        if not isinstance(user, dict):
            user, error = {}, "config/ai.yaml: mục ai: phải là một nhóm (provider: ..., model: ...)"
    for k, v in user.items():
        if v is None:                     # an emptied block ("ollama:" with nothing under it) keeps the defaults
            continue
        if isinstance(v, dict) and isinstance(s.get(k), dict):
            s[k].update({kk: vv for kk, vv in v.items() if vv is not None})
        elif not isinstance(s.get(k), dict):   # a wrong type for a block (e.g. "deepseek: abc") is ignored
            s[k] = v
    route = s["tasks"].get(task) if task else None
    if not route and task in ("figure_reading", "node_card"):  # own route absent: use the generic analysis route
        route = s["tasks"].get("analysis")
    if isinstance(route, str) and route:
        s["provider"] = route
    elif isinstance(route, dict) and route.get("provider"):
        s["provider"] = route["provider"]
        if isinstance(s.get(route["provider"]), dict):  # model, or command `run`: one task may use another model
            s[route["provider"]] = {**s[route["provider"]],
                                    **{k: v for k, v in route.items() if k != "provider" and v not in (None, "")}}
    if s["provider"] not in PROVIDERS:
        error = error or (f"config/ai.yaml: không có AI tên “{s['provider']}” (ai.provider hoặc ai.tasks.{task}); "
                          f"chọn một trong: {', '.join(PROVIDERS)}")
        s["provider"] = "none"
    try:
        if not math.isfinite(float(s["timeout_seconds"])) or float(s["timeout_seconds"]) <= 0:
            raise ValueError
    except (TypeError, ValueError):
        s["timeout_seconds"] = DEFAULTS["timeout_seconds"]
    s["timeout_seconds"] = timeout_for(s)
    s["task"] = task
    s["config_error"] = error
    return s


def timeout_for(s, provider=None):
    """Return the positive timeout selected for a provider."""
    selected = provider or s.get("provider")
    values = s.get("provider_timeouts")
    value = values.get(selected) if isinstance(values, dict) else None
    if value is None:
        value = s.get("timeout_seconds", DEFAULTS["timeout_seconds"])
    try:
        value = float(value)
    except (TypeError, ValueError):
        value = float(DEFAULTS["timeout_seconds"])
    if not math.isfinite(value) or value <= 0:
        value = float(DEFAULTS["timeout_seconds"])
    return value


def model_of(s):
    """Model name recorded next to AI output.

    For `command` it is the `--model` inside `run` (what really runs), never the hand `model:` label, which a
    task route without its own `model` inherits from the shared block; no `--model` = "" (the CLI's default)."""
    p = s["provider"]
    if p == "command":
        run = [str(x) for x in (s.get(p) or {}).get("run") or []]
        for i, arg in enumerate(run):
            if arg.startswith("--model="):
                return arg.split("=", 1)[1]
            if arg == "--model" and i + 1 < len(run):
                return run[i + 1]
        return ""
    return str((s.get(p) or {}).get("model") or "") if isinstance(s.get(p), dict) else ""


def _secret(name):
    if not SECRETS.is_file():
        return ""
    try:
        data = yaml.safe_load(SECRETS.read_text(encoding="utf-8-sig"))
    except (yaml.YAMLError, UnicodeDecodeError):   # reported as a missing key, never as a crash
        return ""
    return str(data.get(name) or "").strip() if isinstance(data, dict) else ""


def provider_status(s=None):
    """What the web page shows next to the question box."""
    s = s or settings("answer")
    p = s["provider"]
    if s.get("config_error"):
        return {"ready": False, "provider": p, "message": s["config_error"]}
    if p == "none":
        return {"ready": False, "provider": p, "message": "Chưa chọn AI (config/ai.yaml). Vẫn tìm kiếm và xem bảng so sánh được."}
    if p == "mcp_agent":
        return {"ready": False, "provider": p, "mcp": True,
                "message": "AI chạy qua MCP: mở ứng dụng AI đã nối MCP (Claude Desktop, Claude Code, Codex, "
                           "Gemini CLI, Cursor…) và nhờ nó làm việc; xem HUONG_DAN.md, mục “Chọn AI”."}
    if p in KEY_NEEDED and not _secret(f"{p}_api_key"):
        return {"ready": False, "provider": p,
                "message": f"Thiếu key hoặc đọc không được: thêm dòng {p}_api_key: ... vào config/secrets.yaml"}
    if p in ("openai_compatible", "ollama", "openrouter") and not s[p].get("model"):
        return {"ready": False, "provider": p, "message": f"Thiếu tên model trong config/ai.yaml ({p}.model)"}
    if p == "command":
        run = s[p].get("run") or []
        if not run or not shutil.which(str(run[0])):
            return {"ready": False, "provider": p,
                    "message": "Chưa ghi lệnh AI (command.run) trong config/ai.yaml, hoặc không tìm thấy lệnh đó"}
    if p == "codex_cli":
        if not shutil.which(s[p].get("command") or "codex"):
            return {"ready": False, "provider": p, "message": "Không tìm thấy lệnh codex trên máy này"}
        if not (_codex_home() / "auth.json").is_file():
            return {"ready": False, "provider": p, "message": "Codex chưa đăng nhập: mở Codex và đăng nhập (hoặc chạy codex login)"}
        return {"ready": True, "provider": p, "model": s[p].get("model", ""),
                "message": f"AI: Codex (tài khoản đang đăng nhập) · {s[p].get('model') or 'model mặc định'}"}
    model = model_of(s)
    return {"ready": True, "provider": p, "model": model, "message": f"AI: {p} · {model}"}


AI_TASKS = ("answer", "analysis", "synthesis", "enrichment", "crosscheck", "figure_reading", "node_card")  # every settings(<task>) caller
KEY_NEEDED = ("deepseek", "gemini", "anthropic", "openrouter")   # provider_status refuses these without <p>_api_key
KEY_PROVIDERS = KEY_NEEDED + ("openai_compatible", "ollama")       # every <p>_api_key read by _secret (the last two optional)


def mask_secrets(text):
    """The whole key, then any 4+ character piece of it (an error body cut at 300 characters, "sk-...abcd"), as ***."""
    secrets = [v for v in (_secret(f"{p}_api_key") for p in KEY_PROVIDERS) if v]
    for v in secrets:
        text = str(text).replace(v, "***")
    return re.sub(r"[\w-]{4,}", lambda m: "***" if any(m.group() in v for v in secrets) else m.group(), str(text))


def ai_check(call=False):
    """`kb.py ai-check`: provider + readiness per AI task; key only as present/missing, never its value.

    With `call` one tiny prompt goes through _chat to each ready provider (once per provider+model); otherwise nothing is sent."""
    clean = mask_secrets
    rows, called = [], {}
    for task in AI_TASKS:
        s = settings(task)
        status = provider_status(s)
        row = {"task": task, "provider": status["provider"], "ready": status["ready"], "message": clean(status["message"]),
               "key": "present" if _secret(f"{status['provider']}_api_key") else
               "missing" if status["provider"] in KEY_NEEDED else "not needed"}
        if call and status["ready"]:
            who = (status["provider"], model_of(s), repr(s.get(status["provider"])))   # two commands with no --model differ by run
            if who not in called:
                try:
                    text, _ = _chat(s, "You are a connection test.", 'Reply with the JSON {"ok": true}.')   # json_mode providers refuse a prompt without "JSON"
                    called[who] = {"ok": True, "reply": clean(text)[:80]}
                except Exception as e:  # any provider failure is a report line, not a crash; AIError text is already Vietnamese
                    called[who] = {"ok": False, "error": clean(e)[:300]}
            row["call"] = called[who]
        rows.append(row)
    return rows


# ---------------------------------------------------------------- calling the model

class AIError(Exception):
    pass


class ProviderTimeout(AIError):
    """A provider reached its wall-clock limit and was stopped."""

    status = "provider_timeout"

    def __init__(self, provider, timeout):
        self.provider = str(provider)
        self.timeout = float(timeout)
        super().__init__(f"{self.provider} exceeded its provider timeout ({self.timeout:g}s)")


HTTP_HINT = {400: "yêu cầu bị từ chối (kiểm tra tên model trong config/ai.yaml)",
             401: "key sai hoặc đã hết hạn (kiểm tra config/secrets.yaml)",
             403: "key không có quyền dùng model này",
             404: "không có model hoặc địa chỉ này (kiểm tra model/base_url trong config/ai.yaml)",
             429: "hết lượt hoặc gọi quá nhanh; chờ một lúc hoặc nạp thêm hạn mức",
             500: "máy chủ AI đang lỗi; thử lại sau", 502: "máy chủ AI đang lỗi; thử lại sau",
             503: "máy chủ AI đang quá tải; thử lại sau"}


def _post_json(p, req, timeout):
    """Send one HTTP request to an AI provider; every failure becomes an AIError in plain Vietnamese."""
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:300]
        raise AIError(f"{p} trả lỗi {e.code}: {HTTP_HINT.get(e.code, 'xem chi tiết')}. Chi tiết: {detail}") from None
    except urllib.error.URLError as e:
        if isinstance(e.reason, TimeoutError) or "timed out" in str(e.reason).lower():
            raise ProviderTimeout(p, timeout) from None
        raise AIError(f"Không gọi được {p} (kiểm tra mạng / base_url, hoặc tăng timeout_seconds): {e}") from None
    except TimeoutError:
        raise ProviderTimeout(p, timeout) from None
    except (OSError, http.client.HTTPException) as e:
        raise AIError(f"Không gọi được {p} (kiểm tra mạng / base_url, hoặc tăng timeout_seconds): {e}") from None
    except ValueError:
        raise AIError(f"{p} trả về nội dung không phải JSON (base_url có đúng không?)") from None
    if not isinstance(data, dict):
        raise AIError(f"{p} trả kết quả lạ: {str(data)[:300]}")
    return data


def _kill_process_tree(proc):
    """Stop a CLI and all descendants after a provider timeout."""
    if os.name == "nt":
        try:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
        except (FileNotFoundError, OSError, subprocess.TimeoutExpired):
            pass
    else:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except (ProcessLookupError, OSError):
            pass
    try:
        proc.kill()
    except (ProcessLookupError, OSError):
        pass
    try:
        proc.wait(timeout=5)
    except (subprocess.TimeoutExpired, OSError):
        pass


def _run_cli(cmd, prompt, timeout, cwd=None, provider="command"):
    """Run a CLI provider with a wall-clock timeout and tree cleanup."""
    kwargs = {
        "stdin": subprocess.PIPE, "stdout": subprocess.PIPE, "stderr": subprocess.PIPE,
        "text": True, "encoding": "utf-8", "errors": "replace", "cwd": cwd,
    }
    if os.name != "nt":
        kwargs["start_new_session"] = True
    proc = subprocess.Popen(cmd, **kwargs)
    try:
        stdout, stderr = proc.communicate(input=prompt, timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_process_tree(proc)
        try:
            proc.communicate(timeout=5)
        except (subprocess.TimeoutExpired, OSError):
            pass
        raise ProviderTimeout(provider, timeout) from None
    return subprocess.CompletedProcess(cmd, proc.returncode, stdout, stderr)


def _chat(s, system, user):
    """One request; returns (text, usage dict)."""
    p = s["provider"]
    if p == "codex_cli":
        return _codex(s, system, user)
    if p == "anthropic":
        return _anthropic(s, system, user)
    if p == "command":
        return _command(s, system, user)
    if p in ("none", "mcp_agent"):
        raise AIError("Không có AI tự chạy (provider: " + p + "). "
                      + ("Dùng một ứng dụng AI nối qua MCP." if p == "mcp_agent" else "Chọn AI trong config/ai.yaml."))
    conf = s[p]
    body = {"model": conf["model"], "temperature": 0.1,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    if conf.get("json_mode"):
        body["response_format"] = {"type": "json_object"}
    headers = {"Content-Type": "application/json"}
    key = _secret(f"{p}_api_key")
    if key:
        headers["Authorization"] = f"Bearer {key}"
    url = conf["base_url"].rstrip("/") + "/chat/completions"
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST")
    data = _post_json(p, req, s["timeout_seconds"])
    try:
        text = data["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError):
        raise AIError(f"{p} trả kết quả lạ: {str(data)[:300]}") from None
    return text, data.get("usage") or {}


def _anthropic(s, system, user):
    """Claude via the Anthropic Messages API (key: anthropic_api_key in config/secrets.yaml)."""
    conf = s["anthropic"]
    key = _secret("anthropic_api_key")
    body = {"model": conf["model"], "max_tokens": int(conf.get("max_tokens") or 4096), "temperature": 0.1,
            "system": system, "messages": [{"role": "user", "content": user}]}
    headers = {"Content-Type": "application/json", "x-api-key": key, "anthropic-version": "2023-06-01"}
    req = urllib.request.Request(conf["base_url"].rstrip("/") + "/messages", data=json.dumps(body).encode("utf-8"),
                                 headers=headers, method="POST")
    data = _post_json("anthropic", req, s["timeout_seconds"])
    text = "".join(block.get("text", "") for block in data.get("content") or []
                   if isinstance(block, dict) and block.get("type") == "text")
    if not text:
        raise AIError(f"anthropic trả kết quả lạ: {str(data)[:300]}")
    return text, data.get("usage") or {}


def _command(s, system, user, image_paths=()):
    """Any command-line AI: the prompt goes to stdin, the reply is read from stdout.

    Examples for `command.run` in config/ai.yaml: ["claude", "-p"], ["gemini", "-p"], ["ollama", "run", "qwen3"].
    Images (figure reading) are copied into the CLI's empty working folder and named in the prompt: the CLI must
    be able to open a local image file (claude -p reads it with its file tool)."""
    run = [str(x) for x in s["command"].get("run") or []]
    exe = shutil.which(run[0]) if run else None
    if not exe:
        raise AIError("Không tìm thấy lệnh AI trong command.run (config/ai.yaml)")
    with tempfile.TemporaryDirectory(prefix="kb_ai_") as tmp:  # an empty working folder: no project files exposed
        names = [f"image{i}{Path(p).suffix}" for i, p in enumerate(image_paths, 1)]
        for path, name in zip(image_paths, names):
            shutil.copyfile(path, Path(tmp) / name)
        tail = (f"The image to read is the file {', '.join(names)} in the current folder: open it with your file "
                "reading tool and run no other command or tool." if names else "Do not run any command or tool.")
        prompt = system + "\n\n" + user + "\n\n" + tail + " Reply with the JSON only."
        proc = _run_cli([exe, *run[1:]], prompt, s["timeout_seconds"], cwd=tmp, provider="command")
    if proc.returncode or not (proc.stdout or "").strip():
        detail = ((proc.stderr or "") + (proc.stdout or "")).strip()[-300:] or "không in ra gì"
        raise AIError(f"Lệnh AI không trả lời (mã {proc.returncode}): {detail}")
    return proc.stdout, {"model": model_of({**s, "provider": "command"}) or run[0]}


CODEX_NOT_LOGGED_IN = re.compile(r"not logged in|log ?in|401|unauthori[sz]ed|auth(?:entication)? (?:failed|required)|"
                                 r"token (?:expired|invalid)|refresh token", re.I)
CODEX_NO_QUOTA = re.compile(r"usage limit|rate limit|429|quota|too many requests|limit reached|credits", re.I)
CODEX_BAD_MODEL = re.compile(r"model.{0,80}(?:not supported|not found|does not exist|not available|no access|unknown)|"
                             r"(?:unsupported|unknown|invalid) model", re.I)


def _codex_home():
    import os
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def _codex(s, system, user):
    """Codex CLI with whatever ChatGPT account is logged in right now (no API key); no tools, read-only, no repo.

    Codex reads the login from CODEX_HOME at every call. A unavailable configured model
    returns an error instead of silently spending quota on a different model."""
    conf = s["codex_cli"]
    exe = shutil.which(conf.get("command") or "codex")
    if not exe:
        raise AIError("Không tìm thấy lệnh codex. Cài Codex CLI (npm i -g @openai/codex) hoặc đổi provider trong config/ai.yaml.")
    prompt = system + "\n\n" + user + "\n\nDo not run any command or tool. Reply with the JSON only."
    work = config.CACHE_DIR / "codex_answer"
    work.mkdir(parents=True, exist_ok=True)
    attempts = [conf.get("model") or None]
    last = ""
    for model in attempts:
        with tempfile.TemporaryDirectory(dir=work) as tmp:
            out = Path(tmp) / "last.txt"
            cmd = [exe, "exec", "--json", "--skip-git-repo-check", "--ephemeral", "--ignore-user-config",
                   "-s", "read-only", "-C", tmp, "-o", str(out)]
            if model:
                cmd += ["-m", model]
                if conf.get("reasoning"):
                    cmd += ["-c", f'model_reasoning_effort="{conf["reasoning"]}"']
            cmd.append("-")
            try:
                proc = _run_cli(cmd, prompt, s["timeout_seconds"], provider="codex_cli")
            except FileNotFoundError:
                raise AIError("Không tìm thấy lệnh codex") from None
            if out.is_file() and out.read_text(encoding="utf-8").strip() and proc.returncode == 0:
                usage = {"model": model or "mặc định của tài khoản"}
                for line in (proc.stdout or "").splitlines():
                    try:
                        event = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(event, dict) and event.get("type") == "turn.completed" and isinstance(event.get("usage"), dict):
                        for key, value in event["usage"].items():
                            if type(value) in (int, float):
                                usage[key] = usage.get(key, 0) + value
                return out.read_text(encoding="utf-8"), usage
            output = (proc.stderr or "") + "\n" + (proc.stdout or "")
            last = "\n".join(line for line in output.splitlines() if "error" in line.lower())[-600:] or output[-600:]
        if model and CODEX_BAD_MODEL.search(last):
            break               # configured model only; no hidden quota-consuming fallback
        break
    if CODEX_NO_QUOTA.search(last):
        raise AIError("Tài khoản Codex đang đăng nhập đã hết lượt dùng. Đổi sang tài khoản khác trong Codex "
                      "(hoặc chờ hồi lượt), rồi bấm tìm lại — không cần tắt trang.")
    if CODEX_NOT_LOGGED_IN.search(last):
        raise AIError("Codex chưa đăng nhập hoặc phiên đăng nhập đã hết hạn. Mở Codex và đăng nhập lại "
                      "(hoặc chạy: codex login), rồi bấm tìm lại.")
    raise AIError(f"Codex không trả lời: {last[-300:]}")


def _json(text):
    """The first JSON object in a model reply (models sometimes wrap it in ``` or prose)."""
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    try:
        data = json.loads(text)
        if isinstance(data, (dict, list)):   # a bare number or string is not an answer
            return data
    except ValueError:
        pass
    start = text.find("{")
    while start != -1:
        depth = 0
        for i in range(start, len(text)):
            if text[i] == "{":
                depth += 1
            elif text[i] == "}":
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(text[start:i + 1])
                    except ValueError:
                        break
        start = text.find("{", start + 1)
    raise AIError("AI không trả về JSON đọc được")


# ---------------------------------------------------------------- 1. queries

QUERY_SYSTEM = """You turn a biomedical researcher's question into English keyword queries for a full-text
search engine (SQLite FTS5 with stemming) over the researcher's own library of papers.
Rules: English only; use standard biomedical terms (MeSH-style) and common synonyms/abbreviations;
2-6 words per query; no boolean operators; put an exact multi-word term in double quotes only when
needed. Reply with JSON: {"queries": ["...", "..."], "english_question": "..."}"""


def make_queries(s, question, n):
    text, usage = _chat(s, QUERY_SYSTEM, f"Question: {question}\nGive at most {n} queries.")
    data = _json(text)
    if isinstance(data, list):              # a bare list of queries
        data = {"queries": data}
    queries = [str(q).strip() for q in _pick(data, "queries") or [] if isinstance(q, str) and q.strip()][:n]
    if not queries:
        raise AIError("AI không trả về từ khóa tìm kiếm nào")
    return queries, str(data.get("english_question") or "").strip(), usage


# ---------------------------------------------------------------- 2. evidence items

MAX_SENTENCE_ITEMS_PER_UNIT = 3

def _unit_details(paper_id, unit_ids):
    """model/intervention/outcome of these units, read from the paper's evidence.jsonl."""
    wanted = set(unit_ids)
    return {u["unit_id"]: u for u in read_jsonl(paper_dir(paper_id) / "evidence.jsonl") if u["unit_id"] in wanted}


def part_run(query, r):
    """RT-05: the search summary of one query (a part of the question); the written answer names every part not found."""
    return {"query": query, "mode": r["mode"], "total": r["total"], "groups": len(r["groups"]),
            "best_groups_matched": r.get("best_groups_matched", 0), "not_found": r.get("not_found", False),
            "not_found_message": r.get("not_found_message")}


def not_found_lines(runs):
    """RT-05 / AN-21: one Part 4 line per question part (query) whose search says not found, written by code."""
    return list(dict.fromkeys(f"«{r['query']}»: {r['not_found_message']}" for r in runs or () if r.get("not_found")))


def collect(con, cfg, queries, vault, all_vaults, filters, max_items):
    """Evidence items of all queries.  Every query keeps its own top items (a fair share of the
    slots, RT-07); the rest of the slots go to the best scores."""
    merged, reserved, runs = {}, [], []
    share = max(1, max_items // max(len(queries), 1))
    for q in queries:
        r = find.search(con, cfg, q, vault=vault, all_vaults=all_vaults, filters=filters, limit=max_items)
        runs.append(part_run(q, r))
        own = sorted(source_items(con, r["hits"], r["groups"]), key=lambda h: -h["score"])
        reserved += [h["id"] for h in own[:share]]
        for h in own:
            if h["id"] not in merged or merged[h["id"]]["score"] < h["score"]:
                merged[h["id"]] = h
    ordered = sorted(merged.values(), key=lambda h: -h["score"])
    keep = set(reserved[:max_items])
    for h in ordered:
        if len(keep) >= max_items:
            break
        keep.add(h["id"])
    return [h for h in ordered if h["id"] in keep][:max_items], runs


def source_items(con, hits, groups=None):
    """Unaccepted generated units contribute at most three source sentences: those that match the
    query `groups` (most groups first, RT-07), the first three when `groups` is not given or none matches.

    The selected sentence is still rendered from the source row.  If it is the
    first part of a stored or read-time continuation chain, ``_whole_quote``
    joins the chain so bounding item count does not turn a source fragment into
    a standalone claim.
    """
    out, seen = [], set()
    for hit in hits:
        if hit.get('kind')=='unit' and hit.get('status') not in ('ok','human_confirmed'):
            sids=list(dict.fromkeys(hit.get('sentence_ids') or []))
            rows=[con.execute('SELECT s.*,pa.evidence_type AS paper_evidence_type,pa.publication_types FROM sentences s JOIN papers pa ON pa.paper_id=s.paper_id WHERE s.sentence_id=?',(sid,)).fetchone() for sid in (sids if groups else sids[:MAX_SENTENCE_ITEMS_PER_UNIT])]
            rows=[dict(r) for r in rows if r]
            if groups:
                patterns=find._group_patterns(groups)
                count=lambda r:sum(1 for p in patterns if p.search(sentence_utils.fold_search_glyphs(r['text'] or '')))
                best=[r['sentence_id'] for r in sorted((r for r in rows if count(r)),key=lambda r:-count(r))[:MAX_SENTENCE_ITEMS_PER_UNIT]]
                rows=[r for r in rows if r['sentence_id'] in best] or rows[:MAX_SENTENCE_ITEMS_PER_UNIT]  # unit order is kept
            replacements=[]
            for row in rows:
                item=find._sentence_hit(row)
                item['score']=hit.get('score',0)
                replacements.append(item)
        else:
            replacements=[hit]
        for item in replacements:
            # Keep provenance when a flagged generated unit is replaced by its original sentence.
            if hit.get("analysis_origin"):
                item["analysis_origin"] = hit["analysis_origin"]
            if item['id'] not in seen:
                out.append(item)
                seen.add(item['id'])
    find._attach_citations(con,out)
    return out


def add_context(con, hits, top, window, max_total):
    """Deep mode: the sentences around the best hits become extra (citable) items."""
    have = {sid for h in hits for sid in h["sentence_ids"]}
    extra = []
    for h in hits[:top]:
        for sid in h["sentence_ids"][:1] + h["sentence_ids"][-1:]:
            for c in find.context(con, sid, window):
                if c["sentence_id"] in have or len(hits) + len(extra) >= max_total:
                    continue
                have.add(c["sentence_id"])
                extra.append({"kind": "sentence", "id": c["sentence_id"], "paper_id": h["paper_id"],
                              "unit_type": None, "label": "Câu lân cận (nguyên văn)", "statement": None,
                              "text": c["text"], "sentence_ids": [c["sentence_id"]], "pages": [c["page"]],
                              "sections": [c["section"]], "sentence_kind": c["kind"],
                              "review_paper": h["review_paper"], "score": 0, "context_of": h["id"]})
    find._attach_citations(con, extra)
    return hits + extra


def _unit_flags(item, vault=None):
    """The v1.11 flag lines the paper note shows under the evidence unit of an item (CT.1 point 3); none for a sentence."""
    from . import flags  # late: flags reaches the conform checks, which import this module
    return flags.unit_lines(item, vault) if item.get("kind") == "unit" else []


def _item_block(n, h, card):
    where = f"{section_label((h['sections'] or [''])[0])}, p. {', '.join(str(p) for p in h['pages'])}"
    kind = h["unit_type"] or h.get("sentence_kind") or "sentence"
    lines = [f"[#{n}] {card.get('cite', h['paper_id'])} · {kind} · {where}"
             + (" · REVIEW ARTICLE" if h["review_paper"] else "")
             + (" · hedged" if h.get("hedging") == "hedged" else "")]
    if h.get("analysis_origin") == "heuristic_draft":
        lines.append("Unit type assigned by rule script (heuristic_draft): rely on the quoted sentence, not on the type label.")
    lines.append(f"Verbatim: {h['text']}")
    from . import figure_reading  # late: figure_reading imports answer
    flags = figure_reading.sentence_warnings(h["paper_id"])
    lines += [f"WARNING: {flags[sid]}" for sid in dict.fromkeys(h.get("sentence_ids") or []) if sid in flags]
    lines += [f"WARNING: {line}" for line in _unit_flags(h)]  # v1.11: the flags the paper note shows under this unit
    if h.get("cited_refs"):
        refs = "; ".join(f"[{r['num']}] {r['first_author'] or '?'} {r['year'] or ''}" for r in h["cited_refs"])
        lines.append(f"This passage cites other papers: {refs}")
    return "\n".join(lines)


# ---------------------------------------------------------------- 3. the answer

ANSWER_RULES = """You answer a biomedical researcher's question using ONLY the numbered evidence items below,
taken from the researcher's own library. You never use memory or outside knowledge, except in a Part 3 """ + (
    f'sentence whose basis is ["{AI_KNOWLEDGE}"] alone.') + """
Write in Vietnamese; keep biomedical terms in English in parentheses the first time, e.g. "tế bào Muse (Muse cells)".
For the default four-part format, return JSON with exactly these content fields:
{"answer": [{"text": "...", "evidence": [n]}],
 "reasoning": [{"text": "...", "basis": [n or a server-provided note path]}],
 "missing": ["..."]}.
Part 1 (Bằng chứng từ tài liệu) is written by code from the verbatim item text; never reproduce or paraphrase
that part yourself. Part 2 (Trả lời dựa trên bằng chứng) may only translate or restate the cited items; every
sentence must cite item numbers like [#2] or [#2][#5] (a plain [12] is a literature reference, not an item).
Part 3 ([REASONING] Phần suy luận của AI) is synthesis,
framing, or inference from source items and, on the neural route, the supplied vault note paths/wikilinks;
it is not document content and must always be labelled as reasoning. Cite its numeric sources in `basis` and
use only note references supplied by the server. Part 4 (Không tìm thấy / không chắc chắn) lists what is
missing and what remains uncertain. Do not put quotes in your response; code copies them from the store.
Numbers (n, %, p, doses, times) must be copied exactly as printed in the cited items (keep "." decimals).
Never add a number that is not in the cited items.
Keep the strength of the source: if an item says may / suggest / associated / hypothesis, write "có thể",
"gợi ý", "có liên quan", "giả thuyết" — never "gây ra", "chứng minh", "dẫn đến".
Association is not causation. An author's hypothesis or interpretation is not a demonstrated finding.
In a chain (cause -> process -> result) give each link the conditions its items state (species, stage,
dose); a link no item covers is written as not found in the items read, never filled from memory.
Items of type cited_statement or background report OTHER papers: write them as attribution, e.g.
"Theo tài liệu được Smith 2016 trích dẫn [12], ..." — never as a result of this library.
If an item is from a REVIEW ARTICLE say so briefly in brackets, e.g.
"(tổng quan Kelmorin 2026 trích Varnel 2008 và Ostrik 2018) [#1]", so it never reads as a primary result.
If the items do not answer (part of) the question, say plainly what was not found in the current library.
Never open a Part 2 sentence with a bare verdict such as "Có.", "Không.", "Yes.", or "No.";
state what the cited items report instead. If cited items disagree, Part 2 must present both
findings with their own item citations and must not collapse them into one verdict.
Reply with JSON only."""

VIEW_FORMAT = {
    "evidence4": """{"answer": [{"text": "... [#n]", "evidence": [n]}],
 "reasoning": [{"text": "...", "basis": [n, "server-note.md"]}],   // every basis non-empty; each chain link states its conditions
 "missing": ["what the question asks that the items do not cover"]}""",
    "google": """{"answer": [{"text": "one sentence [#n]", "evidence": [n]}],   // 3-6 sentences
 "missing": ["what the question asks that the items do not cover"]}""",
    "report5": """{"evidence": [{"text": "...", "evidence": [n]}],          // Bằng chứng: what the items show, most direct first
 "can_conclude": [{"text": "...", "evidence": [n]}],      // Kết luận được: only what the items support
 "cannot_conclude": [{"text": "...", "evidence": [n]}],   // Không kết luận được: tempting claims the items do NOT support, and why
 "missing": ["..."]}                                      // Còn thiếu: evidence one would need; not found in the current library""",
}


def build_prompt(question, english, items, cards, view, numbers=None):
    """`numbers`: the item numbers to show (a research session's session-wide numbers, NW-11); None numbers from 1."""
    numbers = range(1, len(items) + 1) if numbers is None else numbers
    blocks = "\n\n".join(_item_block(n, h, cards.get(h["paper_id"], {})) for n, h in zip(numbers, items))
    q = question + (f"\n(English: {english})" if english and english != question else "")
    bound = (f"between 1 and {len(items)}" if isinstance(numbers, range) else
             "the [#n] numbers of this research session (shown here or in its earlier rounds)")
    return (f"Question: {q}\n\nEvidence items:\n\n{blocks}\n\n"
            f"Answer format (JSON):\n{VIEW_FORMAT[view]}\n"
            "In \"cannot_conclude\" sentences, cite the items that show the limit. Evidence numbers must be "
            f"{bound}. Reasoning basis note references are accepted only when supplied by "
            "the server; a heuristic_draft type label is not evidence and must not replace the quoted sentence.")


# ---------------------------------------------------------------- 4. checking

_SLASH = re.compile(r"\b([A-Za-z]\w*?)(\d+)/(\d+)(\w*)")   # H3K4me2/3, H4K12/16ac, CD34/45
_MOD = r"(?:me\d?|ac|ph|ub)"
_MARKS = re.compile(rf"\b(H\d[A-Za-z]\d+)({_MOD})((?:/(?:{_MOD}|\d))+)\b", re.I)   # H3K4me2/me3, H3K4me1/2/3, H3K27ac/me3


def _marks(m):
    pre = re.match(r"[A-Za-z]*", m[2])[0]
    return " ".join(m[1] + (pre + p if p.isdigit() else p) for p in [m[2], *m[3].split("/")[1:]])


# no comma list and a capital B/H only: "Theo Bảng 2, 30% phôi", "mô hình 3 nhóm", "điển hình 3 ca" keep their numbers
_VI_LABEL = re.compile(r"\b(?-i:Bảng|Hình)\s*(?:bổ sung\s*)?S?\d{1,2}[A-Za-z]?(?:\s*(?:[–\-&]|và)\s*S?\d{1,2}[A-Za-z]?\b(?!\s*%))*", re.I)


def _claim_text(text):
    # "[3]" and "Figure 6" / "Table S1" are labels, not claim content; "H3K4me2/3" is two marks (AN-10), not the number 3
    text = sentence_utils.MENTION.sub(" ", _LITERATURE.sub(" ", text))   # first: "Table S1/2" is a label, not S1 + S2
    text = _VI_LABEL.sub(" ", text)   # "Bảng 2" / "Hình 3B" too
    return _SLASH.sub(lambda m: f"{m[1]}{m[2]}{m[4]} {m[1]}{m[3]}{m[4]}", _MARKS.sub(_marks, text))


def _answer_numbers(text):
    """Numbers in an answer sentence. A Vietnamese decimal comma ("3,5") is read both ways."""
    clean = _claim_text(text)
    found = numbers(clean)
    alt = numbers(re.sub(r"(?<=\d),(?=\d{1,2}\b)", ".", clean))
    return found, alt


def _identifier_numbers(terms):
    """Numbers embedded in known biomedical identifiers, not measurements.

    Terms are supplied by the source/card context (canonical name and aliases),
    so this does not turn arbitrary answer text into an exemption.  Splitting a
    letter-to-digit boundary handles ``SIRT1`` and ``H3K9me3`` while preserving
    the usual numeric normalisation for ``8-cell`` and ``2D/3D``.
    """
    pool = set()
    for term in terms or ():
        value = re.sub(r"(?<=[A-Za-z])(?=\d)", " ", str(term or ""))
        pool |= numbers(value)
    return pool


_ENTITY = re.compile(r"\b[A-Za-z]+\d\w*")   # H4K12ac, sip150, SIRT1: a name that carries a digit
_DIGIT_LED = re.compile(r"\b\d+[a-z]+[A-Z]\w*")   # 5mC, 5hmC, 6mA: A2 narrowing only (not A10)


# AN-10 condition terms (closed set): vitrification, slow freezing. An item about one cannot support a sentence about the other.
_CONDITIONS = {"vitrification": re.compile(r"vitrif|th(?:ủy|uỷ) tinh (?:hóa|hoá)"),
               "slow freezing": re.compile(r"slow[- ]freez|làm lạnh chậm|đông lạnh chậm")}


_GREEK = str.maketrans({"α": "alpha", "β": "beta", "γ": "gamma", "δ": "delta", "κ": "kappa"})


def _idents(text):
    """Identifier tokens (digit-bearing names such as H4K12ac, sip150) and condition terms of a text, case-folded.
    PDF "m^6A" is m6A; a superscript reference "H4K16ac^44" is H4K16ac; Greek letters are read as their names (TGF-β1 = TGF-beta1)."""
    text = re.sub(r"\^\d+(?:[,–-]\d+)*(?!\w)|[\^_]", "",unicodedata.normalize("NFC", _claim_text(text)).casefold().translate(_GREEK))
    return set(_ENTITY.findall(text)) | {name for name, rx in _CONDITIONS.items() if rx.search(text)}


def _foreign(sentence, held):
    """Identifiers of the sentence that no cited item holds. "H4K16" held covers "H4K16ac" (a suffix of up to 3 characters, both ways;
    a digit never extends a name: "CD3" is not "CD34")."""
    return {t for t in _idents(sentence) - held
            if not any(len(b := min(h, t, key=len)) < len(a := max(h, t, key=len)) <= len(b) + 3
                       and a.startswith(b) and not a[len(b)].isdigit() for h in held)}   # CD3 does not hold CD34


def _names(haystack, tokens):
    return any(re.search(r"(?<![a-z0-9])" + re.escape(t) + r"(?![a-z0-9])", haystack) for t in tokens)


_LEANS_ON_PREVIOUS = re.compile(r"\s*(?:However|But|Yet|Nevertheless|Nonetheless|Although|This|These|Such|It)(?![\w])")


def _claim_sentences(item_text, claim):
    """The sentence(s) of a cited unit that the claim restates: most words in common (a single-letter word counts
    only as a capital: "Y"). A one-sentence unit, or a claim sharing nothing, gives the whole text."""
    words = lambda s: {w.casefold() for w in re.findall(r"\w+", s) if len(w) > 1 or w.isupper()}
    mine = words(_claim_text(claim))
    parts = [item_text[a:b] for a, b in sentence_utils.split_sentences(item_text)]
    scores = [len(mine & words(p)) for p in parts]
    if len(parts) < 2 or not max(scores):
        return item_text
    keep = {i for i, n in enumerate(scores) if n == max(scores)}
    # "... increased. However, this was not significant": a sentence that leans on the one before it qualifies it
    keep |= {i + 1 for i in keep if i + 1 < len(parts) and _LEANS_ON_PREVIOUS.match(parts[i + 1])}
    return item_text if len(keep) == len(parts) else " ".join(parts[i] for i in sorted(keep))


def _hedge_hits(text):
    # Lazy import avoids structure -> answer imports during the source checks.
    from .structure import uncertainty
    return uncertainty(text)


def _is_hedged(text):
    return bool(_hedge_hits(text))


def _item_identifier_terms(item, card):
    terms = []
    for source in (item or {}, card or {}):
        if not isinstance(source, dict):
            continue
        for key in ("identifier_terms", "concept_terms", "node_name", "concept_name", "aliases", "synonyms"):
            value = source.get(key)
            terms.extend(value if isinstance(value, (list, tuple, set)) else [value] if value else [])
    return terms


def check_sentence(sentence, items, cards, limits=False, part2=False, text_markers=True, scope="answer", unopened=(), pooled=False):
    """Returns {"check": "ok" | "struck:A?", "problems": [...], "warnings": [...]}.

    `limits`: a "cannot conclude" sentence (it names claims the sources do NOT support), so the
    overclaiming (A3) and direction (A6) checks do not apply.
    `text_markers=False`: "[#3]" in the text is NOT an evidence marker (node cards cite by sentence_ids).
    `scope`: "answer" (the ask-answer path) runs the A2 narrowing and A10; any other scope ("card", "note": one
    statement merging several papers) pools the numbers of every cited item and skips A10 (D-PENDING-8, NC-01).
    Evidence values that are not item numbers (bool, float, NaN, Infinity, text) strike A1.
    `unopened` (NW-11): item numbers the client never received in full; a Part 2 sentence (`part2`) citing one, by its
    evidence list or a "[#n]" marker, gets the warning A12 (never a strike).
    `pooled` (BS confidence_why naming no item): a line about the whole evidence base restates no one item, so A6 strikes
    only when it contradicts every cited item with a direction and A7 only when every cited item's read is hedged (CT.d)."""
    nfc = lambda value: unicodedata.normalize("NFC", value)   # CHR-01: an NFD answer is judged like its NFC form
    text = nfc(str(sentence.get("text") or ""))
    ev = sentence.get("evidence")
    if has_ai_knowledge(ev):   # AN-15: model knowledge only as a Part 3 basis (check_reasoning never passes it here)
        return {"check": "struck:A11", "evidence": [], "problems": ["A11"], "warnings": []}
    values = [_item_number(x) for x in (ev if isinstance(ev, list) else [] if ev is None else [ev])]
    invalid = None in values
    nums = sorted({n for n in values if n is not None}
                  | {int(m.group(1)) for m in (_MARKERS.finditer(text) if text_markers else ())})
    problems, warnings = [], []
    cited = [{**items[n - 1], "text": nfc(str(items[n - 1].get("text") or ""))} for n in nums if 1 <= n <= len(items)]
    if invalid or not nums or len(cited) != len(nums):
        problems.append("A1")
        return {"check": "struck:A1", "evidence": nums, "problems": problems, "warnings": warnings}
    if part2 and re.match(r"^\s*(?:Có|Không|Yes|No)\.(?:\s|$)", text, re.I):
        warnings.append("A9")
    if part2 and unopened and set(unopened).intersection(nums):
        warnings.append("A12")

    # A2 numbers: a number must come from a cited item that names the entity the sentence describes
    # (ponytail: "names" = holds a digit-bearing name such as H4K12ac that the sentence has; when no cited item does, any item)
    claim = _claim_text(text)
    tokens = {t.casefold() for t in _ENTITY.findall(claim) + _DIGIT_LED.findall(claim)}
    shared, pools, named = set(), [], []
    for h in cited:
        card = cards.get(h["paper_id"], {})
        terms = _item_identifier_terms(h, card)
        pools.append(numbers(h["text"]) | _identifier_numbers(terms))
        named.append(_names((h["text"] + " " + " ".join(map(str, terms))).casefold(), tokens))
        if card.get("year"):
            shared.add(str(card["year"]))
        for r in h.get("cited_refs") or []:
            shared |= {str(r["num"])} | ({str(r["year"])} if r.get("year") else set())
    pool = shared.union(*(p for p, ok in zip(pools, named) if scope != "answer" or ok or not any(named)))
    # "giảm 2.0" may state a source "−2.0" without its sign; a sign the source does not have is still wrong
    pool |= {n[1:] for n in pool if n.startswith("-")}
    plain, alt = _answer_numbers(text)
    if not (plain <= pool or alt <= pool):
        problems.append("A2")

    # A3 overclaiming: every source hedged or speculative, the sentence says it firmly
    def hedged(h):
        return (h.get("hedging") == "hedged" or h.get("unit_type") in ("hypothesis", "interpretation")
                or _is_hedged(h["text"]))
    firm = (VI_DEFINITIVE.search(text) or DEFINITIVE.search(text)) and not _is_hedged(text)
    # ... or the sentence asserts causation/proof that no cited source states (association ≠ causation)
    def definitive(h):
        return bool(DEFINITIVE.search(h["text"]))
    if not limits and firm and (all(hedged(h) for h in cited) or not any(definitive(h) for h in cited)):
        problems.append("A3")
    # Even an ordinary declarative sentence can drop "seems" or "slightly".
    # AN-07: the hedge is read on the source sentence the claim restates, not on the whole unit
    # (a unit flagged hedged that the lexicon finds nowhere cannot be localised: the flag stays)
    def hedge_read(h):
        part = _claim_sentences(h["text"], text)
        if part == h["text"]:
            return part if hedged(h) else None
        return part if (h.get("unit_type") in ("hypothesis", "interpretation") or _is_hedged(part)
                        or (h.get("hedging") == "hedged" and not _is_hedged(h["text"]))) else None
    reads = [r for r in map(hedge_read, cited) if r is not None] if not limits else []
    kept = {x["category"] for x in _hedge_hits(text)}
    # a claim whose only hedge is a null result ("không đáng kể") keeps a source hedge only if that source sentence is a null result too
    if reads and (not pooled or len(reads) == len(cited)) and (not kept or (kept == {"non_significance"} and any(
            {x["category"] for x in _hedge_hits(r)} - {"non_significance"} or not _is_hedged(r) for r in reads))):
        problems.append('A7')

    if limits and _affirms(text):   # AN-11: relaxed A3 does not let a limits sentence assert a result
        problems.append("A3")

    # A4 other papers' statements written as findings
    def secondhand(h):
        return bool(h.get("cited_refs")) or ((h["kind"] == "unit" or h.get("unit_id")) and h.get("unit_type") in ("cited_statement", "background"))  # a sentence item labelled by its owning unit (neural.prepare) counts too
    if all(secondhand(h) for h in cited) and not (VI_ATTRIBUTION.search(text) or ATTRIBUTION.search(text)):
        problems.append("A4")

    # A5 review-only support
    if all(h.get("review_paper") for h in cited) and not VI_REVIEW.search(text):
        warnings.append("A5")

    # A6 direction
    # a sentence item has no stored direction: when the sentence restates that one item, the single direction its own text
    # states counts (none or several: no check; a sentence over several items compares conditions, G7F W13 replay)
    def direction(h):   # the directions a sentence may restate this item with
        if h.get("direction") or len(cited) != 1 or h.get("kind") != "sentence":
            return {h.get("direction")} & {"increase", "decrease", "no_change"}
        found = directions(h["text"])   # it reads no negation: "No decrease was seen" / "was not reduced" give no check (W14)
        if len(found) != 1 or re.search(r"\b(?:no|not|never|without)\b|n't", h["text"], re.I):
            return set()
        # "decreased (p > 0.05)": its own non-significance mark lets a no-change sentence restate it; the opposite
        # direction is still struck (G7F W16, NC-01); only when that mark is the item's one p-value, no but/while/whereas
        # joins a second finding, and the sentence states no other direction (an English card's "increased" is read by
        # directions only; review W16)
        mark = r"(?<![\w])p\s*[<>=≤≥]"
        alone = (len(re.findall(mark, h["text"], re.I)) == 1 and not CONTRAST.search(h["text"])
                 and directions(text) - {"no_change"} <= found
                 # the mark's own clause states that direction: "X decreased significantly and Y rose (P > 0.05)" holds
                 # the mark of Y, so X's decrease is not widened (CT.d)
                 and found <= directions(next(c for c in re.split(r"\band\b|;", h["text"]) if re.search(mark, c, re.I))))
        return found | ({"no_change"} if alone and NON_SIGNIFICANCE.search(h["text"]) else set())
    dirs = [d for d in map(direction, cited) if d]
    if dirs and not limits:
        up, down, same = bool(VI_UP.search(text)), bool(VI_DOWN.search(text)), bool(VI_NOCHANGE.search(text) or NON_SIGNIFICANCE.search(text))
        wrong = set()   # unit directions this sentence contradicts; every cited unit that has one counts
        # "nhiệt độ không đổi, số tế bào giảm": the no-change of another measure does not cancel the change it states (CT.d)
        if up:
            wrong |= ({"no_change"} if not same else set()) | ({"decrease"} if not down else set())
        if down:
            wrong |= ({"no_change"} if not same else set()) | ({"increase"} if not up else set())
        if same and not up and not down:
            wrong |= {"increase", "decrease"}
        if (all if pooled else any)(d <= wrong for d in dirs):
            problems.append("A6")

    # A10 subject / condition: an identifier or condition term of the sentence that no cited item holds
    # (a limits sentence names what the sources do NOT show, so it may name a foreign one)
    if not limits and scope == "answer":
        held = set().union(*(_idents(" ".join(map(str, [h["text"], h.get("agent") or "", h.get("species") or "",
                                                     cards.get(h["paper_id"], {}).get("title") or "",
                                                     *_item_identifier_terms(h, cards.get(h["paper_id"], {}))]))) for h in cited))
        if _foreign(text, held):
            problems.append("A10")

    check = "ok" if not [p for p in problems if p in STRIKE] else "struck:" + problems[0]
    return {"check": check, "evidence": nums, "problems": problems, "warnings": warnings}


def _checked(sentences, items, cards, limits=False, part2=False, unopened=()):
    out = []
    for s in sentences or []:
        if isinstance(s, str):
            s = {"text": s, "evidence": []}
        if not isinstance(s, dict) or not str(s.get("text") or "").strip():
            continue
        c = check_sentence(s, items, cards, limits, part2=part2, unopened=unopened)
        out.append({"text": str(s["text"]).strip(), **c,
                    "reasons": [CHECK_TEXT[p] for p in c["problems"] + c["warnings"]], **_place(s)})
    return out


SCOPE_NOTE = "Không tìm thấy trong kho hiện tại không có nghĩa là không tồn tại trong y văn"


def _author_year(card):
    authors = card.get("authors") or []
    author_value = card.get("first_author") or (authors[0] if authors else None)
    return (author_value if author_value not in (None, "", "Unknown") else "không rõ",
            card.get("year") if card.get("year") not in (None, "", "n.d.") else "không rõ")


def _page_of(item):
    page = item.get("page")
    return (item.get("pages") or [None])[0] if page is None else page


def _citation(card, item):
    """A display citation made only from paper metadata and the item's page."""
    author, year = _author_year(card)
    page = _page_of(item)
    return f"[{author}, {year}, trang {page if page is not None else 'không rõ'}] ({item.get('id', 'không rõ')})"


def code_evidence(items, cards, cited=None):
    """Copy evidence text from the retrieved store items; never use AI text here."""
    cards = cards or {}
    wanted = set(range(1, len(items) + 1)) if cited is None else set(cited)
    result, rows_by_paper = [], {}
    for number, item in enumerate(items, 1):
        if number not in wanted:
            continue
        quote = _whole_quote(item, rows_by_paper)
        result.append({"item": number, "id": item.get("id"), "quote": quote,
                       "text": quote, "citation": _citation(cards.get(item.get("paper_id"), {}), item)})
    return result


def _whole_quote(item, rows_by_paper):
    """Join a sentence split by a page break or figure (`continues`), copied from the store; a sentence that
    still ends mid-way is marked so a fragment is never read as the full claim (Lee 2025 S0276)."""
    text = str(item.get("text") or "")
    sid, pid = str(item.get("id") or ""), item.get("paper_id")
    has_predecessor = False
    joined_chain = False
    is_sentence = bool(pid and ":S" in sid)
    if is_sentence:
        if pid not in rows_by_paper:
            try:
                path = paper_dir(pid) / "sentences.jsonl"
                rows_by_paper[pid] = {
                    r["sentence_id"]: r
                    for r in sentence_utils.cached_linked_rows(read_jsonl(path), path)
                }
            except (OSError, ValueError, KeyError):
                rows_by_paper[pid] = {}
        rows, seen = rows_by_paper[pid], {sid}
        prev = {row.get("continues"): key for key, row in rows.items() if row.get("continues")}
        has_predecessor = sid in prev
        cur = sid
        while cur in prev and prev[cur] not in seen and len(seen) < 4:  # start at the sentence's first fragment
            joined_chain = True
            cur = prev[cur]
            seen.add(cur)
            text = sentence_utils.join_fragments(rows[cur]["text"], text, rows[cur], rows.get(sid))
        nxt = item.get("continues") or (rows.get(sid) or {}).get("continues")
        previous_row = rows.get(sid)
        while nxt and nxt in rows and nxt not in seen and len(seen) < 4:
            joined_chain = True
            seen.add(nxt)
            text = sentence_utils.join_fragments(text, rows[nxt]["text"], previous_row, rows[nxt])
            previous_row = rows[nxt]
            nxt = rows[nxt].get("continues")
    first = text.lstrip()[:1]
    if is_sentence and first.isalpha() and first.islower() and not has_predecessor and not joined_chain:
        text = "[…] " + text.lstrip()
    if text and sentence_utils.TERMINAL.search(text.rstrip()):
        return text
    if text and not re.search(r"[.!?:;)\]\"”’]\s*$", text):
        text += " […] (câu bị cắt bởi trang/hình trong bản trích — mở nguồn để đọc đủ)"
    return text


def _is_marker(value):
    return isinstance(value, str) and value.strip().casefold() == AI_KNOWLEDGE


def has_ai_knowledge(values):
    """True when the basis / evidence holds the `ai_knowledge` marker (strip + casefold; a string or a list)."""
    return any(_is_marker(v) for v in (values if isinstance(values, list) else [values]))


def _numeric_refs(values):
    """(item numbers, note refs). The `ai_knowledge` marker is neither: ask `has_ai_knowledge` for it."""
    nums, notes = [], []
    values = values if isinstance(values, list) else [values]
    for value in values:
        number = _item_number(value)
        if number is not None:
            nums.append(number)
        elif value is None or _is_marker(value):
            continue
        elif str(value).strip():   # bool / float / Infinity stay text: not an allowed note, so A8 strikes them
            notes.append(str(value).strip())
    return sorted(set(nums)), notes


def check_reasoning(sentence, items, cards, note_texts=(), note_refs=(), pooled=False):
    """Check a Part 3 sentence. AN-15: exactly one kind of basis: item numbers and/or allowed ticket notes, or
    `ai_knowledge` alone; anything else strikes A11."""
    text = str(sentence.get("text") or "")
    basis = sentence.get("basis", sentence.get("evidence", []))
    nums, notes = _numeric_refs(basis)
    nums = sorted(set(nums) | {int(m.group(1)) for m in _MARKERS.finditer(text)})   # "[#n]" in the text cites too (as in check_sentence)
    marker = has_ai_knowledge(basis)
    allowed_notes = {str(ref).strip().strip("[]") for ref in (note_refs or ())}
    unknown_notes = sorted(note for note in set(notes) if note.strip().strip("[]") not in allowed_notes)
    if nums:
        checked = check_sentence({"text": text, "evidence": nums}, items, cards, pooled=pooled)
    else:
        # A note-only synthesis has no evidence-item number to satisfy A1, but its numbers
        # must still be present in the text carried by the ticket or source items.
        pool = set()
        for item in items:
            pool |= numbers(str(item.get("text") or ""))
        for note in note_texts or ():
            pool |= numbers(str(note))
        plain, alt = _answer_numbers(text)
        problems = ["A2"] if not (plain <= pool or alt <= pool) else []
        checked = {"check": "struck:A2" if problems else "ok", "evidence": [],
                   "problems": problems, "warnings": []}
    if unknown_notes:
        checked = {**checked, "problems": list(checked.get("problems") or []) + ["A8"]}
        checked["check"] = "struck:" + checked["problems"][0]
    if marker == bool(nums or notes):   # no basis at all, or the marker next to another kind
        checked = {**checked, "problems": ["A11"] + list(checked.get("problems") or []), "check": "struck:A11"}
    kind = ("none" if "A11" in checked["problems"] else "ai_knowledge" if marker else
            "items_notes" if nums and notes else "items" if nums else "notes")
    refs = [items[n - 1].get("id", n) for n in nums if 1 <= n <= len(items)] + notes
    return {"text": text.strip(), "basis": nums + notes + ([AI_KNOWLEDGE] if marker else []), **checked,
            "basis_kind": kind, "basis_label": AI_KNOWLEDGE_LABEL if kind == "ai_knowledge" else
            ("suy luận từ " + ", ".join(map(str, refs)) if refs and kind != "none" else ""),
            "reasons": [CHECK_TEXT[p] for p in checked["problems"] + checked["warnings"]]}


def _checked_reasoning(rows, items, cards, note_refs=(), note_texts=()):
    return [{**check_reasoning(row, items, cards, note_texts=note_texts, note_refs=note_refs), **_place(row)}
            for row in (rows or []) if isinstance(row, dict) and str(row.get("text") or "").strip()]


def uncertainty_items(items, cited):
    """Return cited items whose stored quote carries uncertainty markers."""
    result = []
    for number in sorted(set(cited)):
        if not 1 <= number <= len(items):
            continue
        item = items[number - 1]
        text = str(item.get("text") or "")
        marker = item.get("uncertainty")
        if marker is None:
            marker = _hedge_hits(text)
        if marker or item.get("hedging") == "hedged" or _is_hedged(text):
            result.append(number)
    return result


# ---------------------------------------------------------------- AN-21 layout (G7 P2)
# Optional evidence4 fields: short_answer (as many rows as the question's parts need), confidence (a label), chain (the
# optional outline line, one row, in any reasoning form), para / seq on answer and
# reasoning rows, for / against ({"<para>": [n, ...]}). A reply without them is checked and shown exactly as before.
# The BS layout (NP step BS) adds group / key on short rows, analysis, brainstorm and confidence_why (BS_KEYS).
BS_KEYS = ("analysis", "brainstorm", "confidence_why")
LAYOUT_KEYS = ("short_answer", "confidence", "chain", "for", "against") + BS_KEYS
_PLACE = ("para", "seq")
_DIGITS = re.compile(r"\d{1,9}", re.ASCII)


class LayoutError(ValueError):
    """AN-21: a layout field the check refuses (label outside the list, for/against item not read, bad paragraph)."""


def _place(row):
    return {k: row[k] for k in _PLACE if k in row} if isinstance(row, dict) else {}


def is_layout(data):
    """True when an evidence4 reply uses an AN-21 field (a layout key, or para / seq on an answer or reasoning row)."""
    if not isinstance(data, dict):
        return False
    rows = (_pick(data, "answer", "sentences", "answers", "summary") or []) + (_pick(data, "reasoning", "suy_luan") or [])
    return any(k in data for k in LAYOUT_KEYS) or any(_place(r) for r in rows)


def is_bs(data):
    """True when an evidence4 reply uses the BS layout (NP step BS): analysis, brainstorm, confidence_why or a short-answer
    row with `group`."""
    short = data.get("short_answer") if isinstance(data, dict) else None
    return isinstance(data, dict) and (any(k in data for k in BS_KEYS)
                                       or isinstance(short, list) and any(isinstance(r, dict) and "group" in r for r in short))


def frequency_words(text):
    """A13 (AN-21): the params.frequency_words a text uses as whole words (NFC, case-folded), after removing the
    compounds of params.frequency_word_not ("bình thường" = normal, not "usually")."""
    whole = lambda w: r"(?<!\w)" + re.escape(unicodedata.normalize("NFC", w).casefold()) + r"(?!\w)"
    folded = unicodedata.normalize("NFC", str(text or "")).casefold()
    for phrase in standard.param("AN-21", "frequency_word_not"):
        folded = re.sub(whole(phrase), " ", folded)
    return [w for w in standard.param("AN-21", "frequency_words") if re.search(whole(w), folded)]


def _asked_numbers(text, questions=()):
    """A2 of a line that may only name what was asked: every number it has is a number of the question(s)."""
    pool = set().union(*(set().union(*_answer_numbers(str(q))) for q in questions if q))
    plain, alt = _answer_numbers(text)
    return plain <= pool or alt <= pool


def _states_finding(text, questions=()):
    """A3 (AN-11) of a line that may only name a part of the question or what was not found (a BS group title, a missing
    line): a definitive, result, direction or effect word that is neither a word of the question ("Vì sao số tế bào tăng"
    repeats it) nor negated earlier in its clause ("chưa thấy bài nào cho thấy X tăng"). ponytail: lexicon check only."""
    asked = {w.casefold() for q in questions if q for w in re.findall(r"\w+", unicodedata.normalize("NFC", str(q)))}
    text = re.sub(r"\w+", lambda m: " " if m.group(0).casefold() in asked and not _NEGATED.fullmatch(m.group(0)) else m.group(0),
                  unicodedata.normalize("NFC", str(text)))
    return _affirms(text) or any(not _NEGATED.search(_CLAUSE_END.split(text[:m.start()])[-1])
                                 for rx in (VI_UP, VI_DOWN, VI_NOCHANGE, EFFECT_VERB) for m in rx.finditer(text))


def _not_found_row(row, questions=()):
    """AN-21 (amendment A1): a short-answer row `{text, not_found: true}` saying a part of the question has no item. It
    cites nothing (LayoutError otherwise); it must say so with an AN-21 params.not_found_words phrase (else A1), carry no
    number the question does not have (A2: "phôi 2–4 tế bào" names the part asked) and assert no result (A3, AN-11).
    Every sentence / ';' piece needs the phrase (A1), and no result or direction word may appear (A3), so an uncited claim
    cannot ride along ("X tăng Y; ở người chưa thấy trong kho")."""
    if row.get("evidence") or row.get("basis") or _MARKERS.search(str(row.get("text") or "")):
        raise LayoutError("a not_found short_answer row cites no item (AN-21)")
    text = unicodedata.normalize("NFC", str(row.get("text") or "")).strip()
    words = [unicodedata.normalize("NFC", w).casefold() for w in standard.param("AN-21", "not_found_words")]
    pieces = [p for a, b in sentence_utils.split_sentences(text) for p in text[a:b].split(";") if p.strip()] or [text]
    # ponytail: lexicon check only; a comma-joined claim with no direction/definitive/effect word still passes
    claim = _affirms(text) or any(rx.search(text) for rx in (VI_UP, VI_DOWN, VI_NOCHANGE, EFFECT_VERB))
    problems = ([] if all(any(w in p.casefold() for w in words) for p in pieces) else ["A1"]) \
        + ([] if _asked_numbers(text, questions) else ["A2"]) + (["A3"] if claim else [])
    return {"text": text, "not_found": True, "check": "struck:" + problems[0] if problems else "ok", "evidence": [],
            "problems": problems, "warnings": [], "reasons": [CHECK_TEXT[p] for p in problems]}


def _layout_rows(data, items, cards, note_refs, note_texts, unopened, questions=()):
    """(short_answer rows, chain row or None), each checked: a row with `basis` as a reasoning sentence, a row with
    `not_found: true` as a not-found sentence, else as a Part 2 sentence. As many short rows as the question's parts need
    (amendment A1: no cap); the chain (outline) line is optional. Refuses (LayoutError) a value that is not a row."""
    short = data.get("short_answer")
    short = [] if short is None else short
    if not isinstance(short, list):
        raise LayoutError("short_answer must be a list of sentences (AN-21)")
    chain = data.get("chain")
    if isinstance(chain, str):
        chain = {"text": chain, "basis": []}
    if chain is not None and not isinstance(chain, dict):
        raise LayoutError("chain (the outline line) must be one sentence {text, basis} (AN-21)")

    def one(row):
        row = {"text": row, "evidence": []} if isinstance(row, str) else row
        if not isinstance(row, dict):
            raise LayoutError("a short_answer row must be {text, evidence}, {text, basis} or {text, not_found: true} (AN-21)")
        if row.get("not_found") is True:
            return [_not_found_row(row, questions)] if str(row.get("text") or "").strip() else []
        if "basis" in row:
            return _checked_reasoning([row], items, cards, note_refs, note_texts)
        return _checked([row], items, cards, part2=True, unopened=unopened)
    tags = lambda row: {k: row[k] for k in ("group", "key") if isinstance(row, dict) and k in row}   # BS: kept for the renderers
    short = [{**r, **tags(row)} for row in short for r in one(row)]
    chain = (_checked_reasoning([chain], items, cards, note_refs, note_texts) or [None])[0] if chain else None
    return short, chain


def _bs_rows(data, items, cards, note_refs, note_texts, unopened, short, questions=()):
    """(analysis rows, brainstorm rows, confidence_why row or None) of a BS reply (NP step BS), checked by the AN-21 row
    checks: a row with `evidence` as a Part 2 sentence, one with `basis` as a reasoning sentence; a brainstorm row is always
    reasoning; confidence_why is a reasoning sentence on the items the short answer cites (none, and no [#n] in it: a
    not-found sentence). Refuses (LayoutError) the long-form fields, an empty short row (bullet numbers count the rows), a
    [#n] in a group title (it could not link), a role outside AN-21 params.bs_roles, a brainstorm row with `evidence`, an
    analysis `bullet` that is not a short_answer row number and a confidence_why without its confidence label."""
    if any(data.get(k) for k in ("chain", "for", "against")) or _pick(data, "answer", "sentences", "answers", "summary") \
            or _pick(data, "reasoning", "suy_luan"):
        raise LayoutError("a BS reply has short_answer, analysis and brainstorm rows; answer, reasoning, chain, for and against "
                          "belong to the long AN-21 form (BS)")
    if len(short) != len(data.get("short_answer") or []):
        raise LayoutError("every BS short_answer row needs text: analysis bullet numbers count the rows (BS)")
    if any(_MARKERS.search(str(r.get("group") or "")) for r in short):
        raise LayoutError("a group title cites no item: put the [#n] in its bullets (BS)")
    for title in dict.fromkeys(str(r.get("group") or "") for r in short):
        if _states_finding(title, questions) or not _asked_numbers(title, questions):
            raise LayoutError(f"a group title names a part of the question; it states no finding and no number the question "
                              f"does not have: put them in its bullets with [#n] (BS): {title!r}")
    roles, out = standard.param("AN-21", "bs_roles"), {}
    for key in ("analysis", "brainstorm"):
        rows = data.get(key)
        if rows is not None and not isinstance(rows, list):
            raise LayoutError(f"{key} must be a list of rows (BS)")
        out[key] = []
        for row in rows or []:
            if not isinstance(row, dict) or not str(row.get("text") or "").strip():
                raise LayoutError(f"a {key} row is {{role, text, evidence | basis}} with text (BS)")
            if row.get("role") not in list(roles[key]):   # a list, so an unhashable role is refused, not a TypeError
                raise LayoutError(f"{key} role must be one of {list(roles[key])} (BS), not {row.get('role')!r}")
            if key == "brainstorm" and "evidence" in row:
                raise LayoutError('a brainstorm row is AI reasoning: basis [n] or ["ai_knowledge"], never evidence (BS)')
            bullet = row.get("bullet")
            if key == "analysis" and (type(bullet) is not int or not 1 <= bullet <= len(short)):
                raise LayoutError(f"analysis bullet must be a short_answer row number 1-{len(short)} (BS), not {bullet!r}")
            done = (_checked_reasoning([row], items, cards, note_refs, note_texts) if key == "brainstorm" or "basis" in row
                    else _checked([row], items, cards, part2=True, unopened=unopened))
            out[key] += [{**r, **{k: row[k] for k in ("bullet", "role") if k in row}} for r in done]
    why = data.get("confidence_why")
    if why is not None and not isinstance(why, str):
        raise LayoutError("confidence_why is one line of text (BS)")
    if why and why.strip() and data.get("confidence") is None:   # the chat and the page print the reason after its label
        raise LayoutError("confidence_why is the reason of the confidence label: give confidence too (BS)")
    cited = sorted({n for r in short for n in _cited_numbers(r, items)})
    own = bool(why and _MARKERS.search(why))   # the items it names itself; else the short answer's, pooled (CT.d)
    why = (None if not (why and why.strip()) else check_reasoning({"text": why, "basis": [] if own else cited}, items, cards,
                                                                  pooled=not own)
           if cited or own else _not_found_row({"text": why}, questions))   # no item: may only say "chưa thấy"
    return out["analysis"], out["brainstorm"], why


def _layout_fields(data, items, unopened, rows):
    """(confidence, paragraphs) of an AN-21 reply. Refuses (LayoutError) a label outside params.confidence_labels, a
    para / seq that is not an integer >= 1, and a for / against list naming a paragraph no row has or an item not read
    (out of range, or never received in full in a session: `unopened`)."""
    labels = [unicodedata.normalize("NFC", label) for label in standard.param("AN-21", "confidence_labels")]
    confidence = data.get("confidence")
    if confidence is not None:
        fold = lambda value: " ".join(unicodedata.normalize("NFC", value).casefold().split())
        # "Kho Chỉ  Gợi Ý" is the label "kho chỉ gợi ý": stored in the list's spelling; anything else is still refused
        confidence = next((label for label in labels if isinstance(confidence, str) and fold(confidence) == fold(label)), None)
        if confidence is None:
            raise LayoutError(f"confidence must be one of {labels} (AN-21), not {data.get('confidence')!r}")
    for row in rows:
        for key, value in _place(row).items():
            if type(value) is not int or value < 1:
                raise LayoutError(f"{key} must be an integer >= 1 (AN-21), not {value!r}")
    read = set(range(1, len(items) + 1)) - set(unopened)
    sides = {k: {"para": k, "for": [], "against": []} for k in sorted({row["para"] for row in rows if "para" in row})}
    for side in ("for", "against"):
        value = data.get(side)
        if value is None:
            continue
        if not isinstance(value, dict):
            raise LayoutError(f'{side} must map a paragraph number to item numbers, e.g. {{"1": [2, 5]}} (AN-21)')
        for key, nums in value.items():
            para = int(key) if isinstance(key, str) and _DIGITS.fullmatch(key.strip()) else key if type(key) is int else None
            if para not in sides:
                raise LayoutError(f"{side} names paragraph {key!r}, but no answer or reasoning row has that para (AN-21)")
            nums = nums if isinstance(nums, list) else [nums]
            got = [_item_number(n) for n in nums]
            bad = [n for n, g in zip(nums, got) if g not in read]
            if bad:
                raise LayoutError(f"{side}[{key}] lists {bad}: only items that were read may be listed (AN-21)")
            sides[para][side] = sorted(set(got) | set(sides[para][side]))
    for para in sides.values():
        both = set(para["for"]) & set(para["against"])
        if both:
            raise LayoutError(f"paragraph {para['para']} lists {sorted(both)} both for and against (AN-21)")
    return confidence, list(sides.values())


def check_parts(data, items, cards, note_refs=(), note_texts=(), unopened=(), read_known=False, question=None, code_missing=()):
    """Normalize/check the four-part reply and add code-owned evidence and uncertainty.
    An AN-21 reply (`is_layout`) also gets its short answer, chain, confidence label and per-paragraph for/against
    checked (LayoutError on a refused field), the warning A13 on every AI row, and one merged uncertainty line.
    `read_known`: `unopened` is the session's exact list (NW-11), so the count line may say "đã đọc".
    `question` (str or list): the question(s) asked; a not-found short row may repeat their numbers ("phôi 2–4 tế bào").
    `code_missing`: Part 4 lines written by code (RT-05 parts not found), added after the AI's own lines."""
    data = data if isinstance(data, dict) else {}
    layout = is_layout(data)
    bs = layout and is_bs(data)
    answers = _checked(_pick(data, "answer", "sentences", "answers", "summary"), items, cards, part2=True, unopened=set(unopened))
    reasoning = _checked_reasoning(_pick(data, "reasoning", "suy_luan"), items, cards, note_refs, note_texts)
    questions = [question] if isinstance(question, str) else list(question or ())
    short, chain = _layout_rows(data, items, cards, note_refs, note_texts, set(unopened), questions) if layout else ([], None)
    analysis, brainstorm, why = _bs_rows(data, items, cards, note_refs, note_texts, set(unopened), short, questions) if bs else ([], [], None)
    confidence, paragraphs = _layout_fields(data, items, unopened, answers + reasoning) if layout else (None, [])
    rows = answers + reasoning + short + ([chain] if chain else []) + analysis + brainstorm + ([why] if why else [])
    for row in rows if layout else ():
        if frequency_words(row["text"]):
            row["warnings"] = list(row.get("warnings") or []) + ["A13"]
            row["reasons"] = list(row.get("reasons") or []) + [CHECK_TEXT["A13"]]
    cited = []
    for row in rows:
        cited.extend(row.get("evidence") or [])
        cited.extend(n for n in row.get("basis") or [] if isinstance(n, int))
    cited = sorted(set(cited))
    for row in rows:
        row["chunk_ids"] = [items[n - 1].get("id") for n in (row.get("evidence") or row.get("basis") or [])
                             if isinstance(n, int) and 1 <= n <= len(items)]
    missing = [str(m.get("text") if isinstance(m, dict) else m).strip()
               for m in (_pick(data, "missing", "gaps") or []) if m]
    missing = [m for m in missing if m and m != "None"]
    for line in missing if bs else ():   # the AI's own Part 4 lines (CT.d)
        if _MARKERS.search(line) or _states_finding(line, questions):
            raise LayoutError(f"a missing line says what was not found or is uncertain; it cites no item and states no "
                              f"finding: put a finding in the short answer or the analysis with [#n] (BS): {line!r}")
    missing += [m for m in code_missing if m not in missing]
    unsure = uncertainty_items(items, cited)
    if layout and unsure:   # AN-21: the uncertainty notes are merged into one line
        missing.append("Các mục " + ", ".join(f"[#{n}] ({items[n - 1].get('id', n)})" for n in unsure)
                       + " có dấu hiệu không chắc chắn trong trích dẫn.")
    for number in () if layout else unsure:
        marker = items[number - 1].get("id", number)
        note = f"Mục bằng chứng [#{number}] ({marker}) có dấu hiệu không chắc chắn trong trích dẫn."
        if note not in missing:
            missing.append(note)
    # Scope is rendered from the dedicated field; do not print it again in missing.
    missing = list(dict.fromkeys(m for m in missing if m != SCOPE_NOTE))
    out = {"evidence": code_evidence(items, cards, cited), "answer": answers,
           "sentences": answers, "reasoning": reasoning, "missing": missing,
           "scope_note": SCOPE_NOTE}
    if layout:
        out.update({"layout": "BS" if bs else "AN-21", "short_answer": short, "confidence": confidence, "chain": chain,
                    "paragraphs": paragraphs, "items_read": len(set(range(1, len(items) + 1)) - set(unopened)),
                    "read_known": bool(read_known)})
    if bs:
        out.update({"analysis": analysis, "brainstorm": brainstorm, "confidence_why": why})
    return out


def _markdown_sentence(row, items, reasoning=False):
    text = str(row.get("text") or "")
    if row.get("check") != "ok":
        text = f"~~{text}~~" + (f" [bị gạch: {'; '.join(row['reasons'])}]" if row.get("reasons") else "")   # AN-13
    if reasoning and row.get("basis_kind") == "ai_knowledge":   # AN-15: the one shared label
        return f"{text} — {AI_KNOWLEDGE_LABEL}"
    if reasoning and row.get("basis_kind") in ("items", "notes", "items_notes"):
        return f"{text} ({row['basis_label']})" if row.get("basis_label") else text
    refs = [f"({chunk_id})" for chunk_id in row.get("chunk_ids") or [] if chunk_id]
    if refs:
        return text + " " + " ".join(refs)
    refs = []
    for number in row.get("evidence") or row.get("basis") or []:
        if isinstance(number, int) and 1 <= number <= len(items):
            refs.append(f"({items[number - 1].get('id', number)})")
        elif not isinstance(number, int) and not _is_marker(number):
            refs.append(f"({number})")
    return text + (" " + " ".join(refs) if refs else "")


def paragraphs(checked):
    """AN-21 argument paragraphs in reading order: [(number, rows, {"for": [...], "against": [...]})]. Rows of one
    paragraph follow `seq`, then list order with cited (Part 2) rows before reasoning rows; rows without `para` form one
    last paragraph."""
    rows = [(kind, i, r) for kind, key in enumerate(("answer", "reasoning")) for i, r in enumerate(checked.get(key) or [])]
    numbers = sorted({r["para"] for _, _, r in rows if "para" in r})
    last = (numbers[-1] if numbers else 0) + 1
    sides = {p["para"]: p for p in checked.get("paragraphs") or []}
    out = []
    for n in numbers + ([last] if any("para" not in r for _, _, r in rows) else []):
        mine = sorted((x for x in rows if x[2].get("para", last) == n),
                      key=lambda x: (x[2].get("seq") is None, x[2].get("seq") or 0, x[0], x[1]))
        out.append((n, [r for _, _, r in mine], sides.get(n) or {"for": [], "against": []}))
    return out


def count_line(side, checked):
    """AN-21: the code-printed for/against line of a paragraph ("" when the AI listed none). N = the items read in the
    session (NW-11 `opened`) when known, else the items of the ask round."""
    if not (side.get("for") or side.get("against")):
        return ""
    refs = lambda nums: f"{len(nums)} mục " + " ".join(f"[#{n}]" for n in nums) if nums else "không có"
    n = checked.get("items_read", 0)
    scope = f"code đếm trên {n} mục đã đọc" if checked.get("read_known") else f"code đếm trên {n} mục của lượt hỏi"
    return f"Ủng hộ: {refs(side.get('for') or [])} · Bác: {refs(side.get('against') or [])} (AI xếp, {scope})."


def _chat_sentence(row):
    """One checked row for the chat: its [#n] markers, never a quote; struck rows stay struck with their reasons."""
    text = str(row.get("text") or "")
    if row.get("check") != "ok":
        text = f"~~{text}~~" + (f" [bị gạch: {'; '.join(row['reasons'])}]" if row.get("reasons") else "")   # AN-13
    elif row.get("warnings"):
        text += f" [cảnh báo: {'; '.join(CHECK_TEXT.get(w, w) for w in row['warnings'])}]"
    if row.get("basis_kind") == "ai_knowledge":   # AN-15: the one shared label
        return f"{text} — {AI_KNOWLEDGE_LABEL}"
    if "basis_kind" in row:
        refs = [f"[#{b}]" if type(b) is int else str(b) for b in row.get("basis") or [] if not _is_marker(b)]
        return f"{text} (suy luận từ {', '.join(refs)})" if refs and row["basis_kind"] != "none" else text
    shown = {int(m.group(1)) for m in _MARKERS.finditer(str(row.get("text") or ""))}
    extra = [f"[#{n}]" for n in row.get("evidence") or [] if type(n) is int and n not in shown]
    return text + (" " + "".join(extra) if extra else "")


def _markdown_an21(checked):
    """AN-21 chat-ready text: short answer + label, the optional outline line (`chain`), paragraphs with the code count line, one merged list of
    what is missing or uncertain. Quotes are never in it (they are on the answer page)."""
    lines = ["**Trả lời ngắn.** " + " ".join(_chat_sentence(r) for r in checked.get("short_answer") or [])]
    if checked.get("confidence"):
        lines.append(f"*Độ chắc (AI tự đánh giá): {checked['confidence']}.*")
    if checked.get("chain"):
        lines += ["", "**Dàn ý:** " + _chat_sentence(checked["chain"])]
    for number, rows, side in paragraphs(checked):
        lines += ["", f"**{number}.** " + " ".join(_chat_sentence(r) for r in rows)]
        line = count_line(side, checked)
        lines += [f"*{line}*"] if line else []
    lines += ["", "**Chưa chắc / chưa có:**"] + [f"- {m}" for m in checked.get("missing") or []]
    lines.append(f"- {checked.get('scope_note') or SCOPE_NOTE}.")
    return "\n".join(lines)


def _bs_groups(short):
    """Short-answer rows as [(group title, [(bullet number, row)])], a new group wherever the title changes (BS)."""
    out = []
    for number, row in enumerate(short, 1):
        group = str(row.get("group") or "").strip()
        if not out or out[-1][0] != group:
            out.append((group, []))
        out[-1][1].append((number, row))
    return out


def _bs_analysis(checked):
    """[(bullet, [(role label, rows)])]: analysis rows by bullet, by role in AN-21 params.bs_roles order, list order inside."""
    labels, rows = standard.param("AN-21", "bs_roles")["analysis"], checked.get("analysis") or []
    return [(b, [(label, mine) for role, label in labels.items() if (mine := [r for r in rows if r["bullet"] == b and r["role"] == role])])
            for b in sorted({r["bullet"] for r in rows})]


def _markdown_bs(checked):
    """BS chat text (NP step BS): numbered short bullets under bold group titles (a key row ➢ in bold), the confidence label
    and its reason, one analysis block per bullet by role, the AI brainstorm with its role and code label, what was not
    found and the scope note. [#n] markers only, never a quote (quotes are on the answer page)."""
    lines = ["## Trả lời ngắn"]
    for group, rows in _bs_groups(checked.get("short_answer") or []):
        lines += ["", f"**{group}:**", ""] if group else [""]
        lines += [f"{n}. " + (f"➢ **{_chat_sentence(r)}**" if r.get("key") else _chat_sentence(r)) for n, r in rows]
    why = checked.get("confidence_why")
    if checked.get("confidence"):   # the reason's basis is the short answer's items: no "suy luận từ" tail
        lines += ["", f"*Độ chắc (AI tự đánh giá): {checked['confidence']}.*" + (f" {_chat_sentence({**why, 'basis_kind': 'none'})}" if why else "")]
    blocks = _bs_analysis(checked)
    lines += ["", "## Phân tích"] if blocks else []
    for bullet, roles in blocks:
        lines += ["", f"**Ý {bullet}.**"] + [f"- {label}: " + " ".join(_chat_sentence(r) for r in rows) for label, rows in roles]
    labels = standard.param("AN-21", "bs_roles")["brainstorm"]
    if checked.get("brainstorm"):
        lines += ["", "## Brainstorm (AI, không phải bằng chứng)"] + [f"- {labels[r['role']]}: {_chat_sentence(r)}" for r in checked["brainstorm"]]
    lines += ["", "## Chưa thấy trong kho"] + [f"- {m}" for m in checked.get("missing") or []]
    lines.append(f"- {checked.get('scope_note') or SCOPE_NOTE}.")
    return "\n".join(lines)


def render_markdown(checked, items=()):
    """Pure renderer for the checked four-part answer, suitable for export/MCP clients. An AN-21 or BS answer renders as
    its chat-ready text (`_markdown_an21`, `_markdown_bs`, no quotes)."""
    checked = checked or {}
    if checked.get("layout") == "AN-21":
        return _markdown_an21(checked)
    if checked.get("layout") == "BS":
        return _markdown_bs(checked)
    items = list(items or [])
    evidence = checked.get("evidence") or []
    lines = ["## Bằng chứng từ tài liệu"]
    if evidence:
        lines += [f'> [#{row.get("item")}] "{row.get("quote", row.get("text", ""))}" — {row.get("citation", "[không rõ, không rõ, trang không rõ] (không rõ)")}'
                  for row in evidence]
    else:
        lines.append("> Không có trích dẫn được chọn từ kho.")
    lines.append("")
    lines.append("## Trả lời dựa trên bằng chứng")
    answers = checked.get("answer") or checked.get("sentences") or []
    lines.extend(_markdown_sentence(row, items) for row in answers)
    lines.append("")
    lines.append("## [REASONING] Phần suy luận của AI")
    lines.append(REASONING_NOTE)
    lines.extend(_markdown_sentence(row, items, True) for row in checked.get("reasoning") or [])
    lines.append("")
    lines.append("## Không tìm thấy / không chắc chắn")
    lines.extend(f"- {m}" for m in checked.get("missing") or [])
    return "\n".join(lines)


# Descriptive alias for callers that prefer the complete name.
render_answer_markdown = render_markdown


# ---------------------------------------------------------------- 4b. local HTML page (U10b)
# Written only by the MCP dispatch (write_html), never by the shared check: the web page, gold gate and conform use it too.

OUTPUT_DIR = config.ROOT / "output" / "answers"
SHORT_QUOTE = 300
# ponytail: the hedge lexicon has no plain negation category; this small constant is the stricter reading (a hidden
# "not" keeps the quote whole). Move it to the lexicon if a negation category is added.
_NEGATION = re.compile(r"\b(?:not|no|never|neither|nor|without|cannot|none|unable|unchanged|fail(?:s|ed|ure)?|lack\w*|absen(?:t|ce)"
                       r"|(?:in|non-?)significant\w*)\b|n['’]t\b", re.I)
_e = lambda value: html.escape("" if value is None else str(value), quote=True)


def short_quote(quote):
    """(shown, whole): the leading whole sentences of a long quote (a prefix of it, up to ~SHORT_QUOTE chars) and the full
    quote; (quote, None) when it is short, no sentence end is in reach, or the hidden rest holds a hedge or a negation."""
    if len(quote) <= SHORT_QUOTE:
        return quote, None
    cut = max((end for _, end in sentence_utils.split_sentences(quote) if end <= SHORT_QUOTE), default=0)
    hidden = quote[cut:]
    if not hidden.strip() or not cut or hedges.uncertainty(hidden) or _NEGATION.search(unicodedata.normalize("NFC", hidden)):
        return quote, None
    return quote[:cut] + "…", quote


def _cited_numbers(row, items):
    """Item numbers a checked row cites: its evidence list, its basis and every [#n] in its text (U9a)."""
    nums = {n for n in list(row.get("evidence") or []) + list(row.get("basis") or []) if type(n) is int}
    nums |= {int(m.group(1)) for m in _MARKERS.finditer(str(row.get("text") or ""))}
    return sorted(n for n in nums if 1 <= n <= len(items))


def _row_html(row, extra=""):
    struck = row.get("check") != "ok"
    why = [CHECK_TEXT.get(p, p) for p in row.get("problems") or []] or (list(row.get("reasons") or []) if struck else [])
    text = f"<del>{_e(row.get('text'))}</del>" if struck else _e(row.get("text"))   # AN-13
    out = text + (f' <span class="why">[bị gạch: {_e("; ".join(why))}]</span>' if struck and why else "")
    warn = [CHECK_TEXT.get(w, w) for w in row.get("warnings") or []]
    return out + (f'<div class="warn">{_e("; ".join(warn))}</div>' if warn else "") + extra


def _where_sids(item):
    """(section(s), sentence ids) of an item as the answer page prints them."""
    return (", ".join(str(s) for s in item.get("sections") or [] if s) or str(item.get("section") or "không rõ"),
            ", ".join(map(str, item.get("sentence_ids") or [item.get("id")])))


def render_html(checked, items, question, vault=None, cards=None):
    """One readable, self-contained page for a checked four-part answer: stdlib only, inline CSS, no script, no URL.
    Quotes come from the code-owned `checked["evidence"]` rows; every text is escaped; only obsidian:// becomes a link."""
    checked, items, cards = checked or {}, list(items or []), cards or {}
    answers = checked.get("answer") or checked.get("sentences") or []
    reasoning = checked.get("reasoning") or []
    missing = checked.get("missing") or []
    layout = checked.get("layout") in ("AN-21", "BS")
    rows = answers + reasoning + (list(checked.get("short_answer") or []) + [checked["chain"]] * bool(checked.get("chain"))
                                  + list(checked.get("analysis") or []) + list(checked.get("brainstorm") or [])
                                  + ([checked["confidence_why"]] if checked.get("confidence_why") else []) if layout else [])
    sided = {n for p in checked.get("paragraphs") or [] for n in p["for"] + p["against"] if 1 <= n <= len(items)} if layout else set()
    quotes = {r.get("item"): str(r.get("quote", r.get("text", ""))) for r in checked.get("evidence") or []}
    cited = sorted({n for n in quotes if type(n) is int and 1 <= n <= len(items)} | {n for r in rows for n in _cited_numbers(r, items)} | sided)
    pids = {items[n - 1].get("paper_id") for n in cited}
    links = {}
    if vault and pids:
        from . import neural   # neural imports this module
        links = neural.paper_note_links(vault, [p for p in pids if p])

    def quote(n):
        return quotes.get(n, str(items[n - 1].get("text") or ""))

    def note_link(item):
        url = item.get("obsidian_url") or (links.get(item.get("paper_id")) or {}).get("obsidian_url")
        if not url:
            return ""
        return f'<a href="{_e(url)}">mở note</a>' if str(url).startswith("obsidian://") else f'<span>{_e(url)}</span>'

    def evidence_html(n):
        item = items[n - 1]
        card = cards.get(item.get("paper_id")) or {}
        author, year = _author_year(card)
        kind = item.get("unit_type")
        badges = ([find.UNIT_LABELS.get(kind, kind).upper()] if kind else []) + (
            ["TỔNG QUAN"] if card.get("evidence_type") in find.REVIEW_TYPES or item.get("review_paper") else [])
        shown, whole = short_quote(quote(n))
        more = f"<details><summary>xem đủ câu</summary>{_e(whole)}</details>" if whole else ""
        return (f'<div class="ev"><div class="meta">{"".join(f"<b>{_e(b)}</b>" for b in badges)}'
                f"[#{n}] {_e(author)} {_e(year)} · tr. {_e(_page_of(item) if _page_of(item) is not None else 'không rõ')} {note_link(item)}</div>"
                f'<blockquote title="{_e(item.get("id"))}">{_e(shown)}{more}</blockquote>'
                + "".join(f'<div class="meta">{_e(line)}</div>' for line in _unit_flags(item, vault)) + "</div>")

    def basis_html(row):
        if row.get("basis_kind") == "ai_knowledge":
            return f'<div class="meta">{_e(AI_KNOWLEDGE_LABEL)}</div>'
        refs = [f"[#{b}]" if type(b) is int else str(b) for b in row.get("basis") or [] if type(b) is int or not _is_marker(b)]
        ok = row.get("basis_kind") in ("items", "notes", "items_notes") and refs
        return f'<div class="meta">suy luận từ {_e(", ".join(refs))}</div>' if ok else ""

    if layout:   # BS: an anchor also shows the item's section and sentence ids
        locus = lambda n: evidence_html(n) + '<div class="meta">mục {} · câu {}</div>'.format(*map(_e, _where_sids(items[n - 1])))
        return _html_an21(checked, items, question, cited, locus if checked["layout"] == "BS" else evidence_html, note_link, cards)

    ok_rows = [r for r in answers if r.get("check") == "ok"]
    m_papers = {items[n - 1].get("paper_id") for r in ok_rows for n in _cited_numbers(r, items)}
    struck = sum(1 for r in rows if r.get("check") != "ok")
    summary = (f"{len(ok_rows)} câu trả lời có bằng chứng từ {len(m_papers)} bài · {len(reasoning)} câu suy luận · "
               f"{len(missing)} điều không tìm thấy · {struck} câu bị gạch")
    part2 = "".join("<li>" + _row_html(r, "".join(evidence_html(n) for n in _cited_numbers(r, items))) + "</li>" for r in answers)
    part3 = "".join("<li>" + _row_html(r, basis_html(r)) + "</li>" for r in reasoning)
    by_paper = {}
    for n in cited:
        by_paper.setdefault(items[n - 1].get("paper_id"), []).append(n)
    sources = ""
    for pid, nums in by_paper.items():
        card = cards.get(pid) or {}
        author, year = _author_year(card)
        ids = " · ".join(f"{k.upper()} {_e(card[k])}" for k in ("doi", "pmid") if card.get(k))
        sources += (f'<div class="paper" title="{_e(pid)}"><h3>{_e(author)} {_e(year)} — {_e(card.get("title") or "không rõ tiêu đề")}</h3>'
                    f'<div class="meta">{ids} {note_link(items[nums[0] - 1])}</div>')
        for n in nums:
            item = items[n - 1]
            where, sids = _where_sids(item)
            sources += (f'<div class="ev"><div class="meta">[#{n}] · {_e(where)} · tr. '
                        f"{_e(_page_of(item) if _page_of(item) is not None else 'không rõ')} · {_e(sids)}</div>"
                        f"<blockquote>{_e(quote(n))}</blockquote>" + "".join(f'<div class="meta">{_e(line)}</div>' for line in _unit_flags(item, vault))
                        + "</div>")
        sources += "</div>"
    scope = checked.get("scope_note") or SCOPE_NOTE
    return (f'<!doctype html><html lang="vi"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f"<title>Trả lời có kiểm chứng</title><style>{_HTML_CSS}</style></head><body><main>"
            f"<h1>{_e(question)}</h1><p class=\"sum\">{_e(summary)}</p>"
            f"<h2>Trả lời dựa trên bằng chứng</h2><ol>{part2}</ol>"
            f"<h2>[REASONING] Phần suy luận của AI</h2><p class=\"meta\">{REASONING_NOTE}</p><ol>{part3}</ol>"
            f"<h2>Không tìm thấy / không chắc chắn</h2><ul>{''.join(f'<li>{_e(m)}</li>' for m in missing)}</ul><p class=\"meta\">{_e(scope)}</p>"
            f"<h2>Bằng chứng từ tài liệu (nguồn)</h2>{sources}</main></body></html>")


_MARKER_LINK = re.compile(r"\[#(\d{1,9})\]", re.ASCII)


def _html_an21(checked, items, question, cited, evidence_html, note_link, cards):
    """AN-21 answer page: short answer, chain and paragraphs (section ids short, chain, p<k>), each followed by the quotes
    of the items it cites or lists for/against, once per block (id <block>-n<n>, where its [#n] links point); then one
    source row per item (id n<n>) with links to where it is quoted."""
    quoted = {}

    def link(text, key, nums):
        return _MARKER_LINK.sub(lambda m: f'<a href="#{key}-n{m[1]}">{m[0]}</a>' if int(m[1]) in nums else m[0], text)

    def sentence(row):
        struck = row.get("check") != "ok"
        why = [CHECK_TEXT.get(p, p) for p in row.get("problems") or []] or (list(row.get("reasons") or []) if struck else [])
        out = f"<del>{_e(row.get('text'))}</del>" if struck else _e(row.get("text"))   # AN-13
        out += f' <span class="why">[bị gạch: {_e("; ".join(why))}]</span>' if struck and why else ""
        warn = [CHECK_TEXT.get(w, w) for w in row.get("warnings") or []]
        out += f' <span class="warn">[{_e("; ".join(warn))}]</span>' if warn else ""
        if row.get("basis_kind") == "ai_knowledge":
            return out + f' <span class="meta">— {_e(AI_KNOWLEDGE_LABEL)}</span>'
        if "basis_kind" in row:
            refs = [f"[#{b}]" if type(b) is int else str(b) for b in row.get("basis") or [] if not _is_marker(b)]
            return out + (f' <span class="meta">(suy luận từ {_e(", ".join(refs))})</span>' if refs and row["basis_kind"] != "none" else "")
        shown = {int(m.group(1)) for m in _MARKERS.finditer(str(row.get("text") or ""))}
        extra = [n for n in row.get("evidence") or [] if type(n) is int and n not in shown]
        return out + (" " + "".join(f"[#{n}]" for n in extra) if extra else "")

    def block(key, title, rows, side=None, label="", shape=None, tag="h2"):
        side = side or {}
        nums = sorted({n for r in rows for n in _cited_numbers(r, items)} | {n for n in side.get("for", []) + side.get("against", [])
                                                                            if 1 <= n <= len(items)})
        for n in nums:
            quoted.setdefault(n, []).append((f"{key}-n{n}", title))
        line = count_line(side, checked) if side else ""
        body = shape(lambda r: link(sentence(r), key, set(nums))) if shape else f'<p>{link(" ".join(sentence(r) for r in rows), key, set(nums))}</p>'
        return (f'<section id="{key}"><{tag}>{_e(title)}</{tag}>{body}{label}'
                + (f'<p class="meta">{link(_e(line), key, set(nums))}</p>' if line else "")
                + "".join(f'<div id="{key}-n{n}">{evidence_html(n)}</div>' for n in nums) + "</section>")

    short = checked.get("short_answer") or []
    bs = checked.get("layout") == "BS"
    if bs:   # NP step BS: grouped numbered bullets, one block per analysed bullet, the brainstorm; [#n] link inside each block
        why = {**checked["confidence_why"], "basis_kind": "none"} if checked.get("confidence_why") else None
        roles = standard.param("AN-21", "bs_roles")["brainstorm"]

        def short_shape(say):
            out = "".join((f"<h3>{_e(group)}</h3>" if group else "") + f'<ol start="{rows[0][0]}">' + "".join(
                "<li>" + (f"➢ <strong>{say(r)}</strong>" if r.get("key") else say(r)) + "</li>" for _, r in rows) + "</ol>"
                for group, rows in _bs_groups(short))
            return out + (f'<p class="meta">Độ chắc (AI tự đánh giá): {_e(checked["confidence"])}' + (f" — {say(why)}" if why else "")
                          + "</p>" if checked.get("confidence") else "")
        listed = lambda pairs: "<ul>" + "".join(f"<li><strong>{_e(label)}:</strong> {text}</li>" for label, text in pairs) + "</ul>"
        blocks, ideas = _bs_analysis(checked), checked.get("brainstorm") or []
        body = [block("short", "Trả lời ngắn", short + [why] * bool(why), shape=short_shape)]
        body += ["<h2>Phân tích</h2>"] * bool(blocks) + [
            block(f"a{b}", f"Ý {b}", [r for _, rows in by_role for r in rows], tag="h3",
                  shape=lambda say, by_role=by_role: listed((label, " ".join(say(r) for r in rows)) for label, rows in by_role))
            for b, by_role in blocks]
        body += [block("bs", "Brainstorm (AI, không phải bằng chứng)", ideas,
                       shape=lambda say: listed((roles[r["role"]], say(r)) for r in ideas))] if ideas else []
    else:
        label = f'<p class="meta">Độ chắc (AI tự đánh giá): {_e(checked["confidence"])}</p>' if checked.get("confidence") else ""
        body = [block("short", "Trả lời ngắn", short, label=label)] if short or label else []
        body += [block("chain", "Dàn ý", [checked["chain"]])] if checked.get("chain") else []
        body += [block(f"p{number}", f"Đoạn {number}", rows, side) for number, rows, side in paragraphs(checked)]
    by_paper, sources = {}, ""
    for n in cited:
        by_paper.setdefault(items[n - 1].get("paper_id"), []).append(n)
    for pid, nums in by_paper.items():
        card = cards.get(pid) or {}
        author, year = _author_year(card)
        ids = " · ".join(f"{k.upper()} {_e(card[k])}" for k in ("doi", "pmid") if card.get(k))
        sources += (f'<div class="paper" title="{_e(pid)}"><h3>{_e(author)} {_e(year)} — {_e(card.get("title") or "không rõ tiêu đề")}</h3>'
                    f'<div class="meta">{ids} {note_link(items[nums[0] - 1])}</div>')
        for n in nums:
            item = items[n - 1]
            where, sids = _where_sids(item)
            at = " ".join(f'<a href="#{i}">{_e(t)}</a>' for i, t in quoted.get(n, []))
            sources += (f'<div class="ev" id="n{n}"><div class="meta">[#{n}] · {_e(where)} · tr. '
                        f"{_e(_page_of(item) if _page_of(item) is not None else 'không rõ')} · {_e(sids)} · "
                        + (f"trích ở: {at}</div>" if at else f"</div>{evidence_html(n)}") + "</div>")
        sources += "</div>"
    rows = short + [checked["chain"]] * bool(checked.get("chain")) + list(checked.get("answer") or []) + list(checked.get("reasoning") or [])
    rows += list(checked.get("analysis") or []) + list(checked.get("brainstorm") or []) + ([checked["confidence_why"]] if checked.get("confidence_why") else [])
    missing = checked.get("missing") or []
    struck = sum(1 for r in rows if r.get("check") != "ok")
    summary = f"{len(rows) - struck} câu đã qua kiểm · {struck} câu bị gạch · {len(missing)} điều chưa chắc / chưa có"
    return (f'<!doctype html><html lang="vi"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f"<title>Trả lời có kiểm chứng</title><style>{_HTML_CSS}</style></head><body><main>"
            f"<h1>{_e(question)}</h1><p class=\"sum\">{_e(summary)}</p>{''.join(body)}"
            f"<h2>{'Chưa thấy trong kho' if bs else 'Chưa chắc / chưa có'}</h2><ul>{''.join(f'<li>{_e(m)}</li>' for m in missing)}</ul>"
            f"<p class=\"meta\">{_e(checked.get('scope_note') or SCOPE_NOTE)}</p>"
            f"<h2>Nguồn</h2>{sources}</main></body></html>")


_HTML_CSS = """
:root{--bg:#fff;--fg:#1d2430;--mute:#5d6778;--line:#d9dee7;--card:#f5f7fa;--warn:#9a5b00;--bad:#a12626}
@media (prefers-color-scheme:dark){:root{--bg:#14181f;--fg:#e4e8ef;--mute:#9aa4b5;--line:#2c3441;--card:#1c222c;--warn:#e0b25a;--bad:#ef8a8a}}
body{margin:0;background:var(--bg);color:var(--fg);font:16px/1.55 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:860px;margin:0 auto;padding:16px}
h1{font-size:1.4rem}h2{font-size:1.1rem;margin-top:2rem;border-bottom:1px solid var(--line);padding-bottom:.2rem}h3{font-size:1rem;margin:.8rem 0 .2rem}
.sum,.meta{color:var(--mute);font-size:.88rem}.warn{color:var(--warn);font-size:.85rem}.why{color:var(--bad);font-size:.88rem}
del{color:var(--mute)}li{margin:.9rem 0}.ev{margin:.4rem 0 .4rem 1rem}
blockquote{margin:.2rem 0;padding:.4rem .7rem;background:var(--card);border-left:3px solid var(--line)}
b{font-size:.72rem;border:1px solid var(--line);border-radius:4px;padding:0 .35rem;margin-right:.4rem}
summary{cursor:pointer;color:var(--mute);font-size:.85rem}a{color:inherit}
"""


def write_html(checked, items, question, vault=None, cards=None):
    """Write render_html to OUTPUT_DIR/<YYYYmmdd-HHMMSS>-<slug>.html (never over an older page) and return the path."""
    folded = unicodedata.normalize("NFKD", str(question or "").replace("đ", "d").replace("Đ", "D")).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", folded.lower()).strip("-")[:40].strip("-") or "answer"
    page = render_html(checked, items, question, vault, cards)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for suffix in [""] + [f"-{i}" for i in range(2, 100)]:
        path = OUTPUT_DIR / f"{stamp}-{slug}{suffix}.html"
        try:
            with open(path, "x", encoding="utf-8", newline="\n") as handle:
                handle.write(page)
            return path
        except FileExistsError:
            continue
    raise OSError("no free file name in " + str(OUTPUT_DIR))


# ---------------------------------------------------------------- 5. code-written parts

def overview(items, cards, papers_scanned, runs):
    """Report part 1 "Kho có gì", written by code from the retrieved items (no AI)."""
    by_type, papers = {}, {}
    for h in items:
        key = h["label"]
        by_type[key] = by_type.get(key, 0) + 1
        papers.setdefault(h["paper_id"], 0)
        papers[h["paper_id"]] += 1
    reviews = [p for p in papers if cards.get(p, {}).get("evidence_type") in find.REVIEW_TYPES]
    lines = [f"Đã quét {papers_scanned} bài trong phạm vi tìm; {len(items)} mục bằng chứng được đưa cho AI, "
             f"từ {len(papers)} bài" + (f" (trong đó {len(reviews)} bài tổng quan)." if reviews else ".")]
    lines.append("Theo loại: " + "; ".join(f"{k}: {v}" for k, v in sorted(by_type.items(), key=lambda x: -x[1])) + ".")
    lines.append("Bài có nhiều mục nhất: " + "; ".join(
        f"{cards.get(p, {}).get('cite', p)} ({n})" for p, n in sorted(papers.items(), key=lambda x: -x[1])[:5]) + ".")
    lines.append("Từ khóa đã tìm: " + "; ".join(f"“{r['query']}” ({r['total']} kết quả)" for r in runs) + ".")
    if items and all("từ khóa" not in (h.get("via") or ["từ khóa"]) for h in items):
        lines.append("Không mục nào chứa đúng từ khóa; các mục chỉ gần nghĩa — có thể kho hiện tại chưa có câu trả lời.")
    return lines


TABLE_COLUMNS = ["Bài", "Loài", "Mẫu", "Can thiệp / liều", "Chỉ số", "Chiều", "Số liệu, p", "Trang", "Mục"]
DIRECTION_VI = {"increase": "↑ tăng", "decrease": "↓ giảm", "no_change": "= không đổi", "mixed": "± hỗn hợp",
                "not_applicable": ""}


def comparison_table(items, cards):
    """Bảng so sánh from the structured fields of evidence units (code only, no AI)."""
    by_paper = {}
    for h in items:
        if h["kind"] == "unit" and h["unit_type"] in ("result", "method_detail", "conclusion"):
            by_paper.setdefault(h["paper_id"], []).append(h["id"])
    details = {}
    for pid, ids in by_paper.items():
        details.update(_unit_details(pid, ids))
    rows = []
    for n, h in enumerate(items, start=1):
        u = details.get(h["id"])
        if not u:
            continue
        m, iv, o = u.get("model") or {}, u.get("intervention") or {}, u.get("outcome") or {}
        sample = ", ".join(x for x in (m.get("cell_type"), m.get("origin"), m.get("stage"), m.get("setting")) if x)
        agent = "; ".join(x for x in (iv.get("agent"), iv.get("dose"), iv.get("timing"), iv.get("duration")) if x)
        if iv.get("comparator"):
            agent += f" (so với {iv['comparator']})"
        data = "; ".join(str(v) for v in o.get("values") or [])
        extra = ", ".join(f"{k} {o[k]}" for k in ("n", "p") if o.get(k))
        if o.get("value_source") == "figure_only":
            data = "chỉ có trong hình"
        rows.append({"item": n, "unit_id": h["id"], "paper_id": h["paper_id"],
                     "cells": [cards.get(h["paper_id"], {}).get("cite", h["paper_id"]), m.get("species") or "",
                               sample, agent, o.get("measure") or "", DIRECTION_VI.get(o.get("direction"), ""),
                               "; ".join(x for x in (data, extra) if x), ", ".join(str(p) for p in h["pages"]),
                               h["label"]],
                     "statement": h["statement"], "status": h.get("status")})
    return {"columns": TABLE_COLUMNS, "rows": rows}


# ---------------------------------------------------------------- entry point

def translate(question, speed="fast"):
    """English queries for a question (used by the web page before searching a Vietnamese question)."""
    s = settings("answer")
    if not provider_status(s)["ready"]:
        return {"queries": [], "english_question": "", "error": provider_status(s)["message"]}
    try:
        qs, english, _ = make_queries(s, question, s[speed if speed in ("fast", "deep") else "fast"]["queries"])
    except AIError as e:
        return {"queries": [], "english_question": "", "error": str(e)}
    return {"queries": qs, "english_question": english, "error": None}


def answer(con, cfg, question, view="evidence4", speed="fast", vault=None, all_vaults=False, filters=None,
           use_ai=True, queries=None, snapshot=None):
    """The whole pipeline. Always returns a dict (errors are reported inside, never raised).

    `queries`: English queries already made (e.g. by `translate`); then no query step is run.
    `snapshot`: (items, runs) kept from an earlier call; then nothing is retrieved again and the [#n] numbers stay (AN-13)."""
    t0 = time.time()
    s = settings("answer")
    status = provider_status(s)
    view = view if view in ("evidence4", "google", "report5", "table") else "evidence4"
    speed = speed if speed in ("fast", "deep") else "fast"
    conf = s[speed]
    ai_ok = use_ai and status["ready"]
    out = {"question": question, "view": view, "speed": speed, "provider": status, "queries_run": [],
           "english_question": "", "papers_scanned": find.papers_in_scope(con, cfg, vault, all_vaults),
           "items": [], "papers": {}, "answer": None, "overview": [], "table": None, "errors": [],
           "usage": [], "scope_note": SCOPE_NOTE, "evidence": []}

    # 1. queries
    vietnamese = find.looks_vietnamese(question)
    queries = [queries] if isinstance(queries, str) else queries if isinstance(queries, list) else []
    given = [str(q).strip() for q in queries if isinstance(q, str) and q.strip()]
    queries = given + ([] if vietnamese else [question]) if given else [question]
    if given:
        pass
    elif ai_ok and (vietnamese or speed == "deep"):
        try:
            qs, english, usage = make_queries(s, question, conf["queries"])
            out["english_question"], out["usage"] = english, [usage]
            queries = qs + ([] if vietnamese else [question])
        except AIError as e:
            out["errors"].append(f"Không đổi được câu hỏi sang từ khóa tiếng Anh: {e}")
    elif vietnamese:
        out["errors"].append("Câu hỏi tiếng Việt: máy chỉ tìm được theo nghĩa. Để chính xác hơn hãy gõ từ khóa tiếng Anh, "
                             + ("hoặc hỏi qua ứng dụng AI đã nối MCP (ask_prepare → ask_check)." if status.get("mcp")
                                else "hoặc chọn AI trong config/ai.yaml."))

    # 2. evidence
    if snapshot:
        items, runs = snapshot
    else:
        items, runs = collect(con, cfg, queries[:4], vault, all_vaults, filters or {}, conf["max_items"])
        if speed == "deep" and items:
            items = add_context(con, items, conf["context_for_top"], conf["context_window"], conf["max_total_items"])
    cards = find.paper_cards(con, {h["paper_id"] for h in items})
    # RT-05: every query's best item covers too few keyword groups -> say so in the answer, the items stay
    judged = [r for r in runs if r["query"] in given] or runs  # the given parts decide, not the question run that rides along
    not_found = bool(runs) and all(r.get("not_found") for r in judged)
    best = max(judged, key=lambda r: r["best_groups_matched"] / max(r["groups"], 1)) if not_found else {}
    note = best.get("not_found_message")
    # RT-05 / AN-21: Part 4 names each part not found; the parts are the queries the caller gave (the question run that
    # rides along is not a part unless given). AI keyword paraphrases are no parts: one note, only when ALL runs miss.
    lines = not_found_lines([r for r in runs if r["query"] in given] if given else [best] if not_found else [])
    out.update(items=items, papers=cards, queries_run=runs, not_found=not_found, not_found_message=note)
    out["evidence"] = code_evidence(items, cards)
    out["overview"] = overview(items, cards, out["papers_scanned"], runs)
    if view == "table":
        out["table"] = comparison_table(items, cards)
    if not items:
        out["answer"] = {"not_found": True, "evidence": [], "answer": [], "sentences": [],
                          "reasoning": [], "missing": ["Không tìm thấy bằng chứng trong kho hiện tại cho câu hỏi này.", SCOPE_NOTE]}
        out["markdown"] = render_markdown(out["answer"], items)
        return _finish(out, t0)
    if view == "table" or not ai_ok:
        if view == "evidence4":
            out["answer"] = {"evidence": out["evidence"], "answer": [], "sentences": [],
                              "reasoning": [], "missing": [SCOPE_NOTE] + lines}
            out["markdown"] = render_markdown(out["answer"], items)
        return _finish(out, t0)

    # 3–4. answer + checks
    english = out["english_question"]
    try:
        text, usage = _chat(s, ANSWER_RULES, build_prompt(question, english, items, cards, view))
        out["usage"].append(usage)
        data = _json(text)
    except AIError as e:
        out["errors"].append(str(e))
        return _finish(out, t0)
    if (isinstance(data, dict) and len(data) == 1 and isinstance(next(iter(data.values())), dict)
            and "text" not in next(iter(data.values()))):
        data = next(iter(data.values()))          # {"report": {...}} wrapper
    missing = [str(m.get("text") if isinstance(m, dict) else m).strip()
               for m in (_pick(data, "missing", "gaps") if isinstance(data, dict) else None) or [] if m]
    missing = [m for m in missing if m and m != "None"]
    written = list(missing)   # the AI's own lines; the rest are code's
    if isinstance(data, dict) and data.get("not_found") is True and not missing:
        missing = ["Không tìm thấy bằng chứng trong kho hiện tại cho câu hỏi này."]
    missing += [m for m in lines if m not in missing]
    code_missing = [m for m in missing if m not in written]
    if view == "evidence4":
        try:
            out["answer"] = check_parts(data, items, cards, question=[question, english], code_missing=code_missing)
        except LayoutError as e:   # AN-21: the web page shows the four parts and the error; ask_check refuses (agent_tasks)
            out["errors"].append(f"AN-21: {e}")
            out["layout_error"] = str(e)
            out["answer"] = check_parts({k: [{x: v for x, v in r.items() if x not in _PLACE} if isinstance(r, dict) else r
                                             for r in rows] if isinstance(rows, list) else rows
                                         for k, rows in data.items() if k not in LAYOUT_KEYS}, items, cards,
                                        code_missing=code_missing)   # old shape: no question needed
        out["evidence"] = out["answer"]["evidence"]
        out["markdown"] = render_markdown(out["answer"], items)
        n = len(out["answer"]["answer"]) + len(out["answer"]["reasoning"]) + len(out["answer"].get("short_answer") or []) + bool(out["answer"].get("chain"))
        n += len(out["answer"].get("analysis") or []) + len(out["answer"].get("brainstorm") or [])   # BS rows
    elif view == "google":
        out["answer"] = {"sentences": _checked(_pick(data, "answer", "sentences", "answers", "summary"), items, cards),
                         "missing": missing}
        n = len(out["answer"]["sentences"])
    else:
        out["answer"] = {"evidence": _checked(_pick(data, "evidence", "bang_chung"), items, cards),
                         "can_conclude": _checked(_pick(data, "can_conclude", "conclusions"), items, cards),
                         "cannot_conclude": _checked(_pick(data, "cannot_conclude", "cannot"), items, cards, True),
                         "missing": missing}
        n = sum(len(out["answer"][k]) for k in ("evidence", "can_conclude", "cannot_conclude"))
    meaningful_missing = [m for m in missing if m != SCOPE_NOTE and m not in lines]
    if not n and not meaningful_missing:
        out["errors"].append("AI trả lời sai định dạng (không có câu nào đọc được). Bấm tìm lại; nếu lặp lại, "
                             "xem bản thô trong lưu vết.")
        out["raw_reply"] = text[:4000]
    return _finish(out, t0)


def _pick(data, *keys):
    """First present key (models do not always use the exact name asked for), always as a list:
    a single sentence or string given instead of a list is wrapped, never iterated letter by letter."""
    if not isinstance(data, dict):
        return data if isinstance(data, list) else None
    for k in keys:
        v = data.get(k)
        if v and isinstance(v, list):
            return v
        if v and isinstance(v, (str, dict)):
            return [v]
    return None


def _finish(out, t0):
    out["elapsed_seconds"] = round(time.time() - t0, 1)
    sentences = []
    a = out.get("answer") or {}
    keys = ("sentences", "reasoning") if out.get("view") == "evidence4" else \
           ("sentences", "evidence", "can_conclude", "cannot_conclude")
    for key in keys:
        sentences += a.get(key) or []
    sentences += (a.get("short_answer") or []) + ([a["chain"]] if a.get("chain") else [])   # AN-21 rows: counted and traced
    sentences += (a.get("analysis") or []) + (a.get("brainstorm") or []) + ([a["confidence_why"]] if a.get("confidence_why") else [])   # BS rows
    out["summary_checks"] = {"sentences": len(sentences),
                             "struck": sum(1 for x in sentences if x["check"] != "ok"),
                             "warnings": sum(1 for x in sentences if x.get("warnings"))}
    if not out.get("markdown") and out.get("view") == "evidence4":
        out["markdown"] = render_markdown(out.get("answer") or {}, out.get("items") or [])
    if sentences or out.get("raw_reply"):   # keep a trace of every AI answer (machine cache; can be deleted)
        _save_trace(out)
    return out


def _save_trace(out):
    try:
        ANSWER_CACHE.mkdir(parents=True, exist_ok=True)
        name = time.strftime("%Y%m%d_%H%M%S") + f"_{out['view']}_{out['speed']}.json"
        (ANSWER_CACHE / name).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
        out["saved_as"] = config.rel(ANSWER_CACHE / name)
    except OSError:
        pass
