import uuid
from pydantic import BaseModel, Field
from typing import List, Literal, Optional
from app.models.products import ItemType, MainCategory

# ==========================================
# VENDOR SCHEMAS
# ==========================================
class VendorBase(BaseModel):
    name: str
    contact_info: Optional[str] = None

class VendorIn(VendorBase):
    pass

class VendorResponse(VendorBase):
    id: uuid.UUID
    is_active: bool

    class Config:
        from_attributes = True

# ==========================================
# PRODUCT INGREDIENT (RECIPE LINK) SCHEMAS
# ==========================================
class ProductIngredientIn(BaseModel):
    raw_stock_id: uuid.UUID
    quantity_used: float = Field(..., gt=0)
    order_type_filter: Literal["all", "dine_in", "takeaway"] = "all"


class ProductIngredientRead(BaseModel):
    id: uuid.UUID
    raw_stock_id: uuid.UUID
    raw_stock_name: Optional[str] = None
    raw_stock_unit: Optional[str] = None
    quantity_used: float
    order_type_filter: str = "all"

    class Config:
        from_attributes = True


# ==========================================
# PRODUCT SCHEMAS
# ==========================================
class ProductBase(BaseModel):
    name: str
    item_type: ItemType
    retail_price: float = Field(..., ge=0)
    main_category: Optional[MainCategory] = None
    stock_quantity: Optional[int] = Field(None, ge=0)
    consignment_fee: Optional[float] = Field(None, ge=0)
    vendor_id: Optional[uuid.UUID] = None

class ProductIn(ProductBase):
    retail_price: float = Field(..., gt=0)
    ingredients: Optional[List[ProductIngredientIn]] = None

class ProductUpdate(BaseModel):
    name: Optional[str] = None
    item_type: Optional[ItemType] = None
    retail_price: Optional[float] = Field(None, ge=0)
    main_category: Optional[MainCategory] = None
    stock_quantity: Optional[int] = Field(None, ge=0)
    consignment_fee: Optional[float] = Field(None, ge=0)
    vendor_id: Optional[uuid.UUID] = None
    is_active: Optional[bool] = None
    ingredients: Optional[List[ProductIngredientIn]] = None

class ProductRead(ProductBase):
    id: uuid.UUID
    is_active: bool
    # Optional nested data so Next.js can read the vendor object directly if needed
    vendor: Optional[VendorResponse] = None
    ingredients: List[ProductIngredientRead] = []

    class Config:
        from_attributes = True
