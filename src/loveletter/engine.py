from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import IntEnum
from random import Random

from loveletter.observation import Knowledge


class Rank(IntEnum):
    SPY = 0
    GUARD = 1
    PRIEST = 2
    BARON = 3
    HANDMAID = 4
    PRINCE = 5
    CHANCELLOR = 6
    KING = 7
    COUNTESS = 8
    PRINCESS = 9


CARD_COUNTS = (2, 6, 2, 2, 2, 2, 2, 1, 1, 1)
TARGET_SCORES = {2: 6, 3: 5, 4: 4, 5: 3, 6: 3}
TARGETED = frozenset({Rank.GUARD, Rank.PRIEST, Rank.BARON, Rank.PRINCE, Rank.KING})
GUARD_GUESSES = tuple(rank for rank in Rank if rank != Rank.GUARD)


@dataclass(slots=True)
class Seat:
    hand: list[int] = field(default_factory=list)
    discards: list[int] = field(default_factory=list)
    table_cards: list[int] = field(default_factory=list)
    eliminated: bool = False
    protected: bool = False
    spy_count: int = 0
    favor: int = 0
    missed_guards: list[int] = field(default_factory=lambda: [0] * len(CARD_COUNTS))

    @property
    def alive(self) -> bool:
        return not self.eliminated


@dataclass(frozen=True, slots=True)
class Action:
    card: int
    target: int | None = None
    guess: int | None = None


@dataclass(frozen=True, slots=True)
class Effect:
    actor: int
    card: int
    target: int | None = None
    guess: int | None = None
    revealed: tuple[tuple[int, int], ...] = ()
    eliminated: tuple[int, ...] = ()
    discarded: int | None = None

    def private_cards(self, viewer: int) -> tuple[tuple[int, int], ...]:
        if viewer == self.actor or (
            viewer == self.target and self.card in {Rank.BARON, Rank.KING}
        ):
            return self.revealed
        return ()


@dataclass(frozen=True, slots=True)
class ObservedSeat:
    id: int
    alive: bool
    protected: bool
    spy: bool
    score: int
    discard: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class Movement:
    type: str
    actor: int
    target: int | None = None


@dataclass(frozen=True, slots=True)
class Observation:
    actor: int
    phase: str
    hand: tuple[int, ...]
    actions: tuple[Action, ...]
    players: tuple[ObservedSeat, ...]
    deck_count: int
    target_score: int
    known_hands: dict[int, int] = field(default_factory=dict)
    known_deck: dict[int, int] = field(default_factory=dict)
    excluded: dict[int, frozenset[int]] = field(default_factory=dict)
    weights: dict[int, tuple[float, ...]] = field(default_factory=dict)
    movements: tuple[Movement, ...] = ()
    exposed_to: tuple[int, ...] = ()
    guard_habits: dict[int, tuple[int, ...]] = field(default_factory=dict)
    equal_hands: tuple[tuple[int, ...], ...] = ()
    visible_aside: tuple[int, ...] = ()
    has_reserve: bool = True


def actions_for(
    hand: Sequence[int], actor: int, players: Sequence[Seat | ObservedSeat]
) -> tuple[Action, ...]:
    """List legal plays using only the two cards and public seating state."""
    if Rank.COUNTESS in hand and (Rank.KING in hand or Rank.PRINCE in hand):
        return (Action(Rank.COUNTESS),)
    actions = []
    for card in dict.fromkeys(hand):
        targets = tuple(
            i
            for i, seat in enumerate(players)
            if card in TARGETED
            and seat.alive
            and (card == Rank.PRINCE if i == actor else not seat.protected)
        )
        if not targets:
            actions.append(Action(card))
        elif card == Rank.GUARD:
            actions.extend(
                Action(card, target, guess)
                for target in targets
                for guess in GUARD_GUESSES
            )
        else:
            actions.extend(Action(card, target) for target in targets)
    return tuple(actions)


