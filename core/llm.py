"""OpenAI 兼容接口的最小封装：列模型、看图问答、生图 / 改图。

只认一个形状：用户填 base_url + api_key，剩下按 OpenAI 规范打。
中转站五花八门，所以每个调用都带降级和明确的报错。
"""

from __future__ import annotations

import base64
import json
import http.client
import ipaddress
import mimetypes
import ssl
import urllib.error
import urllib.parse
import urllib.request
import uuid
import time
from pathlib import Path
from typing import Any


class ApiError(RuntimeError):
    def __init__(self, message: str, *, status: int | None = None, body: str = "", retry_safe=False):
        super().__init__(message)
        self.status = status
        self.retry_safe = retry_safe
        self.body = body


_PROXY_URL = ""
_AUTO_ROUTES = {}
_LOCAL_PORTS = (7890, 7897, 10809, 10808, 1080, 8080)


def proxy_url(value):
    value = (value or "").strip().rstrip("/")
    if not value:
        return ""
    if "://" not in value:
        value = "http://" + value
    try:
        u = urllib.parse.urlsplit(value)
        port = u.port
    except ValueError:
        raise ApiError("代理端口应为 1 到 65535 的数字") from None
    if (u.scheme not in ("http","https") or not u.hostname or u.path or
            u.query or u.fragment or u.username is not None or not port):
        raise ApiError("代理地址请填 HTTP 主机和端口，例如 127.0.0.1:7890")
    return value


def set_proxy(value=""):
    global _PROXY_URL
    value = proxy_url(value)
    if value != _PROXY_URL:
        _PROXY_URL = value
        _AUTO_ROUTES.clear()


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def _opener_for(proxy):
    routes = {"http":proxy, "https":proxy} if proxy else {}
    opener = urllib.request.build_opener(urllib.request.ProxyHandler(routes), _NoRedirect())
    opener.addheaders = [("User-Agent","PetStudio/2.3.1"), ("Accept","application/json")]
    return opener


def _route_candidates(root, configured):
    u = urllib.parse.urlsplit(root)
    # Never route local providers or cleartext credentials through discovered proxies.
    host = (u.hostname or "").rstrip(".").lower()
    try:
        local = not ipaddress.ip_address(host).is_global
    except ValueError:
        local = host == "localhost" or host.endswith((".localhost",".local")) or "." not in host
    if u.scheme != "https" or local:
        return {"":"直连"}
    routes = {}
    if configured:
        routes[configured] = "指定代理"
    env = urllib.request.getproxies()
    if urllib.request.proxy_bypass(u.hostname):
        return {"":"直连"}
    for name in ("https","http"):
        try:
            addr = proxy_url(env.get(name))
        except ApiError:
            continue
        if addr:
            routes.setdefault(addr,"系统代理")
    routes[""] = "直连"
    for port in _LOCAL_PORTS:
        routes.setdefault(f"http://127.0.0.1:{port}",f"本机代理 {port}")
    return routes


def check_route(base_url, *, configured=None, timeout=15):
    """Choose a transport using anonymous GETs only. Never redirect a provider request."""
    root = _root(base_url)
    routes = _route_candidates(root, _PROXY_URL if configured is None else proxy_url(configured))
    signature = tuple(routes)
    cached = _AUTO_ROUTES.get(root)
    order = list(routes)
    if cached and cached[0] == signature and cached[2] > time.monotonic():
        order.remove(cached[1])
        order.insert(0, cached[1])
    deadline = time.monotonic() + min(timeout, 15)
    url = root + "/models"
    last = None
    for proxy in order:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        label = routes[proxy]
        req = urllib.request.Request(url)
        try:
            with _opener_for(proxy).open(req,timeout=min(remaining, 1.5 if label.startswith("本机") else 4)) as r:
                data = json.loads(r.read(4*1024*1024))
                if not isinstance(data,dict) or not any(isinstance(data.get(k),list) for k in ("data","models")):
                    raise ValueError()
            note = "模型列表可访问"
        except urllib.error.HTTPError as exc:
            if exc.code == 401:
                note = "接口要求身份验证"
                exc.close()
            elif exc.code in (404,405) and ("json" in exc.headers.get("Content-Type","").lower()
                                           or not label.startswith("本机")):
                note = "服务在线，未开放模型列表"
                exc.close()
            elif exc.code == 407:
                exc.close()
                continue
            else:
                raise _http_error(url,exc,action=label+" · 匿名线路检查") from exc
        except (ValueError, OSError, http.client.HTTPException) as exc:
            last = exc
            continue
        _AUTO_ROUTES[root] = (signature,proxy,time.monotonic()+90)
        return proxy, label, note
    _AUTO_ROUTES.pop(root,None)
    raise ApiError("线路检查失败，未提交任务。请检查 API 地址、网络和代理设置。", retry_safe=True) from last


