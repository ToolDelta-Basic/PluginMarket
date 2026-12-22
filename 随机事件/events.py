import random
import time
import math
import datetime

TAG_BLOOD = "RE_BloodMoon"
TAG_SIEGE = "RE_Siege"
DIM_NAME = {"0": "overworld", "1": "nether", "2": "the_end"}
DIM_CN = {"overworld": "主世界", "nether": "下界", "the_end": "末地"}
ALL_DIMS = ("overworld", "nether", "the_end")

DEFAULT_CONFIG = {
    "血月": {
        "开关": True, "触发时间": "18:00", "结束时间": "23:50",
        "刷怪间隔(秒)": 300, "每轮数量": 2, "刷怪距离": [14, 24],
        "强化怪池": ["zombie", "skeleton", "creeper", "spider"],
        "强化效果": {"strength": 1, "speed": 1},
    },
    "矿脉日": {
        "开关": True, "触发时间": "18:00", "结束时间": "23:50",
        "矿脉规模": 24, "生成高度": 16, "埋藏距离": [40, 80], "生成中心": [0, 0],
        "矿石池": {"diamond_ore": 3, "gold_ore": 4, "redstone_ore": 5,
                   "lapis_ore": 4, "iron_ore": 8, "coal_ore": 6},
    },
    "藏宝日": {
        "开关": True, "触发时间": "18:00", "结束时间": "23:50",
        "宝箱数量": 3, "埋藏距离": [40, 80], "埋藏深度(格)": 4, "埋藏中心": [0, 64, 0],
        "解锁间隔(秒)": 900,
        "宝箱奖励": {"diamond": 3, "emerald": 2, "golden_apple": 1, "bread": 6},
    },
    "围城": {
        "开关": True, "触发时间": "18:00", "高阶概率": 0.5,
        "刷怪距离": [12, 20], "强化效果": {"strength": 1, "speed": 1},
        "低阶奖励": {"diamond": 2, "emerald": 2, "bread": 8},
        "高阶奖励": {"diamond": 5, "emerald": 3, "golden_apple": 2},
        "波次表": {
            "低阶": [
                {"数量": 4, "怪物": ["zombie"], "强化": False, "时限(分钟)": 15},
                {"数量": 5, "怪物": ["zombie", "skeleton"], "强化": False, "时限(分钟)": 15},
                {"数量": 6, "怪物": ["zombie", "skeleton", "spider"], "强化": False, "时限(分钟)": 15},
                {"数量": 8, "怪物": ["zombie", "skeleton", "spider", "creeper"], "强化": True, "时限(分钟)": 15},
            ],
            "高阶": [
                {"数量": 6, "怪物": ["husk", "stray"], "强化": True, "时限(分钟)": 15},
                {"数量": 7, "怪物": ["drowned", "stray", "pillager"], "强化": True, "时限(分钟)": 15},
                {"数量": 8, "怪物": ["pillager", "vindicator", "phantom"], "强化": True, "时限(分钟)": 15},
                {"数量": 10, "怪物": ["vindicator", "ravager", "phantom"], "强化": True, "时限(分钟)": 15},
            ],
        },
    },
    "补给日": {
        "开关": True, "触发时间": "12:00",
        "机器人名字": "SupplyBot",
        "补给包数量": [1, 3], "单件数量范围": [1, 4],
        "物品池": {
            "diamond": 2, "emerald": 2, "gold_ingot": 3, "iron_ingot": 5,
            "coal": 6, "redstone": 4, "lapis_lazuli": 4, "quartz": 4,
            "amethyst_shard": 3, "bread": 6, "cooked_beef": 5, "cooked_porkchop": 5,
            "golden_carrot": 3, "golden_apple": 2, "apple": 5, "arrow": 6,
            "torch": 8, "oak_planks": 6, "obsidian": 3, "ender_pearl": 2,
            "string": 5, "gunpowder": 4, "bone": 5, "slimeball": 4,
            "tnt": 2, "milk_bucket": 2, "saddle": 1, "name_tag": 2,
        },
    },
}

