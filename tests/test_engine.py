import unittest
from collections import Counter
from dataclasses import replace
from random import Random

from loveletter.engine import Action, Game
from loveletter.strategy import choose_action, choose_chancellor


class GameTests(unittest.TestCase):
    def at_play(
        self,
        hand: list[int],
        opponent: int,
        deck: tuple[int, ...] = (2,),
        reserve: int = 4,
    ) -> Game:
        game = Game(2, Random(0))
        game.current = 0
        game.phase = "play"
        game.players[0].hand = hand.copy()
        game.players[1].hand = [opponent]
        game.deck = list(deck)
        game.reserve = reserve
        return game

    def test_duel_deal(self):
        game = Game(2, Random(0))

        self.assertEqual(len(game.deck), 15)
        self.assertIsNotNone(game.reserve)
        self.assertEqual(len(game.aside), 3)
        self.assertEqual(game.observation().visible_aside, ())
        self.assertEqual([len(player.hand) for player in game.players], [1, 1])
        self.check_card_counts(game)

    def test_countess_is_required_with_prince_or_king(self):
        for partner in (5, 7):
            with self.subTest(partner=partner):
                game = self.at_play([8, partner], 2)

                self.assertEqual(game.legal_actions(), (Action(8),))
                game.play(Action(8))
                self.assertEqual(game.players[0].hand, [partner])

        game = self.at_play([8, 1], 2)
        self.assertIn(Action(1, 1, 2), game.legal_actions())
        self.assertIn(Action(8), game.legal_actions())

    def test_guard_can_guess_spy_or_miss(self):
        game = self.at_play([1, 5], 0)
        self.assertNotIn(Action(1, 1, 1), game.legal_actions())
        self.assertNotIn(Action(1, 0, 0), game.legal_actions())

        effect = game.play(Action(1, 1, 0))

        self.assertEqual(effect.eliminated, (1,))
        self.assertEqual(game.players[1].hand, [])
        self.assertEqual(game.players[1].discards, [0])
        self.assertEqual(game.round_winners, (0,))
        self.assertIsNone(game.spy_winner)

        game = self.at_play([1, 5], 0)
        effect = game.play(Action(1, 1, 2))
        self.assertEqual(effect.eliminated, ())
        self.assertEqual(game.players[1].hand, [0])

    def test_priest_reports_only_the_target_card(self):
        game = self.at_play([2, 4], 9)

        effect = game.play(Action(2, 1))

        self.assertEqual(effect.revealed, ((1, 9),))
        self.assertEqual(effect.private_cards(0), ((1, 9),))
        self.assertEqual(effect.private_cards(1), ())
        self.assertEqual([seat.hand for seat in game.players], [[4], [9]])

    def test_baron_compares_the_remaining_cards(self):
        for kept, rival, eliminated in [(9, 4, (1,)), (4, 9, (0,)), (4, 4, ())]:
            with self.subTest(kept=kept, rival=rival):
                game = self.at_play([3, kept], rival)

                effect = game.play(Action(3, 1))

                self.assertEqual(effect.eliminated, eliminated)
                self.assertEqual(dict(effect.revealed), {0: kept, 1: rival})

    def test_handmaid_excludes_target_until_its_owners_next_draw(self):
        game = self.at_play([4, 5], 2, deck=(1, 0, 3))

        game.play(Action(4))
        self.assertTrue(game.players[0].protected)
        game.draw()
        self.assertIn(Action(2), game.legal_actions())
        self.assertNotIn(Action(2, 0), game.legal_actions())
        effect = game.play(Action(2))
        self.assertEqual(effect.revealed, ())

        game.draw()
        self.assertFalse(game.players[0].protected)

    def test_prince_can_target_self_and_counts_discarded_spy(self):
        game = self.at_play([4, 2], 0, deck=(6, 3, 5))
        game.play(Action(4))
        game.draw()
        self.assertNotIn(Action(5, 0), game.legal_actions())

        game.play(Action(5, 1))

        self.assertEqual(game.players[1].hand, [3])
        self.assertEqual(game.players[1].discards, [5, 0])
        self.assertEqual(game.players[1].spy_count, 1)

    def test_prince_discarding_princess_eliminates_without_replacement(self):
        game = self.at_play([5, 2], 9, deck=(6, 3))

        effect = game.play(Action(5, 1))

        self.assertEqual(effect.eliminated, (1,))
        self.assertEqual(game.players[1].discards, [9])
        self.assertEqual(game.players[1].hand, [])
        self.assertEqual(game.deck, [6, 3])

    def test_prince_uses_hidden_reserve_before_finishing_round(self):
        game = self.at_play([5, 7], 2, deck=(), reserve=9)

        game.play(Action(5, 1))

        self.assertEqual(game.players[1].hand, [9])
        self.assertIsNone(game.reserve)
        self.assertEqual(game.round_winners, (1,))

    def test_chancellor_returns_cards_in_selected_draw_order(self):
        game = self.at_play([6, 1], 3, deck=(4, 5, 7, 9))

        game.play(Action(6))
        self.assertEqual(game.phase, "chancellor")
        self.assertEqual(game.players[0].hand, [1, 9, 7])
        game.resolve_chancellor(keep_index=1, bottom_order=(2, 0))

        self.assertEqual(game.players[0].hand, [9])
        self.assertEqual(list(reversed(game.deck)), [5, 4, 7, 1])
        self.assertEqual(game.current, 1)

    def test_chancellor_works_with_fewer_than_two_draws(self):
        game = self.at_play([6, 1], 2, deck=(9,))
        game.play(Action(6))
        self.assertEqual(game.players[0].hand, [1, 9])
        game.resolve_chancellor(keep_index=0, bottom_order=(1,))
        self.assertEqual(game.players[0].hand, [1])
        self.assertEqual(game.deck, [9])

        game = self.at_play([6, 1], 2, deck=())
        game.play(Action(6))
        self.assertEqual(game.phase, "round_over")
        self.assertEqual(game.round_winners, (1,))

    def test_king_swaps_remaining_hands(self):
        game = self.at_play([7, 1], 9)

        effect = game.play(Action(7, 1))

        self.assertEqual(dict(effect.revealed), {0: 1, 1: 9})
        self.assertEqual([seat.hand for seat in game.players], [[9], [1]])

    def test_princess_eliminates_its_player(self):
        game = self.at_play([9, 8], 1)

        effect = game.play(Action(9))

        self.assertEqual(effect.eliminated, (0,))
        self.assertEqual(game.players[0].hand, [])
        self.assertEqual(game.players[0].discards, [9, 8])
        self.assertEqual(game.round_winners, (1,))

    def test_tied_hands_both_win_the_round(self):
        game = self.at_play([3, 5], 5, deck=())

        game.play(Action(3, 1))

        self.assertEqual(game.round_winners, (0, 1))
        self.assertEqual([seat.favor for seat in game.players], [1, 1])

    def test_spy_and_round_points_can_produce_two_game_winners(self):
        game = self.at_play([0, 1], 2, deck=())
        for seat in game.players:
            seat.favor = game.target_score - 1

        game.play(Action(0))

        self.assertEqual(game.spy_winner, 0)
        self.assertEqual(game.round_winners, (1,))
        self.assertEqual(game.game_winners, (0, 1))

    def test_round_winner_and_spy_bonus_can_be_the_same_player(self):
        game = self.at_play([0, 7], 2, deck=())
        game.players[0].spy_count = 1

        game.play(Action(0))

        self.assertEqual(game.spy_winner, 0)
        self.assertEqual(game.round_winners, (0,))
        self.assertEqual(game.players[0].favor, 2)

    def test_spies_played_by_two_survivors_cancel_bonus(self):
        game = self.at_play([0, 7], 2, deck=())
        game.players[1].spy_count = 1

        game.play(Action(0))

        self.assertIsNone(game.spy_winner)
        self.assertEqual(game.players[0].favor, 1)

    def test_new_round_resets_flags_and_starts_with_round_winner(self):
        game = self.at_play([9, 0], 2)
        game.players[1].protected = True
        game.players[1].spy_count = 1
        game.play(Action(9))
        prior_score = game.players[1].favor

        game.next_round()

        self.assertEqual(game.current, 1)
        self.assertEqual(game.phase, "draw")
        self.assertEqual(game.players[1].favor, prior_score)
        self.assertEqual(game.players[1].spy_count, 0)
        self.assertFalse(
            any(seat.eliminated or seat.protected for seat in game.players)
        )
        self.check_card_counts(game)

    def check_card_counts(self, game: Game):
        cards = Counter([*game.deck, *game.aside])
        if game.reserve is not None:
            cards[game.reserve] += 1
        for seat in game.players:
            cards.update(seat.hand)
            cards.update(seat.discards)
        self.assertEqual(
            cards, {0: 2, 1: 6, 2: 2, 3: 2, 4: 2, 5: 2, 6: 2, 7: 1, 8: 1, 9: 1}
        )

    def test_complete_games_preserve_card_counts(self):
        for player_count in range(2, 7):
            with self.subTest(player_count=player_count):
                game = Game(player_count, Random(player_count))
                choices = Random(100 + player_count)

                for _ in range(1000):
                    self.check_card_counts(game)
                    if game.phase == "game_over":
                        break
                    if game.phase == "round_over":
                        game.next_round()
                    elif game.phase == "draw":
                        game.draw()
                    elif game.phase == "play":
                        game.play(choices.choice(game.legal_actions()))
                    elif game.phase == "chancellor":
                        order = list(range(len(game.players[game.current].hand)))
                        choices.shuffle(order)
                        game.resolve_chancellor(
                            keep_index=order[0], bottom_order=order[1:]
                        )
                    else:
                        self.fail(f"Unknown phase {game.phase!r}")
                else:
                    self.fail("Game did not finish in 1000 transitions")

                self.assertTrue(game.game_winners)
                for winner in game.game_winners:
                    self.assertGreaterEqual(
                        game.players[winner].favor, game.target_score
                    )


