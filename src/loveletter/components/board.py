import asyncio
import json
import random
from collections.abc import Iterable
from threading import Lock
from typing import Literal

from textual import on, work
from textual.app import ComposeResult
from textual.containers import Container, Horizontal
from textual.events import Click, Key
from textual.reactive import reactive
from textual_image.widget import Image

from loveletter import utils
from loveletter.components.card import CARD_VALUES, Card
from loveletter.components.deck import Deck
from loveletter.components.discard import Discard
from loveletter.components.player import Player, PlayerView
from loveletter.engine import Action, Effect, Game, Rank
from loveletter.strategy import choose_action, choose_chancellor

InputKind = Literal["draw", "hand", "target", "guess", "continue"]
HUMAN = 0


class Board(Container, can_focus=True):
    started: reactive[bool] = reactive(False, recompose=True)
    players_count = 2

    def __init__(self) -> None:
        super().__init__()
        self.game: Game | None = None
        self.players: list[Player] = []
        self.deck = Deck()
        self.discard = Discard()
        self._choice: asyncio.Future[int] | None = None
        self._input_kind: InputKind | None = None
        self._options: frozenset[int] = frozenset()
        self._speech_lock = Lock()

    def compose(self) -> ComposeResult:
        with Image(image=utils.ASSETS_DIR / "board.png", id="board"):
            if self.started:
                yield from self.players[1:]
                with Horizontal(id="central"):
                    yield self.deck
                    yield self.discard
                yield self.players[HUMAN]

            self.guard_reference = Image(image=utils.ASSETS_DIR / "help.png", id="help")
            self.guard_reference.display = False
            yield self.guard_reference

    async def new_game(self) -> None:
        game = Game(self.players_count)
        bot_rng = random.Random()
        self.game = game
        self.players = self._make_players()
        self.deck = Deck()
        self.discard = Discard()
        if self.started:
            await self.recompose()
        else:
            self.started = True
        self.focus()

        while True:
            await self._play_round(game, bot_rng)
            self._show_round_result(game)
            if game.phase == "game_over":
                return
            await self._select("continue", (0,), self.app.sub_title + " · Entrée")
            game.next_round()

    def _make_players(self) -> list[Player]:
        names = json.loads(
            (utils.ASSETS_DIR / "firstnames.json").read_text(encoding="utf-8")
        )
        utils.init_voices()
        players = [Player("François", False, utils.get_random_voice("M"))]
        used_names = {"François"}
        for _ in range(self.players_count - 1):
            sex = random.choice(("M", "F"))
            name = random.choice(
                [name for name in names[sex] if name not in used_names]
            )
            used_names.add(name)
            players.append(Player(name, True, utils.get_random_voice(sex)))
        return players

    def position_player(self) -> None:
        if not self.players:
            return
        human = self.players[HUMAN]
        if not human.is_mounted:
            return

        width, height = human.parent.content_size
        player_width, player_height = human.outer_size
        human.offset = (
            max(0, (width - player_width) // 2),
            max(0, height - player_height - 1),
        )

        bots = self.players[1:]
        for index, player in enumerate(bots):
            left = width * index // len(bots)
            right = width * (index + 1) // len(bots)
            seat_width = right - left
            width_to_use = max(1, min(seat_width, 24))
            player.styles.width = width_to_use
            player.offset = (left + (seat_width - width_to_use) // 2, 1)

    def _sync_game(self, game: Game, revealed: dict[int, int] | None = None) -> None:
        reveal = revealed or {}
        self.deck.show_remaining(len(game.deck))
        self.discard.card = game.last_discard
        round_active = game.phase in {"draw", "play", "chancellor"}
        for index, (player, seat) in enumerate(
            zip(self.players, game.players, strict=True)
        ):
            if index == HUMAN:
                hand = tuple(seat.hand)
            elif index in reveal:
                hand = (reveal[index],)
            else:
                hand = (None,) * len(seat.hand)
            player.view = PlayerView(
                hand,
                tuple(seat.table_cards),
                seat.favor,
                round_active and game.current == index,
            )
            player.set_class(len(hand) > 2, "three-cards")
        self.call_after_refresh(self.position_player)

    async def _play_round(self, game: Game, bot_rng: random.Random) -> None:
        while game.phase == "draw":
            actor = game.current
            self._sync_game(game)
            if actor == HUMAN:
                await self._select("draw", (0,), "À vous de piocher")
            else:
                self.app.sub_title = f"Tour de {self.players[actor].name}"
                await asyncio.sleep(0.65)

            game.draw()
            self._sync_game(game)
            if actor == HUMAN:
                action = await self._choose_human_action(game)
            else:
                action = await asyncio.to_thread(
                    choose_action, game.observation(), bot_rng
                )

            effect = game.play(action)
            self._show_effect(effect)
            if game.phase == "chancellor":
                self._sync_game(game)
                if actor == HUMAN:
                    keep, order = await self._choose_chancellor(game)
                else:
                    keep, order = await asyncio.to_thread(
                        choose_chancellor, game.observation(), bot_rng
                    )
                game.resolve_chancellor(keep, order)
            await self._read_private_effect(game, effect)

    async def _choose_human_action(self, game: Game) -> Action:
        actions = game.legal_actions()
        hand = game.players[HUMAN].hand
        offered = {action.card for action in actions}
        slots = [slot for slot, rank in enumerate(hand) if rank in offered]
        caption = (
            "Jouez la Comtesse"
            if len(slots) == 1 and Rank.COUNTESS in offered
            else "Choisissez une carte"
        )
        slot = await self._select("hand", slots, caption)
        actions = tuple(action for action in actions if action.card == hand[slot])
        targets = {action.target for action in actions if action.target is not None}
        if targets:
            target = await self._choose_target(targets)
            actions = tuple(action for action in actions if action.target == target)
        guesses = {action.guess for action in actions if action.guess is not None}
        if guesses:
            reference = self.guard_reference
            reference.display = True
            try:
                guess = await self._select(
                    "guess", guesses, "Annoncez une carte avec 0 ou 2 à 9"
                )
            finally:
                reference.display = False
            return next(action for action in actions if action.guess == guess)
        return actions[0]

    async def _choose_target(self, targets: set[int]) -> int:
        players = [self.players[target] for target in targets]
        for player in players:
            player.add_class("targetable")
        try:
            return await self._select("target", targets, "Choisissez une cible")
        finally:
            for player in players:
                player.remove_class("targetable")

    async def _choose_chancellor(self, game: Game) -> tuple[int, tuple[int, ...]]:
        slots = range(len(game.players[HUMAN].hand))
        keep = await self._select(
            "hand", slots, "Chancelier · choisissez la carte à garder"
        )
        remaining = tuple(slot for slot in slots if slot != keep)
        if len(remaining) < 2:
            return keep, remaining
        first = await self._select(
            "hand",
            remaining,
            "Chancelier · choisissez la carte qui sera repiochée en premier",
        )
        return keep, (first, next(slot for slot in remaining if slot != first))

    def _show_effect(self, effect: Effect) -> None:
        actor = self.players[effect.actor]
        name = Card.get_translation(CARD_VALUES[effect.card])
        if effect.actor != HUMAN or effect.card in {Rank.SPY, Rank.HANDMAID}:
            self._announce(actor, f"Je joue {name}")
        caption = f"{actor.name} joue {name}"
        if effect.target is not None and effect.guess is not None:
            guessed = Card.get_translation(CARD_VALUES[effect.guess])
            target = self.players[effect.target].name
            result = "bonne réponse" if effect.eliminated else "mauvaise réponse"
            caption = f"{actor.name} annonce {guessed} pour {target} · {result}"
        elif effect.target is not None:
            target = self.players[effect.target].name
            caption += f" sur {target}"
            if effect.discarded is not None:
                discarded = Card.get_translation(CARD_VALUES[effect.discarded])
                caption += f" · {target} défausse {discarded}"
            if effect.card == Rank.BARON and not effect.eliminated:
                caption += " · égalité"

        if effect.eliminated:
            names = ", ".join(
                self.players[index].name or "" for index in effect.eliminated
            )
            caption += f" · Élimination de {names}"
        if effect.actor != HUMAN or effect.target is not None or effect.eliminated:
            self.notify(caption)

    @work(thread=True, exit_on_error=False)
    def _announce(self, actor: Player, text: str) -> None:
        if self._speech_lock.acquire(blocking=False):
            try:
                actor.speak(text)
            finally:
                self._speech_lock.release()

    async def _read_private_effect(self, game: Game, effect: Effect) -> None:
        private_cards = dict(effect.private_cards(HUMAN))
        if effect.card == Rank.KING and private_cards:
            sent_card = private_cards[HUMAN]
            private_cards = {
                index: sent_card for index in private_cards if index != HUMAN
            }
        else:
            private_cards.pop(HUMAN, None)

        self._sync_game(game, private_cards)
        if private_cards:
            name = Card.get_translation(CARD_VALUES[effect.card])
            await self._select(
                "continue", (0,), f"{name.capitalize()} · Entrée pour continuer"
            )
            self._sync_game(game)

    def _show_round_result(self, game: Game) -> None:
        revealed = (
            {
                index: seat.hand[0]
                for index, seat in enumerate(game.players)
                if seat.hand
            }
            if game.round_reason == "deck_empty"
            else {}
        )
        self._sync_game(game, revealed)
        winners = game.game_winners if game.phase == "game_over" else game.round_winners
        names = ", ".join(self.players[index].name or "" for index in winners)
        result = "Partie remportée" if game.phase == "game_over" else "Manche remportée"
        self.app.sub_title = f"{result} · {names}"
        if game.spy_winner is not None:
            self.notify(f"Faveur de l’Espionne · {self.players[game.spy_winner].name}")

    async def _select(
        self, kind: InputKind, options: Iterable[int], caption: str
    ) -> int:
        choice = asyncio.get_running_loop().create_future()
        self._choice = choice
        self._input_kind = kind
        self._options = frozenset(options)
        self.app.sub_title = caption
        try:
            return await choice
        finally:
            if self._choice is choice:
                self._choice = None
                self._input_kind = None
                self._options = frozenset()

    def _accept(self, kind: InputKind, value: int) -> None:
        choice = self._choice
        if (
            self._input_kind == kind
            and value in self._options
            and choice is not None
            and not choice.done()
        ):
            choice.set_result(value)

    def on_key(self, event: Key) -> None:
        if event.key == "enter":
            self._accept("continue", 0)
        elif len(event.key) == 1 and event.key in "0123456789":
            self._accept("guess", int(event.key))

    @on(Click, "Deck, Deck *")
    def on_click_deck(self, event: Click) -> None:
        if event.control is not None and self.deck in event.control.ancestors_with_self:
            self._accept("draw", 0)

    @on(Click, "Player Card.hand-card")
    def on_click_player_card(self, event: Click) -> None:
        card = event.control
        if (
            isinstance(card, Card)
            and card.hand_index is not None
            and self.players[HUMAN] in card.ancestors_with_self
        ):
            self._accept("hand", card.hand_index)

    @on(Click, "Player, Player *")
    def on_click_player(self, event: Click) -> None:
        if event.control is not None and self._input_kind == "target":
            for index, player in enumerate(self.players):
                if player in event.control.ancestors_with_self:
                    self._accept("target", index)
                    return
