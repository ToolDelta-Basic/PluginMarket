# -*- coding: utf-8 -*-
"""前置_指令通道限速

背景：网易租赁服对单个机器人的指令数据包（CommandRequest）有速率限制。
2026-12-10 的官方生态公告确认：单个机器人每秒最多只能发送 5 条
CommandRequest，超出部分会被服务端直接忽略，指令不执行，也不会返回
CommandOutput；调用方等不到回包，就会报「获取命令 xxx 返回超时」。
即使没有超限，偶发的回包丢失也需要调用方自行重试。

本插件给 launcher 的所有指令发送方法加一个全局最小发送间隔（默认 0.35 秒，
约 2.9 条/秒），让同一时刻基本只有一条指令在等回包，从发送端规避限流丢包，
同时减少回包配对错位导致的“解析不到坐标 / 内容不完整”。

注意：
* 只加发送间隔，不改指令内容、不串行等待，不会造成插件假超时；
* 超时时间仍从“指令实际发出”时开始计算；
* 只包装 sendwscmd / sendcmd / sendaicmd；sendwocmd 由 WO 修复插件处理。
"""
import threading
import time

from tooldelta import Plugin, fmts, plugin_entry

MIN_SEND_INTERVAL = 0.35
PATCH_VERSION = (0, 0, 1)


class CmdChannelPacer(Plugin):
    name = "前置-指令通道限速"
    author = "一个高质量的神秘人"
    version = PATCH_VERSION

    def __init__(self, frame):
        super().__init__(frame)
        self._patch()

    def on_def(self):
        self._patch()

    def on_inject(self):
        self._patch()

    def _patch(self):
        launcher = getattr(self.frame, "launcher", None)
        if launcher is None:
            return
        if getattr(launcher, "_cmd_pacer_ver", None) == PATCH_VERSION:
            return
        schedule_lock = threading.Lock()
        state = {"next": 0.0}

        def pace():
            with schedule_lock:
                now = time.monotonic()
                slot = max(now, state["next"])
                state["next"] = slot + MIN_SEND_INTERVAL
            delay = slot - time.monotonic()
            if delay > 0:
                time.sleep(delay)

        def make_wrapper(original):
            def wrapper(cmd, waitForResp=False, timeout=30):
                pace()
                return original(cmd, waitForResp, timeout)

            return wrapper

        patched = []
        for method_name in ("sendwscmd", "sendcmd", "sendaicmd"):
            original = getattr(launcher, method_name, None)
            if not callable(original):
                continue
            setattr(launcher, method_name, make_wrapper(original))
            patched.append(method_name)
        launcher._cmd_pacer_ver = PATCH_VERSION
        fmts.print_suc(
            f"§a[指令通道限速] 已启用：{'/'.join(patched)} 发送间隔 ≥ {MIN_SEND_INTERVAL*1000:.0f}ms"
        )


entry = plugin_entry(CmdChannelPacer)