def _transport_error(url: str, error: Exception) -> ApiError:
    if isinstance(error, ApiError):
        return error
    reason = getattr(error, "reason", error)
    if isinstance(reason, ssl.SSLCertVerificationError):
        return ApiError("服务证书验证失败，请检查地址、系统时间和证书。")
    if isinstance(reason, TimeoutError):
        return ApiError("请求超时，无法确定服务是否已处理。未自动重发，请先检查服务记录。")
    return ApiError("连接中断，无法确定服务是否已处理。未自动重发，下一次将重新检查线路。")


def _http_error(url: str, error: urllib.error.HTTPError, *, action: str = "请求") -> ApiError:
    """Give common relay and edge responses a useful next step without leaking keys."""
    try:
        detail = error.read(16384).decode("utf-8", "ignore")
    finally:
        error.close()
    low = detail.lower()
    status = error.code
    title = f"{action} HTTP {status}"
    if status == 401:
        hint = "身份验证失败，请核对 API 地址和密钥"
    elif status == 403:
        if "1010" in low or "cloudflare" in low or "cf-ray" in low:
            hint = ("网关拒绝请求" + ("（1010）" if "1010" in low else "") +
                    "，请让服务商确认 API 客户端访问规则")
        elif any(x in low for x in ("model_not_allowed","permission_denied","insufficient_permissions","没有权限","无权访问","no permission")):
            hint = "服务商明确提示权限不足，请核对模型和接口授权"
        else:
            hint = "服务拒绝访问，原因未明确。请向服务商核对接口权限及访问规则"
    elif status in (404,405):
        hint = "未开放此接口，请核对 API 地址和接口支持"
    elif status == 429:
        hint = "请求受限，请检查额度或稍后再试"
    elif 300 <= status < 400:
        hint = "接口发生跳转，请直接填写服务商的 API 地址"
    else:
        hint = "请求失败，请核对服务状态和请求参数"
    return ApiError(title+" · "+hint, status=status, body=detail)


def _open_request(req, timeout, *, route=None):
    opener = _opener_for(route) if route is not None else _opener()
    try:
        return opener.open(req, timeout=timeout)
    except Exception as exc:
        root = (req.full_url.removesuffix("/models") if req.full_url.endswith("/models")
                else req.full_url.rsplit("/",2)[0])
        _AUTO_ROUTES.pop(root,None)
        if isinstance(exc, urllib.error.HTTPError):
            raise
        raise _transport_error(req.full_url, exc) from exc


def _root(base_url: str) -> str:
    b = (base_url or "").strip().rstrip("/")
    if not b:
        raise ApiError("还没填 API 地址")
    # Users often paste a complete endpoint from the provider docs.  Store and
    # use the service root so list, chat and image calls do not duplicate paths.
    for suffix in ("/chat/completions", "/images/generations", "/images/edits", "/models"):
        if b.endswith(suffix):
            b = b[:-len(suffix)].rstrip("/")
            break
    try:
        u = urllib.parse.urlsplit(b)
        if u.port == 0:
            raise ValueError()
    except ValueError:
        raise ApiError("API 地址或端口无效，请检查服务商地址") from None
    if u.scheme not in ("http","https") or not u.hostname or u.username is not None or u.query or u.fragment:
        raise ApiError("请填写完整 API 地址，不要附带密钥或查询参数")
    if b.endswith("/v1") or "/v1/" in b:
        return b
    return b + "/v1"


