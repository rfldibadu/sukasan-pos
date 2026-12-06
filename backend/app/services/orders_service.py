import math
import uuid
from datetime import datetime, timedelta
from typing import Literal, Optional
from fastapi import HTTPException
from sqlalchemy import func, or_, cast, String
from sqlalchemy.orm import joinedload

from app.core.timezone import get_wita_day_bounds, now_wita, to_wita, today_wita
from app.db.database import SessionLocal
from app.models.orders import Order, OrderItem, OrderStatus, OrderType, PaymentMethod, PaymentStatus
from app.models.products import Product, ProductIngredient, ItemType
from app.models.settings import AppSetting
from app.models.stocks import RawStock
from app.models.users import User
from app.services.push_service import notify_admins_new_order
from app.schemas.orders_schema import (
    OrderCreateIn, 
    OrderRead, 
    OrderSettleIn, 
    OrderVoidIn, 
    OrderAddItemsIn,
    OrderCounts,
    PaginatedOrdersResponse,
)


def _apply_raw_stock_delta(
    session,
    product_id: uuid.UUID,
    addon_ids: list | None,
    qty_delta: int,
    order_type: OrderType,
) -> None:
    """
    Deducts (qty_delta > 0) or restores (qty_delta < 0) linked RawStock quantities
    for a product and its add-ons. Respects order_type_filter ('all' | 'dine_in' | 'takeaway')
    and clamps deductions at 0.0 so sales are never blocked (flagged for opname instead).
    """
    if qty_delta == 0:
        return

    product_ids: list[uuid.UUID] = [product_id]
    for raw_addon in addon_ids or []:
        try:
            product_ids.append(
                raw_addon if isinstance(raw_addon, uuid.UUID) else uuid.UUID(str(raw_addon))
            )
        except (ValueError, TypeError):
            continue

    order_type_val = (
        order_type.value if hasattr(order_type, "value") else str(order_type or "dine_in")
    )

    ingredients = (
        session.query(ProductIngredient)
        .filter(ProductIngredient.product_id.in_(product_ids))
        .all()
    )
    if not ingredients:
        return

    for ing in ingredients:
        if ing.order_type_filter != "all" and ing.order_type_filter != order_type_val:
            continue
        raw_stock = session.query(RawStock).filter(RawStock.id == ing.raw_stock_id).first()
        if not raw_stock:
            continue

        amount = float(ing.quantity_used) * abs(qty_delta)
        current = float(raw_stock.current_quantity or 0.0)
        if qty_delta > 0:
            raw_stock.current_quantity = max(0.0, round(current - amount, 4))
        else:
            raw_stock.current_quantity = round(current + amount, 4)

