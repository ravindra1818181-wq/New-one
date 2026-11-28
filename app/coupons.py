from datetime import datetime, timezone

def calculate_coupon(coupon, amount):
    if not coupon or not coupon.get("active", True):
        return None, 0.0, "Invalid or inactive coupon."
    now=datetime.now(timezone.utc)
    exp=coupon.get("expires_at")
    if exp and hasattr(exp,"tzinfo") and exp < now:
        return None,0.0,"This coupon has expired."
    if amount < float(coupon.get("min_order",0)):
        return None,0.0,f"Minimum order is ₹{float(coupon.get('min_order',0)):.2f}."
    if int(coupon.get("usage_limit",0)) > 0 and int(coupon.get("used_count",0)) >= int(coupon["usage_limit"]):
        return None,0.0,"This coupon has reached its usage limit."
    if coupon.get("discount_type")=="percent":
        discount=amount*float(coupon["discount"])/100
    else:
        discount=float(coupon["discount"])
    maxd=float(coupon.get("max_discount",0))
    if maxd>0: discount=min(discount,maxd)
    discount=max(0.0,min(discount,amount))
    return coupon,round(discount,2),""