def _opener():
    if _PROXY_URL:
        return urllib.request.build_opener(urllib.request.ProxyHandler({
            "http": _PROXY_URL, "https": _PROXY_URL}))
    # Respect proxy environment variables and Windows Internet Settings. This
    # matters for relays that are reachable only through the user's tunnel.
    return urllib.request.build_opener()


def _headers(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}


def _get_json(url, key, timeout=30, *, configured=None):
    route,label,_ = check_route(url.removesuffix("/models"),configured=configured,timeout=timeout)
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {key}"})
    try:
        with _open_request(req, timeout, route=route) as r:
            data = json.loads(r.read())
        if not isinstance(data,dict) or not any(isinstance(data.get(k),list) for k in ("data","models")):
            raise ValueError()
        return data
    except urllib.error.HTTPError as exc:
        raise _http_error(url,exc,action=label+" · 模型列表") from exc
    except ValueError as exc:
        raise ApiError("服务没有返回模型列表，请核对 API 地址或填写自定义模型名") from exc


def _post_json(url: str, key: str, body: dict, timeout: int = 300) -> dict:
    route,label,_ = check_route(url.removesuffix("/chat/completions"),timeout=timeout)
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=_headers(key))
    try:
        with _open_request(req, timeout, route=route) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        raise _http_error(url, e, action=label+" · 模型请求") from e
    except Exception as e:
        raise _transport_error(url, e)


# ---------------------------------------------------------------- models
IMAGE_HINTS = ("image", "images", "imagen", "banana", "dall", "gpt-image", "flux", "sd", "kolors",
               "seedream", "qwen-image", "gemini-2.5-flash-image", "gemini-3-pro-image", "ideogram",
               "recraft", "midjourney")


def list_models(base_url: str, api_key: str, *, configured=None) -> dict[str, Any]:
    data = _get_json(f"{_root(base_url)}/models", api_key, configured=configured)
    rows = data.get("data") or data.get("models") or []
    ids: list[str] = []
    for r in rows:
        if not isinstance(r,(str,dict)):continue
        mid = r if isinstance(r, str) else (r.get("id") or r.get("name"))
        if mid:
            ids.append(str(mid).replace("models/", ""))
    uniq = sorted(set(ids))
    images = [m for m in uniq if any(k in m.lower() for k in IMAGE_HINTS)]
    return {"models": images, "all": uniq, "image_count": len(images), "count": len(uniq)}


# ---------------------------------------------------------------- vision
def _data_uri(path: Path, max_side: int = 0, detail: str = "") -> str:
    """Encode for the vision API. A 1024px长边 is plenty to read a character's design and is
    several times faster to run through a VLM than a full-resolution upload."""
    mime = mimetypes.guess_type(path.name)[0] or "image/png"
    blob = path.read_bytes()
    if max_side > 0:
        try:
            from io import BytesIO

            from PIL import Image

            im = Image.open(BytesIO(blob))
            w, h = im.size
            if max(w, h) > max_side:
                k = max_side / float(max(w, h))
                im = im.convert("RGB").resize((int(w * k), int(h * k)), Image.LANCZOS)
                buf = BytesIO()
                im.save(buf, "JPEG", quality=92)
                blob, mime = buf.getvalue(), "image/jpeg"
        except Exception:
            pass
    return f"data:{mime};base64," + base64.b64encode(blob).decode()


def vision_chat(base_url: str, api_key: str, model: str, prompt: str,
                image: Path | None = None, timeout: int = 180,
                max_side: int = 1024, detail: str = "auto") -> str:
    """Ask a vision model. Returns plain text (the caller parses it).

    `max_side` downsizes the upload before sending: reading a character sheet does not need
    4K pixels, and a smaller image cuts the round trip a lot.
    """
    content: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
    if image is not None:
        url_obj: dict[str, Any] = {"url": _data_uri(image, max_side=max_side)}
        if detail:
            url_obj["detail"] = detail
        content.append({"type": "image_url", "image_url": url_obj})
    body = {
        "model": model,
        "messages": [{"role": "user", "content": content}],
        "temperature": 0.4,
    }
    data = _post_json(f"{_root(base_url)}/chat/completions", api_key, body, timeout)
    choices = data.get("choices") or []
    if not choices:
        raise ApiError(f"模型没返回内容：{json.dumps(data, ensure_ascii=False)[:300]}")
    msg = choices[0].get("message") or {}
    text = msg.get("content")
    if isinstance(text, list):                       # some relays return content parts
        text = "".join(p.get("text", "") for p in text if isinstance(p, dict))
    return str(text or "").strip()