_send_cmd = _say_all = _tell = _log = _save = None
_get_online = _get_pos = _bot_depart = _bot_home = None
_state = {}


def init(send_cmd, say_all, tell, log, save, get_online, get_pos, bot_depart, bot_home):
    """接收主程序注入的工具"""
    global _send_cmd, _say_all, _tell, _log, _save, _get_online, _get_pos, _bot_depart, _bot_home
    _send_cmd, _say_all, _tell, _log, _save = send_cmd, say_all, tell, log, save
    _get_online, _get_pos = get_online, get_pos
    _bot_depart, _bot_home = bot_depart, bot_home


def dim_name(dim):
    """维度id转名称"""
    s = str(dim)
    if s in ("overworld", "nether", "the_end"):
        return s
    return DIM_NAME.get(s, "overworld")


def dim_cn(dim):
    """维度中文名"""
    return DIM_CN.get(dim_name(dim), "主世界")


def fmt_xyz(xyz):
    """坐标展示文本"""
    return f"{dim_cn(xyz[0])} {int(xyz[1])} {int(xyz[2])} {int(xyz[3])}"


def current_name():
    """当前事件名"""
    return _state.get("name")


def start(name, tier, snapshot, data):
    """事件启动入口(有进度则续跑)"""
    global _state
    _state = {"name": name, "tier": tier, "cfg": snapshot or {}, "data": data}
    data.setdefault("进度", {})
    try:
        if name == "血月":
            return _start_blood(data)
        if name == "矿脉日":
            return _start_vein(data)
        if name == "藏宝日":
            return _start_treasure(data)
        if name == "围城":
            return _start_siege(data)
        if name == "补给日":
            return _start_supply(data)
    except Exception as e:
        _log(f"事件启动异常({name}): {e}")
    return False


def tick(data):
    """每秒推进, 返回True表示结束"""
    name = _state.get("name")
    if not name:
        return True
    try:
        if name == "血月":
            return _tick_blood()
        if name == "矿脉日":
            return _now_minutes() >= _end_mins(_state["cfg"])
        if name == "藏宝日":
            return _tick_treasure()
        if name == "围城":
            return _tick_siege()
        if name == "补给日":
            return _tick_supply()
    except Exception as e:
        _log(f"事件推进异常({name}): {e}")
    return False


def _kill_tags(*tags):
    """全维度清标签怪"""
    for dim in ALL_DIMS:
        for tag in tags:
            _send_cmd(f"execute in {dim} run kill @e[tag={tag}]")


def stop():
    """强制收尾"""
    try:
        _kill_tags(TAG_SIEGE, TAG_BLOOD)
        for c in (_state.get("data") or {}).get("进度", {}).get("藏宝日", {}).get("宝箱", []):
            if c.get("状态") != "已领":
                _send_cmd(f"execute in {dim_name(c['坐标'][0])} run setblock "
                          f"{c['坐标'][1]} {c['坐标'][2]} {c['坐标'][3]} air")
    except Exception as e:
        _log(f"强制收尾异常: {e}")


def on_new_day():
    """换日清理"""
    try:
        _kill_tags(TAG_SIEGE, TAG_BLOOD)
    except Exception:
        pass
    _state.clear()


