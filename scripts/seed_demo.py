"""生成可复现的演示业务库与元数据库。

用法：
    python scripts/seed_demo.py                # 生成 data/demo.db + data/meta.db
    python scripts/seed_demo.py --with-runs    # 额外预置 3 条历史问答
    python scripts/seed_demo.py --if-missing   # 数据库已存在时跳过（Docker 启动用）
"""

from __future__ import annotations

# ruff: noqa: E402
import argparse
import random
import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.config import Settings
from app.core.executor import SqlExecutor
from app.core.guard import SqlGuard
from app.core.pipeline import Pipeline
from app.core.semantic import SemanticLayer
from app.db import MetaStore
from app.errors import AppError
from app.llm.factory import create_llm

CITIES = (
    ("北京", "华北"),
    ("上海", "华东"),
    ("广州", "华南"),
    ("深圳", "华南"),
    ("杭州", "华东"),
    ("成都", "西南"),
    ("武汉", "华中"),
    ("南京", "华东"),
)
CATEGORIES = ("数码", "服饰", "家居", "美妆", "食品")
REFUND_REASONS = ("质量问题", "尺码不合适", "不想要了", "发错货", "物流太慢")
START_TIME = datetime(2025, 1, 1, 0, 0, 0)
END_TIME = datetime(2026, 12, 15, 23, 59, 59)

SCHEMA_SQL = """
CREATE TABLE users (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    city TEXT NOT NULL,
    region TEXT NOT NULL,
    age INTEGER NOT NULL,
    gender TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE products (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    category TEXT NOT NULL,
    price REAL NOT NULL,
    cost REAL NOT NULL,
    stock INTEGER NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE orders (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    status TEXT NOT NULL CHECK (status IN ('paid', 'refunded', 'cancelled')),
    created_at TEXT NOT NULL,
    paid_at TEXT,
    total_amount REAL NOT NULL
);
CREATE TABLE order_items (
    id INTEGER PRIMARY KEY,
    order_id INTEGER NOT NULL REFERENCES orders(id),
    product_id INTEGER NOT NULL REFERENCES products(id),
    quantity INTEGER NOT NULL,
    unit_price REAL NOT NULL
);
CREATE TABLE refunds (
    id INTEGER PRIMARY KEY,
    order_id INTEGER NOT NULL REFERENCES orders(id),
    amount REAL NOT NULL,
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX ix_orders_user_id ON orders(user_id);
CREATE INDEX ix_orders_created_at ON orders(created_at);
CREATE INDEX ix_order_items_order_id ON order_items(order_id);
CREATE INDEX ix_order_items_product_id ON order_items(product_id);
CREATE INDEX ix_refunds_order_id ON refunds(order_id);
"""

HISTORY_QUESTIONS = (
    "2025 年每个月的 GMV 趋势",
    "各城市的订单数排名",
    "各品类的销售额占比",
)


def _random_datetime(rng: random.Random, start: datetime, end: datetime) -> datetime:
    seconds = int((end - start).total_seconds())
    return start + timedelta(seconds=rng.randint(0, seconds))


def _iso(value: datetime) -> str:
    return value.strftime("%Y-%m-%d %H:%M:%S")


