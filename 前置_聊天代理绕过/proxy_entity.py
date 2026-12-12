import threading
import time

from tooldelta import GameCtrl, fmts, utils

from .config import ProxyConfig


class ProxyEntityManager:
    """负责维护主世界里用来代发消息的盔甲架和它的常加载区."""

    def __init__(
        self,
        game_ctrl: GameCtrl,
        config: ProxyConfig,
        log_prefix: str,
    ) -> None:
        self._game_ctrl = game_ctrl
        self._config = config
        self._log_prefix = log_prefix
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._ready = False
        self._active = False

    @property
    def is_ready(self) -> bool:
        return self._ready

    @property
    def config(self) -> ProxyConfig:
        return self._config

    def start(self) -> None:
        self._active = True
        self._stop_event.clear()
        self.ensure(refresh_area=True)
        self._keepalive_loop()

    def stop(self) -> None:
        self._active = False
        self._stop_event.set()
        self._ready = False

    def apply_config(self, new_config: ProxyConfig) -> bool:
        old = self._config
        self._config = new_config
        if not self._active:
            return self._ready

        need_kill = new_config.pos != old.pos or new_config.proxy_tag != old.proxy_tag
        need_rm_area = old.auto_tickingarea and (
            not new_config.auto_tickingarea
            or new_config.pos != old.pos
            or new_config.area_name != old.area_name
        )
        if need_kill or need_rm_area:
            with self._lock:
                self._cleanup(old, remove_entity=need_kill, remove_area=need_rm_area)
        return self.ensure(refresh_area=True)

    def ensure(self, refresh_area: bool = False) -> bool:
        with self._lock:
            if not refresh_area and self._exists():
                self._ready = True
                return True
            if self._config.auto_tickingarea:
                self._ensure_tickingarea()
            if not self._exists():
                self._spawn()
            ready = self._exists()
            self._set_ready(ready)
            return ready

    @utils.thread_func("聊天代理实体保活")
    def _keepalive_loop(self) -> None:
        while not self._stop_event.wait(self._config.keepalive_interval):
            self.ensure()

    def _exists(self) -> bool:
        try:
            res = self._game_ctrl.sendwscmd_with_resp(
                f"testfor {self._config.selector}", timeout=8
            )
            return res is not None and res.SuccessCount > 0
        except Exception:
            return False

    def _ensure_tickingarea(self) -> None:
        x, y, z = self._config.pos
        area = self._config.area_name
        try:
            self._game_ctrl.sendwscmd_with_resp(
                f'execute in overworld run tickingarea add circle {x} {y} {z} 1 "{area}" true',
                timeout=8,
            )
            time.sleep(0.2)
        except Exception as err:
            fmts.print_war(f"[{self._log_prefix}] 创建常加载区失败: {err}")

    def _spawn(self) -> None:
        x, y, z = self._config.pos
        tag = self._config.proxy_tag
        try:
            if self._config.auto_barrier:
                self._game_ctrl.sendwscmd_with_resp(
                    f"execute in overworld run setblock {x} {y - 1} {z} barrier keep",
                    timeout=8,
                )
            self._game_ctrl.sendwscmd_with_resp(
                f'execute in overworld run summon armor_stand "{tag}" {x} {y} {z}',
                timeout=8,
            )
            self._game_ctrl.sendwscmd_with_resp(
                f'execute in overworld run tag @e[type=armor_stand,name="{tag}",x={x},y={y},z={z},r=3,c=1] add "{tag}"',
                timeout=8,
            )
        except Exception as err:
            fmts.print_war(f"[{self._log_prefix}] 召唤代理盔甲架失败: {err}")

    def _cleanup(
        self, old: ProxyConfig, *, remove_entity: bool, remove_area: bool
    ) -> None:
        try:
            if remove_entity:
                self._game_ctrl.sendwscmd_with_resp(
                    f'kill @e[type=armor_stand,tag="{old.proxy_tag}"]', timeout=8
                )
            if remove_area:
                self._game_ctrl.sendwscmd_with_resp(
                    f'execute in overworld run tickingarea remove "{old.area_name}"',
                    timeout=8,
                )
        except Exception:
            pass

    def _set_ready(self, ready: bool) -> None:
        prev = self._ready
        self._ready = ready
        x, y, z = self._config.pos
        if ready and not prev:
            fmts.print_suc(
                f"[{self._log_prefix}] 代理盔甲架已经就绪, 标签为 {self._config.proxy_tag}, 位置在主世界 ({x}, {y}, {z})"
            )
        elif not ready:
            fmts.print_war(
                f"[{self._log_prefix}] 暂时找不到代理盔甲架, 先改回由机器人直接发 tellraw"
            )