def on_player_join(names):
    """中途进服通知"""
    name_ev = _state.get("name")
    data = _state.get("data") or {}
    prog = data.get("进度", {})
    for name in names:
        try:
            if name_ev == "血月":
                _tell(name, "§c血月进行中, 怪物被强化, 夜行小心！")
            elif name_ev == "矿脉日":
                xyz = prog.get("矿脉日", {}).get("矿脉坐标")
                if xyz:
                    _tell(name, f"§6今日矿脉在: {fmt_xyz(xyz)}")
            elif name_ev == "藏宝日":
                if name in data.get("已领名单", {}):
                    _tell(name, "§e藏宝日进行中, 你已领过宝箱啦！")
                else:
                    left = [c for c in prog.get("藏宝日", {}).get("宝箱", []) if c["状态"] == "已解锁"]
                    if left:
                        _tell(name, "§e藏宝日进行中! 已解锁坐标: " +
                              " / ".join(fmt_xyz(c["坐标"]) for c in left))
            elif name_ev == "围城":
                if name not in data.setdefault("参战名单", []):
                    data["参战名单"].append(name)
                    _save()
                _tell(name, "§c围城进行中(第%d波)! 已加入防守名单, 坚持到结束有奖励！"
                      % (int(prog.get("围城", {}).get("波", 0)) + 1))
            elif name_ev == "补给日":
                sp = prog.get("补给日", {})
                if not sp.get("已完成") and name != _state["cfg"].get("机器人名字"):
                    sp.setdefault("队列", []).append(name)
                    _save()
                    _tell(name, "§a补给日进行中, 稍后给你送补给！")
        except Exception as e:
            _log(f"进服处理异常({name}): {e}")


def _now():
    """时间戳"""
    return time.time()


def _now_minutes():
    """当前分钟数"""
    t = datetime.datetime.now()
    return t.hour * 60 + t.minute


def _mins(t, default=None):
    """HH:MM转分钟数"""
    try:
        h, m = str(t).split(":")
        return int(h) * 60 + int(m)
    except Exception:
        return default


def _end_mins(cfg, default="23:50"):
    """结束分钟数"""
    end = _mins(cfg.get("结束时间"))
    start = _mins(cfg.get("触发时间"))
    if end is None or (start is not None and end <= start):
        return _mins(default)
    return end


def _dist3d(pos, xyz):
    """三维距离, 不同维度视为不可达"""
    if str(pos[0]) != str(xyz[0]):
        return 9999.0
    return math.sqrt((pos[1] - xyz[1]) ** 2 + (pos[2] - xyz[2]) ** 2 + (pos[3] - xyz[3]) ** 2)


def _pick(pool):
    """按权重随机"""
    total = float(sum(pool.values()))
    r = random.uniform(0, total)
    acc = 0.0
    for k, w in pool.items():
        acc += w
        if r <= acc:
            return k
    return k


def _rand_offset(dist_range):
    """随机水平偏移"""
    d = random.uniform(float(dist_range[0]), float(dist_range[1]))
    a = random.uniform(0, 6.28318)
    return math.cos(a) * d, math.sin(a) * d


def _give_items(name, items):
    """固定数量发放"""
    for item, cnt in (items or {}).items():
        _send_cmd(f'give "{name}" {item} {int(cnt)}')


def _give_package(name, pool, count_range, unit_range):
    """随机抽发, 返回明细"""
    if not pool:
        return ""
    summary = []
    for _ in range(random.randint(int(count_range[0]), int(count_range[1]))):
        item = _pick(pool)
        cnt = random.randint(int(unit_range[0]), int(unit_range[1]))
        _send_cmd(f'give "{name}" {item} {cnt}')
        summary.append(f"{item} x{cnt}")
    return ", ".join(summary)


def _spawn_ring(mobs, count, dist_range, pos, tag, effects):
    """环状召唤, 定位执行打标签上效果"""
    if not mobs:
        return
    dim = dim_name(pos[0])
    for i in range(int(count)):
        ang = 6.28318 * (i + random.random()) / max(1, int(count))
        d = random.uniform(float(dist_range[0]), float(dist_range[1]))
        x = pos[1] + math.cos(ang) * d
        z = pos[3] + math.sin(ang) * d
        mob = random.choice(mobs)
        _send_cmd(f"execute in {dim} run summon {mob} {x:.2f} {pos[2]:.2f} {z:.2f}")
        _send_cmd(f"execute in {dim} positioned {x:.2f} {pos[2]:.2f} {z:.2f} "
                  f"run tag @e[type={mob},r=0.5,c=1] add {tag}")
        for eff, lv in (effects or {}).items():
            _send_cmd(f"execute in {dim} positioned {x:.2f} {pos[2]:.2f} {z:.2f} "
                      f"run effect @e[tag={tag},r=1,c=1] {eff} 36000 {int(lv)} true")


