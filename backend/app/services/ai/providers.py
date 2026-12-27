"""AI 供應者抽象層。

統一介面：provider.complete(system, parts, schema=None, cite=False) -> AiResult
history 是前幾輪對話 [{"role": "user"|"assistant", "text": ...}]；有 on_text 時改用逐字輸出，每收到一段就傳目前為止的全文

parts 是內容片段清單：
- {"kind": "text", "text": ...}
- {"kind": "source", "title": ..., "text": ...}     問答用的參考段落（依序編號 [1]、[2]…）
- {"kind": "pdf", "name": ..., "data": bytes}       PDF 原檔（讀不了 PDF 的供應者改用文字層＋頁面圖片）
- {"kind": "image", "data": png bytes}

- Claude：官方 anthropic SDK；問答用原生 citations，結構化輸出用 output_config.format
- GPT（OpenAI）、Grok（xAI，OpenAI 相容介面）、Gemini、Ollama：用 httpx 呼叫各家 REST
- 手動模式：不呼叫任何服務，丟出 ManualPrompt，由使用者複製到自己的 AI 對話
回傳的答案一律用 [n] 標示出處（Claude 的 citations 也轉成同樣格式）。
"""

import base64
import json
import re
from dataclasses import dataclass, field

import httpx

from app.config import get_settings
from app.services.ai import settings as ai_settings
from app.services.versioning import VersioningError

# 測試時可以替換 httpx 的 transport（MockTransport），或直接替換整個供應者
http_transport: httpx.BaseTransport | None = None
_overrides: dict[str, "Provider"] = {}


class AiError(VersioningError):
    pass


class ManualPrompt(Exception):
    """手動模式：回傳組好的提示，由使用者自己貼到 AI 對話。"""

    def __init__(self, prompt: str, expects_json: bool, schema: dict | None, attachments: list[str]):
        super().__init__("manual")
        self.prompt = prompt
        self.expects_json = expects_json
        self.schema = schema
        self.attachments = attachments


@dataclass
class AiResult:
    text: str = ""
    data: dict | None = None
    cited: list[int] = field(default_factory=list)  # 被引用的 source 編號（1 起算）
    input_tokens: int = 0
    output_tokens: int = 0
    provider: str = ""
    model: str = ""
    cloud: bool = False  # 由 run() 填：有沒有送到公司外面


def override(name: str, provider: "Provider | None") -> None:
    if provider is None:
        _overrides.pop(name, None)
    else:
        _overrides[name] = provider


def _client() -> httpx.Client:
    return httpx.Client(timeout=get_settings().ai_timeout_seconds, transport=http_transport)


def _http_error(name: str, r: httpx.Response) -> AiError:
    try:
        body = r.json()
        msg = body.get("error", {}).get("message") if isinstance(body.get("error"), dict) else body.get("error")
    except Exception:  # noqa: BLE001
        msg = r.text[:300]
    return AiError(502, f"{name} 回應錯誤（HTTP {r.status_code}）：{msg or '未知錯誤'}")


def parse_json(text: str) -> dict:
    """容忍 ```json 圍欄或前後多餘文字。"""
    t = text.strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", t, re.DOTALL)
    if m:
        t = m.group(1).strip()
    if not t.startswith("{"):
        a, b = t.find("{"), t.rfind("}")
        if a >= 0 and b > a:
            t = t[a : b + 1]
    try:
        data = json.loads(t)
    except json.JSONDecodeError:
        raise AiError(502, "AI 回傳的內容不是有效的 JSON")
    if not isinstance(data, dict):
        raise AiError(502, "AI 回傳的 JSON 格式不正確")
    return data


def _stream_lines(url: str, body: dict, headers: dict, label: str):
    """逐行讀取串流回應；連線或狀態錯誤轉成 AiError。"""
    try:
        with _client() as c, c.stream("POST", url, json=body, headers=headers) as r:
            if r.status_code >= 400:
                r.read()
                raise _http_error(label, r)
            yield from r.iter_lines()
    except httpx.HTTPError:
        raise AiError(502, f"與 {label} 的連線中斷")


def _sse(lines):
    for line in lines:
        if line.startswith("data:"):
            data = line[5:].strip()
            if data and data != "[DONE]":
                yield json.loads(data)


def cited_numbers(text: str, n_sources: int) -> list[int]:
    nums = []
    for m in re.finditer(r"\[(\d+(?:\s*[,，、]\s*\d+)*)\]", text):
        for x in re.split(r"[,，、]", m.group(1)):
            k = int(x)
            if 1 <= k <= n_sources and k not in nums:
                nums.append(k)
    return nums


