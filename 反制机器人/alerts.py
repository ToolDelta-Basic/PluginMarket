# -*- coding: utf-8 -*-
"""
群消息报警 + 群消息接收

对接插件：群服互通云链版Ultra版（QQLinkerUltraAPI）
发送：api_send_group_msg（降级 send_group_msg / sendmsg）
接收：api_register_message_listener
"""

import inspect
import time
from typing import Any

from tooldelta import fmts


class GroupAlert:
    """对接群服互通插件：向报警群推送消息，并接收群聊消息回调。"""

    API_NAMES = ("QQLinkerUltraAPI", "群服互通云链版Ultra版")
    SEND_CANDIDATES = ("api_send_group_msg", "send_group_msg", "sendmsg")
    LISTEN_CANDIDATES = (
        "api_register_message_listener",
        "register_message_listener",
        "add_message_listener",
    )
    GROUP_GETTERS = ("api_get_default_group", "get_default_group")
    BLOCK_ALERT_COOLDOWN = 300.0  # 黑名单拦截报警冷却秒数

    def __init__(self, plugin, cfg):
        """保存插件引用与配置，初始化内部状态。"""
        self.plugin = plugin
        self.cfg = cfg
        self.api: Any = None
        self.on_group_message = None  # 由 __init__.py 注入
        self._send_method = None  # (方法名, 参数顺序)
        self._default_group = None
        self._seen_sigs = set()
        self._register_ok = False
        self._no_group_warned = False
        self._block_alert_times = {}  # xuid -> 上次拦截报警时间

    # ================= API 获取 =================
    def _lookup_api(self):
        """按候选名查找群服互通插件API，找不到返回 None。"""
        for name in self.API_NAMES:
            for getter_name in ("GetPluginAPI", "get_plugin_api"):
                getter = getattr(self.plugin, getter_name, None)
                if getter is None:
                    getter = getattr(self.plugin.frame, getter_name, None)
                if not callable(getter):
                    continue
                try:
                    api = getter(name)
                except Exception:
                    api = None
                if api is not None:
                    return api
        return None

    def _get_default_group(self):
        """读取群服互通插件的默认报警群号。"""
        api = self.api
        if api is None:
            return None
        for gname in self.GROUP_GETTERS:
            fn: Any = getattr(api, gname, None)
            if not callable(fn):
                continue
            try:
                # 上一行 callable(fn) 已确保可调用；pylint 无流敏感收窄，
                # 推断集合混入 getattr 默认值 None 才误报，此处定点压制
                g = fn()  # pylint: disable=not-callable
            except Exception:
                continue
            if g:
                return str(g[0] if isinstance(g, (list, tuple)) else g)
        return None

    # ================= 消息监听注册 =================
    def setup_message_listener(self):
        """接入群服互通 API 并注册群消息监听。"""
        self.api = self._lookup_api()
        if self.api is None:
            fmts.print_err("[反机器人] 未找到群服互通插件API，QQ报警不可用")
            return
        fmts.print_inf("[反机器人] 已接入 QQLinkerUltraAPI")
        self._default_group = self._get_default_group()
        for mname in self.LISTEN_CANDIDATES:
            fn = getattr(self.api, mname, None)
            if not callable(fn):
                continue
            try:
                _, names = self._pos_params(fn)
            except Exception:
                names = []
            if self._register_with(fn, mname, names):
                return
        fmts.print_err(
            "[反机器人] 所有监听候选方法均注册失败，"
            "群聊指令不可用（报警推送仍可用）"
        )

    def _register_with(self, fn, mname, names):
        """按参数名把回调放到正确位置；参数名看不出来时按 (回调, 群号) 兜底。"""
        cb = self._on_raw_group_message
        attempts = []
        if len(names) <= 1:
            attempts.append((cb,))
        else:
            keys = ("call", "listen", "func", "cb", "handler")
            idx = next(
                (
                    i
                    for i, nm in enumerate(names)
                    if any(k in nm.lower() for k in keys)
                ),
                None,
            )
            if idx is None:
                idx = 0
            if self._default_group:
                argv = [self._default_group] * len(names)
                argv[idx] = cb
                attempts.append(tuple(argv))
            attempts.append((cb,))
        for argv in attempts:
            try:
                fn(*argv)
            except TypeError:
                continue
            except Exception as e:
                fmts.print_war(f"[反机器人] {mname} 注册失败: {e}")
                continue
            self._register_ok = True
            fmts.print_suc(
                f"[反机器人] 群消息监听已注册（方法: {mname}，{len(argv)}个参数）"
            )
            return True
        try:
            fn(callback=cb)
        except Exception as e:
            fmts.print_war(f"[反机器人] {mname} 注册失败: {e}")
            return False
        self._register_ok = True
        fmts.print_suc(
            f"[反机器人] 群消息监听已注册（方法: {mname}, 关键字callback）"
        )
        return True

    @staticmethod
    def _pos_params(fn):
        """返回 (位置参数个数, [参数名])；*args 不计入。"""
        sig = inspect.signature(fn)
        names = [
            p.name
            for p in sig.parameters.values()
            if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)
        ]
        return len(names), names

    # ================= 群消息回调 =================
    def _on_raw_group_message(self, *args):
        """群消息回调：首次见到的参数形态打印一次侦查日志，再转交处理器。"""
        key = (len(args), tuple(type(a).__name__ for a in args))
        if key not in self._seen_sigs:
            self._seen_sigs.add(key)

            def _brief(a):
                """把回调参数压成一行简短描述，便于日志排查。"""
                if isinstance(a, dict):
                    msg = a.get("message")
                    if msg is None:
                        msg = a.get("raw_message")
                    keys = ",".join(list(a.keys())[:12])
                    mtype = a.get("message_type")
                    return (
                        f"dict(keys=[{keys}], message_type={mtype}, "
                        f"message={type(msg).__name__}:{str(msg)[:60]})"
                    )
                return f"{type(a).__name__}={str(a)[:40]}"

            briefs = ", ".join(_brief(a) for a in args)
            fmts.print_inf(f"[反机器人] 群消息回调参数侦查: {briefs}")
        if self.on_group_message is None:
            return
        try:
            self.on_group_message(*args)
        except Exception as e:
            fmts.print_err(f"[反机器人] 群消息处理异常: {e}")

    # ================= 报警发送 =================
    def _pick_send(self):
        """按参数个数决定发送方式：单参数按文本，双参数按 (群号, 文本)。"""
        for mname in self.SEND_CANDIDATES:
            fn = getattr(self.api, mname, None)
            if not callable(fn):
                continue
            try:
                n, _ = self._pos_params(fn)
            except Exception:
                n = 2
            if n <= 1:
                return mname, "text"
            return mname, "gt"
        return None, None

    def _send(self, group_id, text):
        """向指定群发送文本；首次调用时探测可用的发送方法。"""
        if self.api is None:
            self.api = self._lookup_api()
        if self.api is None:
            fmts.print_err("[反机器人] 未找到群服互通插件API，消息未发送")
            return False
        if self._send_method is None:
            mname, order = self._pick_send()
            if mname is None:
                fmts.print_err(
                    "[反机器人] 所有发送候选方法均不可用，"
                    "请检查报警接收群号列表"
                )
                return False
            if order == "text":
                fmts.print_war(
                    f"[反机器人] {mname} 只接受单参数，报警将无法指定群号"
                )
            self._send_method = (mname, order)
            fmts.print_suc(
                f"[反机器人] 报警通道接通（方法: {mname}，顺序: {order}）"
            )
        mname, order = self._send_method
        fn = getattr(self.api, mname, None)
        if not callable(fn):
            self._send_method = None
            return False
        try:
            if order == "text":
                fn(text)
            else:
                fn(group_id, text)
            return True
        except Exception as e:
            fmts.print_err(f"[反机器人] 报警发送失败（{mname}/{order}）: {e}")
            return False

    def _target_groups(self):
        """取报警目标群列表：配置优先，回退默认群。"""
        groups = [str(g) for g in (self.cfg.get("报警接收群号列表") or [])]
        if not groups and self._default_group:
            groups = [self._default_group]
        if not groups and not self._no_group_warned:
            self._no_group_warned = True
            fmts.print_war(
                "[反机器人] 报警接收群号列表为空，且未取到默认群，报警不会发出"
            )
        return groups

    def broadcast(self, text):
        """向所有报警群推送一条消息，返回是否至少成功一次。"""
        ok = False
        for g in self._target_groups():
            ok = self._send(g, text) or ok
        return ok

    def reply_group(self, group_id, text):
        """供 QQ 指令模块调用：向指定群回一条消息。"""
        return self._send(str(group_id), text)

    # ================= 事件报警 =================
    def on_kick(self, name, xuid, count):
        """推送“超时请离”报警到报警群。"""
        mx = self.cfg.get("最大违规次数", "?")
        self.broadcast(
            f"⚠️ 疑似机器人已请离\n玩家: {name}\nXUID: {xuid}\n"
            f"违规: 第{count}次/{mx}（累计达上限将永久拉黑）"
        )

    def on_ban(self, name, xuid, count):
        """推送“永久拉黑”报警到报警群。"""
        self.broadcast(
            f"🚫 已写入永久黑名单\n玩家: {name}\nXUID: {xuid}\n"
            f"累计违规: {count}次\n该账号再次进服将被自动请离"
        )

    def on_blacklist_block(self, name, xuid):
        """推送“黑名单拦截”报警到报警群（同一账号冷却期内只报一次）。"""
        key = str(xuid)
        now = time.time()
        if now - self._block_alert_times.get(key, 0) < self.BLOCK_ALERT_COOLDOWN:
            return
        self._block_alert_times[key] = now
        self.broadcast(f"⛔ 黑名单玩家尝试进服，已拦截\n玩家: {name}\nXUID: {xuid}")
