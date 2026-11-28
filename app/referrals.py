from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from app.db import now, referral_rewards, users, wallet_transactions

REFERRAL_RATE = 0.05


def reserve_credit(user_id, amount):
    current = users.find_one({"telegram_id": user_id}, {"referral_credit": 1}) or {}
    credit = min(round(float(current.get("referral_credit", 0)), 2), round(float(amount), 2))
    if credit <= 0:
        return 0.0
    updated = users.find_one_and_update(
        {"telegram_id": user_id, "referral_credit": {"$gte": credit}},
        {"$inc": {"referral_credit": -credit}, "$set": {"updated_at": now()}},
        return_document=ReturnDocument.AFTER,
    )
    return credit if updated else 0.0


def release_credit(user_id, amount):
    if amount > 0:
        users.update_one(
            {"telegram_id": user_id},
            {"$inc": {"referral_credit": round(float(amount), 2)}, "$set": {"updated_at": now()}},
        )


def reward_referrer(buyer_id, order_id, paid_amount):
    buyer = users.find_one({"telegram_id": buyer_id}, {"referred_by": 1}) or {}
    referrer_id = buyer.get("referred_by")
    if not referrer_id or referrer_id == buyer_id:
        return 0.0
    reward = round(float(paid_amount) * REFERRAL_RATE, 2)
    if reward <= 0:
        return 0.0
    try:
        referral_rewards.insert_one(
            {
                "order_id": order_id,
                "buyer_id": buyer_id,
                "referrer_id": referrer_id,
                "amount": reward,
                "created_at": now(),
            }
        )
    except DuplicateKeyError:
        return 0.0
    users.update_one(
        {"telegram_id": referrer_id},
        {"$inc": {"referral_credit": reward}, "$set": {"updated_at": now()}},
    )
    wallet_transactions.insert_one(
        {
            "telegram_id": referrer_id,
            "type": "referral_reward",
            "amount": reward,
            "order_id": order_id,
            "created_at": now(),
        }
    )
    return reward