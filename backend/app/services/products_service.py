import uuid
from fastapi import HTTPException
from app.db.database import SessionLocal
from app.models.products import Product, ProductIngredient, Vendor
from app.schemas.products_schema import ProductIn, ProductUpdate, ProductRead, VendorIn, VendorResponse

# --- Vendor Services ---
def create_vendor(vendor_data: VendorIn) -> VendorResponse:
    with SessionLocal() as session:
        db_vendor = Vendor(
            name=vendor_data.name,
            contact_info=vendor_data.contact_info
        )
        session.add(db_vendor)
        session.commit()
        session.refresh(db_vendor)
        return VendorResponse.model_validate(db_vendor)

def list_vendors() -> list[VendorResponse]:
    with SessionLocal() as session:
        vendors = session.query(Vendor).filter(Vendor.is_active == True).all()
        return [VendorResponse.model_validate(v) for v in vendors]

# --- Product Services ---
def create_product(product_data: ProductIn) -> ProductRead:
    with SessionLocal() as session:
        db_product = Product(
            name=product_data.name,
            item_type=product_data.item_type,
            retail_price=product_data.retail_price,
            main_category=product_data.main_category,
            consignment_fee=product_data.consignment_fee,
            stock_quantity=product_data.stock_quantity,
            vendor_id=product_data.vendor_id
        )
        session.add(db_product)
        session.flush()

        if product_data.ingredients:
            for ing in product_data.ingredients:
                session.add(
                    ProductIngredient(
                        product_id=db_product.id,
                        raw_stock_id=ing.raw_stock_id,
                        quantity_used=ing.quantity_used,
                        order_type_filter=ing.order_type_filter,
                    )
                )

        session.commit()
        session.refresh(db_product)
        return ProductRead.model_validate(db_product)

def list_products(include_inactive: bool = False) -> list[ProductRead]:
    with SessionLocal() as session:
        query = session.query(Product)
        if not include_inactive:
            query = query.filter(Product.is_active == True)
        products = query.order_by(Product.name.asc()).all()
        return [ProductRead.model_validate(p) for p in products]

def update_product(product_id: uuid.UUID, payload: ProductUpdate, is_manager: bool = False) -> ProductRead:
    with SessionLocal() as session:
        product = session.query(Product).filter(Product.id == product_id).first()
        if not product:
            raise HTTPException(status_code=404, detail="Product not found")

        update_data = payload.model_dump(exclude_unset=True)
        ingredients_payload = update_data.pop("ingredients", None) if is_manager else None
        if not is_manager:
            allowed = {"stock_quantity", "is_active"}
            update_data = {k: v for k, v in update_data.items() if k in allowed}

        for key, value in update_data.items():
            setattr(product, key, value)

        if is_manager and ingredients_payload is not None and payload.ingredients is not None:
            product.ingredients.clear()
            session.flush()
            for ing in payload.ingredients:
                product.ingredients.append(
                    ProductIngredient(
                        product_id=product.id,
                        raw_stock_id=ing.raw_stock_id,
                        quantity_used=ing.quantity_used,
                        order_type_filter=ing.order_type_filter,
                    )
                )

        session.commit()
        session.refresh(product)
        return ProductRead.model_validate(product)

def delete_or_archive_product(product_id: uuid.UUID) -> ProductRead:
    with SessionLocal() as session:
        product = session.query(Product).filter(Product.id == product_id).first()
        if not product:
            raise HTTPException(status_code=404, detail="Product not found")
        product.is_active = False
        session.commit()
        session.refresh(product)
        return ProductRead.model_validate(product)

def update_product_stock(product_id: uuid.UUID, new_stock: int) -> ProductRead:
    """Explicitly update stock level for consignment items."""
    with SessionLocal() as session:
        product = session.query(Product).filter(
            Product.id == product_id
        ).first()
        
        if not product:
            raise HTTPException(status_code=404, detail="Product not found")
            
        product.stock_quantity = max(0, new_stock)
        session.commit()
        session.refresh(product)
        return ProductRead.model_validate(product)
    
def adjust_product_stock(product_id: uuid.UUID, delta: int) -> ProductRead:
    """Increment or decrement product stock quantity (e.g., delta=-1 on sale)."""
    with SessionLocal() as session:
        product = session.query(Product).filter(
            Product.id == product_id, 
            Product.is_active == True
        ).first()
        
        if not product:
            raise HTTPException(status_code=404, detail="Product not found or inactive")
            
        current = product.stock_quantity or 0
        new_quantity = current + delta
        if new_quantity < 0:
            raise HTTPException(
                status_code=400, 
                detail=f"Insufficient stock for {product.name}. Available: {current}"
            )
            
        product.stock_quantity = new_quantity
        session.commit()
        session.refresh(product)
        return ProductRead.model_validate(product)
