"""板块注册表：把各板块连起来，只负责互相引用，不含业务逻辑。"""

from .chara import CharaBoard
from .deck import DeckBoard
from .forces import ForcesBoard


def build_boards(state):
    """按依赖顺序建板块，互相注入。"""
    from ..store import StateStore

    store = StateStore(state)
    boards = {}
    boards["deck"] = DeckBoard(store, boards)
    boards["forces"] = ForcesBoard(store, boards)
    boards["chara"] = CharaBoard(store, boards)
    return boards
