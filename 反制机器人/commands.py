# -*- coding: utf-8 -*-
"""
反制机器人 - 控制台指令模块

由主插件 __init__.py 调用 register_console_commands(plugin, text)，
返回 True 表示该行控制台输入已被本插件消费，False 表示与本插件无关。

text 允许两种形态：带触发词前缀（"反制机器人" / "反机器人"），
或框架已剥掉触发词的裸正文（如 "统计"）。

指令一览（控制台直接输入）：
  反机器人统计                        -> 统计概览
  反机器人名单 信任/黑名单 [搜索词]    -> 名单查询（玩家名/XUID 模糊搜索）
  反机器人移黑 <XUID>                 -> 移出黑名单（同时清零违规记录）
  反机器人移信 <XUID>                 -> 移出信任名单
"""

from tooldelta import fmts

TRIGGERS = ("反制机器人", "反机器人")  # 先长后短，避免前缀误剥
SUB_COMMANDS = ("统计", "名单", "移黑", "移信")
LIST_PAGE_SIZE = 20


def register_console_commands(plugin, text) -> bool:
    """控制台消息入口。返回 True 表示已消费，False 表示与本插件无关。"""
    if isinstance(text, (list, tuple)):
        text = " ".join(str(a) for a in text)
    text = (text or "").strip()
    stripped = False
    for trigger in TRIGGERS:
        if text.startswith(trigger):
            text = text[len(trigger):].strip()
            stripped = True
            break
    if not stripped:
        # 没有触发词前缀：只有正文确实是本插件的子指令时才接管，避免吞掉无关行
        first = text.split()[0] if text else ""
        if first not in SUB_COMMANDS:
            return False
    if not text:
        _help()
        return True
    parts = text.split()
    sub, params = parts[0], parts[1:]
    if sub == "统计":
        _stats(plugin)
    elif sub == "名单":
        _list(plugin, params)
    elif sub == "移黑":
        _remove_black(plugin, params)
    elif sub == "移信":
        _remove_trust(plugin, params)
    else:
        fmts.print_war(f"[反机器人] 未知子指令「{sub}」")
        _help()
    return True


def _help():
    """打印控制台指令帮助。"""
    fmts.print_inf(
        "〓 反机器人控制台指令 〓\n"
        "反机器人统计 - 统计概览\n"
        "反机器人名单 信任/黑名单 [搜索词] - 名单查询（模糊搜索）\n"
        "反机器人移黑 <XUID> - 移出黑名单并清除违规记录\n"
        "反机器人移信 <XUID> - 移出信任名单"
    )


def _stats(plugin):
    """打印黑名单/信任/违规统计与当前观察人数。"""
    stats = plugin.db.get_stats()
    watching = 0
    watch = getattr(plugin, "_watch", None)
    if isinstance(watch, dict):
        watching = len(watch)
    fmts.print_inf(
        "〓 反机器人统计 〓\n"
        f"黑名单人数：{stats['blacklist_count']}\n"
        f"信任玩家数：{stats['trust_count']}\n"
        f"累计违规次数：{stats['total_violations']}\n"
        f"当前观察中（警告期）：{watching} 人"
    )


def _list(plugin, params):
    """按关键词列出信任或黑名单记录。"""
    if not params or params[0] not in ("信任", "黑名单"):
        fmts.print_war("格式：反机器人名单 信任/黑名单 [搜索词]")
        return
    section = params[0]
    keyword = "".join(params[1:])
    if section == "信任":
        records = plugin.db.list_trust(keyword)
        title = f"信任名单（{len(records)}人）"
        empty = "信任名单为空"
    else:
        records = plugin.db.list_blacklist(keyword)
        title = f"黑名单（{len(records)}人）"
        empty = "黑名单为空" + (f"，无匹配「{keyword}」的记录" if keyword else "")
    if not records:
        fmts.print_war(f"[反机器人] {empty}")
        return
    fmts.print_inf(f"〓 {title} 〓")
    for index, (xuid, info) in enumerate(records[:LIST_PAGE_SIZE], start=1):
        name = info.get("name") or "未知"
        line = f"{index}. {name}（{xuid}）"
        violations = info.get("violations", 0)
        if section == "黑名单" and violations:
            line += f" 违规{violations}次"
        fmts.print_inf(line)
    if len(records) > LIST_PAGE_SIZE:
        fmts.print_inf(f"…共{len(records)}条，仅显示前{LIST_PAGE_SIZE}条")


def _remove_black(plugin, params):
    """按 XUID 移出黑名单并清除违规计数。"""
    if not params:
        fmts.print_war("格式：反机器人移黑 <XUID>")
        return
    xuid = params[0].strip()
    violations = plugin.db.get_violations(xuid)
    if not plugin.db.remove_blacklist(xuid):
        fmts.print_war(f"[反机器人] XUID {xuid} 不在黑名单中")
        return
    note = ""
    if violations:
        plugin.db.clear_violations(xuid)
        note = f"，已同时清除违规记录（{violations}次）"
    fmts.print_suc(f"[反机器人] 已移出黑名单：{xuid}{note}")


def _remove_trust(plugin, params):
    """按 XUID 移出信任名单。"""
    if not params:
        fmts.print_war("格式：反机器人移信 <XUID>")
        return
    xuid = params[0].strip()
    if not plugin.db.remove_trust(xuid):
        fmts.print_war(f"[反机器人] XUID {xuid} 不在信任名单中")
        return
    fmts.print_suc(f"[反机器人] 已移出信任：{xuid}")