def process_checkout(order_data: OrderCreateIn, current_user: User) -> OrderRead:
    with SessionLocal() as session:
        if not order_data.items:
            raise HTTPException(status_code=400, detail="Cart cannot be empty")

        subtotal_amount = 0.0
        net_cafe_revenue = 0.0
        db_order_items: list[OrderItem] = []

        for item in order_data.items:
            # 1. Fetch primary product
            product = session.query(Product).filter(
                Product.id == item.product_id, 
                Product.is_active == True
            ).first()
            
            if not product:
                raise HTTPException(
                    status_code=404, 
                    detail=f"Product ID {item.product_id} not found or inactive"
                )

            # 2. Fetch and calculate add-ons total
            addons_total_price = 0.0
            if item.addon_ids:
                addons = session.query(Product).filter(
                    Product.id.in_(item.addon_ids), 
                    Product.is_active == True
                ).all()
                addons_total_price = sum(a.retail_price for a in addons)

            # 3. Line total & subtotal math
            single_unit_price = product.retail_price + addons_total_price
            line_total = single_unit_price * item.quantity
            subtotal_amount += line_total

            # 4. Net revenue split logic
            if product.item_type in (ItemType.MAIN, ItemType.ADD_ON):
                item_cafe_revenue = line_total
            else:
                # Consignment item: cafe only keeps consignment_fee * quantity
                fee = product.consignment_fee or 0.0
                item_cafe_revenue = fee * item.quantity

            net_cafe_revenue += item_cafe_revenue

            # 5. Direct Stock deduction for tracked items (Consignment or items with explicit stock)
            if product.item_type == ItemType.CONSIGNMENT or product.stock_quantity is not None:
                current_stock = product.stock_quantity or 0
                if current_stock < item.quantity:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Insufficient stock for '{product.name}'. Remaining: {current_stock}"
                    )
                product.stock_quantity = current_stock - item.quantity

            # 5b. Auto-deduct linked RawStock ingredients (clamped at 0, respects order type)
            _apply_raw_stock_delta(
                session,
                product.id,
                item.addon_ids,
                item.quantity,
                order_data.order_type,
            )

            # 6. Build OrderItem entity
            str_addon_ids = [str(a) for a in (item.addon_ids or [])]
            db_order_items.append(
                OrderItem(
                    product_id=product.id,
                    quantity=item.quantity,
                    unit_price=product.retail_price,
                    addons_price=addons_total_price,
                    line_total=line_total,
                    calculated_cafe_revenue=item_cafe_revenue,
                    addon_ids=str_addon_ids,
                    item_notes=item.item_notes
                )
            )

        # 7. Overall Discount Math
        discount = min(order_data.discount_amount, subtotal_amount)
        final_total = subtotal_amount - discount
        net_cafe_revenue = max(0.0, net_cafe_revenue - discount)

        # 8. Daily order sequence number calculation (FIFO for today in WITA UTC+8)
        today_start, today_end = get_wita_day_bounds(today_wita())
        max_order_num = session.query(func.max(Order.daily_order_number)).filter(
            Order.created_at >= today_start,
            Order.created_at <= today_end,
        ).scalar()
        daily_order_number = (max_order_num or 0) + 1

        # 9. Handle Payment Details
        change_given = 0.0
        order_status = OrderStatus.QUEUED

        if order_data.payment_status == PaymentStatus.PAID:
            if order_data.payment_method == PaymentMethod.CASH:
                if order_data.cash_amount_received is None:
                    raise HTTPException(
                        status_code=400, 
                        detail="cash_amount_received is required for CASH transactions"
                    )
                if order_data.cash_amount_received < final_total:
                    raise HTTPException(
                        status_code=400, 
                        detail=f"Insufficient cash payment. Needed: {final_total}, Received: {order_data.cash_amount_received}"
                    )
                change_given = order_data.cash_amount_received - final_total
            payment_method = order_data.payment_method
            cash_received = order_data.cash_amount_received
        else:
            # Unpaid / Open Bill
            payment_method = None
            cash_received = None
            change_given = None

        # 10. Create Order
        db_order = Order(
            subtotal_amount=subtotal_amount,
            discount_amount=discount,
            total_amount=final_total,
            net_cafe_revenue=net_cafe_revenue,
            payment_method=payment_method,
            payment_status=order_data.payment_status,
            cash_amount_received=cash_received,
            change_given=change_given,
            order_type=order_data.order_type,
            cashier_id=current_user.id,
            customer_name=order_data.customer_name,
            table_number=order_data.table_number,
            daily_order_number=daily_order_number,
            status=order_status,
            created_at=now_wita(),
            items=db_order_items
        )

        session.add(db_order)
        session.commit()
        session.refresh(db_order)

        try:
            notify_admins_new_order(db_order, session)
        except Exception as push_err:
            print(f"[PushNotification] Order notify notice: {push_err}")

        return OrderRead.model_validate(db_order)