def pdf_text_and_images(data: bytes, max_pages: int = 2) -> tuple[str, list[bytes]]:
    """讀不了 PDF 的供應者用：前幾頁的文字層＋轉成 PNG 的頁面。"""
    import io

    import pypdfium2 as pdfium

    texts, images = [], []
    try:
        pdf = pdfium.PdfDocument(data)
    except Exception:  # noqa: BLE001
        return "", []
    try:
        for i in range(min(len(pdf), max_pages)):
            page = pdf[i]
            texts.append(page.get_textpage().get_text_bounded())
            scale = 1600 / max(page.get_width(), page.get_height())
            buf = io.BytesIO()
            page.render(scale=scale).to_pil().save(buf, "PNG")
            images.append(buf.getvalue())
    finally:
        pdf.close()
    return "\n".join(texts), images


def _sources_text(parts: list[dict]) -> str:
    out, n = [], 0
    for p in parts:
        if p["kind"] == "source":
            n += 1
            out.append(f"[{n}] {p['title']}\n{p['text']}")
    return "\n\n".join(out)


def _schema_instruction(schema: dict) -> str:
    return "請只回覆一個符合下列 JSON Schema 的 JSON 物件，不要有其他文字：\n" + json.dumps(schema, ensure_ascii=False)


CITE_INSTRUCTION = "引用參考資料時，在句子後面用 [編號] 標示出處，例如 [1] 或 [2, 3]。"


class Provider:
    name = ""

    def __init__(self, model: str = "", cfg: dict | None = None):
        self.model = model
        self.cfg = cfg or {}

    def complete(self, system: str, parts: list[dict], schema: dict | None = None, cite: bool = False, max_tokens: int = 8000,
                 history: list[dict] | None = None, on_text=None) -> AiResult:
        raise NotImplementedError

    def embed(self, texts: list[str], model: str) -> list[list[float]]:
        raise AiError(422, f"{self.name} 不提供向量服務")


# ---------------------------------------------------------------- Claude


CLAUDE_FALLBACK_MODELS = {"claude-opus-5-5", "claude-opus-5", "claude-fable-5-1", "claude-fable-5-2", "claude-sonnet-5-5"}


class ClaudeProvider(Provider):
    name = "claude"

    def complete(self, system, parts, schema=None, cite=False, max_tokens=8000, history=None, on_text=None):
        import anthropic

        content = []
        for p in parts:
            if p["kind"] == "source":
                block = {"type": "document", "source": {"type": "text", "media_type": "text/plain", "data": p["text"]}, "title": p["title"]}
                if cite and not schema:
                    block["citations"] = {"enabled": True}
                content.append(block)
            elif p["kind"] == "pdf":
                content.append(
                    {
                        "type": "document",
                        "source": {"type": "base64", "media_type": "application/pdf", "data": base64.b64encode(p["data"]).decode()},
                        "title": p.get("name", "file.pdf"),
                    }
                )
            elif p["kind"] == "image":
                content.append({"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": base64.b64encode(p["data"]).decode()}})
        content += [{"type": "text", "text": p["text"]} for p in parts if p["kind"] == "text"]

        kwargs: dict = {"model": self.model, "max_tokens": max_tokens, "system": system}
        kwargs["messages"] = [*[{"role": h["role"], "content": h["text"]} for h in history or []], {"role": "user", "content": content}]
        if schema:
            kwargs["output_config"] = {"format": {"type": "json_schema", "schema": schema}}
        if self.model in CLAUDE_FALLBACK_MODELS:
            # 安全分類器拒答時由伺服器自動改用備援模型
            kwargs["betas"] = ["server-side-fallback-2026-07-01"]
            kwargs["fallbacks"] = "default"
        client = anthropic.Anthropic(
            api_key=get_settings().anthropic_api_key, timeout=get_settings().ai_timeout_seconds, max_retries=2
        )
        try:
            api = client.beta.messages if "betas" in kwargs else client.messages
            if on_text:
                with api.stream(**kwargs) as stream:
                    so_far = ""
                    for piece in stream.text_stream:
                        so_far += piece
                        on_text(so_far)
                    resp = stream.get_final_message()
            else:
                resp = api.create(**kwargs)
        except anthropic.AuthenticationError:
            raise AiError(502, "Claude API 金鑰無效")
        except anthropic.PermissionDeniedError:
            raise AiError(502, "Claude API 金鑰沒有權限")
        except anthropic.NotFoundError:
            raise AiError(502, f"Claude 找不到模型 {self.model}，請在 AI 設定確認模型名稱")
        except anthropic.RateLimitError:
            raise AiError(429, "Claude API 用量已達上限，請稍後再試")
        except anthropic.BadRequestError as e:
            raise AiError(502, f"Claude API 拒絕請求：{e.message}")
        except anthropic.APIStatusError as e:
            raise AiError(502, f"Claude API 錯誤（{e.status_code}）")
        except anthropic.APIConnectionError:
            raise AiError(502, "無法連線到 Claude API，請確認伺服器能連到 api.anthropic.com")
        if resp.stop_reason == "refusal":
            raise AiError(422, "Claude 拒絕回答這個請求")

        # 文件順序：source 依序對應 document_index（pdf 也算 document，要扣掉）
        doc_index_to_source: dict[int, int] = {}
        di, si = 0, 0
        for p in parts:
            if p["kind"] in ("source", "pdf"):
                if p["kind"] == "source":
                    si += 1
                    doc_index_to_source[di] = si
                di += 1
        text, cited = "", []
        for block in resp.content:
            if block.type != "text":
                continue
            text += block.text
            nums = []
            for c in getattr(block, "citations", None) or []:
                n = doc_index_to_source.get(getattr(c, "document_index", -1))
                if n and n not in nums:
                    nums.append(n)
            if nums:
                text += "[" + ", ".join(str(n) for n in nums) + "]"
                cited += [n for n in nums if n not in cited]
        result = AiResult(
            text=text.strip(),
            cited=cited,
            input_tokens=resp.usage.input_tokens or 0,
            output_tokens=resp.usage.output_tokens or 0,
            provider=self.name,
            model=resp.model or self.model,
        )
        if schema:
            result.data = parse_json(text)
        return result


