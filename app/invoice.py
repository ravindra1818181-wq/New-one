from datetime import datetime, timezone
def make_invoice(order, store_name="Happy Key Bot", support="@happy_key_official"):
    dt=order.get("paid_at") or datetime.now(timezone.utc)
    return (f"━━━━━━━━━━━━━━━━━━━━\n"
            f"       {store_name.upper()}\n"
            f"     PAYMENT RECEIPT\n"
            f"━━━━━━━━━━━━━━━━━━━━\n\n"
            f"Order ID: {order['order_id']}\n"
            f"Product: {order.get('product_name','-')}\n"
            f"Original Price: ₹{float(order.get('amount',0)):.2f}\n"
            f"Discount: -₹{float(order.get('discount',0)):.2f}\n"
            f"Paid Amount: ₹{float(order.get('final_amount',order.get('amount',0))):.2f}\n\n"
            f"Payment: UPI\nUTR: {order.get('utr','-')}\n"
            f"Status: ✅ COMPLETED\n"
            f"Date: {dt.strftime('%d %b %Y, %I:%M %p')}\n\n"
            f"Support: {support}\n━━━━━━━━━━━━━━━━━━━━")
