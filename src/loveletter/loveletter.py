from dataclasses import replace
from functools import cached_property
from typing import ClassVar

from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal
from textual.widgets import Footer, Header

from loveletter.components.board import Board
from loveletter.components.rulebook import Rulebook


class LoveLetterApp(App):
    ENABLE_COMMAND_PALETTE = False
    TITLE = "Love letter"
    CSS_PATH = "style.tcss"

    BINDINGS: ClassVar[list[Binding]] = [
        Binding("q", "quit", "Quitter"),
        Binding("c", "set_player_count", "Set player count (2)"),
        Binding("n", "new_game", "New Game"),
        Binding("h", "toggle_rulebook", "Aide", priority=True),
    ]

    players_count: int = 2

    @cached_property
    def board(self) -> Board:
        return Board()

    def on_mount(self):
        self.screen.screen_layout_refresh_signal.subscribe(
            self, lambda _: self.board.position_player()
        )

    def compose(self) -> ComposeResult:
        yield Header(show_clock=False)

        with Horizontal(id="game-area"):
            yield self.board
            yield Rulebook()

        yield Footer()

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool:
        game_action = action in {"new_game", "set_player_count", "quit"}
        return not (self.board.disabled and game_action)

    def action_toggle_rulebook(self) -> None:
        rulebook = self.query_one(Rulebook)
        if rulebook.display:
            rulebook.close()
            self.board.disabled = False
            self.board.focus()
        else:
            self.board.disabled = True
            rulebook.open()
        self.refresh_bindings()

    @work(exclusive=True)
    async def action_new_game(self):
        self.board.players_count = self.players_count
        await self.board.new_game()

    def action_set_player_count(self):
        self.players_count += 1

        if self.players_count == 7:
            self.players_count = 2

        bindings = self._bindings.key_to_bindings["c"]
        bindings[0] = replace(
            bindings[0], description=f"Set player count ({self.players_count})"
        )
        self.refresh_bindings()
