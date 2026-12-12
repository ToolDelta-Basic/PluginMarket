from dataclasses import dataclass

from tooldelta import cfg

CFG_DEFAULT = {
    "代理实体标签": "td_chat_proxy",
    "自动创建常加载区": True,
    "常加载区名称": "td_chat_proxy",
    "代理实体坐标": {"x": 0, "y": 319, "z": 0},
    "自动放置脚下屏障": True,
    "保活检测间隔 (秒)": 15,
}


@dataclass(frozen=True)
class ProxyConfig:
    proxy_tag: str = "td_chat_proxy"
    auto_tickingarea: bool = True
    area_name: str = "td_chat_proxy"
    x: int = 0
    y: int = 319
    z: int = 0
    auto_barrier: bool = True
    keepalive_interval: int = 15

    @property
    def pos(self) -> tuple[int, int, int]:
        return (self.x, self.y, self.z)

    @property
    def selector(self) -> str:
        return f'@e[type=armor_stand,tag="{self.proxy_tag}",c=1]'

    def to_dict(self) -> dict:
        return {
            "代理实体标签": self.proxy_tag,
            "自动创建常加载区": self.auto_tickingarea,
            "常加载区名称": self.area_name,
            "代理实体坐标": {"x": self.x, "y": self.y, "z": self.z},
            "自动放置脚下屏障": self.auto_barrier,
            "保活检测间隔 (秒)": self.keepalive_interval,
        }

    @classmethod
    def from_dict(cls, raw: dict) -> "ProxyConfig":
        pos = raw["代理实体坐标"]
        return cls(
            proxy_tag=str(raw["代理实体标签"]).strip() or "td_chat_proxy",
            auto_tickingarea=bool(raw["自动创建常加载区"]),
            area_name=str(raw["常加载区名称"]).strip() or "td_chat_proxy",
            x=int(pos["x"]),
            y=int(pos["y"]),
            z=int(pos["z"]),
            auto_barrier=bool(raw["自动放置脚下屏障"]),
            keepalive_interval=max(1, int(raw["保活检测间隔 (秒)"])),
        )


def load_config(plugin_name: str, version: cfg.VERSION) -> ProxyConfig:
    raw, _ = cfg.get_plugin_config_and_version(
        plugin_name, cfg.auto_to_std(CFG_DEFAULT), CFG_DEFAULT, version
    )
    return ProxyConfig.from_dict(raw)


def save_config(
    plugin_name: str, version: cfg.VERSION, config: ProxyConfig
) -> None:
    cfg.upgrade_plugin_config(plugin_name, config.to_dict(), version)
