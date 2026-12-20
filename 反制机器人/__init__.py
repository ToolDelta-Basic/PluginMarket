# -*- coding: utf-8 -*-
"""
反制机器人 v2.1

进服验证流程：
  未信任玩家进服 -> 10秒后私聊发4位验证码
  60秒内 ① 在聊天栏输入验证码，或 ② 移动 5 格
  任一即通过 -> 写入信任名单（按XUID，下次免验证）
  输错3次 -> 永久黑名单
  超时 -> 踢出 + 记违规，累计3次 -> 永久黑名单

XUID查询：前置_玩家XUID获取 (API名: XUID获取)，伪ID兜底
"""

import json
import os
import re
import secrets
import threading
import time

from tooldelta import Plugin, plugin_entry, fmts, cfg

from .database import BotDetectorDB
from .alerts import GroupAlert
from .qq_commands import QQCommands
from .commands import register_console_commands

_POS_RE = re.compile(
    r"to\s+(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)"
)


class BotDetector(Plugin):
    """进服真人验证插件：验证码/位移双通道验证，维护信任与黑名单。"""

    name = "反制机器人"
    author = "SBiBai"
    version = (2, 1, 0)

    default_cfg = {
        "验证码发送延迟(秒)": 10,
        "验证总时长(秒)": 60,
        "验证码位数": 4,
        "移动通过距离(格)": 5,
        "最大输错次数": 3,
        "最大违规次数": 3,
        "通过后加入信任名单": True,
        "是否启用QQ群报警": True,
        "报警接收群号列表": [],
        "群聊操作员QQ列表": [],
    }

    def __init__(self, frame):
        """初始化配置、数据文件与报警/指令模块。"""
        super().__init__(frame)
        self._watch = {}  # xuid -> 状态
        self._lock = threading.RLock()  # 可重入锁：同线程可重复进入
        self._stop = threading.Event()
        self.xuid_api = None
        # ---------- 事件监听 ----------
        self.ListenPreload(self.on_preload)
        self.ListenActive(self.on_active)
        self.ListenPlayerJoin(self.on_player_join)
        self.ListenPlayerLeave(self.on_player_leave)
        self.ListenChat(self.on_chat)
        self.ListenFrameExit(self.on_frame_exit)
        # ---------- 配置 ----------
        self.cfg, _ = cfg.get_plugin_config_and_version(
            "反制机器人", {}, self.default_cfg, (2, 0, 0)
        )
        self.code_delay = max(0, int(self.cfg["验证码发送延迟(秒)"]))
        self.total_seconds = max(15, int(self.cfg["验证总时长(秒)"]))
        self.code_digits = max(2, min(6, int(self.cfg["验证码位数"])))
        self.move_blocks = max(1, int(self.cfg["移动通过距离(格)"]))
        self.max_errors = max(1, int(self.cfg["最大输错次数"]))
        self.max_violations = max(1, int(self.cfg["最大违规次数"]))
        self.trust_on_pass = bool(self.cfg["通过后加入信任名单"])
        self.alert_enabled = bool(self.cfg["是否启用QQ群报警"])
        # ---------- 数据文件 ----------
        try:
            base = self.data_path
            os.makedirs(str(base), exist_ok=True)
            data_path = os.path.join(str(base), "反机器人数据.json")
        except AttributeError:
            data_path = "反制机器人_反机器人数据.json"
        self.db = BotDetectorDB(data_path)
        # ---------- QQ报警 + 群聊指令 ----------
        self.alerts = GroupAlert(self, self.cfg)
        self.qq_commands = QQCommands(self, self.db, self.alerts, self.cfg)
        self.alerts.on_group_message = self.qq_commands.handle_raw_message

    # ================= 生命周期 =================
    def on_preload(self):
        """获取前置插件API（此时所有插件已加载完毕）。"""
        try:
            self.xuid_api = self.GetPluginAPI("XUID获取")
            fmts.print_suc("[反制机器人] 已接入前置: XUID获取")
        except Exception as e:
            self.xuid_api = None
            fmts.print_war(
                f"[反制机器人] 未接入 XUID获取 前置（{e}），将使用伪ID兜底"
            )

    def on_active(self):
        """插件启动：注册控制台指令并启动后台线程。"""
        try:
            self.frame.add_console_cmd_trigger(
                ["反制机器人", "反机器人"],
                "<统计|名单 信任/黑名单|移黑 XUID|移信 XUID>",
                "反制机器人：查看统计、管理名单",
                self._console_cb,
            )
        except Exception as e:
            fmts.print_war(f"[反制机器人] 控制台指令注册失败: {e}")
        threading.Thread(
            target=self._timer_loop, name="BotDetectorTimer", daemon=True
        ).start()
        threading.Thread(
            target=self._move_loop, name="BotDetectorMove", daemon=True
        ).start()
        threading.Thread(
            target=self.alerts.setup_message_listener, daemon=True
        ).start()
        fmts.print_suc(
            f"反制机器人已加载（进服{self.code_delay}秒后发码，"
            f"{self.total_seconds}秒内输码或移动{self.move_blocks}格即通过）"
        )

    def on_frame_exit(self, _evt):
        """框架退出时停止后台线程。"""
        self._stop.set()

    # ================= XUID 解析 =================
    def _resolve_xuid(self, name, player_xuid=""):
        """解析玩家 XUID：登录态优先，其次前置 API，最后伪ID兜底。"""
        xuid = str(player_xuid or "").strip()
        if xuid and xuid not in ("0", "None"):
            return xuid
        api = self.xuid_api
        if api is not None:
            try:
                x = api.get_xuid_by_name(name, allow_offline=True)
                if x:
                    return str(x)
            except Exception as e:
                fmts.print_war(f"[反制机器人] XUID 查询失败: {e}")
        return "name:" + name  # 伪ID兜底

    # ================= 进服 / 退服 =================
    def on_player_join(self, player):
        """玩家进服：黑名单拦截，信任放行，否则进入验证流程。"""
        name = player.name
        xuid = self._resolve_xuid(name, getattr(player, "xuid", ""))
        fmts.print_inf(f"[反制机器人][侦查] 进服: {name}, XUID={xuid}")
        if self.db.is_blacklisted(xuid):
            self._kick(name, "账号在黑名单中（累计违规过多）")
            if self.alert_enabled:
                self.alerts.on_blacklist_block(name, xuid)
            return
        if self.db.is_trusted(xuid):
            self.db.update_player_name(xuid, name)
            return
        low = 10 ** (self.code_digits - 1)
        code = str(secrets.randbelow(9 * low) + low)  # 安全随机验证码
        with self._lock:
            self._watch[xuid] = {
                "name": name,
                "code": code,
                "stage": "waiting",  # waiting -> coded
                "joined": time.monotonic(),
                "code_sent": None,
                "errors": 0,
                "origin": None,  # (维度, x, z)
                "player": player,  # 进服时的玩家对象，直接复用
                "pos_src": None,  # None=getPos, "tp"=指令回包兜底
                "pos_warned": False,
                "tp_warned": False,
            }
        self.db.update_player_name(xuid, name)
        fmts.print_inf(f"[反制机器人] {name} 进入验证（{self.total_seconds}秒窗口）")

    def on_player_leave(self, player):
        """玩家退服：移出观察表（未完成验证不记违规）。"""
        name = getattr(player, "name", "")
        with self._lock:
            for xuid, info in list(self._watch.items()):
                if info.get("name") == name:
                    self._watch.pop(xuid, None)
                    break

    # ================= 聊天（验证码比对） =================
    def on_chat(self, chat):
        """验证阶段：输入正确验证码即通过；纯数字输错累计，达上限拉黑。"""
        try:
            name = chat.player.name
            msg = chat.msg
        except Exception:
            return
        todo = None
        with self._lock:
            hit = None
            for xuid, info in self._watch.items():
                if info.get("name") == name:
                    hit = (xuid, info)
                    break
            if hit is None:
                return
            xuid, info = hit
            if info.get("stage") != "coded":
                return  # 验证码还没发出，此时输入数字不算尝试
            raw = str(msg).strip()
            digits = re.sub(r"\D", "", raw)
            if not digits:
                return
            if info["code"] in digits:
                todo = ("pass", xuid, info, "验证码")
            elif raw.isdigit():
                info["errors"] += 1
                errors = info["errors"]
                if errors < self.max_errors:
                    todo = ("warn", info, self.max_errors - errors)
                else:
                    self._watch.pop(xuid, None)
                    todo = ("ban", xuid, info["name"], errors)
        if todo is None:
            return
        kind = todo[0]
        if kind == "pass":
            self._pass(todo[1], todo[2], todo[3])
        elif kind == "warn":
            info, left = todo[1], todo[2]
            self._tell(
                info["name"],
                f"§c[真人验证] 验证码错误，还可尝试 {left} 次。\n"
                f"§f你的验证码：§l{info['code']}",
            )
            fmts.print_war(
                f"[反制机器人] {info['name']} 输错验证码"
                f"（{info['errors']}/{self.max_errors}）"
            )
        else:
            _, xuid, pname, errors = todo
            self.db.add_blacklist(xuid, pname, "连续输错验证码")
            self._kick(pname, f"验证码连续输错{self.max_errors}次，已永久拉黑")
            fmts.print_err(
                f"[反制机器人] 已写入永久黑名单: {pname}（XUID {xuid}）"
            )
            if self.alert_enabled:
                self.alerts.on_ban(pname, xuid, errors)

    # ================= 线程 1：计时（发码 / 超时） =================
    def _timer_loop(self):
        """后台线程：每秒推进验证计时（发码/超时）。"""
        while not self._stop.is_set():
            try:
                self._timer_tick()
            except Exception as e:
                fmts.print_err(f"[反制机器人] 计时循环异常: {e}")
            self._stop.wait(1.0)

    def _timer_tick(self):
        """单次计时推进：到点发码或超时请离。"""
        now = time.monotonic()
        with self._lock:
            items = list(self._watch.items())
        for xuid, info in items:
            stage = info.get("stage")
            if stage == "waiting" and now - info["joined"] >= self.code_delay:
                self._send_code(xuid, info)
            elif (
                stage == "coded" and now - info["joined"] >= self.total_seconds
            ):
                with self._lock:
                    # 只处理快照里的这一条，防止误伤重进后的新记录
                    removed = self._watch.get(xuid) is info
                    if removed:
                        self._watch.pop(xuid, None)
                if removed:
                    self._fail_timeout(info["name"], xuid)

    # ================= 线程 2：移动检测 =================
    def _move_loop(self):
        """后台线程：每秒轮询观察表中玩家的位移。"""
        while not self._stop.is_set():
            try:
                self._move_tick()
            except Exception as e:
                fmts.print_err(f"[反制机器人] 移动检测循环异常: {e}")
            self._stop.wait(1.0)

    def _move_tick(self):
        """单次位移轮询：对观察表中的玩家逐个检查。"""
        with self._lock:
            items = [
                (x, i)
                for x, i in self._watch.items()
                if i.get("stage") in ("waiting", "coded")
            ]
        for xuid, info in items:
            if self._stop.is_set():
                break
            self._poll_move(xuid, info)

    def _poll_move(self, xuid, info):
        """读取玩家坐标，位移达到阈值则判定通过。"""
        name = info["name"]
        pos = self._read_pos(info, name)
        if pos is None:
            if not info.get("pos_warned"):
                info["pos_warned"] = True
                fmts.print_war(
                    f"[反制机器人][移动] 读不到坐标，位移判定跳过: {name}"
                )
            return
        info["pos_warned"] = False
        dim, x, z = pos
        with self._lock:
            if self._watch.get(xuid) is not info:
                return  # 记录已被替换或移除
        origin = info.get("origin")
        if origin is None or origin[0] != dim:
            info["origin"] = (dim, x, z)  # 换维度/首次取样 -> 重置基准
            return
        dx, dz = x - origin[1], z - origin[2]
        moved = (dx * dx + dz * dz) ** 0.5 >= self.move_blocks
        if moved:
            self._pass(xuid, info, "移动")  # 锁外调用，避免重入死锁

    # ---------- 坐标读取：getPos 优先，/tp 回包兜底 ----------
    def _read_pos(self, info, name):
        """读取玩家坐标；getPos 优先，失败切 /tp 回包兜底。"""
        if info.get("pos_src") != "tp":
            p = info.get("player")
            res = None
            try:
                try:
                    res = p.getPos(1.5)  # 支持传超时的版本
                except TypeError:
                    res = p.getPos()  # 老版本签名
                except Exception:
                    res = None
                pos = self._parse_pos(res)
                if pos is not None:
                    return pos
            except Exception as e:
                fmts.print_war(f"[反制机器人][移动] 读取坐标异常: {e}")
        # getPos 不可用：切到 /tp 回包，并清掉失效的玩家对象
        if not info.get("tp_warned"):
            info["tp_warned"] = True
            fmts.print_war(
                f"[反制机器人][移动] getPos 不可用，改用 /tp 回包取坐标: {name}"
            )
        info["pos_src"] = "tp"
        info["player"] = None
        return self._pos_by_tp(name)

    @staticmethod
    def _parse_pos(res):
        """把 getPos 的各种返回形态统一成 (维度, x, z)。"""
        if res is None:
            return None
        try:
            if isinstance(res, dict):
                x, z = res.get("x"), res.get("z")
                if x is None or z is None:
                    return None
                return (
                    str(res.get("dim", res.get("dimension", 0))),
                    float(x),
                    float(z),
                )
            seq = list(res)
            if len(seq) >= 4:
                return (str(seq[0]), float(seq[1]), float(seq[3]))
            if len(seq) == 3:
                return ("0", float(seq[0]), float(seq[2]))
        except Exception:
            return None
        return None

    def _pos_by_tp(self, name):
        """用 /tp 回包解析玩家坐标（getPos 不可用时的兜底）。"""
        cmd = f'/execute as "{name}" at @s run tp @s ~ ~ ~'
        res = None
        try:
            res = self.game_ctrl.sendcmd_with_resp(cmd, timeout=3)
        except TypeError:
            try:
                res = self.game_ctrl.sendcmd_with_resp(cmd)
            except Exception:
                res = None
        except Exception:
            res = None
        if not isinstance(res, str):
            return None
        m = _POS_RE.search(res)
        if not m:
            return None
        return ("?", float(m.group(1)), float(m.group(3)))

    # ================= 发码 / 通过 / 失败 =================
    def _send_code(self, xuid, info):
        """到点发送验证码私聊消息。"""
        with self._lock:
            if self._watch.get(xuid) is not info:
                return  # 记录已被替换或移除
            if info.get("stage") != "waiting":
                return
            info["stage"] = "coded"
            info["code_sent"] = time.monotonic()
        lines = [
            "§e§l[真人验证]",
            f"§f你的验证码：§b§l{info['code']}",
            "§f① 在聊天栏输入这串数字；",
            f"§f② 或移动 §b{self.move_blocks}§f 格。",
            f"§f任一完成即通过，进服 §c{self.total_seconds}§f 秒后截止。",
        ]
        self._tell(info["name"], "\n".join(lines))
        fmts.print_inf(f"[反制机器人] 已向 {info['name']} 发送验证码")

    def _pass(self, xuid, info, how):
        """验证通过：移出观察表，写信任名单并私聊提示。"""
        with self._lock:
            if self._watch.get(xuid) is not info:
                return  # 记录已被替换或移除
            self._watch.pop(xuid, None)
        if self.trust_on_pass:
            try:
                self.db.add_trust(xuid, info["name"])
            except Exception as e:
                fmts.print_war(f"[反制机器人] 写入信任名单失败: {e}")
        self._tell(
            info["name"],
            "§a[真人验证] 验证通过，已加入信任名单，下次进服免验证。",
        )
        fmts.print_suc(f"[反制机器人] {info['name']} 通过真人验证（{how}）")

    def _fail_timeout(self, name, xuid):
        """超时处理：记违规并请离，达上限则永久拉黑。"""
        count = self.db.add_violation(xuid, name)
        self._kick(name, f"未通过真人验证（第{count}次）")
        fmts.print_err(f"[反制机器人] 已请离: {name}（累计第{count}次）")
        if count >= self.max_violations:
            self.db.add_blacklist(xuid, name, "累计未通过真人验证达上限")
            fmts.print_err(
                f"[反制机器人] 已写入永久黑名单: {name}（XUID {xuid}）"
            )
            if self.alert_enabled:
                self.alerts.on_ban(name, xuid, count)
        else:
            if self.alert_enabled:
                self.alerts.on_kick(name, xuid, count)

    # ================= 底层工具 =================
    def _get_player(self, name):
        """按名字查玩家对象，兼容多种框架取法。"""
        gc = self.game_ctrl
        for getter in (
            "getPlayersByName", "getplayerbyname", "getPlayerByName"
        ):
            fn = getattr(gc, getter, None)
            if not callable(fn):
                continue
            try:
                res = fn(name)
            except Exception:
                res = None
            if isinstance(res, (list, tuple)):
                res = res[0] if res else None
            if res is not None:
                return res
        pobj = getattr(gc, "playerobj", None)
        if isinstance(pobj, dict):
            p = pobj.get(name)
            if p is not None:
                return p
        for fallback in ("getAllPlayers", "getOnlinePlayers"):
            fn = getattr(gc, fallback, None)
            if not callable(fn):
                continue
            try:
                for p in fn() or []:
                    if getattr(p, "name", None) == name:
                        return p
            except Exception as e:
                fmts.print_war(f"[反机器人] 玩家列表读取失败: {e}")
        return None

    def _tell(self, name, text):
        """私聊：优先 player.show，失败降级 tellraw 定向选择器。"""
        p = self._get_player(name)
        if p is not None:
            try:
                p.show(text)
                return True
            except Exception as e:
                fmts.print_war(f"[反机器人] player.show 失败，改用 tellraw: {e}")
        try:
            payload = json.dumps(
                {"rawtext": [{"text": text}]}, ensure_ascii=False
            )
            self.game_ctrl.sendcmd(f'/tellraw @a[name="{name}"] ' + payload)
            return True
        except Exception as e:
            fmts.print_war(f"[反机器人] 私聊发送失败（{name}）: {e}")
            return False

    def _kick(self, name, reason):
        """踢出玩家，失败只记日志。"""
        try:
            self.game_ctrl.sendcmd(f'/kick "{name}" {reason}')
        except Exception as e:
            fmts.print_err(f"[反机器人] 踢出 {name} 失败: {e}")

    # ================= 控制台指令 =================
    def _console_cb(self, args):
        """控制台指令回调：拼参后转交指令模块处理。"""
        try:
            text = (
                args if isinstance(args, str) else " ".join(str(a) for a in args)
            )
        except Exception:
            text = ""
        try:
            register_console_commands(self, text)
        except Exception as e:
            fmts.print_err(f"[反机器人] 控制台指令处理异常: {e}")


entry = plugin_entry(BotDetector)