def text_chat(base_url: str, api_key: str, model: str, prompt: str,
              timeout: int = 180) -> str:
    """Plain text completion — no image. Used to turn loose wishes into a real prompt."""
    body = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.6,
    }
    data = _post_json(f"{_root(base_url)}/chat/completions", api_key, body, timeout)
    choices = data.get("choices") or []
    if not choices:
        raise ApiError(f"模型没返回内容：{json.dumps(data, ensure_ascii=False)[:300]}")
    msg = choices[0].get("message") or {}
    text = msg.get("content")
    if isinstance(text, list):
        text = "".join(p.get("text", "") for p in text if isinstance(p, dict))
    return str(text or "").strip()


# ---------------------------------------------------------------- images
def _decode_image_response(data: dict, trace=None, mark=None, t0: float = 0.0, route=None) -> list[bytes]:
    out: list[bytes] = []
    items = data.get("data") or data.get("images") or []
    op = _opener_for(route) if route is not None else _opener()
    for i, it in enumerate(items):
        url = None
        if not isinstance(it, dict):
            if isinstance(it, str) and it.startswith("http"):
                url = it
        elif it.get("b64_json"):
            out.append(base64.b64decode(it["b64_json"]))
            if mark:
                t0 = mark(f"第{i+1}张解码", t0)
            continue
        elif it.get("url"):
            url = it["url"]
        if url:
            # 中转站常常只回一个链接：这一段是纯下载，慢就慢在这里。
            # 单独记时间，好让人一眼看出「生成」和「取图」各花了多久。
            for attempt in range(2):
                try:
                    with op.open(url, timeout=90) as r:
                        out.append(r.read())
                    break
                except Exception:
                    if attempt:
                        raise ApiError("已生成，取图失败。为避免重复计费，未重新生成。")
            if mark:
                t0 = mark(f"第{i+1}张下载", t0)

    return out


def _http_json(url: str, key: str, body: dict, timeout: int, route) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=_headers(key))
    try:
        with _open_request(req, timeout, route=route) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        raise _http_error(url, e, action="生图请求") from e
    except Exception as e:
        raise _transport_error(url, e)


def _multipart(fields: dict[str, str], file_field: str, file_name: str,
               file_bytes: bytes, mime: str) -> tuple[bytes, str]:
    boundary = uuid.uuid4().hex
    buf = bytearray()
    for k, v in fields.items():
        buf += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n"
                f"{v}\r\n").encode()
    buf += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{file_field}\"; "
            f"filename=\"{file_name}\"\r\nContent-Type: {mime}\r\n\r\n").encode()
    buf += file_bytes + b"\r\n"
    buf += f"--{boundary}--\r\n".encode()
    return bytes(buf), f"multipart/form-data; boundary={boundary}"


def _rejects_response_format(error: ApiError) -> bool:
    """Return true only for a validation response that rejects the optional field.

    Retrying after a timeout or generic 4xx/5xx is unsafe because the upstream
    may already have accepted the generation request.  Keep fallback narrowly
    tied to an explicit response_format/b64_json validation error.
    """
    if error.status not in (400, 422):
        return False
    detail = error.body.lower()
    mentions_field = "response_format" in detail or "b64_json" in detail
    rejects_field = any(term in detail for term in (
        "unsupported", "not supported", "unknown parameter", "unrecognized",
        "unexpected parameter", "invalid parameter", "unknown field",
        "not allowed", "not accepted",
    ))
    return mentions_field and rejects_field