# ---------------------------------------------------------------- GPT / Grok（OpenAI 相容介面）


class OpenAICompatProvider(Provider):
    name = "openai"
    reads_pdf = True

    def __init__(self, model="", cfg=None, name="openai"):
        super().__init__(model, cfg)
        s = get_settings()
        self.name = name
        if name == "grok":
            self.base, self.key, self.reads_pdf = s.xai_base_url, s.xai_api_key, False
        else:
            self.base, self.key = s.openai_base_url, s.openai_api_key

    def _user_content(self, parts, schema, cite):
        content = []
        sources = _sources_text(parts)
        if sources:
            content.append({"type": "text", "text": "參考資料：\n\n" + sources})
        for p in parts:
            if p["kind"] == "pdf":
                if self.reads_pdf:
                    b64 = base64.b64encode(p["data"]).decode()
                    content.append({"type": "file", "file": {"filename": p.get("name", "file.pdf"), "file_data": f"data:application/pdf;base64,{b64}"}})
                else:
                    text, images = pdf_text_and_images(p["data"])
                    content.append({"type": "text", "text": f"檔案 {p.get('name', '')} 的文字層：\n{text or '（沒有文字層）'}"})
                    content += [
                        {"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(img).decode()}} for img in images
                    ]
            elif p["kind"] == "image":
                content.append({"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(p["data"]).decode()}})
        content += [{"type": "text", "text": p["text"]} for p in parts if p["kind"] == "text"]
        return content

    def complete(self, system, parts, schema=None, cite=False, max_tokens=8000, history=None, on_text=None):
        if not self.key:
            raise AiError(409, f"{self.name} 尚未設定 API 金鑰")
        sys_text = system + ("\n" + CITE_INSTRUCTION if cite else "")
        body: dict = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": sys_text},
                *[{"role": h["role"], "content": h["text"]} for h in history or []],
                {"role": "user", "content": self._user_content(parts, schema, cite)},
            ],
            "max_completion_tokens": max_tokens,
        }
        if schema:
            body["response_format"] = {"type": "json_schema", "json_schema": {"name": "result", "schema": schema, "strict": True}}
        label = "Grok" if self.name == "grok" else "OpenAI"
        url, headers = f"{self.base.rstrip('/')}/chat/completions", {"Authorization": f"Bearer {self.key}"}
        if on_text:
            text, j = "", {}
            for ev in _sse(_stream_lines(url, {**body, "stream": True, "stream_options": {"include_usage": True}}, headers, label)):
                if ev.get("error"):
                    raise AiError(502, f"{label} API 錯誤：{(ev['error'] or {}).get('message', '')}")
                j.update({k: ev[k] for k in ("model", "usage") if ev.get(k)})
                for ch in ev.get("choices") or []:
                    piece = (ch.get("delta") or {}).get("content") or ""
                    if piece:
                        text += piece
                        on_text(text)
            text = text.strip()
        else:
            try:
                with _client() as c:
                    r = c.post(url, json=body, headers=headers)
            except httpx.HTTPError:
                raise AiError(502, f"無法連線到 {label} API")
            if r.status_code >= 400:
                raise _http_error(label, r)
            j = r.json()
            text = (j["choices"][0]["message"].get("content") or "").strip()
        usage = j.get("usage") or {}
        result = AiResult(
            text=text,
            input_tokens=usage.get("prompt_tokens", 0),
            output_tokens=usage.get("completion_tokens", 0),
            provider=self.name,
            model=j.get("model", self.model),
        )
        if schema:
            result.data = parse_json(text)
        elif cite:
            result.cited = cited_numbers(text, sum(1 for p in parts if p["kind"] == "source"))
        return result

    def embed(self, texts, model):
        if self.name != "openai":
            return super().embed(texts, model)
        with _client() as c:
            r = c.post(f"{self.base.rstrip('/')}/embeddings", json={"model": model, "input": texts}, headers={"Authorization": f"Bearer {self.key}"})
        if r.status_code >= 400:
            raise _http_error("OpenAI", r)
        return [d["embedding"] for d in sorted(r.json()["data"], key=lambda d: d["index"])]


# ---------------------------------------------------------------- Gemini


def _gemini_schema(schema):
    """Gemini responseSchema 是 OpenAPI 子集：拿掉 additionalProperties 等不支援的欄位。"""
    if isinstance(schema, dict):
        return {k: _gemini_schema(v) for k, v in schema.items() if k not in ("additionalProperties", "$schema", "title")}
    if isinstance(schema, list):
        return [_gemini_schema(x) for x in schema]
    return schema


class GeminiProvider(Provider):
    name = "gemini"

    def _url(self, method: str, model: str | None = None) -> str:
        return f"{get_settings().gemini_base_url.rstrip('/')}/models/{model or self.model}:{method}"

    def _headers(self):
        return {"x-goog-api-key": get_settings().gemini_api_key}

    def complete(self, system, parts, schema=None, cite=False, max_tokens=8000, history=None, on_text=None):
        if not get_settings().gemini_api_key:
            raise AiError(409, "Gemini 尚未設定 API 金鑰")
        gparts = []
        sources = _sources_text(parts)
        if sources:
            gparts.append({"text": "參考資料：\n\n" + sources})
        for p in parts:
            if p["kind"] == "pdf":
                gparts.append({"inline_data": {"mime_type": "application/pdf", "data": base64.b64encode(p["data"]).decode()}})
            elif p["kind"] == "image":
                gparts.append({"inline_data": {"mime_type": "image/png", "data": base64.b64encode(p["data"]).decode()}})
        gparts += [{"text": p["text"]} for p in parts if p["kind"] == "text"]
        gen: dict = {"maxOutputTokens": max_tokens}
        if schema:
            gen["responseMimeType"] = "application/json"
            gen["responseSchema"] = _gemini_schema(schema)
        body = {
            "systemInstruction": {"parts": [{"text": system + ("\n" + CITE_INSTRUCTION if cite else "")}]},
            "contents": [
                *[{"role": "model" if h["role"] == "assistant" else "user", "parts": [{"text": h["text"]}]} for h in history or []],
                {"role": "user", "parts": gparts},
            ],
            "generationConfig": gen,
        }
        blocked = AiError(422, "Gemini 沒有回傳內容（可能被安全設定擋下）")
        if on_text:
            text, j = "", {}
            for ev in _sse(_stream_lines(self._url("streamGenerateContent") + "?alt=sse", body, self._headers(), "Gemini")):
                j.update({k: ev[k] for k in ("usageMetadata", "modelVersion") if ev.get(k)})
                piece = "".join(p.get("text", "") for cand in (ev.get("candidates") or [])[:1] for p in cand.get("content", {}).get("parts", []))
                if piece:
                    text += piece
                    on_text(text)
            if not text:
                raise blocked
            text = text.strip()
        else:
            try:
                with _client() as c:
                    r = c.post(self._url("generateContent"), json=body, headers=self._headers())
            except httpx.HTTPError:
                raise AiError(502, "無法連線到 Gemini API")
            if r.status_code >= 400:
                raise _http_error("Gemini", r)
            j = r.json()
            cands = j.get("candidates") or []
            if not cands:
                raise blocked
            text = "".join(p.get("text", "") for p in cands[0].get("content", {}).get("parts", [])).strip()
        usage = j.get("usageMetadata") or {}
        result = AiResult(
            text=text,
            input_tokens=usage.get("promptTokenCount", 0),
            output_tokens=usage.get("candidatesTokenCount", 0),
            provider=self.name,
            model=j.get("modelVersion", self.model),
        )
        if schema:
            result.data = parse_json(text)
        elif cite:
            result.cited = cited_numbers(text, sum(1 for p in parts if p["kind"] == "source"))
        return result

    def embed(self, texts, model):
        reqs = [{"model": f"models/{model}", "content": {"parts": [{"text": t}]}} for t in texts]
        with _client() as c:
            r = c.post(self._url("batchEmbedContents", model), json={"requests": reqs}, headers=self._headers())
        if r.status_code >= 400:
            raise _http_error("Gemini", r)
        return [e["values"] for e in r.json()["embeddings"]]


# ---------------------------------------------------------------- Ollama（公司內部本機模型）


class OllamaProvider(Provider):
    name = "ollama"

    def complete(self, system, parts, schema=None, cite=False, max_tokens=8000, history=None, on_text=None):
        texts = []
        sources = _sources_text(parts)
        if sources:
            texts.append("參考資料：\n\n" + sources)
        for p in parts:
            if p["kind"] == "pdf":
                text, _ = pdf_text_and_images(p["data"])
                texts.append(f"檔案 {p.get('name', '')} 的文字層：\n{text or '（沒有文字層）'}")
        texts += [p["text"] for p in parts if p["kind"] == "text"]
        images = [base64.b64encode(p["data"]).decode() for p in parts if p["kind"] == "image"]
        model = self.model
        if images:
            model = (self.cfg.get("models") or {}).get("ollama_vision") or ""
            if not model:
                raise AiError(409, "公司還沒有設定本機看圖模型，請洽管理員在「AI 設定」填寫")
        body: dict = {
            "model": model,
            "messages": [
                {"role": "system", "content": system + ("\n" + CITE_INSTRUCTION if cite else "")},
                *[{"role": h["role"], "content": h["text"]} for h in history or []],
                {"role": "user", "content": "\n\n".join(texts), **({"images": images} if images else {})},
            ],
            "stream": bool(on_text),
            "options": {"num_predict": max_tokens},
        }
        if schema:
            body["format"] = schema
        url = ai_settings.ollama_url(self.cfg) if self.cfg else get_settings().ollama_url
        if on_text:
            text, j = "", {}
            for line in _stream_lines(f"{url}/api/chat", body, {}, "Ollama"):
                if not line.strip():
                    continue
                j = json.loads(line)
                if j.get("error"):
                    raise AiError(502, f"Ollama 錯誤：{j['error']}")
                piece = (j.get("message") or {}).get("content", "")
                if piece:
                    text += piece
                    on_text(text)
            text = text.strip()
        else:
            try:
                with _client() as c:
                    r = c.post(f"{url}/api/chat", json=body)
            except httpx.HTTPError:
                raise AiError(502, f"無法連線到 Ollama（{url}）")
            if r.status_code >= 400:
                raise _http_error("Ollama", r)
            j = r.json()
            text = (j.get("message") or {}).get("content", "").strip()
        result = AiResult(
            text=text,
            input_tokens=j.get("prompt_eval_count", 0),
            output_tokens=j.get("eval_count", 0),
            provider=self.name,
            model=j.get("model", model),
        )
        if schema:
            result.data = parse_json(text)
        elif cite:
            result.cited = cited_numbers(text, sum(1 for p in parts if p["kind"] == "source"))
        return result

    def embed(self, texts, model):
        url = ai_settings.ollama_url(self.cfg) if self.cfg else get_settings().ollama_url
        try:
            with _client() as c:
                r = c.post(f"{url}/api/embed", json={"model": model, "input": texts})
        except httpx.HTTPError:
            raise AiError(502, f"無法連線到 Ollama（{url}）")
        if r.status_code >= 400:
            raise _http_error("Ollama", r)
        return r.json()["embeddings"]


# ---------------------------------------------------------------- 手動模式


class ManualProvider(Provider):
    name = "manual"

    def complete(self, system, parts, schema=None, cite=False, max_tokens=8000, history=None, on_text=None):
        lines = [system]
        if cite:
            lines.append(CITE_INSTRUCTION)
        for h in history or []:
            lines.append(("先前的問題：" if h["role"] == "user" else "先前的回答：") + h["text"])
        sources = _sources_text(parts)
        if sources:
            lines.append("參考資料：\n\n" + sources)
        attachments = []
        for p in parts:
            if p["kind"] == "pdf":
                attachments.append(p.get("name", "file.pdf"))
                lines.append(f"（請把檔案「{p.get('name', 'file.pdf')}」附加到這則訊息）")
            elif p["kind"] == "image" and p.get("name"):
                attachments.append(p["name"])
                lines.append(f"（請把圖片「{p['name']}」附加到這則訊息）")
        lines += [p["text"] for p in parts if p["kind"] == "text"]
        if schema:
            lines.append(_schema_instruction(schema))
        raise ManualPrompt("\n\n".join(lines), bool(schema), schema, attachments)


# ---------------------------------------------------------------- 測試用假供應者


class FakeProvider(Provider):
    """不連網：結構化輸出從文字層找「欄位說明：值」，問答引用第一段資料。只在 PDM_AI_FAKE=true 時可用。"""

    name = "fake"

    def complete(self, system, parts, schema=None, cite=False, max_tokens=8000, history=None, on_text=None):
        corpus = []
        for p in parts:
            if p["kind"] in ("text", "source"):
                corpus.append(p["text"])
            elif p["kind"] == "pdf":
                corpus.append(pdf_text_and_images(p["data"], 2)[0])
        text = "\n".join(corpus)
        if schema:
            return AiResult(data=_fake_fill(schema, text), provider="fake", model="fake", input_tokens=len(text) // 4, output_tokens=50)
        srcs = [p for p in parts if p["kind"] == "source"]
        images = sum(1 for p in parts if p["kind"] == "image")
        if not srcs:
            answer = "（測試回答）" + (f"看了 {images} 張圖。" if images else "") + text[:120]
            _fake_stream(answer, on_text)
            return AiResult(text=answer, provider="fake", model="fake", input_tokens=len(text) // 4, output_tokens=40)
        answer = f"根據 {srcs[0]['title']}：{srcs[0]['text'][:80]} [1]"
        _fake_stream(answer, on_text)
        return AiResult(text=answer, cited=[1], provider="fake", model="fake", input_tokens=len(text) // 4, output_tokens=40)

    def embed(self, texts, model):
        from app.services.ai.text import tokenize

        out = []
        for t in texts:
            v = [0.0] * 64
            for tok in tokenize(t):
                v[hash(tok) % 64] += 1.0
            out.append(v)
        return out


def _fake_stream(answer: str, on_text) -> None:
    if on_text:
        for i in range(20, len(answer) + 20, 20):
            on_text(answer[:i])


def _fake_fill(schema: dict, text: str):
    t = schema.get("type")
    if t == "object":
        return {k: _fake_fill(v, text) for k, v in schema.get("properties", {}).items()}
    if t == "array":
        return []
    if t in ("number", "integer"):
        return 0
    if t == "boolean":
        return False
    label = schema.get("description", "").split("（")[0].split("，")[0].strip()
    if label:
        m = re.search(re.escape(label) + r"\s*[:：]\s*([^\n]+)", text)
        if m:
            return m.group(1).strip()
    return ""


# ---------------------------------------------------------------- 取得供應者


def get_provider(cfg: dict, name: str) -> Provider:
    if name in _overrides:
        return _overrides[name]
    ok, reason = ai_settings.availability(name)
    if name == "off" or not ok:
        raise AiError(409, "AI 功能未開啟" if name == "off" else f"AI 無法使用：{reason}")
    model = ai_settings.model_for(cfg, name)
    if name == "claude":
        return ClaudeProvider(model, cfg)
    if name in ("openai", "grok"):
        return OpenAICompatProvider(model, cfg, name)
    if name == "gemini":
        return GeminiProvider(model, cfg)
    if name == "ollama":
        return OllamaProvider(model, cfg)
    if name == "manual":
        return ManualProvider(model, cfg)
    if name == "fake":
        return FakeProvider("fake", cfg)
    raise AiError(422, f"不支援的供應者：{name}")
