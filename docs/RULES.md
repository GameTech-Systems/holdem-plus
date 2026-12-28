# Hold'em Plus: rules as the engine plays them

This is the written form of what `betting_state_machine.py`, `orchestrator.py`, `side_pots.py` and
`hand_evaluator.py` do, with the test that pins each rule that has a choice in it. Where this file and the code
disagree, the code is what runs: fix one of them.

## Dealing

1. Each player gets two hole cards. Preflop betting.
2. Burn, then the flop (three community cards).
3. Burn, then one **plus card** (a third hole card) to each player still in the hand. Folded players get none.
4. Burn, the turn card face down. Burn, the river card face down. The deck is now set.
5. Flop betting. Turn card turned up, turn betting. River card turned up, river betting.
6. Showdown: best five of eight (three hole cards and five community cards), any combination.

Hand rankings are Texas Hold'em's. When no more betting is possible the board runs out.

## Betting (no limit)

- A bet is at least the big blind; a raise is at least the last full bet or raise. A player may always go all in.
- A raise needs somebody who can answer it: when everyone else in the hand is all in, a player may only call or fold.
- An all in for **less than a full bet or raise does not reopen the betting**: players who had already acted may
  only call or fold. This is the same for an opening all in below the big blind, sent as `BET` or as `ALL_IN`
  (TDA Rule 49).
- A **big blind posted short** does not lower the price: others still call the full big blind and raise to at
  least two. A player is never asked to act once everyone else in the hand is all in and already matched.
- Chips nobody called go back to the bettor. They are not counted as part of the pot won.

Known gap: several short all ins that together add up to a full raise do not reopen the betting (TDA says they
do).

## Pots

- Side pots by the amounts committed; folded players' chips stay in the pots they reached.
- Tied hands split each pot. A chip that cannot be split goes to the first tied winner to the left of the button.

## Tournament

- Blinds start at 1/2, then 2/4, 3/6, 4/8, 5/10, then double each level. Fifteen minutes a level; a level takes
  effect on the next hand dealt.
- **Dead button** (TDA Rules 34 and 36): the big blind moves to the next occupied seat each hand, so nobody skips
  it or pays it twice running. The small blind is the seat that just paid the big blind, and is dead if that player
  has gone. The button is the seat that just had the small blind, even if it is empty. Heads-up, the button posts
  the small blind.
- A blind that puts a player all in can end the betting before anyone acts; the hand is settled and the next one
  dealt straight away.
- Players busting on the same hand are placed by the stack they started it with: the smaller stack finishes lower.
  Equal stacks are ordered by player id, not tied.
- With several tables, nobody is moved off a table while its hand is being played.

## Rabbit Runner

- Only after **folding on the turn**, in a hand that ends before the river is turned up. (After a river fold, or when
  the others play on to the river, that card is already face up.)
- The card is shown only to the player who paid. The hand history says who paid, not what they saw.
- The fee is one small blind of the hand folded, paid from the player's chips as they are now, even if the next
  hand has been dealt. It is refused if it would take the last chip behind while the player is still in that next
  hand.
- The demo is play money, so the fee is in chips. It never changes a result.
