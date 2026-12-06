import enum
import uuid
from typing import Optional
from sqlalchemy import String, Float, Boolean, Integer, Enum as SQLEnum, ForeignKey
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.db.database import Base
from app.models.stocks import RawStock

class ItemType(str, enum.Enum):
    MAIN = "MAIN"
    CONSIGNMENT = "CONSIGNMENT"
    ADD_ON = "ADD_ON"

class MainCategory(str, enum.Enum):
    COFFEE = "COFFEE"
    NON_COFFEE = "NON_COFFEE"
    SNACKS = "SNACKS"
    FOODS = "FOODS"
    CUSTOM = "CUSTOM"

class Vendor(Base):
    __tablename__ = "vendors"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), 
        primary_key=True, 
        default=uuid.uuid4, 
        index=True
    )
    name: Mapped[str] = mapped_column(String, nullable=False, index=True)
    contact_info: Mapped[str | None] = mapped_column(String, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    products: Mapped[list["Product"]] = relationship("Product", back_populates="vendor")

class Product(Base):
    __tablename__ = "products"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), 
        primary_key=True, 
        default=uuid.uuid4, 
        index=True
    )
    name: Mapped[str] = mapped_column(String, nullable=False, index=True)
    retail_price: Mapped[float] = mapped_column(Float, nullable=False)
    item_type: Mapped[ItemType] = mapped_column(
        SQLEnum(ItemType, values_callable=lambda x: [e.value for e in x]), 
        nullable=False
    )
    main_category: Mapped[MainCategory | None] = mapped_column(
        SQLEnum(MainCategory, values_callable=lambda x: [e.value for e in x]), 
        nullable=True
    )
    consignment_fee: Mapped[float | None] = mapped_column(Float, nullable=True)
    stock_quantity: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    
    vendor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("vendors.id"), nullable=True)
    
    vendor: Mapped[Vendor | None] = relationship("Vendor", back_populates="products", lazy="joined")
    ingredients: Mapped[list["ProductIngredient"]] = relationship(
        "ProductIngredient",
        back_populates="product",
        cascade="all, delete-orphan",
        lazy="selectin",
    )


class ProductIngredient(Base):
    """Links a menu item to optional raw stock items deducted when sold."""
    __tablename__ = "product_ingredients"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        index=True,
    )
    product_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("products.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    raw_stock_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("raw_stocks.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    quantity_used: Mapped[float] = mapped_column(Float, nullable=False)
    order_type_filter: Mapped[str] = mapped_column(String, default="all", nullable=False)

    product: Mapped["Product"] = relationship("Product", back_populates="ingredients")
    raw_stock: Mapped["RawStock"] = relationship("RawStock", lazy="joined")

    @property
    def raw_stock_name(self) -> Optional[str]:
        return self.raw_stock.name if self.raw_stock else None

    @property
    def raw_stock_unit(self) -> Optional[str]:
        return self.raw_stock.unit if self.raw_stock else None
