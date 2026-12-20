# -*- coding: utf-8 -*-
"""
反制机器人 - 数据存储模块

JSON 文件存储：黑名单、信任名单、独立违规计数表。

设计要点：
1. 独立违规计数表 violations：违规次数在拉黑之前就能累计。
2. add_blacklist 拉黑时快照当前违规次数，不再硬写 0。
3. get_stats 的 total_violations 统计独立计数表。
4. 旧数据自动迁移：没有 violations 段时补空表。
"""

import json
import time
import threading


class BotDetectorDB:
    """黑名单、信任名单与违规计数的 JSON 持久化存储。"""

    def __init__(self, data_path: str):
        """初始化数据结构并从文件加载。"""
        self.path = data_path
        self._lock = threading.Lock()
        self.data = {
            "blacklist": {},  # xuid -> {"name", "violations", "banned_at", "reason"}
            "trust": {},  # xuid -> {"name", "trusted_at"}
            "violations": {},  # xuid -> {"count", "name", "last"}
        }
        self._load()

    # ================= 基础读写 =================
    def _load(self):
        """从磁盘读取数据；缺文件则写入初始结构。"""
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                # 旧数据兼容：老版本记录可能没有 name 字段，自动补空串
                for section in ("blacklist", "trust"):
                    records = loaded.get(section)
                    if not isinstance(records, dict):
                        continue
                    for _xuid, info in records.items():
                        if isinstance(info, dict) and "name" not in info:
                            info["name"] = ""
                self.data.update(loaded)
            # 旧版本没有独立违规表：补空表（历史计数留在黑名单记录里）
            self.data.setdefault("violations", {})
            if not isinstance(self.data["violations"], dict):
                self.data["violations"] = {}
        except FileNotFoundError:
            self._save()
        except Exception as e:
            raise RuntimeError(f"反机器人数据库读取失败: {e}")

    def _save(self):
        """把当前数据写回磁盘。"""
        try:
            with open(self.path, "w", encoding="utf-8") as f:
                json.dump(self.data, f, ensure_ascii=False, indent=2)
        except Exception as e:
            raise RuntimeError(f"反机器人数据库写入失败: {e}")

    # ================= 黑名单 =================
    def is_blacklisted(self, xuid) -> bool:
        """判断 XUID 是否在黑名单中。"""
        return str(xuid) in self.data["blacklist"]

    def add_blacklist(self, xuid, name="", reason="", violations=None):
        """写入黑名单；violations 不传时快照当前违规计数。"""
        xuid = str(xuid)
        with self._lock:
            if violations is None:
                violations = self._raw_violations(xuid)
            self.data["blacklist"][xuid] = {
                "name": str(name or ""),
                "violations": int(violations or 0),
                "banned_at": int(time.time()),
                "reason": str(reason or ""),
            }
            self._save()

    def remove_blacklist(self, xuid) -> bool:
        """移出黑名单，返回是否确实移除了记录。"""
        xuid = str(xuid)
        with self._lock:
            if xuid not in self.data["blacklist"]:
                return False
            del self.data["blacklist"][xuid]
            self._save()
            return True

    # ================= 违规计数（独立表） =================
    def _raw_violations(self, xuid) -> int:
        """读独立计数表，没有则回退黑名单记录里的旧计数。调用方需已持锁。"""
        rec = self.data["violations"].get(xuid)
        if rec is not None:
            return int(rec.get("count", 0))
        bl = self.data["blacklist"].get(xuid)
        return int(bl.get("violations", 0)) if bl else 0

    def add_violation(self, xuid, name="") -> int:
        """累计违规次数并返回新计数；不在黑名单内也照样累计。"""
        xuid = str(xuid)
        with self._lock:
            rec = self.data["violations"].setdefault(
                xuid, {"count": 0, "name": str(name or ""), "last": 0}
            )
            rec["count"] = int(rec.get("count", 0)) + 1
            rec["last"] = int(time.time())
            if name:
                rec["name"] = str(name)
            # 已在黑名单内的记录同步计数，保证查询口径一致
            bl = self.data["blacklist"].get(xuid)
            if bl is not None:
                bl["violations"] = rec["count"]
                if name:
                    bl["name"] = str(name)
            count = rec["count"]
            self._save()
            return count

    def get_violations(self, xuid) -> int:
        """读取违规次数（独立表优先，回退黑名单快照）。"""
        with self._lock:
            return self._raw_violations(str(xuid))

    def clear_violations(self, xuid) -> bool:
        """清零违规计数：独立表与黑名单快照一起清。"""
        xuid = str(xuid)
        with self._lock:
            existed = xuid in self.data["violations"]
            self.data["violations"].pop(xuid, None)
            bl = self.data["blacklist"].get(xuid)
            if bl is not None:
                if bl.get("violations"):
                    existed = True
                bl["violations"] = 0
            if existed:
                self._save()
            return existed

    # ================= 信任名单 =================
    def is_trusted(self, xuid) -> bool:
        """判断 XUID 是否在信任名单中。"""
        return str(xuid) in self.data["trust"]

    def add_trust(self, xuid, name=""):
        """写入信任名单并记录时间。"""
        with self._lock:
            self.data["trust"][str(xuid)] = {
                "name": str(name or ""),
                "trusted_at": int(time.time()),
            }
            self._save()

    def remove_trust(self, xuid) -> bool:
        """移出信任名单，返回是否确实移除了记录。"""
        xuid = str(xuid)
        with self._lock:
            if xuid not in self.data["trust"]:
                return False
            del self.data["trust"][xuid]
            self._save()
            return True

    # ================= 玩家名刷新（进服时调用） =================
    def update_player_name(self, xuid, name):
        """玩家进服时刷新其在各表中的记录名（用于模糊搜索）。"""
        if not name:
            return
        xuid = str(xuid)
        name = str(name)
        with self._lock:
            changed = False
            for section in ("blacklist", "trust", "violations"):
                record = self.data[section].get(xuid)
                if record is not None and record.get("name") != name:
                    record["name"] = name
                    changed = True
            if changed:
                self._save()

    # ================= 查询与统计 =================
    @staticmethod
    def _match(keyword: str, xuid: str, name: str) -> bool:
        """模糊匹配：关键词与 XUID 或玩家名做不区分大小写的包含匹配。"""
        if not keyword:
            return True
        kw = keyword.lower()
        return kw in str(xuid).lower() or kw in str(name).lower()

    def _list_records(self, section: str, keyword: str = ""):
        """列出名单记录，返回 [(xuid, info), ...]，按加入时间倒序。"""
        records = []
        with self._lock:
            for xuid, info in self.data[section].items():
                if self._match(keyword, xuid, info.get("name", "")):
                    records.append((xuid, info))
            records.sort(
                key=lambda item: -int(
                    item[1].get("banned_at") or item[1].get("trusted_at") or 0
                )
            )
        return records

    def list_blacklist(self, keyword: str = ""):
        """按关键词模糊查询黑名单，按拉黑时间倒序。"""
        return self._list_records("blacklist", keyword)

    def list_trust(self, keyword: str = ""):
        """按关键词模糊查询信任名单，按加入时间倒序。"""
        return self._list_records("trust", keyword)

    def get_stats(self):
        """统计概览：黑名单总数 / 信任总数 / 累计违规总次数。"""
        with self._lock:
            total = sum(
                int(info.get("count", 0))
                for info in self.data["violations"].values()
            )
            # 旧数据：违规只记在黑名单记录里的部分
            total += sum(
                int(info.get("violations", 0))
                for xuid, info in self.data["blacklist"].items()
                if xuid not in self.data["violations"]
            )
            return {
                "blacklist_count": len(self.data["blacklist"]),
                "trust_count": len(self.data["trust"]),
                "total_violations": total,
            }
