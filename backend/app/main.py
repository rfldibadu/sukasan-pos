from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from app.db.database import engine
from app.models import products, stocks, operationals, orders, users, notifications, settings
from fastapi.staticfiles import StaticFiles
from pathlib import Path

# Import router instances directly
from app.routers.auth_router import router as auth_router
from app.routers.products_router import router as product_router
from app.routers.stocks_router import router as stock_router
from app.routers.operationals_router import router as operational_router
from app.routers.orders_router import router as order_router
from app.routers.receipt_router import router as receipt_router
from app.routers.reports_router import router as reports_router
from app.routers.push_router import router as push_router
from app.routers.settings_router import router as settings_router


def run_startup_schema_migrations():
    """Idempotently ensures new columns and default staff principal tasks/salary days exist."""
    statements = [
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS admin_task VARCHAR DEFAULT NULL",
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS salary_day INTEGER DEFAULT NULL",
        "ALTER TABLE stock_purchases ADD COLUMN IF NOT EXISTS reimbursement_status VARCHAR NOT NULL DEFAULT 'not_applicable'",
        "ALTER TABLE stock_purchases ADD COLUMN IF NOT EXISTS reimbursed_at TIMESTAMPTZ DEFAULT NULL",
        "ALTER TABLE operational_costs ADD COLUMN IF NOT EXISTS reimbursement_status VARCHAR NOT NULL DEFAULT 'not_applicable'",
        "ALTER TABLE operational_costs ADD COLUMN IF NOT EXISTS reimbursed_at TIMESTAMPTZ DEFAULT NULL",
        "ALTER TABLE orders ADD COLUMN IF NOT EXISTS payment_breakdown JSON DEFAULT NULL",
        # Assign principal tasks for existing managers if not set
        "UPDATE users SET admin_task = 'field_manager' WHERE role = 'MANAGER' AND admin_task IS NULL AND (LOWER(full_name) LIKE '%rifaldi%' OR LOWER(username) = 'admin')",
        "UPDATE users SET admin_task = 'finance' WHERE role = 'MANAGER' AND admin_task IS NULL AND (LOWER(full_name) LIKE '%gerhana%' OR LOWER(username) LIKE 'gean%')",
        "UPDATE users SET admin_task = 'hrd' WHERE role = 'MANAGER' AND admin_task IS NULL AND (LOWER(full_name) LIKE '%apan%' OR LOWER(username) LIKE 'apan%')",
        "UPDATE users SET admin_task = 'field_manager' WHERE role = 'MANAGER' AND admin_task IS NULL",
        # Assign default salary_day = 30 for existing cashiers if not set
        "UPDATE users SET salary_day = 30 WHERE role = 'CASHIER' AND salary_day IS NULL",
        # Push subscriptions table
        """
        CREATE TABLE IF NOT EXISTS push_subscriptions (
            id UUID PRIMARY KEY,
            user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            endpoint TEXT NOT NULL UNIQUE,
            p256dh TEXT NOT NULL,
            auth TEXT NOT NULL,
            device_name VARCHAR NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """,
        "CREATE INDEX IF NOT EXISTS ix_push_subscriptions_user_id ON push_subscriptions (user_id)",
        "CREATE INDEX IF NOT EXISTS ix_push_subscriptions_endpoint ON push_subscriptions (endpoint)",
        # App settings table (for admin-configurable Void Authorization PIN, etc.)
        """
        CREATE TABLE IF NOT EXISTS app_settings (
            key VARCHAR PRIMARY KEY,
            value VARCHAR NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """,
        "INSERT INTO app_settings (key, value) VALUES ('void_pin', '0852') ON CONFLICT (key) DO NOTHING",
        "INSERT INTO app_settings (key, value) VALUES ('wifi_ssid', 'Sukasan') ON CONFLICT (key) DO NOTHING",
        "INSERT INTO app_settings (key, value) VALUES ('wifi_password', 'Buttercloud') ON CONFLICT (key) DO NOTHING",
        # Menu-to-RawStock recipe/ingredient deduction links
        """
        CREATE TABLE IF NOT EXISTS product_ingredients (
            id UUID PRIMARY KEY,
            product_id UUID NOT NULL REFERENCES products(id) ON DELETE CASCADE,
            raw_stock_id UUID NOT NULL REFERENCES raw_stocks(id) ON DELETE CASCADE,
            quantity_used DOUBLE PRECISION NOT NULL,
            order_type_filter VARCHAR NOT NULL DEFAULT 'all'
        )
        """,
        "CREATE INDEX IF NOT EXISTS ix_product_ingredients_product_id ON product_ingredients (product_id)",
        "CREATE INDEX IF NOT EXISTS ix_product_ingredients_raw_stock_id ON product_ingredients (raw_stock_id)",
    ]
    try:
        with engine.begin() as conn:
            for stmt in statements:
                conn.execute(text(stmt))

            # Idempotently seed Boneva Air Mineral -> Boneva air minearal 600ml (1 pcs, all orders)
            boneva_prod = conn.execute(
                text("SELECT id FROM products WHERE LOWER(name) = 'boneva air mineral' LIMIT 1")
            ).first()
            boneva_stock = conn.execute(
                text("SELECT id FROM raw_stocks WHERE LOWER(name) LIKE '%boneva%' LIMIT 1")
            ).first()
            if boneva_prod and boneva_stock:
                existing_link = conn.execute(
                    text(
                        "SELECT id FROM product_ingredients "
                        "WHERE product_id = :pid AND raw_stock_id = :sid LIMIT 1"
                    ),
                    {"pid": boneva_prod[0], "sid": boneva_stock[0]},
                ).first()
                if not existing_link:
                    import uuid as _uuid

                    conn.execute(
                        text(
                            "INSERT INTO product_ingredients (id, product_id, raw_stock_id, quantity_used, order_type_filter) "
                            "VALUES (:id, :pid, :sid, 1.0, 'all')"
                        ),
                        {"id": _uuid.uuid4(), "pid": boneva_prod[0], "sid": boneva_stock[0]},
                    )
    except Exception as e:
        print(f"[Startup Migration Notice] {e}")


