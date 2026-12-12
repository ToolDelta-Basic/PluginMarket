from collections.abc import Callable
from typing import TypeVar

from tooldelta import fmts

from .config import ProxyConfig

T = TypeVar("T")


class _Cancelled(Exception):
    pass


def _prompt(
    question: str,
    current: T,
    default_text: str,
    parser: Callable[[str], T],
) -> T:
    while True:
        raw = input(
            fmts.fmt_info(f"{question} [当前: {default_text}]: ", "§6 配置 ")
        ).strip()
        if raw == "":
            return current
        if raw.lower() == "q":
            raise _Cancelled
        try:
            return parser(raw)
        except ValueError as err:
            fmts.print_war(str(err))


def _parse_name(raw: str) -> str:
    if not raw or any(ch.isspace() or ch in "\"'\\" for ch in raw):
        raise ValueError("名字不能为空, 也不要包含空格或引号")
    return raw


def _parse_pos(raw: str) -> tuple[int, int, int]:
    parts = raw.replace(",", " ").split()
    if len(parts) != 3:
        raise ValueError("格式不对, 请输入 3 个整数, 比如: 0 319 0")
    try:
        return (int(parts[0]), int(parts[1]), int(parts[2]))
    except ValueError as err:
        raise ValueError("格式不对, 请输入 3 个整数, 比如: 0 319 0") from err


def _parse_bool(raw: str) -> bool:
    low = raw.lower()
    if low in ("y", "yes", "1", "true", "是"):
        return True
    if low in ("n", "no", "0", "false", "否"):
        return False
    raise ValueError("请输入 y 或 n")


def _parse_positive_int(raw: str) -> int:
    try:
        val = int(raw)
    except ValueError as err:
        raise ValueError("请输入一个正整数") from err
    if val <= 0:
        raise ValueError("请输入一个正整数")
    return val


def run_interactive_setup(
    plugin_name: str,
    current: ProxyConfig,
    ready: bool,
) -> ProxyConfig | None:
    area_desc = f"开 ({current.area_name})" if current.auto_tickingarea else "关"
    fmts.print_inf(
        f"[{plugin_name}] 当前状态: {'就绪' if ready else '未就绪'} | "
        f"盔甲架 tag: {current.proxy_tag} | "
        f"自动常加载: {area_desc} | "
        f"主世界坐标: ({current.x}, {current.y}, {current.z}) | "
        f"脚下放屏障: {'开' if current.auto_barrier else '关'} | "
        f"检查间隔: {current.keepalive_interval} 秒"
    )
    fmts.print_inf("直接按回车会保留当前设置, 输入 q 可以随时取消")

    try:
        proxy_tag = _prompt(
            "代理盔甲架的 tag 标签叫什么",
            current.proxy_tag,
            current.proxy_tag,
            _parse_name,
        )
        auto_tickingarea = _prompt(
            "要不要自动创建常加载区 (y / n)",
            current.auto_tickingarea,
            "y" if current.auto_tickingarea else "n",
            _parse_bool,
        )
        area_name = current.area_name
        if auto_tickingarea:
            area_name = _prompt(
                "常加载区叫什么名字",
                current.area_name,
                current.area_name,
                _parse_name,
            )
        x, y, z = _prompt(
            "代理盔甲架放在主世界的哪里 (输入 x y z)",
            current.pos,
            f"{current.x} {current.y} {current.z}",
            _parse_pos,
        )
        auto_barrier = _prompt(
            "要不要在它脚下放一个屏障方块防止掉进虚空 (y / n)",
            current.auto_barrier,
            "y" if current.auto_barrier else "n",
            _parse_bool,
        )
        interval = _prompt(
            "每隔多少秒检查一次盔甲架还在不在",
            current.keepalive_interval,
            str(current.keepalive_interval),
            _parse_positive_int,
        )
    except (_Cancelled, KeyboardInterrupt, EOFError):
        fmts.print_inf(f"[{plugin_name}] 已取消修改")
        return None

    return ProxyConfig(
        proxy_tag=proxy_tag,
        auto_tickingarea=auto_tickingarea,
        area_name=area_name,
        x=x,
        y=y,
        z=z,
        auto_barrier=auto_barrier,
        keepalive_interval=interval,
    )