def seed_business_db(
    db_path: Path,
    *,
    users: int = 200,
    products: int = 40,
    orders: int = 3000,
    refunds: int = 200,
    seed: int = 42,
) -> dict[str, int]:
    """按固定随机种子生成业务库，返回各表行数。"""

    rng = random.Random(seed)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()

    connection = sqlite3.connect(db_path)
    try:
        connection.executescript(SCHEMA_SQL)

        user_rows = []
        for user_id in range(1, users + 1):
            city, region = rng.choice(CITIES)
            created = _random_datetime(
                rng, datetime(2024, 6, 1), datetime(2026, 11, 30)
            )
            user_rows.append(
                (
                    user_id,
                    f"用户{user_id:04d}",
                    city,
                    region,
                    rng.randint(18, 60),
                    rng.choice(("male", "female")),
                    _iso(created),
                )
            )
        connection.executemany(
            "INSERT INTO users (id, name, city, region, age, gender, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            user_rows,
        )

        product_rows = []
        for product_id in range(1, products + 1):
            category = rng.choice(CATEGORIES)
            price = round(rng.uniform(20, 2000), 2)
            product_rows.append(
                (
                    product_id,
                    f"{category}商品{product_id:03d}",
                    category,
                    price,
                    round(price * rng.uniform(0.40, 0.75), 2),
                    rng.randint(0, 500),
                    _iso(_random_datetime(rng, datetime(2024, 12, 1), datetime(2025, 6, 30))),
                )
            )
        connection.executemany(
            "INSERT INTO products (id, name, category, price, cost, stock, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            product_rows,
        )
        product_prices = [row[3] for row in product_rows]

        order_rows: list[tuple[int, int, str, str, str | None, float]] = []
        item_rows: list[tuple[int, int, int, int, float]] = []
        item_id = 1
        for order_id in range(1, orders + 1):
            created = _random_datetime(rng, START_TIME, END_TIME)
            status = "cancelled" if rng.random() < 0.06 else "paid"
            paid_at = None if status == "cancelled" else _iso(
                created + timedelta(minutes=rng.randint(1, 1800))
            )
            item_count = rng.choices((1, 2, 3, 4), weights=(0.20, 0.30, 0.30, 0.20))[0]
            total_amount = 0.0
            for _ in range(item_count):
                product_id = rng.randint(1, products)
                quantity = rng.choices((1, 2, 3), weights=(0.70, 0.22, 0.08))[0]
                unit_price = round(product_prices[product_id - 1] * rng.uniform(0.85, 1.05), 2)
                total_amount += quantity * unit_price
                item_rows.append((item_id, order_id, product_id, quantity, unit_price))
                item_id += 1
            order_rows.append(
                (order_id, rng.randint(1, users), status, _iso(created), paid_at, round(total_amount, 2))
            )
        connection.executemany(
            "INSERT INTO orders (id, user_id, status, created_at, paid_at, total_amount) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            order_rows,
        )
        connection.executemany(
            "INSERT INTO order_items (id, order_id, product_id, quantity, unit_price) "
            "VALUES (?, ?, ?, ?, ?)",
            item_rows,
        )

        paid_orders = [row for row in order_rows if row[2] == "paid"]
        refund_count = min(refunds, len(paid_orders))
        refund_targets = rng.sample(paid_orders, refund_count)
        refund_rows = []
        for index, order in enumerate(refund_targets, start=1):
            order_id, _, _, created_at, _, total_amount = order
            created = datetime.strptime(created_at, "%Y-%m-%d %H:%M:%S")
            refund_rows.append(
                (
                    index,
                    order_id,
                    round(total_amount * rng.uniform(0.3, 1.0), 2),
                    rng.choice(REFUND_REASONS),
                    _iso(created + timedelta(days=rng.randint(1, 30))),
                )
            )
        connection.executemany(
            "INSERT INTO refunds (id, order_id, amount, reason, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            refund_rows,
        )
        connection.executemany(
            "UPDATE orders SET status = 'refunded' WHERE id = ?",
            [(row[1],) for row in refund_rows],
        )
        connection.commit()
    finally:
        connection.close()

    return {
        "users": users,
        "products": products,
        "orders": orders,
        "order_items": len(item_rows),
        "refunds": len(refund_rows),
    }


def seed_meta(
    settings: Settings,
    *,
    with_runs: bool = False,
) -> dict[str, int | str]:
    """初始化元数据库：示例问题 + 可选历史 run。"""

    semantic = SemanticLayer.load(settings.semantic_config_path)
    store = MetaStore(settings.meta_db_path)
    store.init_schema()
    store.replace_examples(semantic.examples)
    seeded_runs = 0
    if with_runs and store.count_runs() == 0:
        llm = create_llm(settings, semantic)
        pipeline = Pipeline(
            settings=settings,
            semantic=semantic,
            llm=llm,
            executor=SqlExecutor(
                settings.business_db_path,
                max_rows=settings.max_rows,
                timeout_seconds=settings.query_timeout_seconds,
            ),
            guard=SqlGuard(list(semantic.tables), max_rows=settings.max_rows),
            store=store,
        )
        for question in HISTORY_QUESTIONS:
            try:
                pipeline.run(question, session_id="seed-history")
                seeded_runs += 1
            except AppError as exc:  # pragma: no cover - seed 时的兜底提示
                print(f"[seed] 预置历史失败（{question}）：{exc.message}")
    store.close()
    return {
        "examples": len(semantic.examples),
        "runs": seeded_runs,
        "meta_db": str(settings.meta_db_path),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成 InsightSQL 演示数据")
    parser.add_argument("--db-path", type=Path, default=None, help="业务库路径")
    parser.add_argument("--meta-db", type=Path, default=None, help="元数据库路径")
    parser.add_argument("--with-runs", action="store_true", help="预置 3 条历史问答")
    parser.add_argument(
        "--if-missing",
        action="store_true",
        help="业务库已存在时跳过生成（Docker 启动用）",
    )
    args = parser.parse_args(argv)

    settings = Settings()
    if args.db_path is not None:
        settings.business_db_path = args.db_path
    if args.meta_db is not None:
        settings.meta_db_path = args.meta_db

    if args.if_missing and settings.business_db_path.exists():
        counts = {"status": "skipped"}
        print(f"[seed] 业务库已存在，跳过：{settings.business_db_path}")
    else:
        counts = seed_business_db(settings.business_db_path)
        print(f"[seed] 业务库：{settings.business_db_path}")
        print(
            "[seed] 生成完成："
            + ", ".join(f"{key}={value}" for key, value in counts.items())
        )

    meta_counts = seed_meta(settings, with_runs=args.with_runs)
    print(f"[seed] 元数据库：{meta_counts['meta_db']}")
    print(f"[seed] 示例问题：{meta_counts['examples']} 条；预置历史：{meta_counts['runs']} 条")
    print("[seed] 完成。启动：uvicorn app.main:app --reload")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())