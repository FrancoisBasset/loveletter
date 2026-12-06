from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from loveletter.engine import Seat


@dataclass(frozen=True, slots=True)
class Belief:
    exact: int | None = None
    excluded: frozenset[int] = frozenset()
    weights: tuple[float, ...] = ()

    def weight(self, rank: int) -> float:
        return self.weights[rank] if self.weights else 1.0


UNKNOWN = Belief()


@dataclass(frozen=True, slots=True)
class Draw:
    seat: int
    previous: Belief
    top: int | None


@dataclass(slots=True)
class Notebook:
    hands: dict[int, Belief] = field(default_factory=dict)
    deck: dict[int, int] = field(default_factory=dict)
    exposed: dict[int, int] = field(default_factory=dict)
    ties: list[tuple[int, ...]] = field(default_factory=list)
    draw: Draw | None = None

    def linked(self, seat: int) -> tuple[int, ...]:
        return next((group for group in self.ties if seat in group), (seat,))

    def unlink(self, seat: int) -> None:
        group = self.linked(seat)
        if len(group) > 1:
            self.ties.remove(group)
            remaining = tuple(i for i in group if i != seat)
            if len(remaining) > 1:
                self.ties.append(remaining)

    def take_top(self, count: int) -> int | None:
        top = self.deck.get(0)
        self.deck = {i - count: card for i, card in self.deck.items() if i >= count}
        return top


@dataclass(frozen=True, slots=True)
class LearnedView:
    known_hands: dict[int, int]
    known_deck: dict[int, int]
    excluded: dict[int, frozenset[int]]
    weights: dict[int, tuple[float, ...]]
    exposed_to: tuple[int, ...]
    equal_hands: tuple[tuple[int, ...], ...]


