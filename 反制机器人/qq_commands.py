# -*- coding: utf-8 -*-
"""
反制机器人 - QQ群聊指令模块

依赖 alerts.py 的群消息监听接入，提供：
- 反机器人 -> 交互菜单（统计/信任/黑名单）
- 反机器人统计 -> 统计概览
- 反机器人名单 ... -> 名单查询（支持玩家名/XUID 模糊搜索）
- 反机器人移黑 ... -> 移出黑名单（仅操作员）
- 反机器人移信 ... -> 移出信任（仅操作员）
"""

import re
import time

TRIGGER = "反机器人"
SUB_COMMANDS = ("统计", "名单", "移黑", "移信")
MENU_TIMEOUT = 120.0
LIST_PAGE_SIZE = 20

# QQ 不认 Minecraft 颜色码，原样发出去就是乱码，统一剥掉
_COLOR_RE = re.compile(r"§[0-9a-fk-orxA-FK-OR]")
# OneBot 的 CQ 码（@、图片、表情等），提取纯文本时要剥掉
_CQ_RE = re.compile(r"\[CQ:[^\]]*\]")


def _clean(text):
    """剥掉 Minecraft 颜色码，返回适合 QQ 显示的纯文本。"""
    return _COLOR_RE.sub("", str(text))


def _to_int(value):
    """int / 数字字符串 / None -> int（失败返回 0）。"""
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        s = value.strip()
        return int(s) if s.isdigit() else 0
    return 0


def _text_of(d):
    """取 OneBot 风格消息体里的文本：raw_message(str) > message(str|段数组) > text。"""
    msg = d.get("raw_message")
    if isinstance(msg, str) and msg:
        return _CQ_RE.sub("", msg).strip() or None
    msg = d.get("message") or d.get("msg")
    if isinstance(msg, str):
        return _CQ_RE.sub("", msg).strip() or None
    if isinstance(msg, list):
        parts = []
        for seg in msg:
            if isinstance(seg, dict) and isinstance(
                (seg.get("data") or {}).get("text"), str
            ):
                parts.append(seg["data"]["text"])
        return "".join(parts).strip() or None
    return d.get("text")


