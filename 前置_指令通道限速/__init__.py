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

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any

from tooldelta import Plugin, fmts, plugin_entry

MIN_SEND_INTERVAL = 0.35
PATCH_VERSION = (0, 0, 1)
PACED_METHODS = ("sendwscmd", "sendcmd", "sendaicmd")


class CommandPacer:
    """线程安全的指令发送时间槽调度器。"""

    def __init__(self, interval: float) -> None:
        """记录最小发送间隔并初始化全局时间槽。

        Args:
            interval: 两条指令之间的最小间隔（秒）。
        """
        self.interval = interval
        self._lock = threading.Lock()
        self._next_slot = 0.0

    def pace(self) -> None:
        """等待并占用当前线程可用的下一个发送时间槽。"""
        with self._lock:
            now = time.monotonic()
            slot = max(now, self._next_slot)
            self._next_slot = slot + self.interval
        delay = slot - time.monotonic()
        if delay > 0:
            time.sleep(delay)


class PacedSender:
    """把原始发送方法包装为带全局发送间隔的版本。"""

    def __init__(
        self,
        original: Callable[..., Any],
        pacer: CommandPacer,
    ) -> None:
        """保存原始发送方法与调度器。

        Args:
            original: launcher 上原始的发送方法。
            pacer: 共享的发送时间槽调度器。
        """
        self.original = original
        self.pacer = pacer

    def __call__(
        self,
        cmd: str,
        waitForResp: bool = False,
        timeout: float = 30,
    ) -> Any:
        """等待发送时间槽后转发到原始发送方法。

        Args:
            cmd: Minecraft 指令。
            waitForResp: 是否等待指令返回。
            timeout: 等待返回的超时时间（秒）。

        Returns:
            原始发送方法的返回值。
        """
        self.pacer.pace()
        return self.original(cmd, waitForResp, timeout)


class CmdChannelPacer(Plugin):
    """给 launcher 的指令发送方法加全局最小发送间隔。"""

    name = "前置-指令通道限速"
    author = "一个高质量的神秘人"
    version = PATCH_VERSION

    def __init__(self, frame: Any) -> None:
        """初始化插件并立即尝试安装发送间隔包装。

        Args:
            frame: ToolDelta 框架对象。
        """
        super().__init__(frame)
        self._patch()

    def on_def(self) -> None:
        """预加载阶段确保发送间隔包装已安装。"""
        self._patch()

    def on_inject(self) -> None:
        """激活阶段确保发送间隔包装已安装。"""
        self._patch()

    def _patch(self) -> None:
        """安装发送间隔包装；当前版本已安装时直接返回。"""
        launcher = getattr(self.frame, "launcher", None)
        if launcher is None:
            return
        if getattr(launcher, "_cmd_pacer_ver", None) == PATCH_VERSION:
            return
        pacer = CommandPacer(MIN_SEND_INTERVAL)
        patched: list[str] = []
        for method_name in PACED_METHODS:
            original = getattr(launcher, method_name, None)
            if not callable(original):
                continue
            setattr(launcher, method_name, PacedSender(original, pacer))
            patched.append(method_name)
        setattr(launcher, "_cmd_pacer_ver", PATCH_VERSION)
        interval_ms = MIN_SEND_INTERVAL * 1000
        fmts.print_suc(
            f"§a[指令通道限速] 已启用：{'/'.join(patched)} "
            f"发送间隔 ≥ {interval_ms:.0f}ms"
        )


entry = plugin_entry(CmdChannelPacer)
