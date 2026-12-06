from textual.app import ComposeResult
from textual.reactive import reactive
from textual.widgets import Static

from loveletter.components.card import CARD_VALUES, Card


class Discard(Static):
    card: int | None = reactive(None, recompose=True)

    def __init__(self):
        super().__init__()
        self.display = False

    def compose(self) -> ComposeResult:
        if self.card is not None:
            yield Card(CARD_VALUES[self.card])

    def watch_card(self, last_card: int | None) -> None:
        self.display = last_card is not None
