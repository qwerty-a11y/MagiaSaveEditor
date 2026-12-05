"""板块注册表：只做互相注入，不含业务逻辑。

板块之间只通过这里的 peers 互相调用对方方法，不直接摸对方的表。
按依赖顺序构建：道具、状态、卡片、结晶无依赖；队伍/战力/角色互相需要。
"""

from ..store import StateStore
from .card import CardBoard, PieceBoard
from .chara import CharaBoard
from .deck import DeckBoard
from .forces import ForcesBoard
from .item import ItemBoard
from .progress import ProgressBoard
from .status import StatusBoard


def build_boards(state, graph=None, baseline=None, stamp=None, profile=None):
    """建全部板块。返回 {名字: 板块}。

    profile 是整棵树：分支活动的选择状态在 profile.eventBranchState，
    不在 state 里，所以 ProgressBoard 需要它。
    """
    store = StateStore(state)
    boards = {}

    # 无依赖的先建
    boards["item"] = ItemBoard(store, stamp=stamp, peers=boards)
    boards["status"] = StatusBoard(store, stamp=stamp, peers=boards)
    boards["card"] = CardBoard(store, stamp=stamp, peers=boards)
    boards["piece"] = PieceBoard(store, stamp=stamp, peers=boards)
    boards["deck"] = DeckBoard(store, stamp=stamp, peers=boards)
    boards["forces"] = ForcesBoard(store, stamp=stamp, peers=boards)
    boards["chara"] = CharaBoard(store, stamp=stamp, peers=boards)
    if graph is not None:
        boards["progress"] = ProgressBoard(store, graph, baseline=baseline or {},
                                           stamp=stamp, peers=boards,
                                           profile=profile)
    return boards