def settle_order_payment(order_id: uuid.UUID, settle_data: OrderSettleIn) -> OrderRead:
    """Settles payment for an open bill and marks the order as COMPLETED."""
    with SessionLocal() as session:
        order = session.query(Order).options(
            joinedload(Order.items)
        ).filter(Order.id == order_id).first()

        if not order:
            raise HTTPException(status_code=404, detail="Order not found")

        if order.status == OrderStatus.VOIDED:
            raise HTTPException(status_code=400, detail="Cannot settle payment for a voided order")

        if order.status == OrderStatus.COMPLETED and order.payment_status == PaymentStatus.PAID:
            raise HTTPException(status_code=400, detail="Order is already paid and completed")

        # Recalculate discount if updated
        if settle_data.discount_amount > 0:
            discount = min(settle_data.discount_amount, order.subtotal_amount)
            order.discount_amount = discount
            order.total_amount = order.subtotal_amount - discount
            order.net_cafe_revenue = max(0.0, order.net_cafe_revenue - discount)

        # Split / Multi-Method Payment Settlement vs Single-Method Settlement
        change_given = 0.0
        if settle_data.split_payments and len(settle_data.split_payments) > 0:
            totals_by_method: dict[str, float] = {}
            for part in settle_data.split_payments:
                totals_by_method[part.payment_method] = (
                    totals_by_method.get(part.payment_method, 0.0) + float(part.amount)
                )

            split_total = sum(totals_by_method.values())
            if abs(split_total - order.total_amount) > 0.01:
                raise HTTPException(
                    status_code=400,
                    detail=f"Split payment total ({split_total}) must equal bill total ({order.total_amount}).",
                )

            cash_portion = totals_by_method.get("cash", 0.0)
            cash_received: Optional[float] = None
            if cash_portion > 0:
                if settle_data.cash_amount_received is not None:
                    if settle_data.cash_amount_received < cash_portion:
                        raise HTTPException(
                            status_code=400,
                            detail=f"Insufficient cash payment. Cash share: {cash_portion}, Received: {settle_data.cash_amount_received}",
                        )
                    cash_received = settle_data.cash_amount_received
                    change_given = settle_data.cash_amount_received - cash_portion
                else:
                    cash_received = cash_portion
                    change_given = 0.0

            breakdown = [
                {"payment_method": m, "amount": amt}
                for m, amt in totals_by_method.items()
                if amt > 0
            ]
            order.payment_breakdown = breakdown
            order.payment_method = (
                PaymentMethod.SPLIT
                if len(breakdown) > 1
                else PaymentMethod(breakdown[0]["payment_method"])
            )
            order.cash_amount_received = cash_received
        else:
            if not settle_data.payment_method:
                raise HTTPException(
                    status_code=400,
                    detail="payment_method is required when split_payments is not provided.",
                )

            if settle_data.payment_method == PaymentMethod.CASH:
                if settle_data.cash_amount_received is None:
                    raise HTTPException(
                        status_code=400,
                        detail="cash_amount_received is required for CASH transactions",
                    )
                if settle_data.cash_amount_received < order.total_amount:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Insufficient cash payment. Needed: {order.total_amount}, Received: {settle_data.cash_amount_received}",
                    )
                change_given = settle_data.cash_amount_received - order.total_amount

            order.payment_method = settle_data.payment_method
            order.payment_breakdown = None
            order.cash_amount_received = settle_data.cash_amount_received

        order.payment_status = PaymentStatus.PAID
        order.change_given = change_given
        order.status = OrderStatus.COMPLETED

        session.commit()
        session.refresh(order)
        return OrderRead.model_validate(order)


def complete_order_service(order_id: uuid.UUID) -> OrderRead:
    """Marks an already-paid QUEUED order as COMPLETED (Drink/Order Handover)."""
    with SessionLocal() as session:
        order = session.query(Order).options(
            joinedload(Order.items)
        ).filter(Order.id == order_id).first()

        if not order:
            raise HTTPException(status_code=404, detail="Order not found")

        if order.status == OrderStatus.VOIDED:
            raise HTTPException(status_code=400, detail="Cannot complete a voided order")

        if order.payment_status != PaymentStatus.PAID:
            raise HTTPException(status_code=400, detail="Unpaid open bill must be settled first before marking completed")

        order.status = OrderStatus.COMPLETED
        session.commit()
        session.refresh(order)
        return OrderRead.model_validate(order)


