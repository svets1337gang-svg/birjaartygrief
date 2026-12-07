from aiogram.fsm.state import State, StatesGroup


class NewRequest(StatesGroup):
    server = State()
    nick = State()
    password = State()
    donate = State()
    target_nick = State()
    bindings = State()
    wish = State()


class RejectRequest(StatesGroup):
    reason = State()


class CloseRequest(StatesGroup):
    comment = State()


class AdminStates(StatesGroup):
    add_support = State()
