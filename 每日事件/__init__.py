import json
import os
import time
import random
import threading
import datetime

from tooldelta import Plugin, plugin_entry, fmts, cfg

from . import events

EVENT_NAMES = ["血月", "矿脉日", "藏宝日", "围城", "补给日"]
CMD_MAP = {"血月": "血月", "矿脉": "矿脉日", "藏宝": "藏宝日",
           "围城": "围城", "补给": "补给日"}


class RandomEvents(Plugin):
    name = "随机事件"
    author = "SBiBai"
    version = (0, 0, 1)

    default_cfg = {
        "抽签时间": "05:00",
        "配置热重载": True,
        "热重载间隔(秒)": 5,
        "调试模式": False,
        "事件": events.DEFAULT_CONFIG,
    }

    def __init__(self, frame):
        super().__init__(frame)
        self.cfg, _ = cfg.get_plugin_config_and_version(
            self.name, {}, self.default_cfg, self.version)
        self._fill(self.cfg, self.default_cfg)
        self.lock = threading.RLock()
        self._stop = threading.Event()
        self.running = False
        self.is_test = False
        self._test_data = None
        self.crossed_day = False
        self.pending_clean = []
        self._warned = set()
        self._init_data_file()
        self._load_data()
        events.init(send_cmd=self._send_cmd, say_all=self._say_all, tell=self._tell,
                    log=self._log, save=self._save_data, get_online=self._get_online,
                    get_pos=self._get_pos, bot_depart=self._bot_depart, bot_home=self._bot_home)
        self.ListenActive(self.on_active)
        self.ListenPlayerJoin(self.on_player_join)
        self.ListenFrameExit(self.on_frame_exit)

    def on_active(self):
        try:
            self.frame.add_console_cmd_trigger(
                ["事件"], "<血月|矿脉|藏宝|围城 [高阶]|补给|停止|状态|help>",
                "随机事件: 终端测试命令", self._console_cb)
        except Exception as e:
            fmts.print_war(f"[随机事件] 控制台指令注册失败: {e}")
        for c in self.pending_clean:
            self._send_cmd(f"execute in {events.dim_name(c[0])} run setblock {c[1]} {c[2]} {c[3]} air")
        self.pending_clean = []
        if self.crossed_day:
            events.on_new_day()
            self.crossed_day = False
        self._bot_home()
        ev = self.data.get("当日事件")
        if ev and self.data.get("已开始") and not self.data.get("已结束"):
            snapshot = json.loads(json.dumps(self.cfg["事件"].get(ev, {})))
            if events.start(ev, self.data.get("档位"), snapshot, self.data):
                self.running = True
                self._log(f"恢复未完成事件: {ev}")
            else:
                self.data["已结束"] = True
                self._save_data()
                self._log(f"事件 {ev} 恢复失败, 今日不再触发")
        threading.Thread(target=self._loop, name="RandomEventsLoop", daemon=True).start()
        fmts.print_suc("随机事件已加载, 终端输入 事件 help 查看测试命令")

    def on_player_join(self, player):
        if self.running:
            with self.lock:
                try:
                    events.on_player_join([player.name])
                except Exception as e:
                    fmts.print_war(f"[随机事件] 处理进服异常: {e}")

    def on_frame_exit(self, _evt):
        self._stop.set()
        self._save_data()

    def _loop(self):
        last_reload = 0.0
        while not self._stop.is_set():
            try:
                with self.lock:
                    self._tick()
                if self.cfg.get("配置热重载") and \
                        time.time() - last_reload >= self.cfg.get("热重载间隔(秒)", 5):
                    last_reload = time.time()
                    self._hot_reload()
            except Exception as e:
                fmts.print_err(f"[随机事件] 主循环异常: {e}")
            self._stop.wait(1.0)

    def _tick(self):
        """每秒推进: 换日、抽签、触发、事件收尾"""
        if self.data.get("日期") != str(datetime.date.today()):
            self._new_day()
        self._lottery()
        self._trigger()
        if self.running and events.tick(self._test_data if self.is_test else self.data):
            self._bot_home()
            if not self.is_test:
                self.data["已结束"] = True
            self.running = False
            self.is_test = False
            self._test_data = None
            self._save_data()
            self._log(f"事件 {self.data.get('当日事件')} 已结束")

    def _lottery(self):
        """05:00抽签"""
        if self.running or self.data.get("已抽签"):
            return
        mins = self._minutes(self.cfg["抽签时间"])
        if mins is None or self._now_minutes() < mins:
            return
        self.data["已抽签"] = True
        pool = [n for n in EVENT_NAMES if self.cfg["事件"].get(n, {}).get("开关")]
        if not pool:
            self._log("五事件全关, 今日平静")
            self._save_data()
            return
        pick = random.choice(pool)
        tier = None
        if pick == "围城":
            tier = "高阶" if random.random() < self.cfg["事件"]["围城"].get("高阶概率", 0.5) else "低阶"
        self.data["当日事件"] = pick
        self.data["档位"] = tier
        self._save_data()
        self._log(f"今日抽中: {pick}" + (f"({tier})" if tier else ""))

    def _trigger(self):
        """到点触发当日事件"""
        name = self.data.get("当日事件")
        if not name or self.data.get("已开始") or self.running:
            return
        mins = self._minutes(self.cfg["事件"].get(name, {}).get("触发时间"))
        if mins is not None and self._now_minutes() >= mins:
            self._start_event(name, self.data.get("档位"), "定时触发")

    def _start_event(self, name, tier, source, is_test=False):
        """启动事件, 测试事件使用独立临时数据"""
        if self.running:
            return False
        snapshot = json.loads(json.dumps(self.cfg["事件"].get(name, {})))
        if is_test:
            data = self._blank_data()
            data["已领名单"] = {}
            data["参战名单"] = list(self._get_online())
        else:
            data = self.data
        if not events.start(name, tier, snapshot, data):
            return False
        self.running = True
        self.is_test = is_test
        self._test_data = data if is_test else None
        if not is_test:
            self.data["当日事件"] = name
            self.data["档位"] = tier
            self.data["已开始"] = True
            self.data["已结束"] = False
        self._save_data()
        self._log(f"事件启动: {name}({source})")
        return True

    def _stop_event(self):
        """手动停止当前事件"""
        if not self.running:
            self._log("当前没有进行中的事件")
            return
        name = events.current_name()
        events.stop()
        self._bot_home()
        if not self.is_test:
            self.data["已结束"] = True
        self.running = False
        self.is_test = False
        self._test_data = None
        self._save_data()
        self._log(f"事件 {name} 已停止")

    def _new_day(self):
        """换日: 强停、归位、清状态、重置"""
        if self.running:
            events.stop()
            self.running = False
            self.is_test = False
            self._test_data = None
        self._bot_home()
        events.on_new_day()
        self.data = self._blank_data()
        self._save_data()
        self._log("新的一天, 当日数据已重置")

    def _hot_reload(self):
        """配置热重载"""
        try:
            new_cfg, _ = cfg.get_plugin_config_and_version(
                self.name, {}, self.default_cfg, self.version)
            self._fill(new_cfg, self.default_cfg)
        except Exception as e:
            fmts.print_war(f"[随机事件] 热重载失败: {e} (保留旧配置)")
            return
        if json.dumps(new_cfg, sort_keys=True, ensure_ascii=False) != \
                json.dumps(self.cfg, sort_keys=True, ensure_ascii=False):
            self._log("配置已热重载:")
            self._print_diff(self.cfg, new_cfg, "")
            self.cfg = new_cfg

    def _print_diff(self, old, new, path):
        """打印配置变化"""
        for k in new:
            o, n = old.get(k), new.get(k)
            if isinstance(n, dict) and isinstance(o, dict):
                self._print_diff(o, n, path + k + ".")
            elif o != n:
                self._log(f"{path}{k}: {o} → {n}")

    @staticmethod
    def _fill(dst, tpl):
        """递归补缺键"""
        for k, v in tpl.items():
            if k not in dst:
                dst[k] = json.loads(json.dumps(v))
            elif isinstance(v, dict) and isinstance(dst[k], dict):
                RandomEvents._fill(dst[k], v)

    def _init_data_file(self):
        """存档路径"""
        try:
            os.makedirs(str(self.data_path), exist_ok=True)
            self.data_file = os.path.join(str(self.data_path), "随机事件数据.json")
        except AttributeError:
            self.data_file = "随机事件_数据.json"

    @staticmethod
    def _blank_data():
        """空白当日数据"""
        return {"日期": str(datetime.date.today()), "当日事件": None, "档位": None,
                "已抽签": False, "已开始": False, "已结束": False,
                "已领名单": {}, "参战名单": [], "进度": {}, "机器人原点": None}

    def _save_data(self):
        """写存档"""
        try:
            with open(self.data_file, "w", encoding="utf-8") as f:
                json.dump(self.data, f, ensure_ascii=False, indent=2)
        except Exception as e:
            fmts.print_war(f"[随机事件] 存档失败: {e}")

    def _load_data(self):
        """读存档, 跨天先记残留宝箱"""
        data = None
        if os.path.exists(self.data_file):
            try:
                with open(self.data_file, encoding="utf-8") as f:
                    data = json.load(f)
            except Exception:
                fmts.print_war("[随机事件] 存档损坏, 已重置")
        if not isinstance(data, dict) or "日期" not in data:
            data = self._blank_data()
        if data.get("日期") != str(datetime.date.today()):
            for c in (data.get("进度", {}).get("藏宝日", {}) or {}).get("宝箱", []):
                if c.get("状态") != "已领":
                    self.pending_clean.append(c["坐标"])
            old_home = data.get("机器人原点")
            data = self._blank_data()
            data["机器人原点"] = old_home
            self.crossed_day = True
        self.data = data
        self._save_data()

    def _bot_depart(self, bot_name):
        """出发前记原点(含维度)"""
        pos = self._get_pos(bot_name)
        if pos is None:
            fmts.print_war(f"[随机事件] 拿不到 {bot_name} 坐标, 不派机器人")
            return False
        self.data["机器人原点"] = {"名字": bot_name, "坐标": list(pos)}
        self._save_data()
        return True

    def _bot_home(self):
        """送机器人回原维度原坐标, 离线保留记录待重试"""
        rec = self.data.get("机器人原点")
        if not rec:
            return
        name = rec["名字"]
        if name not in self._get_online():
            self._log(f"机器人 {name} 不在线, 暂不归位")
            return
        dim, x, y, z = rec["坐标"]
        self._send_cmd(f'execute in {events.dim_name(dim)} run tp "{name}" {x:.2f} {y:.2f} {z:.2f}')
        self.data["机器人原点"] = None
        self._save_data()
        self._log(f"机器人 {name} 已归位")

    def _send_cmd(self, cmd):
        """命令出口, OP通道优先回落WS通道"""
        if self.cfg.get("调试模式"):
            self._log(f"发命令: {cmd}")
        wocmd = getattr(self.game_ctrl, "sendwocmd", None)
        if wocmd is not None:
            try:
                if wocmd(cmd) is not False:
                    return
            except Exception:
                pass
        try:
            self.game_ctrl.sendcmd(cmd)
        except Exception as e:
            fmts.print_err(f"[随机事件] 命令发送失败: {e}")

    def _say_all(self, text):
        """全服播报"""
        try:
            self.game_ctrl.say_to("@a", text)
        except Exception as e:
            fmts.print_war(f"[随机事件] 播报失败: {e}")

    def _tell(self, name, text):
        """私聊"""
        p = self._get_player(name)
        if p is not None:
            try:
                p.show(text)
                return
            except Exception:
                pass
        try:
            self._send_cmd(f'/tellraw @a[name="{name}"] '
                           + json.dumps({"rawtext": [{"text": text}]}, ensure_ascii=False))
        except Exception as e:
            fmts.print_war(f"[随机事件] 私聊失败: {e}")

    def _get_online(self):
        """在线名单"""
        try:
            return [p.name for p in self.game_ctrl.getAllPlayers()]
        except Exception:
            return []

    def _get_player(self, name):
        """按名取玩家对象"""
        for getter in ("getPlayersByName", "getplayerbyname", "getPlayerByName"):
            fn = getattr(self.game_ctrl, getter, None)
            if callable(fn):
                try:
                    res = fn(name)
                except Exception:
                    res = None
                if isinstance(res, (list, tuple)):
                    res = res[0] if res else None
                if res is not None:
                    return res
        pobj = getattr(self.game_ctrl, "playerobj", None)
        if isinstance(pobj, dict) and pobj.get(name) is not None:
            return pobj[name]
        try:
            for p in self.game_ctrl.getAllPlayers() or []:
                if getattr(p, "name", None) == name:
                    return p
        except Exception:
            pass
        return None

    def _get_pos(self, name):
        """玩家坐标(维度,x,y,z)"""
        p = self._get_player(name)
        if p is None:
            return None
        try:
            return self._parse_pos(p.getPos())
        except Exception:
            return None

    @staticmethod
    def _parse_pos(res):
        """坐标统一四元组"""
        if res is None:
            return None
        try:
            if isinstance(res, dict):
                if res.get("x") is None or res.get("z") is None:
                    return None
                return (str(res.get("dim", res.get("dimension", 0))),
                        float(res["x"]), float(res.get("y", 0)), float(res["z"]))
            seq = list(res)
            if len(seq) >= 4:
                return (str(seq[0]), float(seq[1]), float(seq[2]), float(seq[3]))
            if len(seq) == 3:
                return ("0", float(seq[0]), float(seq[1]), float(seq[2]))
        except Exception:
            return None
        return None

    def _log(self, text):
        """日志"""
        fmts.print_inf(f"[随机事件] {text}")

    @staticmethod
    def _now_minutes():
        """当前分钟数"""
        t = datetime.datetime.now()
        return t.hour * 60 + t.minute

    def _minutes(self, t):
        """HH:MM转分钟数"""
        try:
            h, m = str(t).split(":")
            assert 0 <= int(h) <= 23 and 0 <= int(m) <= 59
            return int(h) * 60 + int(m)
        except Exception:
            if t not in self._warned:
                self._warned.add(t)
                fmts.print_war(f"[随机事件] 时间格式错误: {t} (应为 HH:MM)")
            return None

    def _console_cb(self, args):
        """终端命令入口"""
        args = args or ""
        try:
            text = args if isinstance(args, str) else " ".join(str(a) for a in args)
            parts = text.split()
            if parts and parts[0] == "事件":
                parts = parts[1:]
            with self.lock:
                self._dispatch(parts)
        except Exception as e:
            fmts.print_err(f"[随机事件] 指令处理异常: {e}")

    def _dispatch(self, parts):
        """分发测试命令"""
        if not parts or parts[0] in ("help", "帮助"):
            self._print_help()
            return
        if parts[0] == "状态":
            self._print_status()
            return
        if parts[0] in ("停止", "stop"):
            self._stop_event()
            return
        name = CMD_MAP.get(parts[0])
        if not name:
            fmts.print_war("[随机事件] 未知命令, 输入 事件 help 查看")
            return
        if self.running:
            fmts.print_war("[随机事件] 事件进行中, 拒绝测试")
            return
        tier = None
        if name == "围城":
            tier = "高阶" if len(parts) >= 2 and parts[1] == "高阶" else "低阶"
        self._start_event(name, tier, "测试命令", is_test=True)

    def _print_help(self):
        """帮助"""
        self._log("测试命令:")
        for line in ("事件 血月      立刻开血月(跑到天亮)",
                     "事件 矿脉      立刻生成矿脉",
                     "事件 藏宝      立刻埋3箱",
                     "事件 围城      立刻打低阶围城",
                     "事件 围城 高阶  立刻打高阶围城",
                     "事件 补给      立刻全员抽发",
                     "事件 停止      停止当前事件并收尾",
                     "事件 状态      查看当前状态"):
            self._log("  " + line)

    def _print_status(self):
        """状态"""
        home = self.data.get("机器人原点")
        self._log(f"当日事件:{self.data.get('当日事件')} 档位:{self.data.get('档位')} "
                  f"运行中:{self.running} 测试中:{self.is_test}")
        self._log(f"已领:{len(self.data['已领名单'])}人 参战:{len(self.data['参战名单'])}人 "
                  f"机器人:{'在外面' if home else '已归位'}")
        self._log("开关:" + ", ".join(
            f"{n}={'开' if self.cfg['事件'].get(n, {}).get('开关') else '关'}"
            for n in EVENT_NAMES))


entry = plugin_entry(RandomEvents)
