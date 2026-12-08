import json
import queue
import threading
import time
from tooldelta import Plugin, fmts, plugin_entry


MAX_TELLRAW_BYTES = 340
COALESCE_WINDOW_SEC = 0.04
DISPATCH_INTERVAL_SEC = 0.26


class WoCmdRouteFix(Plugin):
    name = "前置-WO指令通道修复"
    author = "RTHLanStar"
    version = (0, 0, 4)

    def __init__(self, frame):
        super().__init__(frame)
        self._patch_sendwocmd()
        self.ListenPreload(self.on_def)
        self.ListenActive(self.on_inject)

    def on_def(self):
        self._patch_sendwocmd()

    def on_inject(self):
        self._patch_sendwocmd()

    @staticmethod
    def _parse_simple_tellraw(cmd: str) -> tuple[str, str] | None:
        stripped = cmd.lstrip("/")
        if not stripped.startswith("tellraw "):
            return None
        json_start = cmd.find("{")
        if json_start <= 0:
            return None
        prefix = cmd[:json_start]
        try:
            payload = json.loads(cmd[json_start:])
        except Exception:
            return None
        rawtext = payload.get("rawtext") if isinstance(payload, dict) else None
        if (
            isinstance(rawtext, list)
            and len(rawtext) == 1
            and isinstance(rawtext[0], dict)
            and isinstance(rawtext[0].get("text"), str)
        ):
            return prefix, rawtext[0]["text"]
        return None

    @classmethod
    def _build_tellraw(cls, prefix: str, text: str) -> str:
        return prefix + json.dumps({"rawtext": [{"text": text}]}, ensure_ascii=False)

    @classmethod
    def _split_oversized_tellraw(cls, cmd: str) -> list[str]:
        if len(cmd.encode("utf-8")) <= MAX_TELLRAW_BYTES:
            return [cmd]
        parsed = cls._parse_simple_tellraw(cmd)
        if parsed is None or "\n" not in parsed[1]:
            return [cmd]
        prefix, text = parsed
        parts: list[str] = []
        for line in text.split("\n"):
            if line == "":
                continue
            parts.append(cls._build_tellraw(prefix, line))
        return parts or [cmd]

    def _patch_sendwocmd(self):
        launcher = getattr(self.frame, "launcher", None)
        if launcher is None:
            return
        if getattr(launcher, "_mcsm_wo_patch_ver", None) == (0, 0, 4):
            return

        prev_stop = getattr(launcher, "_mcsm_wo_stop_event", None)
        if prev_stop is not None:
            prev_stop.set()

        orig_wo = getattr(launcher, "_orig_sendwocmd", None) or getattr(
            launcher, "sendwocmd", None
        )
        if not callable(orig_wo):
            return
        launcher._orig_sendwocmd = orig_wo

        stop_event = threading.Event()
        cmd_queue: queue.Queue[str] = queue.Queue(maxsize=2048)

        def _dispatch_one(cmd: str):
            sendws = getattr(launcher, "sendwscmd", None)
            if callable(sendws):
                try:
                    sendws(cmd, waitForResp=False)
                    return
                except (NotImplementedError, AttributeError):
                    pass
                except Exception:
                    return
            sendc = getattr(launcher, "sendcmd", None)
            if callable(sendc):
                try:
                    sendc(cmd, waitForResp=False)
                    return
                except (NotImplementedError, AttributeError):
                    pass
                except Exception:
                    return
            try:
                orig_wo(cmd)
            except Exception:
                pass

        def _worker():
            pending: str | None = None
            while not stop_event.is_set():
                if pending is not None:
                    first_cmd = pending
                    pending = None
                else:
                    try:
                        first_cmd = cmd_queue.get(timeout=0.2)
                    except queue.Empty:
                        continue
                if stop_event.is_set():
                    break

                parsed = self._parse_simple_tellraw(first_cmd)
                if parsed is not None:
                    prefix, acc_text = parsed
                    deadline = time.monotonic() + COALESCE_WINDOW_SEC
                    while not stop_event.is_set():
                        rem = deadline - time.monotonic()
                        if rem <= 0:
                            break
                        try:
                            nxt = cmd_queue.get(timeout=rem)
                        except queue.Empty:
                            break
                        nxt_parsed = self._parse_simple_tellraw(nxt)
                        if nxt_parsed is None or nxt_parsed[0] != prefix:
                            pending = nxt
                            break
                        candidate_text = acc_text + "\n" + nxt_parsed[1]
                        candidate_cmd = self._build_tellraw(prefix, candidate_text)
                        if len(candidate_cmd.encode("utf-8")) > MAX_TELLRAW_BYTES:
                            pending = nxt
                            break
                        acc_text = candidate_text
                    first_cmd = self._build_tellraw(prefix, acc_text)

                _dispatch_one(first_cmd)
                time.sleep(DISPATCH_INTERVAL_SEC)

        worker = threading.Thread(
            target=_worker, name="mcsm-wo-paced-sender", daemon=True
        )
        worker.start()

        def _routed_sendwocmd(cmd: str):
            for sub_cmd in self._split_oversized_tellraw(cmd):
                try:
                    cmd_queue.put_nowait(sub_cmd)
                except queue.Full:
                    _dispatch_one(sub_cmd)

        launcher.sendwocmd = _routed_sendwocmd
        launcher._mcsm_wo_stop_event = stop_event
        launcher._mcsm_wo_patched = True
        launcher._mcsm_wo_patch_ver = (0, 0, 4)
        fmts.print_suc(
            "§a[WO指令通道修复] 已启用合并发包(<=340B) + 260ms 限速队列将 sendwocmd(wo/) 路由至 sendwscmd(ws/)"
        )


entry = plugin_entry(WoCmdRouteFix)
