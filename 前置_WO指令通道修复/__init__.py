"""Route sendwocmd(wo/) to paced sendwscmd(ws/) for NetEase rental servers."""

import json
import queue
import threading
import time
from typing import Any

from tooldelta import Plugin, fmts, plugin_entry

PLUGIN_VERSION = (0, 0, 4)
MAX_TELLRAW_BYTES = 340
COALESCE_WINDOW_SEC = 0.04
DISPATCH_INTERVAL_SEC = 0.26
STATE_ATTR = "wo_cmd_route_fix_state"


def parse_simple_tellraw(cmd: str) -> tuple[str, str] | None:
    """Parse single-segment rawtext tellraw into (prefix, text)."""
    if not cmd.lstrip("/").startswith("tellraw "):
        return None
    json_start = cmd.find("{")
    if json_start <= 0:
        return None
    try:
        payload = json.loads(cmd[json_start:])
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict):
        return None
    rawtext = payload.get("rawtext")
    if not isinstance(rawtext, list) or len(rawtext) != 1:
        return None
    item = rawtext[0]
    if isinstance(item, dict) and isinstance(item.get("text"), str):
        return cmd[:json_start], item["text"]
    return None


def build_tellraw(prefix: str, text: str) -> str:
    """Serialize prefix and message text into a compact tellraw command."""
    body = json.dumps({"rawtext": [{"text": text}]}, ensure_ascii=False)
    return prefix + body


def split_oversized_tellraw(cmd: str) -> list[str]:
    """Split multiline tellraw commands above MAX_TELLRAW_BYTES per line."""
    if len(cmd.encode("utf-8")) <= MAX_TELLRAW_BYTES:
        return [cmd]
    parsed = parse_simple_tellraw(cmd)
    if parsed is None or "\n" not in parsed[1]:
        return [cmd]
    prefix, text = parsed
    parts = [
        build_tellraw(prefix, line) for line in text.split("\n") if line != ""
    ]
    return parts or [cmd]


class WoPacedDispatcher:
    """Coalesce same-target tellraws and pace outgoing commands."""

    def __init__(self, launcher: Any, orig_wo: Any) -> None:
        """Initialize background queue, stop signal, and worker thread."""
        self.launcher = launcher
        self.orig_wo = orig_wo
        self.stop_event = threading.Event()
        self.cmd_queue: queue.Queue[str] = queue.Queue(maxsize=2048)
        self.pending: str | None = None
        self.worker = threading.Thread(
            target=self.worker_loop, name="mcsm-wo-paced-sender", daemon=True
        )
        self.worker.start()

    def enqueue(self, cmd: str) -> None:
        """Split oversized tellraws and enqueue without blocking callers."""
        for sub_cmd in split_oversized_tellraw(cmd):
            try:
                self.cmd_queue.put_nowait(sub_cmd)
            except queue.Full:
                self.dispatch_one(sub_cmd)

    def stop(self) -> None:
        """Signal the background worker thread to exit cleanly on reload."""
        self.stop_event.set()

    @staticmethod
    def try_send(sender: Any, cmd: str, use_wait_flag: bool) -> bool:
        """Invoke a launcher send method; return False when unsupported."""
        if not callable(sender):
            return False
        try:
            if use_wait_flag:
                sender(cmd, waitForResp=False)
            else:
                sender(cmd)
        except (NotImplementedError, AttributeError):
            return False
        except Exception:
            return True
        return True

    def dispatch_one(self, cmd: str) -> None:
        """Send one command via sendwscmd, falling back to sendcmd/orig_wo."""
        sendws = getattr(self.launcher, "sendwscmd", None)
        if self.try_send(sendws, cmd, use_wait_flag=True):
            return
        sendc = getattr(self.launcher, "sendcmd", None)
        if self.try_send(sendc, cmd, use_wait_flag=True):
            return
        self.try_send(self.orig_wo, cmd, use_wait_flag=False)

    def next_queued_cmd(self) -> str | None:
        """Fetch next command from pending slot or bounded queue wait."""
        if self.pending is not None:
            cmd = self.pending
            self.pending = None
            return cmd
        try:
            return self.cmd_queue.get(timeout=0.2)
        except queue.Empty:
            return None

    def coalesce_tellraw(self, first_cmd: str) -> str:
        """Merge consecutive same-target tellraws within coalesce window."""
        parsed = parse_simple_tellraw(first_cmd)
        if parsed is None:
            return first_cmd
        prefix, acc_text = parsed
        deadline = time.monotonic() + COALESCE_WINDOW_SEC
        while not self.stop_event.is_set():
            rem = deadline - time.monotonic()
            if rem <= 0:
                break
            try:
                nxt = self.cmd_queue.get(timeout=rem)
            except queue.Empty:
                break
            nxt_parsed = parse_simple_tellraw(nxt)
            if nxt_parsed is None or nxt_parsed[0] != prefix:
                self.pending = nxt
                break
            candidate = f"{acc_text}\n{nxt_parsed[1]}"
            merged = build_tellraw(prefix, candidate)
            if len(merged.encode("utf-8")) > MAX_TELLRAW_BYTES:
                self.pending = nxt
                break
            acc_text = candidate
        return build_tellraw(prefix, acc_text)

    def worker_loop(self) -> None:
        """Drain commands sequentially at DISPATCH_INTERVAL_SEC intervals."""
        while not self.stop_event.is_set():
            first_cmd = self.next_queued_cmd()
            if first_cmd is None or self.stop_event.is_set():
                continue
            self.dispatch_one(self.coalesce_tellraw(first_cmd))
            time.sleep(DISPATCH_INTERVAL_SEC)