def _start_blood(data):
    """血月启动"""
    prog = data["进度"].setdefault("血月", {})
    if not prog.get("上次刷怪"):
        prog["上次刷怪"] = _now()
        _say_all("§c§l血月降临！§r今晚的怪物被血色强化, 结束前小心夜行！")
    else:
        _say_all("§c§l血月仍在持续……§r小心怪物！")
    _save()
    return True


def _tick_blood():
    """血月推进"""
    cfg = _state["cfg"]
    prog = _state["data"]["进度"]["血月"]
    if _now_minutes() >= _end_mins(cfg):
        _kill_tags(TAG_BLOOD)
        _say_all("§a血月消退, 怪物恢复了原样。")
        return True
    if _now() - prog.get("上次刷怪", 0) >= int(cfg.get("刷怪间隔(秒)", 300)):
        prog["上次刷怪"] = _now()
        for name in _get_online():
            pos = _get_pos(name)
            if pos is not None:
                _spawn_ring(cfg.get("强化怪池", []), cfg.get("每轮数量", 2),
                            cfg.get("刷怪距离", [14, 24]), pos, TAG_BLOOD,
                            cfg.get("强化效果", {}))
        _save()
    return False


def _start_vein(data):
    """矿脉生成"""
    cfg = _state["cfg"]
    prog = data["进度"].setdefault("矿脉日", {})
    if not prog.get("矿脉坐标"):
        pool = cfg.get("矿石池") or {"diamond_ore": 1}
        players = _get_online()
        pos = _get_pos(random.choice(players)) if players else None
        if pos is not None:
            dim = dim_name(pos[0])
            dx, dz = _rand_offset(cfg.get("埋藏距离", [40, 80]))
            x, z = pos[1] + dx, pos[3] + dz
        else:
            dim = "overworld"
            c = cfg.get("生成中心", [0, 0])
            x, z = float(c[0]) + random.uniform(-50, 50), float(c[1]) + random.uniform(-50, 50)
        y = float(cfg.get("生成高度", 16))
        prog["矿脉坐标"] = [dim, int(round(x)), int(round(y)), int(round(z))]
        for _ in range(int(cfg.get("矿脉规模", 24))):
            _send_cmd(f"execute in {dim} run setblock {round(x)} {round(y)} {round(z)} {_pick(pool)}")
            x += random.choice((-1, 0, 1))
            y = min(316, max(-60, y + random.choice((-1, 0, 1))))
            z += random.choice((-1, 0, 1))
        _say_all(f"§6§l大地深处矿脉显现！§r坐标: {fmt_xyz(prog['矿脉坐标'])} , 快去开采！")
    else:
        _say_all(f"§6今日矿脉仍在: {fmt_xyz(prog['矿脉坐标'])}")
    _save()
    return True


def _bury_spot(cfg):
    """埋箱点: 玩家附近地下"""
    players = _get_online()
    depth = int(cfg.get("埋藏深度(格)", 4))
    if players:
        pos = _get_pos(random.choice(players))
        if pos is not None:
            dx, dz = _rand_offset(cfg.get("埋藏距离", [40, 80]))
            return [pos[0], pos[1] + dx, pos[2] - depth, pos[3] + dz]
    c = cfg.get("埋藏中心", [0, 64, 0])
    dx, dz = _rand_offset(cfg.get("埋藏距离", [40, 80]))
    return ["0", float(c[0]) + dx, float(c[1]) - depth, float(c[2]) + dz]