run_startup_schema_migrations()

# Auto-create tables in pgAdmin on boot
# products.Base.metadata.create_all(bind=engine)
# stocks.Base.metadata.create_all(bind=engine)
# operationals.Base.metadata.create_all(bind=engine)
# orders.Base.metadata.create_all(bind=engine)
# users.Base.metadata.create_all(bind=engine)

app = FastAPI(
    title="Sukasan POS API",
    description="Backend API for Sukasan Coffee POS and Management System",
    version="1.0.0"
)

static_dir = Path("app/static")
app.mount("/static", StaticFiles(directory=static_dir), name="static")

# Enable CORS for Next.js frontend (local + custom domain + remote tunnels)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "https://sukasancoffee-pos.my.id",
        "https://www.sukasancoffee-pos.my.id",
    ],
    allow_origin_regex=r"https://.*\.(sukasancoffee-pos\.my\.id|trycloudflare\.com|ngrok-free\.app|ngrok\.app|ngrok\.io|devtunnels\.ms)",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Register routers cleanly
app.include_router(auth_router, prefix="/api")
app.include_router(product_router, prefix="/api")
app.include_router(stock_router, prefix="/api")
app.include_router(operational_router, prefix="/api")
app.include_router(order_router, prefix="/api")
app.include_router(receipt_router, prefix="/api")
app.include_router(reports_router, prefix="/api")
app.include_router(push_router, prefix="/api")
app.include_router(settings_router, prefix="/api")

@app.get("/api/health")
def health_check():
    return {
        "status": "success", 
        "message": "We runing smooth gng.",
        "version": "1.0.0"
        }
