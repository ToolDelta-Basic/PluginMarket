import json
import re
from collections.abc import Callable

from tooldelta import GameCtrl, utils

_SELF_SELECTOR_RE = re.compile(r'"selector"\s*:\s*"@s(?:\[|")')


class RawSayRedirector:
    """把 GameCtrl.raw_say_to 转发给代理盔甲架来执行, 避开玩家聊天限速."""

    def __init__(
        self,
        game_ctrl: GameCtrl,
        is_ready: Callable[[], bool],
        get_selector: Callable[[], str],
    ) -> None:
        self._game_ctrl = game_ctrl
        self._is_ready = is_ready
        self._get_selector = get_selector
        self._orig_raw_say_to: Callable[[str, str | dict], None] | None = None

    def install(self) -> None:
        if self._orig_raw_say_to is None:
            self._orig_raw_say_to = self._game_ctrl.raw_say_to
            self._game_ctrl.raw_say_to = self._redirect  # type: ignore[method-assign]

    def uninstall(self) -> None:
        if self._orig_raw_say_to is not None:
            self._game_ctrl.raw_say_to = self._orig_raw_say_to  # type: ignore[method-assign]
            self._orig_raw_say_to = None

    def _redirect(self, target: str, rawtext: str | dict) -> None:
        orig = self._orig_raw_say_to
        if orig is None:
            return
        if not self._is_ready():
            orig(target, rawtext)
            return

        raw_json = (
            rawtext
            if isinstance(rawtext, str)
            else json.dumps(rawtext, ensure_ascii=False)
        )
        selector = self._resolve_selector(target, raw_json)
        if selector is None:
            orig(target, raw_json)
            return

        self._game_ctrl.sendwocmd(
            f"execute as {self._get_selector()} run tellraw {selector} {raw_json}"
        )

    def _resolve_selector(self, target: str, raw_json: str) -> str | None:
        t = target.strip()
        if t.startswith("@s[") or _SELF_SELECTOR_RE.search(raw_json):
            return None
        if t == "@s":
            return utils.to_player_selector(self._game_ctrl.bot_name)
        return utils.to_player_selector(t)
