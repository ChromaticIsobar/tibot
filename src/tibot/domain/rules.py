"""Current player-count rules, kept separate from board geometry."""

MAX_PLAYERS = 6
MIN_PLAYERS = 3


def alliance_player_count_is_eligible(count: int) -> bool:
    """Return whether the current cap permits an Alliance roster of this size.

    Alliance mode is intentionally defined by an even roster larger than two. The
    cap is the only current limitation and can be raised when geometry is added.
    """
    return MIN_PLAYERS <= count <= MAX_PLAYERS and count % 2 == 0
