# states.py
from aiogram.fsm.state import StatesGroup, State

class MultiListStates(StatesGroup):
    waiting_for_contents = State()
    setting_price_all = State()
    waiting_for_album_common = State()

# New states for the users / request flows
class UserFlows(StatesGroup):
    set_description = State()
    awaiting_request_message = State()

class SendCoins(StatesGroup):
    awaiting_amount = State()

class EditListingStates(StatesGroup):
    waiting_for_title = State()
    waiting_for_album = State()