class StrategyTests(unittest.TestCase):
    def test_choice_uses_same_information_after_hidden_cards_change(self):
        game = Game(2, Random(0), starting_player=0)
        game.draw()
        original_view = game.observation()
        hidden = game.players[1].hand
        different = next(i for i, card in enumerate(game.deck) if card != hidden[0])

        hidden[0], game.deck[different] = game.deck[different], hidden[0]
        game.aside[0], game.reserve = game.reserve, game.aside[0]
        new_view = game.observation()

        self.assertEqual(original_view, new_view)
        action = choose_action(original_view, Random(4))
        self.assertIn(action, original_view.actions)
        self.assertEqual(action, choose_action(new_view, Random(4)))

    def test_final_guard_uses_known_hand_when_it_is_the_winning_move(self):
        game = Game(2, Random(0), starting_player=0)
        game.phase = "play"
        game.players[0].hand = [1, 2]
        game.players[1].hand = [9]
        game.deck.clear()
        view = replace(game.observation(), known_hands={1: 9})

        action = choose_action(view, Random(4))

        self.assertEqual(action, Action(1, 1, 9))
        game.play(action)
        self.assertEqual(game.round_winners, (0,))

    def test_chancellor_bot_returns_each_unused_slot_once(self):
        game = Game(2, Random(0), starting_player=0)
        game.phase = "play"
        game.players[0].hand = [6, 1]
        game.deck = [7, 9]
        game.play(Action(6))

        keep_index, bottom_order = choose_chancellor(game.observation(), Random(4))

        self.assertEqual(sorted([keep_index, *bottom_order]), [0, 1, 2])
        game.resolve_chancellor(keep_index, bottom_order)
        self.assertEqual(len(game.players[0].hand), 1)
        self.assertEqual(len(game.deck), 2)