class QQCommands:
    """群聊指令处理器。由主插件创建，挂到 alerts.on_group_message。"""

    def __init__(self, plugin, db, alerts, cfg=None):
        """保存依赖并初始化操作员集合与菜单状态表。"""
        self.plugin = plugin
        self.db = db
        self.alerts = alerts
        cfg = cfg or {}
        self.operators = {
            str(q).strip() for q in cfg.get("群聊操作员QQ列表", []) if str(q).strip()
        }
        # 菜单状态机：qqid -> {"group": 群号, "expires": 截止时间}
        self._pending_menus = {}

    # ================= 消息入口（alerts 转交） =================
    def handle_raw_message(self, *args, **kwargs):
        """
        防御式解析群消息回调参数。

        支持 dict（OneBot 11 / 框架原生）、(群号, QQ, 消息)、关键字参数三种。
        """
        group_id = kwargs.get("group_id")
        qqid = kwargs.get("qqid") or kwargs.get("sender") or kwargs.get("user_id")
        content = kwargs.get("msg") or kwargs.get("message") or kwargs.get("content")
        # 1) dict 形式
        parsed = self._parse_dict_args(args, group_id, qqid, content)
        if parsed is None:
            return
        group_id, qqid, content = parsed
        # 2) 位置参数形式补齐
        group_id, qqid, content = self._fill_positional_args(
            args, group_id, qqid, content
        )
        # 3) 统一成 int / str
        group_id = _to_int(group_id)
        qqid = _to_int(qqid)
        if group_id <= 0 or content is None:
            return
        content = str(content).strip()
        if not content:
            return
        if self._consume_menu_choice(qqid, group_id, content):
            return
        if not content.startswith(TRIGGER):
            return
        self._dispatch(qqid, group_id, content[len(TRIGGER):].strip())

    @staticmethod
    def _parse_dict_args(args, group_id, qqid, content):
        """解析 dict 形式的回调参数；返回三元组，或 None 表示本条消息应忽略。"""
        for arg in args:
            if not isinstance(arg, dict):
                continue
            if arg.get("post_type") == "message_sent":
                return None  # 机器人自己发出的回显，不处理，防止自问自答
            if arg.get("message_type") not in (None, "group"):
                return None  # 私聊等非群消息不处理
            group_id = (
                group_id or arg.get("group_id") or arg.get("group") or arg.get("gid")
            )
            qqid = qqid or arg.get("user_id") or arg.get("qqid") or arg.get("qq")
            content = content or _text_of(arg)
            if isinstance(qqid, dict):
                qqid = qqid.get("user_id") or qqid.get("qqid") or qqid.get("id")
        return group_id, qqid, content

    @staticmethod
    def _fill_positional_args(args, group_id, qqid, content):
        """dict 里没取到的字段，按位置参数 (群号, QQ, 消息) 的类型补齐。"""
        ints, strs = [], []
        for arg in args:
            if isinstance(arg, bool):
                continue
            if isinstance(arg, int):
                ints.append(arg)
            elif isinstance(arg, str):
                strs.append(arg)
        if group_id is None and ints:
            group_id = ints[0]
        if qqid is None and len(ints) >= 2:
            qqid = ints[1]
        if content is None and strs:
            content = strs[-1]
        return group_id, qqid, content

    # ================= 指令分发 =================
    def _dispatch(self, qqid, group_id, rest):
        """解析触发词后的子指令并分发。"""
        if not rest:
            self._show_menu(qqid, group_id)
            return
        parts = rest.split()
        sub, params = parts[0], parts[1:]
        if sub == "统计":
            self._cmd_stats(qqid, group_id)
        elif sub == "名单":
            self._cmd_list(qqid, group_id, params)
        elif sub == "移黑":
            self._cmd_remove(qqid, group_id, params, is_black=True)
        elif sub == "移信":
            self._cmd_remove(qqid, group_id, params, is_black=False)
        else:
            self._reply(
                qqid,
                group_id,
                f"❀ 未知子指令「{sub}」\n发送 {TRIGGER} 查看可用指令",
            )

    # ================= 权限 =================
    def _is_operator(self, qqid) -> bool:
        """判断 QQ 号是否在操作员列表中。"""
        if qqid <= 0:
            return False
        return str(qqid) in self.operators

    def _deny(self, qqid, group_id):
        """回复无权限提示。"""
        self._reply(
            qqid,
            group_id,
            "❀ 该操作需要群聊操作员权限\n"
            "请让管理员把你配置到插件的「群聊操作员QQ列表」",
        )

    # ================= 菜单 =================
    def _show_menu(self, qqid, group_id):
        """发送管理菜单并记录待选择状态。"""
        self._reply(
            qqid,
            group_id,
            "〓 反机器人管理 〓\n"
            "1. 统计概览\n"
            "2. 信任名单\n"
            "3. 黑名单\n"
            "\n回复数字进入，120秒内有效\n"
            f"也可直接发送：{TRIGGER}统计 / {TRIGGER}名单 信任 / {TRIGGER}名单 黑名单",
        )
        self._pending_menus[qqid] = {
            "group": group_id,
            "expires": time.monotonic() + MENU_TIMEOUT,
        }

    def _consume_menu_choice(self, qqid, group_id, content) -> bool:
        """消费菜单数字选择；命中则执行并返回 True。"""
        pending = self._pending_menus.get(qqid)
        if pending is None:
            return False
        if time.monotonic() > pending["expires"]:
            del self._pending_menus[qqid]
            return False
        if pending.get("group") != group_id:
            return False  # 换群了不算，避免 A 群开的菜单被 B 群触发
        if content not in ("1", "2", "3"):
            del self._pending_menus[qqid]
            return False
        del self._pending_menus[qqid]
        if content == "1":
            self._cmd_stats(qqid, group_id)
        elif content == "2":
            self._cmd_list(qqid, group_id, ["信任"])
        else:
            self._cmd_list(qqid, group_id, ["黑名单"])
        return True

    # ================= 查询类 =================
    def _cmd_stats(self, qqid, group_id):
        """群指令：统计概览。"""
        stats = self.db.get_stats()
        watching = 0
        watch = getattr(self.plugin, "_watch", None)
        if isinstance(watch, dict):
            watching = len(watch)
        self._reply(
            qqid,
            group_id,
            f"〓 反机器人统计 〓\n"
            f"黑名单人数：{stats['blacklist_count']}\n"
            f"信任玩家数：{stats['trust_count']}\n"
            f"累计违规次数：{stats['total_violations']}\n"
            f"当前观察中（警告期）：{watching} 人\n"
            f"\n发送 {TRIGGER}名单 信任/黑名单 查看名单",
        )

    def _cmd_list(self, qqid, group_id, params):
        """群指令：查询信任/黑名单，支持关键词。"""
        if not params or params[0] not in ("信任", "黑名单"):
            self._reply(
                qqid,
                group_id,
                f"❀ 格式：{TRIGGER}名单 信任/黑名单 [搜索词可选]\n"
                f"搜索词支持玩家名或XUID模糊匹配\n"
                f"例：{TRIGGER}名单 黑名单 张三",
            )
            return
        section = params[0]
        keyword = "".join(params[1:])
        if section == "信任":
            records = self.db.list_trust(keyword)
            title = f"信任名单（{len(records)}人）"
            empty_text = "信任名单为空"
        else:
            records = self.db.list_blacklist(keyword)
            title = f"黑名单（{len(records)}人）"
            empty_text = "黑名单为空" + (
                f"，无匹配「{keyword}」的记录" if keyword else ""
            )
        if not records:
            self._reply(qqid, group_id, f"❀ {empty_text}")
            return
        lines = []
        for index, (xuid, info) in enumerate(records[:LIST_PAGE_SIZE], start=1):
            name = info.get("name") or "未知"
            line = f"{index}. {name}（{xuid}）"
            violations = info.get("violations", 0)
            if section == "黑名单" and violations:
                line += f" 违规{violations}次"
            lines.append(line)
        more = (
            f"\n…共{len(records)}条，仅显示前{LIST_PAGE_SIZE}条"
            if len(records) > LIST_PAGE_SIZE
            else ""
        )
        self._reply(qqid, group_id, f"〓 {title} 〓\n" + "\n".join(lines) + more)

    # ================= 操作类（仅操作员） =================
    def _cmd_remove(self, qqid, group_id, params, is_black: bool):
        """群指令：操作员移出黑名单或信任。"""
        action = "移黑" if is_black else "移信"
        if not self._is_operator(qqid):
            self._deny(qqid, group_id)
            return
        if not params:
            self._reply(
                qqid, group_id,
                f"❀ 格式：{TRIGGER}{action} XUID\nXUID可在名单查询结果中看到",
            )
            return
        xuid = params[0].strip()
        if is_black:
            violations = self.db.get_violations(xuid)
            if not self.db.remove_blacklist(xuid):
                self._reply(qqid, group_id, f"❀ XUID {xuid} 不在黑名单中")
                return
            note = ""
            if violations:
                self.db.clear_violations(xuid)
                note = f"\n已同时清除违规记录（{violations}次）"
            self._reply(
                qqid, group_id,
                f"✅ 已移出黑名单：{xuid}{note}\n该账号下次进服恢复正常验证流程",
            )
        else:
            if not self.db.remove_trust(xuid):
                self._reply(qqid, group_id, f"❀ XUID {xuid} 不在信任名单中")
                return
            self._reply(
                qqid, group_id,
                f"✅ 已移出信任：{xuid}\n该账号下次进服需重新通过真人验证",
            )

    # ================= 发送 =================
    def _reply(self, qqid, group_id, text):
        """回复群消息，自动剥掉颜色码。"""
        self.alerts.reply_group(group_id, _clean(text))