class Game:
    """Solo rules and per-seat knowledge independent of the terminal presentation."""

    def __init__(
        self,
        player_count: int,
        rng: Random | None = None,
        starting_player: int | None = None,
    ) -> None:
        if player_count not in TARGET_SCORES:
            raise ValueError("Le nombre de joueurs doit être compris entre 2 et 6.")
        if starting_player is not None and not 0 <= starting_player < player_count:
            raise ValueError("Premier joueur invalide.")
        self.rng = rng if rng is not None else Random()
        self.players = [Seat() for _ in range(player_count)]
        self.target_score = TARGET_SCORES[player_count]
        self.round_number = 0
        starter = (
            self.rng.randrange(player_count)
            if starting_player is None
            else starting_player
        )
        self._start_round(starter)

    def _start_round(self, starter: int) -> None:
        self.round_number += 1
        self.deck = [rank for rank in Rank for _ in range(CARD_COUNTS[rank])]
        self.rng.shuffle(self.deck)
        self.reserve: int | None = self.deck.pop()
        self.aside = (
            [self.deck.pop() for _ in range(3)] if len(self.players) == 2 else []
        )
        for seat in self.players:
            seat.hand = [self.deck.pop()]
            seat.discards.clear()
            seat.table_cards.clear()
            seat.eliminated = False
            seat.protected = False
            seat.spy_count = 0
        self._knowledge = Knowledge(self.players, CARD_COUNTS)
        self.current = starter
        self.phase = "draw"
        self.last_discard: int | None = None
        self.movements: list[Movement] = []
        self.round_winners: tuple[int, ...] = ()
        self.game_winners: tuple[int, ...] = ()
        self.spy_winner: int | None = None
        self.round_reason: str | None = None

    def legal_actions(self) -> tuple[Action, ...]:
        if self.phase != "play":
            return ()
        return actions_for(self.players[self.current].hand, self.current, self.players)

    def draw(self) -> int:
        player = self.players[self.current]
        if (
            self.phase != "draw"
            or not self.deck
            or not player.alive
            or len(player.hand) != 1
        ):
            raise ValueError("La pioche n’est pas disponible.")
        self._expire_handmaid()
        self._knowledge.draw(self.current)
        card = self.deck.pop()
        player.hand.append(card)
        self.phase = "play"
        return card

    def play(self, action: Action) -> Effect:
        if action not in self.legal_actions():
            raise ValueError("Ce coup n’est pas autorisé.")
        actor = self.current
        card, target, guess = action.card, action.target, action.guess
        player = self.players[actor]
        self._knowledge.play(actor, card)
        player.hand.remove(card)
        self._discard(actor, card, pile=card not in {Rank.SPY, Rank.HANDMAID})
        revealed: tuple[tuple[int, int], ...] = ()
        eliminated: tuple[int, ...] = ()
        discarded = None
        movement = Rank(card).name.lower()

        match card:
            case Rank.GUARD if target is not None and guess is not None:
                if self.players[target].hand[0] == guess:
                    self._eliminate(target)
                    eliminated = (target,)
                else:
                    player.missed_guards[guess] += 1
                    self._knowledge.guard_miss(target, guess)
            case Rank.PRIEST if target is not None:
                other = self.players[target].hand[0]
                self._knowledge.see(actor, target, other)
                revealed = ((target, other),)
            case Rank.BARON if target is not None:
                revealed, eliminated = self._baron(actor, target)
            case Rank.HANDMAID:
                player.protected = True
                player.table_cards.append(card)
            case Rank.PRINCE if target is not None:
                discarded = self._prince(target)
                if discarded == Rank.PRINCESS:
                    eliminated = (target,)
            case Rank.CHANCELLOR if self.deck:
                count = min(2, len(self.deck))
                self._knowledge.chancellor_draw(actor, count)
                player.hand.extend(self.deck.pop() for _ in range(count))
                self.phase = "chancellor"
            case Rank.KING if target is not None:
                revealed = self._king(actor, target)
            case Rank.PRINCESS:
                self._eliminate(actor)
                eliminated = (actor,)
            case _ if card in TARGETED:
                movement = "noTarget"

        self.movements.append(Movement(movement, actor, target))
        if self.phase != "chancellor":
            self._end_turn()
        return Effect(actor, card, target, guess, revealed, eliminated, discarded)

    def _discard(self, seat: int, card: int, *, pile: bool = False) -> None:
        player = self.players[seat]
        player.discards.append(card)
        if card == Rank.SPY:
            player.spy_count += 1
            if not pile:
                player.table_cards.append(card)
        if pile:
            self.last_discard = card

    def _eliminate(
        self, seat: int, *, pile: bool = False, revealed: int | None = None
    ) -> None:
        player = self.players[seat]
        if player.hand:
            revealed = player.hand[0]
        for card in player.hand:
            self._discard(seat, card, pile=pile)
        self._knowledge.forget(seat, revealed)
        player.hand.clear()
        player.eliminated = True
        player.protected = False

    def _expire_handmaid(self) -> None:
        player = self.players[self.current]
        if player.protected:
            player.protected = False
            if Rank.HANDMAID in player.table_cards:
                player.table_cards.remove(Rank.HANDMAID)
                self.last_discard = Rank.HANDMAID

    def _baron(
        self, actor: int, target: int
    ) -> tuple[tuple[tuple[int, int], ...], tuple[int, ...]]:
        own, other = (self.players[i].hand[0] for i in (actor, target))
        self._knowledge.see(actor, target, other)
        self._knowledge.see(target, actor, own)
        loser = None
        if own != other:
            loser = actor if own < other else target
        self._knowledge.compare(actor, target, loser, min(own, other))
        if loser is not None:
            self._eliminate(loser, pile=True)
        return ((actor, own), (target, other)), (() if loser is None else (loser,))

    def _prince(self, target: int) -> int:
        recipient = self.players[target]
        discarded = recipient.hand.pop()
        self._discard(target, discarded, pile=discarded != Rank.SPY)
        if discarded == Rank.PRINCESS:
            self._eliminate(target, revealed=discarded)
        elif self.deck:
            self._knowledge.replace(target, discarded)
            recipient.hand.append(self.deck.pop())
        else:
            self._knowledge.forget(target, discarded)
            assert (
                self.reserve is not None
            )  # The first use of the reserve also ends the round.
            recipient.hand.append(self.reserve)
            self.reserve = None
        return discarded

    def _king(self, actor: int, target: int) -> tuple[tuple[int, int], ...]:
        first, second = self.players[actor], self.players[target]
        own, other = first.hand[0], second.hand[0]
        self._knowledge.swap(actor, target)
        first.hand, second.hand = second.hand, first.hand
        self._knowledge.see(actor, target, own)
        self._knowledge.see(target, actor, other)
        return (actor, own), (target, other)

    def resolve_chancellor(self, keep_index: int, bottom_order: Sequence[int]) -> None:
        if self.phase != "chancellor":
            raise ValueError("Le Chancelier n’est pas en cours.")
        player = self.players[self.current]
        hand = player.hand
        returned_indices = tuple(bottom_order)
        expected = set(range(len(hand))) - {keep_index}
        if not 0 <= keep_index < len(hand) or (
            len(returned_indices) != len(expected) or set(returned_indices) != expected
        ):
            raise ValueError("Choix de carte ou ordre de remise invalide.")
        returned = [hand[index] for index in returned_indices]
        self._knowledge.chancellor_return(self.current, len(self.deck), returned)
        # Draws pop from the end of the deck; the first returned card is drawn first.
        self.deck[:0] = reversed(returned)
        player.hand = [hand[keep_index]]
        self._end_turn()

    def _end_turn(self) -> None:
        active = tuple(i for i, seat in enumerate(self.players) if not seat.eliminated)
        if len(active) == 1 or not self.deck:
            self._finish_round(active)
            return
        self.current = min(
            active, key=lambda i: (i - self.current - 1) % len(self.players)
        )
        self.phase = "draw"
        self._expire_handmaid()

    def _finish_round(self, active: tuple[int, ...]) -> None:
        self.round_reason = "last_player" if len(active) == 1 else "deck_empty"
        best = max(self.players[i].hand[0] for i in active)
        self.round_winners = tuple(i for i in active if self.players[i].hand[0] == best)
        for winner in self.round_winners:
            self.players[winner].favor += 1
        spies = [i for i in active if self.players[i].spy_count]
        if len(spies) == 1:
            self.spy_winner = spies[0]
            self.players[self.spy_winner].favor += 1
        self.game_winners = tuple(
            i for i, seat in enumerate(self.players) if seat.favor >= self.target_score
        )
        self.phase = "game_over" if self.game_winners else "round_over"

    def next_round(self) -> None:
        if self.phase != "round_over":
            raise ValueError("La manche suivante n’est pas disponible.")
        self._start_round(self.rng.choice(self.round_winners))

    def observation(self) -> Observation:
        observer = self.current
        learned = self._knowledge.view(observer)
        return Observation(
            actor=observer,
            phase=self.phase,
            hand=tuple(self.players[observer].hand),
            actions=self.legal_actions(),
            players=tuple(
                ObservedSeat(
                    i,
                    p.alive,
                    p.protected,
                    bool(p.spy_count),
                    p.favor,
                    tuple(p.discards),
                )
                for i, p in enumerate(self.players)
            ),
            deck_count=len(self.deck),
            target_score=self.target_score,
            known_hands=learned.known_hands,
            known_deck=learned.known_deck,
            excluded=learned.excluded,
            weights=learned.weights,
            movements=tuple(self.movements),
            exposed_to=learned.exposed_to,
            guard_habits={
                i: tuple(p.missed_guards)
                for i, p in enumerate(self.players)
                if i != observer and any(p.missed_guards)
            },
            equal_hands=learned.equal_hands,
            has_reserve=self.reserve is not None,
        )