def add_items_to_order(order_id: uuid.UUID, items_data: OrderAddItemsIn) -> OrderRead:
    """Adds additional items to an existing QUEUED open bill."""
    with SessionLocal() as session:
        order = session.query(Order).options(
            joinedload(Order.items)
        ).filter(Order.id == order_id).first()

        if not order:
            raise HTTPException(status_code=404, detail="Order not found")

        if order.status != OrderStatus.QUEUED:
            raise HTTPException(status_code=400, detail="Can only add items to an active QUEUED order")

        added_subtotal = 0.0
        added_cafe_revenue = 0.0

        for item in items_data.items:
            product = session.query(Product).filter(
                Product.id == item.product_id, 
                Product.is_active == True
            ).first()

            if not product:
                raise HTTPException(status_code=404, detail=f"Product {item.product_id} not found")

            addons_total_price = 0.0
            if item.addon_ids:
                addons = session.query(Product).filter(
                    Product.id.in_(item.addon_ids), 
                    Product.is_active == True
                ).all()
                addons_total_price = sum(a.retail_price for a in addons)

            single_unit_price = product.retail_price + addons_total_price
            line_total = single_unit_price * item.quantity
            added_subtotal += line_total

            if product.item_type in (ItemType.MAIN, ItemType.ADD_ON):
                item_cafe_revenue = line_total
            else:
                fee = product.consignment_fee or 0.0
                item_cafe_revenue = fee * item.quantity

            added_cafe_revenue += item_cafe_revenue

            # Deduct stock
            if product.item_type == ItemType.CONSIGNMENT or product.stock_quantity is not None:
                current_stock = product.stock_quantity or 0
                if current_stock < item.quantity:
                    raise HTTPException(
                        status_code=400, 
                        detail=f"Insufficient stock for '{product.name}'. Remaining: {current_stock}"
                    )
                product.stock_quantity = current_stock - item.quantity

            # Auto-deduct linked RawStock ingredients
            _apply_raw_stock_delta(
                session,
                product.id,
                item.addon_ids,
                item.quantity,
                order.order_type,
            )

            str_addon_ids = [str(a) for a in (item.addon_ids or [])]
            db_order_item = OrderItem(
                order_id=order.id,
                product_id=product.id,
                quantity=item.quantity,
                unit_price=product.retail_price,
                addons_price=addons_total_price,
                line_total=line_total,
                calculated_cafe_revenue=item_cafe_revenue,
                addon_ids=str_addon_ids,
                item_notes=item.item_notes
            )
            session.add(db_order_item)

        order.subtotal_amount += added_subtotal
        order.total_amount = max(0.0, order.subtotal_amount - order.discount_amount)
        order.net_cafe_revenue += added_cafe_revenue

        session.commit()
        session.refresh(order)
        return OrderRead.model_validate(order)


def remove_item_from_order(order_id: uuid.UUID, item_id: uuid.UUID) -> OrderRead:
    """Removes a single line item from an active unpaid Open Bill and restores stock."""
    with SessionLocal() as session:
        order = session.query(Order).options(
            joinedload(Order.items)
        ).filter(Order.id == order_id).first()

        if not order:
            raise HTTPException(status_code=404, detail="Order not found")

        if order.status != OrderStatus.QUEUED or order.payment_status != PaymentStatus.UNPAID:
            raise HTTPException(
                status_code=400,
                detail="Can only remove items from an active unpaid Open Bill",
            )

        target_item = next((i for i in order.items if i.id == item_id), None)
        if not target_item:
            raise HTTPException(status_code=404, detail="Order item not found")

        if len(order.items) <= 1:
            raise HTTPException(
                status_code=400,
                detail="Cannot remove the last item. Please Void the order instead.",
            )

        # Restore product stock if tracked
        product = session.query(Product).filter(Product.id == target_item.product_id).first()
        if product and product.stock_quantity is not None:
            product.stock_quantity += target_item.quantity

        # Restore linked RawStock ingredients
        _apply_raw_stock_delta(
            session,
            target_item.product_id,
            target_item.addon_ids,
            -target_item.quantity,
            order.order_type,
        )

        # Recalculate order totals
        order.subtotal_amount = max(0.0, order.subtotal_amount - target_item.line_total)
        order.total_amount = max(0.0, order.subtotal_amount - order.discount_amount)
        order.net_cafe_revenue = max(
            0.0, order.net_cafe_revenue - target_item.calculated_cafe_revenue
        )

        session.delete(target_item)
        session.commit()
        session.refresh(order)
        return OrderRead.model_validate(order)


