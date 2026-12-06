"""Expert policy based on the Love Letter site's version 20 strategy.

The policy's input is a single seat's observation, the same perspective a
player has at the table. Hypothetical deals use the physical card counts.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from functools import cache
from random import Random, random

from loveletter.engine import (
    CARD_COUNTS,
    GUARD_GUESSES,
    Action,
    Observation,
    Rank,
    actions_for,
)

_RANKS = range(len(CARD_COUNTS))
_RETENTION = (0.48, 0.50, 0.60, 0.68, 0.86, 1.03, 1.20, 1.35, 1.85, 2.30)
_ChancellorChoice = tuple[int, tuple[int, ...]]


def _mean(distribution: Sequence[float], value: Callable[[int], float]) -> float:
    return sum(
        chance * value(rank) for rank, chance in enumerate(distribution) if chance
    )


def _normalize(values: Sequence[float]) -> list[float]:
    mass = sum(values)
    return [value / mass if mass else 0.0 for value in values]


def _certain(rank: int) -> list[float]:
    return [float(card == rank) for card in _RANKS]


def _best[Option](
    scored: Sequence[tuple[Option, float]],
    random_draw: Callable[[], float],
    tolerance: float = 1e-8,
) -> Option:
    best = max(value for _, value in scored)
    finalists = [option for option, value in scored if value >= best - tolerance]
    return finalists[int(random_draw() * len(finalists))]


def _unseen_counts(view: Observation) -> list[int]:
    counts = list(CARD_COUNTS)
    for seat in view.players:
        for card in seat.discard:
            counts[card] -= 1
    for card in (*view.hand, *view.visible_aside):
        counts[card] -= 1
    return counts


def _deal_marginals(cards: list[int], weights: list[list[float]]) -> list[list[float]]:
    """Assign distinct physical copies to the unknown seats simultaneously."""
    full = (1 << len(weights)) - 1
    suffix = [[0.0] * (full + 1) for _ in range(len(cards) + 1)]
    suffix[-1][full] = 1.0
    for index in range(len(cards) - 1, -1, -1):
        rank = cards[index]
        next_row = suffix[index + 1]
        for occupied in range(full + 1):
            suffix[index][occupied] = next_row[occupied] + sum(
                weight[rank] * next_row[occupied | (1 << seat)]
                for seat, weight in enumerate(weights)
                if not occupied & (1 << seat)
            )
    marginals = [[0.0] * len(_RANKS) for _ in weights]
    mass = suffix[0][0]
    if not mass:
        return marginals

    prefix = [1.0] + [0.0] * full
    for index, rank in enumerate(cards):
        next_prefix = prefix.copy()
        for occupied, prefix_weight in enumerate(prefix):
            if not prefix_weight:
                continue
            for seat, weight in enumerate(weights):
                bit = 1 << seat
                if occupied & bit:
                    continue
                combined = prefix_weight * weight[rank]
                new_mask = occupied | bit
                next_prefix[new_mask] += combined
                marginals[seat][rank] += combined * suffix[index + 1][new_mask] / mass
        prefix = next_prefix
    return marginals


@dataclass(slots=True)
class _Beliefs:
    hands: dict[int, list[float]]
    weights: dict[int, list[float]]
    unseen_draw: list[float]
    view: Observation

    def draw_at(self, position: int) -> list[float]:
        known = self.view.known_deck.get(position)
        return self.unseen_draw if known is None else _certain(known)


def _beliefs(view: Observation) -> _Beliefs:
    counts = _unseen_counts(view)
    for card in view.known_deck.values():
        counts[card] -= 1
    hands: dict[int, list[float]] = {}
    unknown: list[int] = []
    for seat in view.players:
        if not seat.alive or seat.id == view.actor:
            continue
        known = view.known_hands.get(seat.id)
        if known is None:
            unknown.append(seat.id)
        else:
            hands[seat.id] = _certain(known)
            counts[known] -= 1

    retained = [0] * len(view.players)
    for move in view.movements:
        retained[move.actor] = min(3, retained[move.actor] + 1)
        if move.type == "chancellor":
            retained[move.actor] = 3
        elif move.type == "prince" and move.target is not None:
            retained[move.target] = 0
        elif move.type == "king" and move.target is not None:
            retained[move.actor], retained[move.target] = (
                retained[move.target],
                retained[move.actor],
            )
    weights = {
        seat: [
            0.0
            if rank in view.excluded.get(seat, ())
            else view.weights.get(seat, (1.0,) * len(_RANKS))[rank]
            * _RETENTION[rank] ** min(1.7, retained[seat] * 0.75)
            for rank in _RANKS
        ]
        for seat in unknown
    }
    cards = [rank for rank in _RANKS for _ in range(max(0, counts[rank]))]
    for seat, marginal in zip(
        unknown, _deal_marginals(cards, list(weights.values())), strict=True
    ):
        hands[seat] = (
            marginal
            if sum(marginal)
            else _normalize(
                [
                    max(0, count) * weights[seat][rank]
                    for rank, count in enumerate(counts)
                ]
            )
        )
    unseen = [
        max(0.0, count - sum(hands[seat][rank] for seat in unknown))
        for rank, count in enumerate(counts)
    ]
    return _Beliefs(hands, weights, _normalize(unseen), view)


def _credible_actions(
    view: Observation,
    model: _Beliefs,
    *,
    final: bool = False,
) -> list[Action]:
    eligible = [
        action
        for action in view.actions
        if action.guess is not None
        and action.target is not None
        and model.hands[action.target][action.guess] > 1e-10
    ]
    credible = set(eligible)
    credible_targets = {action.target for action in eligible}
    return [
        action
        for action in view.actions
        if (not final or action.card != Rank.PRINCESS)
        and (
            action.guess is None
            or action in credible
            or (final and action.target not in credible_targets)
            or not credible
        )
    ]


def _blind_guard_risks(guesses: Sequence[int]) -> list[float]:
    # Eight prior observations soften small samples of missed guesses.
    sample_count = sum(guesses)
    return [
        0.0
        if rank == Rank.GUARD
        else min(0.65, (8 * 0.085 + guesses[rank]) / (8 + sample_count))
        for rank in _RANKS
    ]


def _expert_play(
    view: Observation, model: _Beliefs, random_draw: Callable[[], float]
) -> Action:
    me = view.players[view.actor]
    rivals = [seat for seat in view.players if seat.alive and seat.id != view.actor]
    next_seats = [
        index
        for offset in range(1, len(view.players))
        if view.players[index := (view.actor + offset) % len(view.players)].alive
    ]
    before_my_turn = next_seats[: view.deck_count]
    alive_count = len(rivals) + 1
    deck = view.deck_count
    draw = model.draw_at(0)
    upcoming = [model.draw_at(position) for position in range(alive_count)]
    mean_draw = _mean(draw, lambda rank: rank / 9)
    cdf = {
        seat.id: [sum(model.hands[seat.id][: rank + 1]) for rank in _RANKS]
        for seat in rivals
    }
    urgency = {
        seat.id: 1
        + (
            0.55
            if seat.score >= view.target_score - 1
            else 0.2 * seat.score / view.target_score
        )
        + 0.25 * seat.spy
        for seat in rivals
    }
    blind_risk = {
        seat.id: _blind_guard_risks(view.guard_habits.get(seat.id, (0,) * len(_RANKS)))
        for seat in rivals
    }
    future_bonus = {
        1: 0.32
        * max(
            (model.hands[seat.id][rank] for seat in rivals for rank in GUARD_GUESSES),
            default=0.0,
        ),
        Rank.HANDMAID: 0.11,
        Rank.PRINCE: 0.24
        * max((model.hands[seat.id][9] for seat in rivals), default=0.0),
    }

    def outcome(
        held: int,
        target: int | None = None,
        target_rank: int | None = None,
        *,
        eliminated: bool = False,
        own_spy: bool = me.spy,
        protection: bool = False,
        remaining: int = deck,
        disclosure: str = "",
        draw_offset: int = 0,
    ) -> float:
        count = alive_count - eliminated
        stake = urgency.get(target, 1.0)
        if count == 1:
            return 1 + own_spy + 0.18 * stake
        showdown = 1.0
        other_spies = 0
        for rival in rivals:
            if rival.id == target and eliminated:
                continue
            other_spies += rival.spy
            showdown *= (
                float(held >= target_rank)
                if rival.id == target and target_rank is not None
                else cdf[rival.id][held]
            )
        ending = remaining == 0
        future_turns = remaining // count
        weight = 1.0 if ending else 0.62 / (1 + 0.7 * future_turns)
        future = (0.52 + 0.92 * held / 9) / count
        if future_turns:
            future += future_bonus.get(held, 0.0)
        equity = weight * showdown + (1 - weight) * future
        if own_spy:
            if other_spies:
                equity += 0 if ending else 0.20 / other_spies
            else:
                equity += 1 if ending else 0.83

        survival = 1.0
        if not protection and not ending:
            turns = [seat for seat in next_seats if not (eliminated and seat == target)]
            for turn, seat in enumerate(turns[:remaining]):
                exact = target_rank if seat == target else None
                hand = model.hands[seat] if exact is None else _certain(exact)
                next_draw = upcoming[draw_offset + turn]
                exposed = seat in view.exposed_to and view.hand[0] == held
                if disclosure == "swap":
                    exposed = seat == target
                elif disclosure == "new":
                    exposed = False
                guard = 0.0
                if held != Rank.GUARD:
                    guard = (0.88 if exposed else blind_risk[seat][held]) * (
                        hand[Rank.GUARD]
                        + next_draw[Rank.GUARD] * (1 - hand[Rank.GUARD])
                    )
                prince = 0.0
                if held == Rank.PRINCESS:
                    prince = (0.90 if exposed else 0.42) * (
                        hand[Rank.PRINCE] * (1 - next_draw[Rank.COUNTESS])
                        + next_draw[Rank.PRINCE]
                        * (1 - hand[Rank.PRINCE] - hand[Rank.COUNTESS])
                    )
                baron = 0.65 * (
                    hand[Rank.BARON] * sum(next_draw[held + 1 :])
                    + next_draw[Rank.BARON] * sum(hand[held + 1 :])
                )
                exposure = min(1.0, 1.7 / (count - 1))
                survival *= 1 - min(0.85, (guard + prince + baron) * exposure)
        value = survival * equity
        if eliminated and target is not None:
            value += 0.15 * stake + 0.12 * view.players[target].spy
        if protection and not ending:
            value += 0.10 * min(3, len(before_my_turn))
        if ending and target_rank is not None and not eliminated and target_rank > held:
            value -= 0.12 * stake
        return value

    def score(action: Action) -> float:
        card, target = action.card, action.target
        held = view.hand[Rank.GUARD] if view.hand[0] == card else view.hand[0]
        if card == Rank.PRINCESS:
            value = -3.0
        elif card == Rank.SPY:
            value = outcome(held, own_spy=True)
        elif card == Rank.HANDMAID:
            value = outcome(held, protection=True)
        elif card == Rank.CHANCELLOR and deck:
            pool = deck + _reserve_slots(view) - len(view.known_deck)
            second = model.draw_at(1)
            scores = [outcome(rank, disclosure="new") for rank in _RANKS]

            def after_first(rank: int) -> float:
                first = max(scores[held], scores[rank])
                if deck == 1:
                    return first
                distribution = second
                if 0 not in view.known_deck and 1 not in view.known_deck and pool >= 2:
                    distribution = _normalize(
                        [
                            max(0.0, chance * pool - (other == rank))
                            for other, chance in enumerate(second)
                        ]
                    )
                return _mean(distribution, lambda other: max(first, scores[other]))

            value = _mean(draw, after_first) + 0.035
        elif target is None:
            value = outcome(held)
        elif card == Rank.PRINCE and target == view.actor:
            value = (
                -3.0
                if held == Rank.PRINCESS
                else _mean(
                    draw,
                    lambda rank: outcome(
                        rank,
                        own_spy=me.spy or held == Rank.SPY,
                        remaining=max(0, deck - 1),
                        disclosure="new",
                        draw_offset=1,
                    ),
                )
            )
        else:
            dist, stake = model.hands[target], urgency[target]
            if card == Rank.GUARD and action.guess is not None:
                guess = action.guess
                baseline = _mean(dist, lambda rank: outcome(held, target, rank))
                gain = outcome(held, target, eliminated=True) - outcome(
                    held, target, guess
                )
                value = baseline + dist[guess] * (gain + 0.10 * stake)
            elif card == Rank.PRIEST:
                value = outcome(held, target) + (1 - max(dist)) * (
                    0.15 if deck >= alive_count else 0.01
                )
            elif card == Rank.BARON:
                value = _mean(
                    dist,
                    lambda rank: (
                        -0.13 * stake
                        if held < rank
                        else outcome(held, target, rank, eliminated=held > rank)
                        + 0.10 * stake * (held > rank)
                    ),
                )
            elif card == Rank.PRINCE:
                replacement = _mean(
                    draw,
                    lambda rank: outcome(
                        held,
                        target,
                        rank,
                        remaining=max(0, deck - 1),
                        draw_offset=1,
                    ),
                )
                value = _mean(
                    dist,
                    lambda rank: (
                        outcome(held, target, eliminated=True) + 0.12 * stake
                        if rank == Rank.PRINCESS
                        else replacement
                        + (rank / 9 - mean_draw) * 0.21 * stake
                        - 0.42 * (rank == Rank.SPY and not view.players[target].spy)
                    ),
                )
            else:
                value = _mean(
                    dist,
                    lambda rank: (
                        outcome(rank, target, held, disclosure="swap")
                        + (rank - held) / 9 * 0.20 * stake
                        - 0.09 * (rank != Rank.GUARD and target in before_my_turn)
                    ),
                )
        return value

    scored = [(action, score(action)) for action in _credible_actions(view, model)]
    return _best(scored, random_draw)


def _reserve_slots(view: Observation) -> int:
    aside = 3 if len(view.players) == 2 else 0
    return int(view.has_reserve) + aside - len(view.visible_aside)


@cache
def _favor_race(scores: tuple[int, ...], goal: int) -> float:
    """Approximate future rounds as an equal chance to earn each favor."""
    return sum(
        float(seat == 0)
        if score == goal - 1
        else _favor_race(
            scores[:seat] + (score + 1,) + scores[seat + 1 :],
            goal,
        )
        for seat, score in enumerate(scores)
    ) / len(scores)


def _match_chance(view: Observation) -> Callable[[tuple[int, ...], int], float]:
    @cache
    def chance(winners: tuple[int, ...], spy: int) -> float:
        scores = tuple(
            seat.score + (seat.id in winners) + (seat.id == spy)
            for seat in view.players
        )
        finishers = tuple(
            seat for seat, score in enumerate(scores) if score >= view.target_score
        )
        if finishers:
            return (view.actor in finishers) / len(finishers)
        rotated = scores[view.actor :] + scores[: view.actor]
        return _favor_race(rotated, view.target_score)

    return chance


@dataclass(slots=True)
class _FinalAction:
    action: Action
    kept: int
    equity: float = 0.0
    secondary: float = 0.0
    hits: float = 0.0


def _final_options(view: Observation, model: _Beliefs) -> list[_FinalAction]:
    first, second = view.hand
    return [
        _FinalAction(action, second if action.card == first else first)
        for action in _credible_actions(view, model, final=True)
    ]


def _score_final(
    option: _FinalAction,
    view: Observation,
    hands: list[int],
    reserve: int,
    weight: float,
    chance: Callable[[tuple[int, ...], int], float],
) -> None:
    card, target = option.action.card, option.action.target
    actor = view.actor
    own = option.kept
    rival = own if target == actor else hands[target] if target is not None else -1
    new_spy = actor if card == Rank.SPY else -1
    if target is not None:
        if card == Rank.GUARD and rival == option.action.guess:
            rival = -1
            option.hits += weight
        elif card == Rank.BARON:
            if own < rival:
                own = -1
            elif own > rival:
                rival = -1
        elif card == Rank.PRINCE:
            if rival == Rank.SPY:
                new_spy = target
            rival = -1 if rival == Rank.PRINCESS else reserve
            if target == actor:
                own = rival
        elif card == Rank.KING:
            own, rival = rival, own

    surviving = {
        seat.id: rank
        for seat in view.players
        if (
            rank := own
            if seat.id == actor
            else rival
            if seat.id == target
            else hands[seat.id]
        )
        >= 0
    }
    highest = max(surviving.values(), default=-1)
    winners = tuple(seat for seat, rank in surviving.items() if rank == highest)
    spies = [seat for seat in surviving if view.players[seat].spy or seat == new_spy]
    spy = spies[0] if len(spies) == 1 else -1
    option.equity += weight * chance(winners, spy)
    option.secondary += weight * (
        (actor in winners) + (spy == actor) + 0.1 * (own >= 0)
    )


def _last_play(
    view: Observation, model: _Beliefs, random_draw: Callable[[], float]
) -> Action | None:
    if not 1 <= view.target_score <= 6:
        return None
    counts = _unseen_counts(view)
    hands = [-1] * len(view.players)
    unknown = []
    for seat in view.players:
        if not seat.alive or seat.id == view.actor:
            continue
        known = view.known_hands.get(seat.id)
        if known is None:
            unknown.append(seat.id)
        else:
            hands[seat.id] = known
            counts[known] -= 1
    reserve_slots = _reserve_slots(view)
    if min(counts) < 0 or sum(counts) != reserve_slots + len(unknown):
        return None
    options = _final_options(view, model)
    if len(options) < 2:
        return options[0].action if options else None
    chance = _match_chance(view)
    total = 0.0

    def deal(seat_index: int, weight: float) -> None:
        nonlocal total
        if seat_index < len(unknown):
            seat = unknown[seat_index]
            for rank in _RANKS:
                prior = model.weights[seat][rank]
                if counts[rank] and prior and model.hands[seat][rank]:
                    branch = weight * counts[rank] * prior
                    counts[rank] -= 1
                    hands[seat] = rank
                    deal(seat_index + 1, branch)
                    counts[rank] += 1
            return
        if any(len({hands[seat] for seat in group}) > 1 for group in view.equal_hands):
            return
        total += weight
        for option in options:
            if option.action.card == Rank.PRINCE and reserve_slots:
                for rank, count in enumerate(counts):
                    if count:
                        _score_final(
                            option,
                            view,
                            hands,
                            rank,
                            weight * count / reserve_slots,
                            chance,
                        )
            else:
                _score_final(option, view, hands, -1, weight, chance)

    deal(0, 1.0)
    if not total:
        return None
    can_hit = any(option.hits for option in options)
    viable = [
        option
        for option in options
        if option.action.guess is None or option.hits or not can_hit
    ]
    best_equity = max(option.equity for option in viable)
    tolerance = 1e-10 * total
    tied = [option for option in viable if option.equity >= best_equity - tolerance]
    best_secondary = max(option.secondary + 0.01 * option.hits for option in tied)
    finalists = [
        option.action
        for option in tied
        if option.secondary + 0.01 * option.hits >= best_secondary - tolerance
    ]
    return finalists[int(random_draw() * len(finalists))]


def _duel(
    view: Observation,
    model: _Beliefs,
    random_draw: Callable[[], float],
) -> Action | _ChancellorChoice | None:
    """Evaluate the last rival move using the facts that rival can observe."""
    actor = view.actor
    me = view.players[actor]
    rival = next(seat for seat in view.players if seat.alive and seat.id != actor)
    resolving = view.phase == "chancellor"
    slots = _reserve_slots(view)
    counts = _unseen_counts(view)
    if (
        not 1 <= view.target_score <= 6
        or min(counts) < 0
        or sum(counts) != slots + (1 if resolving else 2)
    ):
        return None
    chance = _match_chance(view)
    options = _final_options(view, model) if not resolving else []
    chancellor_options = [(keep, (1 - keep,)) for keep in range(2)] if resolving else []
    if not resolving and len(options) < 2:
        return options[0].action if options else None

    def result(own: int, enemy: int, own_spy: bool, rival_spy: bool) -> float:
        high = max(own, enemy)
        winners = tuple(
            seat
            for seat, rank in (
                (actor, own),
                (rival.id, enemy),
            )
            if rank >= 0 and rank == high
        )
        our_bonus = own_spy and own >= 0
        their_bonus = rival_spy and enemy >= 0
        spy = -1 if our_bonus == their_bonus else actor if our_bonus else rival.id
        return chance(winners, spy)

    @cache
    def optimal_reply(
        played: int, enemy: int, drawn: int, revealed: int | None
    ) -> Action | None:
        players = tuple(
            replace(
                seat,
                protected=played == Rank.HANDMAID,
                spy=me.spy or played == Rank.SPY,
                discard=(*seat.discard, played) if played >= 0 else seat.discard,
            )
            if seat.id == actor
            else replace(seat, protected=False)
            if seat.id == rival.id
            else seat
            for seat in view.players
        )
        hand = (enemy, drawn)
        rival_view = replace(
            view,
            actor=rival.id,
            phase="play",
            players=players,
            hand=hand,
            deck_count=0,
            actions=actions_for(hand, rival.id, players),
            known_hands={actor: revealed} if revealed is not None else {},
            known_deck={},
            excluded={},
            weights={},
            equal_hands=(),
            exposed_to=(),
        )
        # A fixed tie-break makes the estimated opponent's reply stable.
        return _last_play(rival_view, _beliefs(rival_view), lambda: 0.5)

    def reply(
        played: int,
        held: int,
        enemy: int,
        drawn: int,
        reserve: Sequence[float],
        revealed: bool = False,
    ) -> float | None:
        action = optimal_reply(played, enemy, drawn, held if revealed else None)
        if action is None:
            return None
        card = action.card
        kept = drawn if card == enemy else enemy
        spy = me.spy or played == Rank.SPY
        if action.target == actor:
            if card == Rank.GUARD and action.guess == held:
                return result(-1, kept, spy, rival.spy)
            if card == Rank.BARON and kept != held:
                return result(
                    held if held > kept else -1,
                    kept if kept > held else -1,
                    spy,
                    rival.spy,
                )
            if card == Rank.KING:
                return result(kept, held, spy, rival.spy)
        if card == Rank.PRINCE:
            self_targeted = action.target == rival.id
            discarded = kept if self_targeted else held
            if discarded == Rank.PRINCESS:
                return result(
                    held if self_targeted else -1,
                    -1 if self_targeted else kept,
                    spy,
                    rival.spy,
                )
            return _mean(
                reserve,
                lambda rank: result(
                    held if self_targeted else rank,
                    rank if self_targeted else kept,
                    spy or (not self_targeted and held == Rank.SPY),
                    rival.spy or (self_targeted and kept == Rank.SPY),
                ),
            )
        return result(held, kept, spy, rival.spy or card == Rank.SPY)

    known_top = view.known_deck.get(0)
    chancellor_scores = [0.0, 0.0]
    by_draw: dict[Action, list[list[float]]] = {}
    total = 0.0
    for enemy, enemy_chance in enumerate(model.hands[rival.id]):
        if not enemy_chance or not counts[enemy]:
            continue
        remaining = counts.copy()
        remaining[enemy] -= 1
        possibilities = (
            (None,)
            if resolving
            else (
                (known_top,)
                if known_top is not None
                else tuple(rank for rank in _RANKS if remaining[rank])
            )
        )
        for drawn in possibilities:
            if drawn is not None and not remaining[drawn]:
                continue
            weight = enemy_chance
            if drawn is not None and known_top is None:
                weight *= remaining[drawn] / (slots + 1)
            reserve = _normalize(
                [count - (rank == drawn) for rank, count in enumerate(remaining)]
            )
            total += weight
            if drawn is None:
                for keep, order in chancellor_options:
                    value = reply(
                        -1, view.hand[keep], enemy, view.hand[order[0]], reserve
                    )
                    if value is None:
                        return None
                    chancellor_scores[keep] += weight * value
                continue

            for option in options:
                action, kept = option.action, option.kept
                card, target = action.card, action.target
                if card == Rank.GUARD and action.guess == enemy:
                    value = result(kept, -1, me.spy, rival.spy)
                elif card == Rank.BARON and target is not None and kept != enemy:
                    value = result(
                        kept if kept > enemy else -1,
                        enemy if enemy > kept else -1,
                        me.spy,
                        rival.spy,
                    )
                elif card == Rank.PRINCE:
                    self_targeted = target == actor
                    value = result(
                        (-1 if kept == Rank.PRINCESS else drawn)
                        if self_targeted
                        else kept,
                        enemy
                        if self_targeted
                        else -1
                        if enemy == Rank.PRINCESS
                        else drawn,
                        me.spy or (self_targeted and kept == Rank.SPY),
                        rival.spy or (not self_targeted and enemy == Rank.SPY),
                    )
                elif card == Rank.CHANCELLOR:
                    # The real chooser will know the draw, never the rival's hand.
                    plan_values = by_draw.setdefault(
                        action, [[0.0, 0.0] for _ in _RANKS]
                    )
                    for index, (retained, returned) in enumerate(
                        ((kept, drawn), (drawn, kept))
                    ):
                        value = reply(6, retained, enemy, returned, reserve)
                        if value is None:
                            return None
                        plan_values[drawn][index] += weight * value
                    continue
                elif card == Rank.KING and target is not None:
                    value = reply(card, enemy, kept, drawn, reserve, True)
                else:
                    revealed = (card == Rank.BARON and target is not None) or (
                        rival.id in view.exposed_to
                        and view.hand[0] == kept
                        and card != kept
                    )
                    value = reply(card, kept, enemy, drawn, reserve, revealed)
                if value is None:
                    return None
                option.equity += weight * value

    if not total:
        return None
    if resolving:
        return _best(
            list(zip(chancellor_options, chancellor_scores, strict=True)),
            random_draw,
            1e-10,
        )
    for option in options:
        if option.action in by_draw:
            option.equity = sum(max(scores) for scores in by_draw[option.action])
    return _best(
        [(option.action, option.equity) for option in options], random_draw, 1e-10
    )


def choose_action(view: Observation, rng: Random | None = None) -> Action:
    """Choose one legal play using the expert policy."""
    random_draw = rng.random if rng is not None else random
    model = _beliefs(view)
    if view.deck_count == 0:
        exact = _last_play(view, model, random_draw)
        if exact is not None:
            return exact
    if view.deck_count == 1 and len(model.hands) == 1:
        duel = _duel(view, model, random_draw)
        if isinstance(duel, Action):
            return duel
    return _expert_play(view, model, random_draw)


def choose_chancellor(
    view: Observation, rng: Random | None = None
) -> _ChancellorChoice:
    """Choose a hand index and the indices to return in future draw order."""
    random_draw = rng.random if rng is not None else random
    model = _beliefs(view)
    rivals = [seat for seat in view.players if seat.alive and seat.id != view.actor]
    if view.deck_count == 0 and len(view.hand) == 2 and len(rivals) == 1:
        duel = _duel(view, model, random_draw)
        if isinstance(duel, tuple):
            return duel
    actor = view.players[view.actor]
    finish_soon = view.deck_count < len(rivals) + 1
    known_target = any(
        view.known_hands.get(rival.id, Rank.GUARD) != Rank.GUARD for rival in rivals
    )
    scored = []
    for keep, rank in enumerate(view.hand):
        value = float(rank)
        if not finish_soon:
            if rank == Rank.SPY and not actor.spy:
                value += 4.1
            if rank == Rank.GUARD and known_target:
                value += 4.7
            if rank == Rank.PRINCESS and view.exposed_to:
                value -= 1.4
        order = sorted(
            (i for i in range(len(view.hand)) if i != keep), key=view.hand.__getitem__
        )
        if len(order) == 2 and view.deck_count % (len(rivals) + 1) == len(rivals):
            order.reverse()
        scored.append(((keep, tuple(order)), value))
    return _best(scored, random_draw)
