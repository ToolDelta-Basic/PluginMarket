from tooldelta import FrameExit, Plugin, ToolDelta, fmts, plugin_entry

from .config import load_config, save_config
from .console_setup import run_interactive_setup
from .proxy_entity import ProxyEntityManager
from .redirector import RawSayRedirector


class ChatProxyBypass(Plugin):
    name = "前置_聊天代理绕过"
    author = "ToolDelta"
    version = (0, 0, 1)

    def __init__(self, frame: ToolDelta):
        super().__init__(frame)
        config = load_config(self.name, self.version)
        self._entity_mgr = ProxyEntityManager(self.game_ctrl, config, self.name)
        self._redirector = RawSayRedirector(
            self.game_ctrl,
            lambda: self._entity_mgr.is_ready,
            lambda: self._entity_mgr.config.selector,
        )
        self._redirector.install()

        self.frame.add_console_cmd_trigger(
            ["聊天代理配置", "chatproxy"],
            None,
            "在控制台里问答修改代理盔甲架的设置",
            self._on_configure_cmd,
        )
        self.ListenActive(self.on_active)
        self.ListenFrameExit(self.on_exit)

    def on_active(self) -> None:
        self._entity_mgr.start()

    def on_exit(self, _: FrameExit) -> None:
        self._entity_mgr.stop()
        self._redirector.uninstall()

    def _on_configure_cmd(self, _: list[str]) -> None:
        new_cfg = run_interactive_setup(
            self.name, self._entity_mgr.config, self._entity_mgr.is_ready
        )
        if new_cfg is None:
            return
        save_config(self.name, self.version, new_cfg)
        ok = self._entity_mgr.apply_config(new_cfg)
        area_desc = f"开 ({new_cfg.area_name})" if new_cfg.auto_tickingarea else "关"
        fmts.print_suc(
            f"[{self.name}] 新设置已生效: tag = {new_cfg.proxy_tag}, "
            f"自动常加载: {area_desc}, "
            f"主世界 {new_cfg.pos}, "
            f"脚下屏障: {'开' if new_cfg.auto_barrier else '关'}, "
            f"检查间隔: {new_cfg.keepalive_interval} 秒, "
            f"状态: {'就绪' if ok else '未就绪 (先由机器人直发)'}"
        )


entry = plugin_entry(ChatProxyBypass, "聊天代理绕过")
