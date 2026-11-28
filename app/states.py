from aiogram.fsm.state import State, StatesGroup

class CouponApply(StatesGroup):
    code=State()
class WalletTopup(StatesGroup):
    amount=State()
class ResellerUpgrade(StatesGroup):
    pass
class AddProduct(StatesGroup):
    name=State(); description=State(); price=State(); category=State(); delivery_type=State(); delivery_value=State()
class AddPlan(StatesGroup):
    product_id=State(); duration=State(); normal_price=State(); reseller_price=State()
class AddCoupon(StatesGroup):
    code=State(); discount_type=State(); discount=State(); min_order=State(); max_discount=State(); usage_limit=State(); per_user_limit=State(); expires=State()
class EditProduct(StatesGroup):
    product_id=State(); field=State(); value=State()
class Broadcast(StatesGroup):
    message=State()
class AddCategory(StatesGroup):
    name=State()
class CategoryEdit(StatesGroup):
    value=State()
class StoreSettings(StatesGroup):
    field=State(); value=State()
class QRSetup(StatesGroup):
    photo=State()
class ApiAndroidID(StatesGroup):
    value=State()
class AdminApiSetup(StatesGroup):
    api_key=State()
class ApiProductCategory(StatesGroup):
    product_id=State()

class UIEdit(StatesGroup):
    target=State()
    field=State()
    value=State()

class AdminManage(StatesGroup):
    action=State()
    value=State()

class TicketCreate(StatesGroup):
    message = State()

class TicketAdminReply(StatesGroup):
    ticket_id = State()
    message = State()

class BinancePayment(StatesGroup):
    screenshot = State()

class LudoReward(StatesGroup):
    number = State()
    reward = State()

class BinanceSettings(StatesGroup):
    field = State()
    value = State()

class AdminWalletManage(StatesGroup):
    user_select = State()
    amount = State()
    confirm = State()

class AdminPricingManage(StatesGroup):
    user_select = State()
    global_price = State()
    personal_price = State()
    confirm = State()

class AdminFamSetup(StatesGroup):
    field = State()
    value = State()

class AdminPanelStoreMarkup(StatesGroup):
    customer_pct = State()
    reseller_pct = State()


class BantiFlow(StatesGroup):
    category = State()
    rate = State()
    mk_customer = State()
    mk_reseller = State()


class PanelStorePricePrompt(StatesGroup):
    waiting_price = State()
