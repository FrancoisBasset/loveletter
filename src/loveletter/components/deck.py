from textual.app import ComposeResult
from textual.widgets import Label, Static

from loveletter.components.card import Card


class Deck(Static):
    def __init__(self) -> None:
        super().__init__()
        self._count = Label(classes="deck-count")

    def compose(self) -> ComposeResult:
        yield Card("back")
        yield self._count

    def show_remaining(self, count: int) -> None:
        self.display = count > 0
        self._count.update(str(count))