def _start_treasure(data):
    """藏宝启动"""
    cfg = _state["cfg"]
    prog = data["进度"].setdefault("藏宝日", {})
    if "宝箱" not in prog:
        chests = []
        for _ in range(int(cfg.get("宝箱数量", 3))):
            spot = _bury_spot(cfg)
            dim = dim_name(spot[0])
            xyz = [spot[0], int(round(spot[1])), int(round(spot[2])), int(round(spot[3]))]
            _send_cmd(f"execute in {dim} run setblock {xyz[1]} {xyz[2]} {xyz[3]} chest")
            chests.append({"坐标": xyz, "状态": "未解锁"})
        prog["宝箱"] = chests
        prog["上次解锁"] = _now()
        _say_all(f"§e§l藏宝日开启！§r{len(chests)}个宝箱被埋进了大地深处……")
        if chests:
            chests[0]["状态"] = "已解锁"
            _say_all(f"§e首个宝箱坐标解锁: {fmt_xyz(chests[0]['坐标'])}")
    else:
        left = len([c for c in prog["宝箱"] if c["状态"] != "已领"])
        _say_all(f"§e藏宝日继续, 还剩{left}个宝箱未寻获！")
    _save()
    return True


def _tick_treasure():
    """藏宝推进"""
    cfg = _state["cfg"]
    data = _state["data"]
    prog = data["进度"]["藏宝日"]
    chests = prog.get("宝箱", [])
    if not chests:
        return True
    if _now() - prog.get("上次解锁", 0) >= int(cfg.get("解锁间隔(秒)", 900)):
        prog["上次解锁"] = _now()
        for c in chests:
            if c["状态"] == "未解锁":
                c["状态"] = "已解锁"
                _say_all(f"§e宝箱坐标解锁: {fmt_xyz(c['坐标'])}")
                break
        _save()
    online = _get_online()
    for c in chests:
        if c["状态"] != "已解锁":
            continue
        for name in online:
            if name in data["已领名单"]:
                continue
            pos = _get_pos(name)
            if pos is not None and _dist3d(pos, c["坐标"]) < 3:
                c["状态"] = "已领"
                data["已领名单"][name] = "藏宝日"
                _send_cmd(f"execute in {dim_name(c['坐标'][0])} run setblock "
                          f"{c['坐标'][1]} {c['坐标'][2]} {c['坐标'][3]} air")
                _give_items(name, cfg.get("宝箱奖励", {}))
                _say_all(f"§a{name} 寻获宝藏, 获得了奖励！")
                _save()
                break
    if all(c["状态"] == "已领" for c in chests):
        _say_all("§a§l藏宝日圆满结束！§r所有宝箱都被寻获啦！")
        return True
    if _now_minutes() >= _end_mins(cfg):
        for c in chests:
            if c["状态"] != "已领":
                _send_cmd(f"execute in {dim_name(c['坐标'][0])} run setblock "
                          f"{c['坐标'][1]} {c['坐标'][2]} {c['坐标'][3]} air")
        _say_all("§e藏宝日结束, 未被寻获的宝箱沉回了大地。")
        return True
    return False


def _wave_list(cfg):
    """当前档位波次"""
    table = cfg.get("波次表", {}) or {}
    return table.get(_state.get("tier") or "低阶") or table.get("低阶") or []


def _start_siege(data):
    """围城启动"""
    cfg = _state["cfg"]
    prog = data["进度"].setdefault("围城", {})
    waves = _wave_list(cfg)
    if not waves:
        _log("围城波次表为空, 事件取消")
        return False
    if "波" not in prog:
        prog["波"] = 0
        prog["上波时间"] = _now()
        data["参战名单"] = list(_get_online())
        _say_all("§c§l围城开始(%s)！§r共%d波怪物来袭, 守住阵地！"
                 % (_state.get("tier") or "低阶", len(waves)))
        _spawn_wave(0)
    else:
        _say_all("§c§l围城继续(%s)！§r当前第%d波。" % (_state.get("tier") or "低阶", prog["波"] + 1))
    _save()
    return True


