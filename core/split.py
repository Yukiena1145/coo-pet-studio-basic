"""本地拆层：把一张图交给 ComfyUI 里的 See-through，拿回一堆语义图层。

See-through 一次通关就拆出全部层（不重画角色，所以设子不会漂）。这里负责：
上传 → 组图 → 排队 → 等 → 收层 → 读每层的坐标与深度。
"""

from __future__ import annotations

import json
import functools
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Callable

import cv2
import numpy as np
from PIL import Image
from . import fidelity

Progress = Callable[[float, str], None]


class SplitError(RuntimeError):
    pass


class SplitCancelled(SplitError):
    """The user requested cancellation and the ComfyUI prompt was interrupted."""


_SPLIT_LOCK = threading.Lock()


def _serialized_split(fn):
    @functools.wraps(fn)
    def run(*args, **kwargs):
        if not _SPLIT_LOCK.acquire(blocking=False):
            raise SplitError("已有拆层任务正在使用 ComfyUI，请等它结束后再试。")
        mutex = None
        process_locked = False
        try:
            if sys.platform == "win32":
                import ctypes
                kernel32 = ctypes.windll.kernel32
                mutex = kernel32.CreateMutexW(None, False, "Local\\PetStudio_ComfyUI_Split")
                if not mutex:
                    raise SplitError("无法建立拆层互斥锁，已阻止重复占用 ComfyUI。")
                wait_result = kernel32.WaitForSingleObject(mutex, 0)
                if wait_result not in (0, 0x80):
                    raise SplitError("另一个形象工坊进程正在拆层，请等它结束后再试。")
                process_locked = True
            return fn(*args, **kwargs)
        finally:
            if mutex:
                if process_locked:
                    ctypes.windll.kernel32.ReleaseMutex(mutex)
                ctypes.windll.kernel32.CloseHandle(mutex)
            _SPLIT_LOCK.release()
    return run


