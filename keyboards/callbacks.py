from aiogram.filters.callback_data import CallbackData


class NavCB(CallbackData, prefix="nv"):
    action: str  # home | plans | orders | help | cancel | noop


class PlanViewCB(CallbackData, prefix="pv"):
    index: int  # kept for backward compatibility with older messages


class PlanOpenCB(CallbackData, prefix="po"):
    plan_id: int


class BuyCB(CallbackData, prefix="by"):
    plan_id: int
    method: str  # 'u' (UPI) | 's' (Stars)


class PayCB(CallbackData, prefix="py"):
    action: str  # skip_note | cancel


class MyOrderCB(CallbackData, prefix="mo"):
    action: str  # list | view
    ref: str     # page int or order_id


class VerifyCB(CallbackData, prefix="vf"):
    action: str   # app | rej | rwr | rsd
    order_id: str


class AdmNavCB(CallbackData, prefix="an"):
    section: str  # dash | plans | orders | settings | users | admins | bcast | export


class AdmPlanCB(CallbackData, prefix="ap"):
    action: str   # list | add | view | tog | del | delok | up | dn | en | ed | ep | ei | es | el
    plan_id: int = 0


class AdmOrdCB(CallbackData, prefix="ao"):
    action: str   # list | view | search
    flt: str = "a"  # a=ALL, p=PENDING, v=APPROVED, r=REJECTED
    ref: str = "0"  # page or order_id


class AdmSetCB(CallbackData, prefix="as"):
    field: str  # wlc | hlp | sup | uid | unm | uqr | qrdel | uin | sun | srl | sin | log | logclr | plg | plgclr | plgurl | plgmod


class AdmUsrCB(CallbackData, prefix="au"):
    action: str  # lookup | ban | unban | addadm | remadm | remadmok
    uid: int = 0


class AdmBcastCB(CallbackData, prefix="ab"):
    action: str  # confirm | cancel


class ForceSubCB(CallbackData, prefix="fs"):
    action: str  # check


class AdmFsCB(CallbackData, prefix="af"):
    action: str  # list | add | addpub | onoff | view | tog | lnk | del | delok
    ch_id: int = 0