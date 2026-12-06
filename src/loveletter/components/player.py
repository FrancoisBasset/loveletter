from dataclasses import dataclass

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.geometry import Region
from textual.reactive import reactive
from textual.strip import Strip
from textual.widgets import Label, Static

from loveletter.components.card import CARD_VALUES, Card
from loveletter.components.favor_token import FavorToken
from loveletter.utils import Voice, speak


@dataclass(frozen=True)
class PlayerView:
    hand: tuple[int | None, ...] = ()
    effects: tuple[int, ...] = ()
    favor: int = 0
    active: bool = False


class Player(Vertical):
    view: reactive[PlayerView] = reactive(PlayerView(), recompose=True)
    voice: Voice

    def __init__(self, name: str, is_bot: bool, voice: Voice) -> None:
        super().__init__(name=name)
        self.is_bot = is_bot
        self.voice = voice

    def render_lines(self, crop: Region) -> list[Strip]:
        if self.styles.background.is_transparent:
            return []

        return super().render_lines(crop)

    def compose(self) -> ComposeResult:
        if self.is_bot:
            yield from self.show_tokens()
            yield self.show_name()
            yield from self.show_cards()
            yield from self.show_effects()
        else:
            yield Label("Vous", classes="self-target")
            yield from self.show_effects()
            yield from self.show_cards()
            yield from self.show_tokens()

    def show_name(self) -> Label:
        label = Label(self.name or "")
        if self.view.active:
            label.styles.background = "springgreen"
            label.styles.color = "black"
            label.styles.text_style = "bold"

        return label

    def show_effects(self) -> ComposeResult:
        if self.view.effects:
            with Horizontal():
                for rank in self.view.effects:
                    yield Card(CARD_VALUES[rank], classes="effect-card")

    def show_cards(self) -> ComposeResult:
        if self.view.hand:
            with Horizontal():
                for index, rank in enumerate(self.view.hand):
                    value = "back" if rank is None else CARD_VALUES[rank]
                    yield Card(
                        value,
                        classes="" if self.is_bot else "hand-card",
                        hand_index=None if self.is_bot else index,
                    )

    def show_tokens(self) -> ComposeResult:
        with Horizontal():
            if not self.view.favor:
                yield Static()
            for _ in range(self.view.favor):
                yield FavorToken()

    def speak(self, text: str) -> None:
        speak(self.voice, text)