def _memory_snapshot() -> tuple[int, int, int, int]:
    """Return committed bytes, commit limit, physical available, and physical total."""
    if sys.platform != "win32":
        return 0, 0, 0, 0
    import ctypes

    class MemoryStatusEx(ctypes.Structure):
        _fields_ = [
            ("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    status = MemoryStatusEx()
    status.dwLength = ctypes.sizeof(status)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        raise SplitError("无法读取系统内存状态，已阻止拆层以保护桌面稳定。")
    return (status.ullTotalPageFile - status.ullAvailPageFile,
            status.ullTotalPageFile, status.ullAvailPhys, status.ullTotalPhys)


def _check_commit_headroom() -> None:
    """Refuse a split when the measured peak would leave too little commit."""
    if sys.platform != "win32":
        return
    committed, limit, physical_available, physical_total = _memory_snapshot()
    # A previous single run reached 43.28 GB system commit from an 18.48 GB
    # starting point, a 24.80 GB system-wide increase. The 28.53 GB process
    # private commit is not additional to the system baseline. Keep an 8 GB
    # system reserve and enforce it again while the job is running.
    # The rerun is deliberately configured below the previous 768/16/384
    # workload (512/12/192). The in-flight guard below remains authoritative
    # and cancels before system commit headroom falls below 8 GiB.
    estimated_peak = 17 * 1024**3
    reserve = 8 * 1024**3
    if committed + estimated_peak > limit - reserve or physical_available < 6 * 1024**3:
        current_gib = committed / 1024**3
        limit_gib = limit / 1024**3
        available_gib = physical_available / 1024**3
        raise SplitError(
            f"当前提交内存 {current_gib:.1f}/{limit_gib:.1f} GB、可用物理内存 {available_gib:.1f} GB，"
            "达不到拆层安全余量。请先暂停其他模型任务再重试。")


def _record_memory(out_dir: Path, phase: str) -> tuple[int, int, int, int]:
    sample = _memory_snapshot()
    if sys.platform == "win32":
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
            processes = []
            try:
                import psutil
                for proc in psutil.process_iter(["pid", "name", "memory_info", "cmdline"]):
                    try:
                        info = proc.info.get("memory_info")
                        if info:
                            processes.append({"pid": proc.info.get("pid"),
                                              "name": proc.info.get("name"),
                                              "private": int(getattr(info, "private", 0)),
                                              "rss": int(info.rss),
                                              "command": " ".join(proc.info.get("cmdline") or [])[:240]})
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        continue
                processes.sort(key=lambda row: row["private"], reverse=True)
            except ImportError:
                pass
            with (out_dir / "memory.jsonl").open("a", encoding="utf-8") as log:
                log.write(json.dumps({"time": time.time(), "phase": phase,
                                      "commit": sample[0], "limit": sample[1],
                                      "physical_available": sample[2], "physical_total": sample[3],
                                      "processes": processes[:12]}, ensure_ascii=False) + "\n")
        except OSError:
            pass
    return sample


def _cancel_prompt(host: str, prompt_id: str) -> None:
    """Remove this prompt from the queue, then interrupt it if it is active."""
    try:
        queue = _api(host, "/queue", timeout=5)
        def ids(rows: Any) -> set[str]:
            return {str(row[1]) for row in rows or [] if isinstance(row, (list, tuple)) and len(row) > 1}
        pending = ids(queue.get("queue_pending"))
        running = ids(queue.get("queue_running"))
        if prompt_id in pending:
            _api(host, "/queue", {"delete": [prompt_id]}, timeout=5)
        if prompt_id in running:
            _api(host, "/interrupt", {"prompt_id": prompt_id}, timeout=5)
    except Exception:
        # A failed interrupt must not be reported as a successful cancellation.
        raise SplitError("无法确认 ComfyUI 已停止当前拆层任务，请检查引擎状态后再关闭窗口。")


def _remove_layer_matte(blob: bytes) -> bytes:
    """Remove a large edge connected matte left by some See-through exports.

    A few model and node versions export a layer with an opaque gray or brown
    rectangle behind the actual part.  Removing every dark pixel would destroy
    black hair and clothes, so this only removes a dominant, low variation color
    connected to the crop boundary.  Small edge pixels are cleared too, which
    avoids a one pixel halo when the layer is composited later.
    """
    try:
        with Image.open(__import__('io').BytesIO(blob)) as source:
            im = source.convert('RGBA')
    except Exception:
        return blob
    ar = np.asarray(im).copy()
    if ar.ndim != 3 or ar.shape[2] != 4 or ar.shape[0] < 8 or ar.shape[1] < 8:
        return blob
    alpha = ar[:, :, 3]
    opaque = alpha > 20
    if opaque.mean() < .96 or (alpha > 240).mean() < .94:
        return blob
    rgb = ar[:, :, :3].astype(np.int32)
    edge = np.concatenate((rgb[0], rgb[-1], rgb[:, 0], rgb[:, -1]), axis=0)
    # Quantizing keeps JPEG-like noise from splitting an otherwise uniform matte.
    quant = np.clip((edge + 8) // 16, 0, 15)
    keys, counts = np.unique(quant[:, 0] * 256 + quant[:, 1] * 16 + quant[:, 2], return_counts=True)
    if not len(keys):
        return blob
    key = int(keys[int(np.argmax(counts))])
    matte = np.array([(key // 256) * 16 + 8, ((key // 16) % 16) * 16 + 8, (key % 16) * 16 + 8], dtype=np.int32)
    edge_share = float(counts.max()) / max(1, len(edge))
    # Only treat a near-uniform neutral rectangular surround as a matte.
    if edge_share < .70 or matte.max()-matte.min()>52 or matte.mean()<68:
        return blob
    distance = np.sqrt(((rgb - matte) ** 2).sum(axis=2))
    # Gray and earth colored mattes have less chroma than a saturated character.
    chroma = rgb.max(axis=2) - rgb.min(axis=2)
    candidate = opaque & (distance <= 34) & (chroma <= 105)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(candidate.astype('uint8'), 8)
    border = np.unique(np.r_[labels[0], labels[-1], labels[:, 0], labels[:, -1]])
    border = set(int(x) for x in border if x)
    remove = np.zeros(candidate.shape, dtype=bool)
    total = candidate.size
    for idx in border:
        x, y, w, h, area = map(int, stats[idx])
        # A matte is a substantial rectangle, and should be visibly dominant on
        # the boundary. This protects black outlines that only touch one edge.
        if area < max(64, total * .045) or (w < ar.shape[1] * .22 and h < ar.shape[0] * .22):
            continue
        if edge_share < .16 and area < total * .12:
            continue
        remove |= labels == idx
    if not remove.any():
        return blob
    # Clear a narrow similar-color fringe adjacent to the removed component.
    fringe = cv2.dilate(remove.astype('uint8'), np.ones((3, 3), np.uint8), iterations=1).astype(bool)
    remove |= fringe & (distance <= 48) & (chroma <= 120)
    if (opaque & ~remove).sum() < max(10, total*.01):
        return blob
    ar[:, :, 3][remove] = 0
    out = __import__('io').BytesIO()
    Image.fromarray(ar, 'RGBA').save(out, 'PNG')
    return out.getvalue()


def _api(host: str, path: str, payload: dict | None = None, timeout: int = 60) -> dict:
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        f"{host}{path}", data=data,
        headers={"Content-Type": "application/json"} if data else {})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read() or b"{}")


def alive(host: str) -> bool:
    try:
        with urllib.request.urlopen(f"{host}/system_stats", timeout=5) as r:
            return r.status == 200
    except Exception:
        return False


def _upload(host: str, name: str, blob: bytes) -> str:
    boundary = uuid.uuid4().hex
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"image\"; "
            f"filename=\"{name}\"\r\nContent-Type: image/png\r\n\r\n").encode() + blob + b"\r\n"
    body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"overwrite\"\r\n\r\n"
             f"true\r\n--{boundary}--\r\n").encode()
    req = urllib.request.Request(f"{host}/upload/image", data=body,
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(req, timeout=180) as r:
        return json.loads(r.read())["name"]


def _graph(image_name: str, prefix: str, resolution: int, steps: int,
           quant: str, use_lama: bool, depth: int = 384) -> dict:
    return {
        "1": {"class_type": "SeeThrough_LoadLayerDiffModel",
              "inputs": {"model": "layerdifforg/seethroughv0.0.2_layerdiff3d", "quant_mode": quant,
                         "cache_tag_embeds": True, "group_offload": False, "auto_download": True}},
        "2": {"class_type": "SeeThrough_LoadDepthModel",
              "inputs": {"model": "layerdifforg/seethroughv0.0.1_marigold", "quant_mode": quant,
                         "cache_tag_embeds": True, "group_offload": False, "auto_download": True}},
        "3": {"class_type": "LoadImage", "inputs": {"image": image_name}},
        "4": {"class_type": "SeeThrough_GenerateLayers",
              "inputs": {"image": ["3", 0], "layerdiff_model": ["1", 0], "seed": 42,
                         "resolution": int(resolution), "num_inference_steps": int(steps)}},
        "5": {"class_type": "SeeThrough_GenerateDepth",
              "inputs": {"layers": ["4", 0], "depth_model": ["2", 0], "seed": 42,
                         "resolution_depth": depth}},
        "6": {"class_type": "SeeThrough_PostProcess",
              "inputs": {"layers_depth": ["5", 0], "tblr_split": True, "use_lama": bool(use_lama)}},
        "7": {"class_type": "SeeThrough_SavePSD",
              "inputs": {"parts": ["6", 0], "filename_prefix": prefix}},
    }


# tools/pet-studio/core/split.py -> tools/ -> 工作区根
TOOLS_DIR = Path(__file__).resolve().parent.parent.parent       # ...\tools
WORKSPACE = TOOLS_DIR.parent                                     # ...\default-workspace
DEFAULT_OUTPUT_DIR = TOOLS_DIR / "comfyui" / "ComfyUI-master" / "output"
# 这几条只是出问题时给人看的候选路径
CANDIDATE_DIRS = [
    DEFAULT_OUTPUT_DIR,
    WORKSPACE / "comfyui" / "ComfyUI-master" / "output",
    WORKSPACE / "tools" / "ComfyUI" / "output",
]


def _find_layers(prefix: str, output_dir: Path | None) -> tuple[dict[str, bytes], Path | None]:
    """Look for this run's PNGs. The exact folder is not always obvious, so try the configured
    one first, then a few known layouts, then fall back to matching by prefix anywhere in tools/."""
    tried: list[Path] = []
    dirs = ([Path(output_dir)] if output_dir else []) + CANDIDATE_DIRS

    for d in dirs:
        if not d or not d.is_dir():
            continue
        tried.append(d)
        hits = {p.name: p.read_bytes() for p in d.glob(f"{prefix}*.png")
                if "_depth" not in p.name}
        if hits:
            return hits, d
        # ComfyUI 会在前缀后面再拼一层 时间戳_uid，所以退一步按前缀模糊找
        loose = {}
        for p in d.glob("*_layers.json"):
            if p.name.startswith(prefix) or prefix in p.name:
                stem = p.name[:-len("_layers.json")]
                for q in d.glob(f"{stem}*.png"):
                    if "_depth" not in q.name:
                        loose[q.name] = q.read_bytes()
        if loose:
            return loose, d

    msg = ["拆层跑完了但没拿到图层。找过这些目录："]
    for d in dict.fromkeys(tried):
        msg.append(f"  · {d}")
    msg.append("")
    msg.append("如果是你自己另装的 ComfyUI，把它的 output 目录填到「拆层引擎」设置里。")
    msg.append(f"这次用的文件名前缀是 {prefix}_，可以在 output 目录里搜一下。")
    raise SplitError("\n".join(msg))


def _collect(host: str, hist: dict, prefix: str, out_dir: Path,
             progress: Progress, output_dir: Path | None = None) -> tuple[list[dict], dict]:
    """SavePSD writes PNGs to disk and returns no IMAGE outputs, so the folder is the source
    of truth. /view only covers a ComfyUI that lives on another machine."""
    files, found_in = _find_layers(prefix, output_dir)
    progress(0.93, f"从 {found_in} 取回 {len(files)} 个图层")

    meta: dict[str, Any] = {}
    if found_in:
        mj = next((p for p in found_in.glob(f"{prefix}*_layers.json")), None)
        if mj is None:
            cands = [p for p in found_in.glob("*_layers.json") if prefix in p.name]
            mj = cands[0] if cands else None
        if mj:
            try:
                meta = json.loads(mj.read_text(encoding="utf-8"))
            except Exception:
                meta = {}
    if not meta or not meta.get('layers') or not all(meta.get(x) for x in ('width','height')):
        raise SplitError("缺少图层坐标，保留了上次成功结果，请检查引擎输出目录")
    layers_dir = out_dir / "layers"
    layers_dir.mkdir(parents=True, exist_ok=True)
    saved = []
    for L in meta["layers"]:
        nm = L["name"]
        if not re.fullmatch(r"[a-zA-Z0-9_ -]+", nm):
            raise SplitError("图层名称不支持")
        blob = files.get(L.get("filename")) or next((v for k,v in files.items() if k.endswith("_"+nm+".png")),None)
        if not blob or L["right"] <= L["left"] or L["bottom"] <= L["top"]:
            raise SplitError("图层或坐标缺失 " + nm)
        # Some See-through builds return an opaque gray/brown crop matte.
        # Clean it before the layer is cached so old bad pixels do not return
        # on every preview.
        blob = _remove_layer_matte(blob)
        (layers_dir / f"{nm}.png").write_bytes(blob)
        saved.append({
            "name": nm,
            "file": f"layers/{nm}.png",
            "left": L.get("left"), "top": L.get("top"),
            "right": L.get("right"), "bottom": L.get("bottom"),
            "depth": L.get("depth_median"),
            "w": (L.get("right") or 0) - (L.get("left") or 0),
            "h": (L.get("bottom") or 0) - (L.get("top") or 0),
        })

    meta_out = {"canvas": [meta.get("width"), meta.get("height")], "layers": saved}
    (out_dir / "layers.json").write_text(json.dumps(meta_out, ensure_ascii=False, indent=1),
                                         encoding="utf-8")
    return saved, meta_out


@_serialized_split
def split_master(host: str, master: Path, out_dir: Path, *,
                 resolution: int = 896, steps: int = 20, quant: str = "nf4",
                 use_lama: bool = False, progress: Progress | None = None,
                 cancelled: Callable[[], bool] | None = None,
                 depth: int = 384, timeout_sec: int = 3600, idle_timeout_sec: int = 1800,
                 output_dir: Path | None = None) -> dict:
    """Run one full See-through pass. Writes layers + layers.json under out_dir."""
    progress = progress or (lambda p, m: None)
    host = (host or "").rstrip("/")
    if not alive(host):
        raise SplitError(
            f"拆层引擎没在跑（{host}）。先启动 ComfyUI，或在设置里改成实际地址。"
            "请点顶部的「启动引擎」。")

    _record_memory(out_dir, "before-preflight")
    _check_commit_headroom()
    _record_memory(out_dir, "preflight-passed")

    queue = _api(host, "/queue", timeout=10)
    if queue.get("queue_running") or queue.get("queue_pending"):
        raise SplitError("ComfyUI 队列里已有任务，为避免叠加占用内存，本次拆层没有提交。")
    if cancelled and cancelled():
        raise SplitCancelled("拆层已取消，尚未提交到 ComfyUI。")

    run = uuid.uuid4().hex
    progress(0.05, "上传母版")
    name = _upload(host, f"petstudio_{run}.png", fidelity.model_png(master))
    prefix = f"petstudio_{run}"
    progress(0.10, f"排队（{resolution}px / {steps} 步）")
    graph = _graph(name, prefix, resolution, steps, quant, use_lama, depth)
    import asyncio
    import sys
    # 使用本机 ComfyUI 自带的 aiohttp。无事件通道时仍可通过 history 收取结果。
    libs = str(TOOLS_DIR / "comfyui" / "libs")
    if libs not in sys.path:
        sys.path.append(libs)

    async def wait():
        ws = session = None
        try:
            try:
                import aiohttp
                session = aiohttp.ClientSession()
                ws = await asyncio.wait_for(session.ws_connect(host.replace("http","ws",1)+"/ws?clientId="+run),3)
            except Exception:
                pass
            pid = _api(host, "/prompt", {"prompt": graph, "client_id": run})["prompt_id"]
            start = last = last_progress = time.monotonic()
            last_memory = start
            last_node = '等待 ComfyUI 开始处理'
            names = {"1":"加载拆层模型","2":"加载深度模型","3":"读取母版","4":"生成身体及头部图层","5":"计算深度","6":"分离左右部件","7":"导出 PNG"}
            while time.monotonic()-start < timeout_sec:
                if cancelled and cancelled():
                    _cancel_prompt(host, pid)
                    raise SplitCancelled("拆层已取消，当前 ComfyUI 任务已停止。")
                now = time.monotonic()
                if now-last_memory >= 1 and sys.platform == "win32":
                    last_memory = now
                    sample = _record_memory(out_dir, "running")
                    commit, limit, physical_available, _ = sample
                    if limit-commit < 8*1024**3 or physical_available < 6*1024**3:
                        _cancel_prompt(host, pid)
                        raise SplitError("内存安全余量低于保护线，已请求 ComfyUI 停止拆层。已有输出和工程状态已保留。")
                if ws and not ws.closed:
                    try:
                        message = await ws.receive(timeout=1.5)
                        if message.type == aiohttp.WSMsgType.TEXT:
                            event = message.json()
                            data = event.get("data",{})
                            if data.get("prompt_id") == pid:
                                node = str(data.get("node"))
                                if event["type"] in ("executing","progress") and node in names:
                                    detail = f" · {data['value']}/{data['max']}" if data.get("max") else ""
                                    last_progress=time.monotonic();last_node=names[node]
                                    progress({"1":.12,"2":.54,"3":.12,"4":.25,"5":.65,"6":.84,"7":.9}[node],last_node+detail)
                                if event["type"] in ("execution_error","execution_success","execution_interrupted"):
                                    last = 0
                    except asyncio.TimeoutError:
                        pass
                    except Exception:
                        ws = None
                else:
                    await asyncio.sleep(2)
                if time.monotonic()-last < 2:
                    continue
                last = time.monotonic()
                if last-last_progress >= idle_timeout_sec:
                    minutes=idle_timeout_sec//60
                    raise SplitError(f"拆层引擎连续 {minutes} 分钟没有报告进度，已停止等待。最后阶段：{last_node}。旧图层和缓存仍已保留，请先关闭补画并选平衡档再试。")
                try:
                    result = _api(host, f"/history/{pid}", timeout=15).get(pid)
                except Exception:
                    if not alive(host):
                        raise SplitError("拆层引擎已离线，上一版已保留")
                    continue
                if result:
                    status = result.get("status",{})
                    if status.get("status_str") == "error":
                        msg = next((m[1].get("exception_message","") for m in status.get("messages",[]) if m[0]=="execution_error"),"任务被中断")
                        raise SplitError("拆层失败 " + msg[:300])
                    return result
            raise SplitError(f"拆层超过 {timeout_sec//60} 分钟上限，已停止等待。最后阶段：{last_node}。旧图层和缓存仍已保留，请选平衡档或关闭补画后再试。")
        finally:
            if session:
                await session.close()
    hist = asyncio.run(wait())
    layers, meta = _collect(host, hist, prefix, out_dir, progress, output_dir)
    progress(1.0, f"完成，{len(layers)} 层")
    return meta