def update_order_item_quantity(
    order_id: uuid.UUID, item_id: uuid.UUID, new_quantity: int
) -> OrderRead:
    """Updates an item's quantity in an active unpaid Open Bill and syncs product & raw stocks."""
    with SessionLocal() as session:
        order = session.query(Order).options(
            joinedload(Order.items)
        ).filter(Order.id == order_id).first()

        if not order:
            raise HTTPException(status_code=404, detail="Order not found")

        if order.status != OrderStatus.QUEUED or order.payment_status != PaymentStatus.UNPAID:
            raise HTTPException(
                status_code=400,
                detail="Can only edit item quantities on an active unpaid Open Bill",
            )

        target_item = next((i for i in order.items if i.id == item_id), None)
        if not target_item:
            raise HTTPException(status_code=404, detail="Order item not found")

        if new_quantity < 1:
            raise HTTPException(status_code=400, detail="Quantity must be at least 1")

        delta = new_quantity - target_item.quantity
        if delta == 0:
            return OrderRead.model_validate(order)

        product = session.query(Product).filter(Product.id == target_item.product_id).first()
        if product and (product.item_type == ItemType.CONSIGNMENT or product.stock_quantity is not None):
            current_stock = product.stock_quantity or 0
            if delta > 0 and current_stock < delta:
                raise HTTPException(
                    status_code=400,
                    detail=f"Insufficient stock for '{product.name}'. Remaining: {current_stock}",
                )
            product.stock_quantity = max(0, current_stock - delta)

        _apply_raw_stock_delta(
            session,
            target_item.product_id,
            target_item.addon_ids,
            delta,
            order.order_type,
        )

        single_unit_price = float(target_item.unit_price) + float(target_item.addons_price)
        old_line_total = float(target_item.line_total)
        old_cafe_rev = float(target_item.calculated_cafe_revenue)
        new_line_total = single_unit_price * new_quantity

        if product and product.item_type == ItemType.CONSIGNMENT:
            new_cafe_rev = float(product.consignment_fee or 0.0) * new_quantity
        else:
            new_cafe_rev = new_line_total

        target_item.quantity = new_quantity
        target_item.line_total = new_line_total
        target_item.calculated_cafe_revenue = new_cafe_rev

        order.subtotal_amount = max(0.0, float(order.subtotal_amount) - old_line_total + new_line_total)
        order.total_amount = max(0.0, float(order.subtotal_amount) - float(order.discount_amount))
        order.net_cafe_revenue = max(0.0, float(order.net_cafe_revenue) - old_cafe_rev + new_cafe_rev)

        session.commit()
        session.refresh(order)
        return OrderRead.model_validate(order)


def void_order(order_id: uuid.UUID, reason: str, auth_pin: str) -> OrderRead:
    """Cancels an existing order after verifying the Authorization PIN and restores stock."""
    with SessionLocal() as session:
        pin_setting = session.query(AppSetting).filter(AppSetting.key == "void_pin").first()
        expected_pin = (
            pin_setting.value.strip()
            if pin_setting and pin_setting.value
            else "0852"
        )
        if (auth_pin or "").strip() != expected_pin:
            raise HTTPException(status_code=403, detail="Invalid authorization PIN.")

        order = session.query(Order).options(
            joinedload(Order.items)
        ).filter(Order.id == order_id).first()

        if not order:
            raise HTTPException(status_code=404, detail="Order not found")

        if order.status == OrderStatus.VOIDED:
            raise HTTPException(status_code=400, detail="Order is already voided")

        # Mark order as voided
        order.status = OrderStatus.VOIDED
        order.void_reason = reason

        # Restore product stock and linked raw stock ingredients for items in this order
        for item in order.items:
            product = session.query(Product).filter(Product.id == item.product_id).first()
            if product and product.stock_quantity is not None:
                product.stock_quantity += item.quantity
            _apply_raw_stock_delta(
                session,
                item.product_id,
                item.addon_ids,
                -item.quantity,
                order.order_type,
            )

        session.commit()
        session.refresh(order)
        return OrderRead.model_validate(order)


def get_order_by_id(order_id: uuid.UUID) -> OrderRead:
    with SessionLocal() as session:
        order = session.query(Order).options(
            joinedload(Order.items)
        ).filter(Order.id == order_id).first()

        if not order:
            raise HTTPException(status_code=404, detail="Order not found")

        return OrderRead.model_validate(order)


def list_orders_service(
    status: Optional[OrderStatus] = None,
    limit: int = 100,
    start_date: Optional[datetime] = None,
    end_date: Optional[datetime] = None
) -> list[OrderRead]:
    with SessionLocal() as session:
        query = session.query(Order).options(
            joinedload(Order.items).joinedload(OrderItem.product),
            joinedload(Order.cashier),
        )

        if status:
            query = query.filter(Order.status == status)
        if start_date:
            query = query.filter(Order.created_at >= to_wita(start_date))
        if end_date:
            query = query.filter(Order.created_at <= to_wita(end_date))

        # FIFO ordering for active QUEUED queue (earliest order first)
        if status == OrderStatus.QUEUED:
            orders = query.order_by(Order.created_at.asc()).limit(limit).all()
        else:
            orders = query.order_by(Order.created_at.desc()).limit(limit).all()

        return [OrderRead.model_validate(o) for o in orders]