class Knowledge:
    """Keep distinct private notebooks behind the game's public actions."""

    def __init__(self, players: Sequence[Seat], card_counts: Sequence[int]) -> None:
        self.players = players
        self.card_counts = card_counts
        self.notebooks = [Notebook() for _ in players]

    def _belief(self, viewer: int, seat: int) -> Belief:
        return self.notebooks[viewer].hands.get(seat, UNKNOWN)

    def _set(self, viewer: int, seat: int, belief: Belief = UNKNOWN) -> None:
        hands = self.notebooks[viewer].hands
        if viewer == seat or belief == UNKNOWN:
            hands.pop(seat, None)
        else:
            hands[seat] = belief

    def _reveal_linked(self, viewer: int, seat: int, rank: int) -> None:
        for partner in self.notebooks[viewer].linked(seat):
            self._set(viewer, partner, Belief(exact=rank))

    def see(self, viewer: int, seat: int, rank: int) -> None:
        self._reveal_linked(viewer, seat, rank)
        self.notebooks[seat].exposed[viewer] = rank

    def forget(self, seat: int, discarded: int | None) -> None:
        for viewer, notebook in enumerate(self.notebooks):
            if discarded is not None:
                self._reveal_linked(viewer, seat, discarded)
            notebook.unlink(seat)
            self._set(viewer, seat)
        self.notebooks[seat].exposed.clear()

    def _exclude(self, viewer: int, seat: int, ranks: frozenset[int]) -> None:
        if viewer == seat:
            return
        for partner in self.notebooks[viewer].linked(seat):
            belief = self._belief(viewer, partner)
            if belief.exact is None:
                self._set(
                    viewer, partner, replace(belief, excluded=belief.excluded | ranks)
                )

    def guard_miss(self, seat: int, rank: int) -> None:
        excluded = frozenset({rank})
        for viewer in range(len(self.notebooks)):
            self._exclude(viewer, seat, excluded)

    def _available_copies(self, viewer: int, seats: tuple[int, ...]) -> list[int]:
        remaining = list(self.card_counts)
        for player in self.players:
            for rank in player.discards:
                remaining[rank] -= 1
        for rank in self.players[viewer].hand:
            remaining[rank] -= 1
        for rank in self.notebooks[viewer].deck.values():
            remaining[rank] -= 1
        for seat, player in enumerate(self.players):
            if seat != viewer and seat not in seats and not player.eliminated:
                exact = self._belief(viewer, seat).exact
                if exact is not None:
                    remaining[exact] -= 1
        return remaining

    def compare(
        self, actor: int, target: int, loser: int | None, revealed: int
    ) -> None:
        for viewer, notebook in enumerate(self.notebooks):
            if loser is not None:
                winner = target if loser == actor else actor
                self._exclude(viewer, winner, frozenset(range(revealed + 1)))
            elif viewer not in (actor, target):
                group = tuple(
                    dict.fromkeys((*notebook.linked(actor), *notebook.linked(target)))
                )
                notebook.ties = [
                    old for old in notebook.ties if set(old).isdisjoint(group)
                ]
                notebook.ties.append(group)
                beliefs = [self._belief(viewer, seat) for seat in group]
                exact = next(
                    (belief.exact for belief in beliefs if belief.exact is not None),
                    None,
                )
                if exact is not None:
                    self._reveal_linked(viewer, actor, exact)
                else:
                    blocked = frozenset().union(
                        *(belief.excluded for belief in beliefs),
                        {
                            rank
                            for rank, count in enumerate(
                                self._available_copies(viewer, group)
                            )
                            if count < len(group)
                        },
                    )
                    self._exclude(viewer, actor, blocked)

    def draw(self, seat: int) -> None:
        for viewer, notebook in enumerate(self.notebooks):
            top = notebook.take_top(1)
            if viewer != seat:
                notebook.draw = Draw(seat, self._belief(viewer, seat), top)
                self._set(viewer, seat)

    def play(self, seat: int, rank: int) -> None:
        from loveletter.engine import Rank

        for viewer, notebook in enumerate(self.notebooks):
            if viewer == seat:
                notebook.exposed = {
                    who: seen for who, seen in notebook.exposed.items() if seen != rank
                }
                continue
            draw = notebook.draw
            if draw is not None and draw.seat == seat:
                self._after_draw(viewer, rank, draw)
                notebook.draw = None
            if rank in (Rank.PRINCE, Rank.KING):
                self._exclude(viewer, seat, frozenset({Rank.COUNTESS}))
            elif rank == Rank.COUNTESS:
                prior = self._belief(viewer, seat)
                if prior.exact is None:
                    weights = tuple(
                        prior.weight(i) * (2.8 if i in (Rank.PRINCE, Rank.KING) else 1)
                        for i in range(len(self.card_counts))
                    )
                    self._set(viewer, seat, replace(prior, weights=weights))

    def _after_draw(self, viewer: int, rank: int, draw: Draw) -> None:
        previous, top, seat = draw.previous, draw.top, draw.seat
        played_draw = (
            (previous.exact is not None and previous.exact != rank)
            or rank in previous.excluded
            or top == rank
        )
        if played_draw:
            self._set(viewer, seat, previous)
            return
        if top is not None:
            self._reveal_linked(viewer, seat, rank)
        self.notebooks[viewer].unlink(seat)
        if top is not None:
            self._set(viewer, seat, Belief(exact=top))
        elif previous.exact is None and (previous.weights or previous.excluded):
            weights = tuple(
                0.55 if i in previous.excluded else 1 + (previous.weight(i) - 1) * 0.5
                for i in range(len(self.card_counts))
            )
            self._set(viewer, seat, Belief(weights=weights))

    def replace(self, seat: int, discarded: int) -> None:
        self.forget(seat, discarded)
        for viewer, notebook in enumerate(self.notebooks):
            top = notebook.take_top(1)
            if top is not None:
                self._set(viewer, seat, Belief(exact=top))

    def chancellor_draw(self, seat: int, count: int) -> None:
        for viewer, notebook in enumerate(self.notebooks):
            prior = self._belief(viewer, seat)
            draws = tuple(notebook.deck.get(i) for i in range(count))
            notebook.unlink(seat)
            self._set(viewer, seat)
            if viewer != seat and (
                any(rank is not None for rank in draws)
                or prior.exact is not None
                or prior.excluded
                or prior.weights
            ):
                self._infer_chancellor(viewer, seat, prior, draws)
            notebook.take_top(count)
        self.notebooks[seat].exposed.clear()

    def _infer_chancellor(
        self, viewer: int, seat: int, prior: Belief, draws: tuple[int | None, ...]
    ) -> None:
        copies = self._available_copies(viewer, (seat,))
        observed = [0] * len(self.card_counts)
        for rank in draws:
            if rank is not None:
                copies[rank] += 1
                observed[rank] += 1
        if prior.exact is not None:
            observed[prior.exact] += 1
        unseen = sum(
            max(0, n - known) for n, known in zip(copies, observed, strict=True)
        )
        unknown_draws = draws.count(None)
        weights = []
        for rank, n in enumerate(copies):
            old_weight = (
                prior.weight(rank)
                if prior.exact is None and rank not in prior.excluded
                else 0
            )
            known = observed[rank]
            weight = (
                (
                    known * max(1, unseen)
                    + max(0, n - known) * (unknown_draws + old_weight)
                )
                / n
                if n > 0
                else 0
            )
            weights.append(weight)
        possible = [rank for rank, weight in enumerate(weights) if weight > 0]
        if len(possible) == 1:
            self._set(viewer, seat, Belief(exact=possible[0]))
        elif possible:
            self._set(
                viewer,
                seat,
                Belief(
                    excluded=frozenset(range(len(weights))) - set(possible),
                    weights=tuple(weight / (len(draws) + 1) for weight in weights),
                ),
            )

    def chancellor_return(
        self, seat: int, first_position: int, ranks: Sequence[int]
    ) -> None:
        deck = self.notebooks[seat].deck
        deck.update(enumerate(ranks, start=first_position))

    def swap(self, first: int, second: int) -> None:
        for viewer, notebook in enumerate(self.notebooks):
            if viewer in (first, second):
                # The two participants see their incoming card.
                other = second if viewer == first else first
                self._reveal_linked(viewer, other, self.players[other].hand[0])
                notebook.unlink(other)
            else:
                exchanges = {first: second, second: first}
                notebook.ties = [
                    tuple(exchanges.get(seat, seat) for seat in group)
                    for group in notebook.ties
                ]
            a, b = self._belief(viewer, first), self._belief(viewer, second)
            self._set(viewer, first, b)
            self._set(viewer, second, a)
        self.notebooks[first].exposed.clear()
        self.notebooks[second].exposed.clear()

    def view(self, viewer: int) -> LearnedView:
        notebook = self.notebooks[viewer]
        known = {
            seat: belief.exact
            for seat, belief in notebook.hands.items()
            if belief.exact is not None
        }
        excluded = {
            seat: belief.excluded
            for seat, belief in notebook.hands.items()
            if belief.excluded
        }
        weights = {
            seat: belief.weights
            for seat, belief in notebook.hands.items()
            if belief.weights
        }
        for group in notebook.ties:
            possible = [
                rank
                for rank, count in enumerate(self._available_copies(viewer, group))
                if count >= len(group)
                and all(
                    rank not in excluded.get(seat, ()) and known.get(seat, rank) == rank
                    for seat in group
                )
            ]
            if len(possible) == 1:
                known.update(dict.fromkeys(group, possible[0]))
            elif possible:
                blocked = frozenset(range(len(self.card_counts))) - set(possible)
                excluded.update(dict.fromkeys(group, blocked))
        return LearnedView(
            known,
            dict(notebook.deck),
            excluded,
            weights,
            tuple(notebook.exposed),
            tuple(notebook.ties),
        )