def compose_reference(character: Path, pose: Path, out: Path) -> Path:
    """Glue the character and the pose reference into one image.

    Most relays only accept a single `image`, so sending two uploads silently drops one.
    Side by side with a divider, and the prompt says which half is which.
    """
    from io import BytesIO

    from PIL import Image

    a = Image.open(BytesIO(character.read_bytes())).convert("RGBA")
    b = Image.open(BytesIO(pose.read_bytes())).convert("RGBA")
    h = min(1536, max(a.height, b.height, 512))

    def fit(im: Image.Image) -> Image.Image:
        k = h / im.height
        return im.resize((max(1, int(im.width * k)), h), Image.LANCZOS)

    a, b = fit(a), fit(b)
    gap = 12
    canvas = Image.new("RGBA", (a.width + gap + b.width, h), (255, 255, 255, 255))
    canvas.alpha_composite(a, (0, 0))
    canvas.alpha_composite(b, (a.width + gap, 0))
    canvas.convert("RGB").save(out, "PNG")
    return out


def gen_image(base_url: str, api_key: str, model: str, prompt: str,
              image: Path | None = None, size: str | None = None,
              timeout: int = 300, trace=None, transparent=False) -> list[bytes]:
    """Edit when an image is given (most relays support /images/edits), else generate.

    请求里带 response_format=b64_json：很多中转站默认只回一个图片链接，客户端还得再下载
    一次，那一段往往是等待时间的大头。直接要 base64 就省掉了。对方不认这个参数时，
    自动去掉重试一次，退回原来的链接方式。
    """
    import time as _t

    def mark(label: str, t0: float) -> float:
        if trace:
            try:
                trace(label, _t.time() - t0)
            except Exception:
                pass
        return _t.time()

    root = _root(base_url)
    t0 = _t.time()
    route,label,_ = check_route(root,timeout=timeout)
    t0 = mark("线路检查 · "+label,t0)

    def call_edit(want_b64: bool, alpha: bool=True):
        mime = mimetypes.guess_type(image.name)[0] or "image/png"
        fields = {"model": model, "prompt": prompt, "n": "1"}
        if transparent and alpha:
            fields["background"] = "transparent"
        if size:
            fields["size"] = size
        if want_b64:
            fields["response_format"] = "b64_json"
        body, ctype = _multipart(fields, "image", image.name, image.read_bytes(), mime)
        req = urllib.request.Request(f"{root}/images/edits", data=body,
                                     headers={"Authorization": f"Bearer {api_key}",
                                              "Content-Type": ctype})
        with _open_request(req, timeout, route=route) as r:
            return json.loads(r.read() or b"{}")

    def call_gen(want_b64: bool):
        body = {"model": model, "prompt": prompt, "n": 1}
        if size:
            body["size"] = size
        if want_b64:
            body["response_format"] = "b64_json"
        return _http_json(f"{root}/images/generations", api_key, body, timeout, route)

    if image is not None:
        want_b64, alpha = True, transparent
        while True:
            try:
                payload = call_edit(want_b64,alpha)
                break
            except urllib.error.HTTPError as exc:
                err = _http_error(root+"/images/edits",exc,action=label+" · 参考图编辑")
                if want_b64 and _rejects_response_format(err):
                    want_b64 = False
                elif (alpha and err.status in (400,422) and "background" in err.body.lower()
                      and any(t in err.body.lower() for t in ("unsupported","not supported","unknown","not allowed","不支持"))):
                    alpha = False
                else:
                    raise err from exc
            except ApiError:
                raise
            except Exception as exc:
                raise _transport_error(root,exc) from exc
        t0 = mark("上游生成", t0)
        return _decode_image_response(payload, trace=trace, mark=mark, t0=t0, route=route)

    try:
        data = call_gen(True)
    except ApiError as first:
        # Only retry without response_format when the endpoint rejected that
        # optional field. Authentication, quota, timeout and server errors
        # should surface immediately so the outer job can handle them once.
        if not _rejects_response_format(first):
            raise
        data = call_gen(False)
    t0 = mark("上游生成", t0)
    return _decode_image_response(data, trace=trace, mark=mark, t0=t0, route=route)


def download(url: str, dest: Path, timeout: int = 180) -> Path:
    with _opener().open(url, timeout=timeout) as r:
        dest.write_bytes(r.read())
    return dest
