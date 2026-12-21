"""Any server that speaks the OpenAI Chat Completions format: OpenRouter, Groq, Mistral, LM Studio, vLLM, llama.cpp ...

config cloud.base_url (for example "https://openrouter.ai/api/v1" or "http://192.168.1.20:1234/v1") and
cloud.model. The key is optional, because servers at home rarely need one."""

from __future__ import annotations

import ipaddress
import json
import urllib.error
import urllib.parse
import urllib.request

from voicepilot.cloud import convert, keys
from voicepilot.cloud.errors import CloudError
from voicepilot.core import config

DEFAULT_MODEL = ""


def base_url() -> str:
    data = config.load().get("cloud")
    return str((data or {}).get("base_url") or "").strip().rstrip("/") if isinstance(data, dict) else ""


def check_url(url: str) -> str:
    """The address, or ValueError. A key and screenshots go there, so plain http is only for the home network."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("the address must start with https:// (or http:// for a server on your own network)")
    if parts.username or parts.password:
        raise ValueError("leave the key out of the address; save it as a key instead")
    if parts.scheme == "http" and not _at_home(parts.hostname):
        raise ValueError("http:// is only for servers on your own network; use https://")
    return url.rstrip("/")


def _at_home(host: str) -> bool:
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_private or ip.is_loopback
    except ValueError:
        return host == "localhost" or host.endswith((".local", ".lan", ".home.arpa")) or "." not in host


def request(model: str, msgs: list[dict], specs: list[dict] | None, schema: dict | None, max_tokens: int,
            effort: str) -> dict:
    out = []
    system = convert.system_text(msgs)
    if system:
        out.append({"role": "system", "content": system})
    for turn in convert.turns(msgs):
        if not turn["images"]:
            out.append({"role": turn["role"], "content": turn["text"] or "(no text)"})
            continue
        out.append({"role": turn["role"], "content": [{"type": "text", "text": turn["text"] or "(no text)"}] + [
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{img}"}} for img in turn["images"]]})
    body: dict = {"model": model, "messages": out, "max_tokens": int(max_tokens), "stream": False}
    if specs:
        body["tools"] = [{"type": "function", "function": t} for t in convert.tool_specs(specs)]
    if schema:
        body["response_format"] = {"type": "json_schema", "json_schema": {
            "name": "answer", "schema": convert.strict(schema), "strict": False}}
    if effort:
        body["reasoning_effort"] = effort
    return body


def parse(data: dict) -> dict:
    choice = (data.get("choices") or [{}])[0]
    message = choice.get("message") or {}
    if message.get("refusal"):
        raise CloudError("The model declined this request")
    calls = []
    for item in message.get("tool_calls") or []:
        fn = item.get("function") or {}
        args = fn.get("arguments") or {}
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except ValueError:
                raise CloudError("The model sent a tool call that can't be read") from None
        calls.append({"name": str(fn.get("name") or ""), "arguments": args if isinstance(args, dict) else {}})
    used = data.get("usage") or {}
    cached = int((used.get("prompt_tokens_details") or {}).get("cached_tokens") or 0)
    return {"content": str(message.get("content") or "").strip(), "tool_calls": calls,
            "usage": {"input": max(0, int(used.get("prompt_tokens") or 0) - cached), "cache_read": cached,
                      "output": int(used.get("completion_tokens") or 0)}}


def chat(model: str, msgs: list[dict], specs: list[dict] | None, schema: dict | None, max_tokens: int, timeout: float,
         effort: str) -> dict:
    url = base_url()
    if not url or not model:
        raise CloudError("Set the server's address and the model name first")
    try:
        check_url(url)
    except ValueError as error:
        raise CloudError(str(error)) from error
    host = urllib.parse.urlsplit(url).hostname
    headers = {"Content-Type": "application/json", "User-Agent": "rory"}
    key = keys.get("compatible")
    if key:
        headers["Authorization"] = f"Bearer {key}"
    body = request(model, msgs, specs, schema, max_tokens, effort)
    for attempt in (0, 1):
        try:
            req = urllib.request.Request(url + "/chat/completions", data=json.dumps(body).encode(), method="POST",
                                         headers=headers)
            with _opener.open(req, timeout=timeout) as response:
                return parse(json.load(response))
        except urllib.error.HTTPError as error:
            if error.code in (400, 422) and attempt == 0 and "reasoning_effort" in body:
                body.pop("reasoning_effort")  # many servers don't know it
                continue
            if error.code in (401, 403):
                raise CloudError(f"{host} rejected the key") from error
            if error.code == 404:
                raise CloudError(f"{host} doesn't know the model {model!r}, or the address is wrong") from error
            if error.code == 429:
                raise CloudError(f"{host}: rate limit or quota; try again later") from error
            raise CloudError(f"{host} answered with error {error.code}") from error
        except (urllib.error.URLError, OSError) as error:
            raise CloudError(f"Can't reach {host}") from error
        except ValueError as error:
            raise CloudError(f"{host} sent an answer that can't be read") from error
    raise CloudError(f"{host} did not accept the request")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would carry the key to another address."""

    def redirect_request(self, *args, **kwargs):
        return None


_opener = urllib.request.build_opener(_NoRedirect)
