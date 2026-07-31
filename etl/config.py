import os

RAW_DIR = os.path.join(os.path.dirname(__file__), "..", "data", "raw")
DB_PATH = os.path.join(os.path.dirname(__file__), "..", "warehouse.db")

ID_HEX32 = r"^[0-9a-f]{32}$"

BRAZIL_STATES = {
    "AC", "AL", "AP", "AM", "BA", "CE", "DF", "ES", "GO", "MA", "MT", "MS",
    "MG", "PA", "PB", "PR", "PE", "PI", "RJ", "RN", "RS", "RO", "RR", "SC",
    "SP", "SE", "TO",
}

ORDER_STATUSES = {
    "delivered", "shipped", "canceled", "unavailable",
    "invoiced", "processing", "created", "approved",
}

PAYMENT_TYPES = {"credit_card", "boleto", "voucher", "debit_card", "not_defined"}

# Brazil's rough bounding box, used as a sanity check on geolocation coords
BRAZIL_LAT_RANGE = (-34.0, 5.5)
BRAZIL_LNG_RANGE = (-74.0, -32.0)

SOURCE_FILES = {
    "customers": "olist_customers_dataset.csv",
    "geolocation": "olist_geolocation_dataset.csv",
    "sellers": "olist_sellers_dataset.csv",
    "products": "olist_products_dataset.csv",
    "category_translation": "product_category_name_translation.csv",
    "orders": "olist_orders_dataset.csv",
    "order_items": "olist_order_items_dataset.csv",
    "order_payments": "olist_order_payments_dataset.csv",
    "order_reviews": "olist_order_reviews_dataset.csv",
}

# load order matters - parent tables (customers, sellers, products, category
# translation) need to exist before we can run referential checks on the
# tables that point at them
LOAD_ORDER = [
    "customers", "sellers", "category_translation", "products",
    "orders", "order_items", "order_payments", "order_reviews", "geolocation",
]