class WoCmdRouteFix(Plugin):
    """ToolDelta plugin routing sendwocmd(wo/) via paced sendwscmd(ws/)."""

    name = "前置-WO指令通道修复"
    author = "RTHLanStar"
    version = PLUGIN_VERSION

    def __init__(self, frame: Any) -> None:
        """Register lifecycle hooks and patch launcher sendwocmd."""
        super().__init__(frame)
        self.patch_sendwocmd()
        self.ListenPreload(self.on_def)
        self.ListenActive(self.on_inject)

    def on_def(self) -> None:
        """Ensure sendwocmd stays patched during plugin preload phase."""
        self.patch_sendwocmd()

    def on_inject(self) -> None:
        """Ensure sendwocmd stays patched once plugins become active."""
        self.patch_sendwocmd()

    def patch_sendwocmd(self) -> None:
        """Install or upgrade the WoPacedDispatcher hook on frame.launcher."""
        launcher = getattr(self.frame, "launcher", None)
        if launcher is None:
            return
        state = getattr(launcher, STATE_ATTR, None)
        if isinstance(state, dict) and state.get("version") == PLUGIN_VERSION:
            return
        if isinstance(state, dict):
            prev = state.get("dispatcher")
            if prev is not None and callable(getattr(prev, "stop", None)):
                prev.stop()

        orig_wo = (
            state.get("orig_wo")
            if isinstance(state, dict)
            else getattr(launcher, "sendwocmd", None)
        )
        if not callable(orig_wo):
            return

        dispatcher = WoPacedDispatcher(launcher, orig_wo)
        launcher.sendwocmd = dispatcher.enqueue
        setattr(
            launcher,
            STATE_ATTR,
            {
                "version": PLUGIN_VERSION,
                "orig_wo": orig_wo,
                "dispatcher": dispatcher,
            },
        )
        fmts.print_suc(
            "§a[WO指令通道修复] 已启用合并发包(<=340B) + 260ms 限速队列"
            "将 sendwocmd(wo/) 路由至 sendwscmd(ws/)"
        )


entry = plugin_entry(WoCmdRouteFix)
