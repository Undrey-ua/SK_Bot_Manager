from aiogram.fsm.state import State, StatesGroup


class StockStates(StatesGroup):
    query = State()
    await_upload = State()