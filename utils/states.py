from aiogram.fsm.state import State, StatesGroup


class UPIPaymentFSM(StatesGroup):
    waiting_for_screenshot = State()
    waiting_for_utr = State()


class StarsPaymentFSM(StatesGroup):
    waiting_for_screenshot = State()
    waiting_for_note = State()


class RejectOrderFSM(StatesGroup):
    waiting_for_reason = State()


class AdminAddPlanFSM(StatesGroup):
    name = State()
    description = State()
    photo = State()
    price_inr = State()
    price_stars = State()
    channel_link = State()


class AdminEditPlanFSM(StatesGroup):
    waiting_for_value = State()


class AdminSettingFSM(StatesGroup):
    waiting_for_value = State()


class AdminOrderSearchFSM(StatesGroup):
    waiting_for_query = State()


class AdminUserLookupFSM(StatesGroup):
    waiting_for_user_id = State()
    waiting_for_ban_reason = State()


class AdminAddAdminFSM(StatesGroup):
    waiting_for_user_id = State()


class AdminBroadcastFSM(StatesGroup):
    waiting_for_content = State()
    confirming = State()


class AdminForceSubFSM(StatesGroup):
    waiting_for_channel = State()
    waiting_for_invite_link = State()
    waiting_for_updated_link = State()