def _spawn_wave(idx):
    """刷出第idx波"""
    cfg = _state["cfg"]
    wave = _wave_list(cfg)[idx]
    fighters = [n for n in _state["data"].get("参战名单", []) if n in _get_online()]
    if not fighters:
        _log("当前无参战玩家在线, 本波跳过")
        return
    pos = _get_pos(random.choice(fighters))
    if pos is None:
        return
    _spawn_ring(wave.get("怪物", []), wave.get("数量", 5),
                cfg.get("刷怪距离", [12, 20]), pos, TAG_SIEGE,
                cfg.get("强化效果", {}) if wave.get("强化") else {})


def _tick_siege():
    """围城推进"""
    cfg = _state["cfg"]
    data = _state["data"]
    prog = data["进度"]["围城"]
    waves = _wave_list(cfg)
    idx = int(prog.get("波", 0))
    if idx < len(waves) and _now() - prog.get("上波时间", _now()) < \
            int(waves[idx].get("时限(分钟)", 15)) * 60:
        return False
    _kill_tags(TAG_SIEGE)
    prog["波"] = idx + 1
    prog["上波时间"] = _now()
    _save()
    if prog["波"] < len(waves):
        _say_all(f"§c§l第{prog['波'] + 1}波来袭！")
        _spawn_wave(prog["波"])
        return False
    _end_siege()
    return True


def _end_siege():
    """围城发奖收尾"""
    cfg = _state["cfg"]
    data = _state["data"]
    _kill_tags(TAG_SIEGE)
    rewards = cfg.get("高阶奖励" if _state.get("tier") == "高阶" else "低阶奖励", {})
    online = _get_online()
    for name in list(data.get("参战名单", [])):
        if name in online:
            _give_items(name, rewards)
            _tell(name, "§a围城结束, 感谢镇守！奖励已发放。")
    data["参战名单"] = []
    _say_all("§a§l围城结束！§r怪物退散, 参与防守的玩家获得奖励。")
    _save()


def _start_supply(data):
    """补给启动, 记机器人原点"""
    cfg = _state["cfg"]
    prog = data["进度"].setdefault("补给日", {})
    bot = cfg.get("机器人名字", "")
    if "队列" not in prog:
        prog["队列"] = [p for p in _get_online() if p != bot]
        prog["上次发放"] = 0.0
        prog["机器人模式"] = False
        prog["已完成"] = False
        if bot and bot in _get_online() and _bot_depart(bot):
            prog["机器人模式"] = True
        else:
            _log(f"机器人 {bot} 不在线或拿不到坐标, 改为直接发放")
        _say_all("§a§l补给日开启！§r" +
                 ("机器人将挨个给在线玩家派送补给～" if prog["机器人模式"] else "全员抽取随机补给！"))
    else:
        if prog.get("机器人模式") and bot:
            _bot_depart(bot)
        _say_all("§a补给日继续, 派送中……")
    _save()
    return True


def _tick_supply():
    """补给推进, 每2秒发一人"""
    cfg = _state["cfg"]
    data = _state["data"]
    prog = data["进度"]["补给日"]
    queue = prog.setdefault("队列", [])
    if not queue:
        prog["机器人模式"] = False
        prog["已完成"] = True
        _save()
        _say_all("§a§l补给派送完毕！§r祝各位游戏愉快～")
        return True
    if _now() - prog.get("上次发放", 0) < 2:
        return False
    prog["上次发放"] = _now()
    name = queue.pop(0)
    if name not in _get_online():
        _save()
        return False
    pos = _get_pos(name)
    bot = cfg.get("机器人名字", "")
    if prog.get("机器人模式") and pos is not None and bot:
        _send_cmd(f'execute in {dim_name(pos[0])} positioned {pos[1]:.2f} {pos[2]:.2f} {pos[3]:.2f} '
                  f'run tp "{bot}" ~1.5 ~ ~1.5')
    got = _give_package(name, cfg.get("物品池", {}),
                        cfg.get("补给包数量", [1, 3]), cfg.get("单件数量范围", [1, 4]))
    _tell(name, f"§a[补给日] 补给已送达: {got}" if got else "§a[补给日] 补给已送达, 请查收！")
    _say_all(f"§a[补给日] {name} 获得补给！")
    _save()
    return False