def list_orders_with_pagination(
    period: Literal["today", "yesterday", "history"] = "today",
    status: Optional[OrderStatus] = None,
    search: Optional[str] = None,
    page: int = 1,
    limit: int = 15,
    start_date: Optional[datetime] = None,
    end_date: Optional[datetime] = None,
) -> PaginatedOrdersResponse:
    """
    Lists orders in WITA (UTC+8):
      - period='today' or 'yesterday': returns ALL matching orders for that WITA day without pagination limit.
      - period='history': enforces server-side pagination (page, limit) so historical orders load cleanly.
    """
    with SessionLocal() as session:
        wita_today = today_wita()
        if period == "today":
            p_start, p_end = get_wita_day_bounds(wita_today)
            is_paginated = False
        elif period == "yesterday":
            p_start, p_end = get_wita_day_bounds(wita_today - timedelta(days=1))
            is_paginated = False
        else:
            p_start = to_wita(start_date) if start_date else None
            p_end = to_wita(end_date) if end_date else None
            is_paginated = True

        base_query = session.query(Order)
        if p_start is not None:
            base_query = base_query.filter(Order.created_at >= p_start)
        if p_end is not None:
            base_query = base_query.filter(Order.created_at <= p_end)

        if search and search.strip():
            term = f"%{search.strip()}%"
            # Match customer_name, table_number, order id prefix, daily_order_number, or product name
            matching_order_ids_subq = (
                session.query(OrderItem.order_id)
                .join(Product, OrderItem.product_id == Product.id)
                .filter(
                    or_(
                        Product.name.ilike(term),
                        OrderItem.item_notes.ilike(term),
                    )
                )
            )
            base_query = base_query.filter(
                or_(
                    Order.customer_name.ilike(term),
                    Order.table_number.ilike(term),
                    cast(Order.id, String).ilike(term),
                    cast(Order.daily_order_number, String).ilike(term),
                    Order.id.in_(matching_order_ids_subq),
                )
            )

        # Compute status counts across this period + search filter
        status_rows = (
            base_query.with_entities(Order.status, func.count(Order.id))
            .group_by(Order.status)
            .all()
        )
        counts_map = {
            (st.value if hasattr(st, "value") else str(st)): int(cnt)
            for st, cnt in status_rows
        }
        q_cnt = counts_map.get(OrderStatus.QUEUED.value, 0)
        c_cnt = counts_map.get(OrderStatus.COMPLETED.value, 0)
        v_cnt = counts_map.get(OrderStatus.VOIDED.value, 0)
        counts = OrderCounts(
            queued=q_cnt,
            completed=c_cnt,
            voided=v_cnt,
            all=q_cnt + c_cnt + v_cnt,
        )

        # Apply status filter
        filtered_query = base_query
        if status is not None:
            filtered_query = filtered_query.filter(Order.status == status)

        # Ordering: FIFO ascending for queued, newest first otherwise
        if status == OrderStatus.QUEUED:
            ordered_query = filtered_query.order_by(Order.created_at.asc())
        else:
            ordered_query = filtered_query.order_by(Order.created_at.desc())

        ordered_query = ordered_query.options(
            joinedload(Order.items).joinedload(OrderItem.product),
            joinedload(Order.cashier),
        )

        if not is_paginated:
            # Today and Yesterday: show ALL orders regardless of count
            orders = ordered_query.all()
            serialized = [OrderRead.model_validate(o) for o in orders]
            return PaginatedOrdersResponse(
                items=serialized,
                period=period,
                is_paginated=False,
                page=1,
                limit=None,
                total_items=len(serialized),
                total_pages=1,
                has_next=False,
                has_prev=False,
                counts=counts,
                timezone="WITA (UTC+8)",
            )

        # History: paginate
        total_items = filtered_query.count()
        total_pages = max(1, math.ceil(total_items / limit)) if total_items > 0 else 1
        safe_page = min(max(1, page), total_pages)
        offset = (safe_page - 1) * limit

        orders = ordered_query.offset(offset).limit(limit).all()
        serialized = [OrderRead.model_validate(o) for o in orders]

        return PaginatedOrdersResponse(
            items=serialized,
            period="history",
            is_paginated=True,
            page=safe_page,
            limit=limit,
            total_items=total_items,
            total_pages=total_pages,
            has_next=safe_page < total_pages,
            has_prev=safe_page > 1,
            counts=counts,
            timezone="WITA (UTC+8)",
        )
