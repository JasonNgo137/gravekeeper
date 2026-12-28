# shop_store.py - what's for sale, who bought what, and which requests mods still have to handle
#
# points still go through the ledger in points.py. a purchase just remembers which row paid for it

from datetime import timedelta
from typing import NamedTuple, Optional

from gravekeeper.points import SHOW_TZ

SCHEMA = """
CREATE TABLE IF NOT EXISTS shop_items (
    guild_id INTEGER NOT NULL,
    name TEXT NOT NULL COLLATE NOCASE,
    description TEXT NOT NULL,
    price INTEGER NOT NULL,
    role_id INTEGER,
    question TEXT,
    per_show INTEGER,
    stock INTEGER,
    PRIMARY KEY (guild_id, name)
);

-- name and price are copied over, so changing an item later doesn't rewrite what people bought
CREATE TABLE IF NOT EXISTS shop_purchases (
    id INTEGER PRIMARY KEY,
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    item_name TEXT NOT NULL COLLATE NOCASE,
    price INTEGER NOT NULL,
    answer TEXT,
    created_at REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'waiting',
    ledger_id INTEGER,
    message_id INTEGER,
    handled_by INTEGER
);

-- where requests get posted for mods
CREATE TABLE IF NOT EXISTS shop_channels (
    guild_id INTEGER PRIMARY KEY,
    channel_id INTEGER NOT NULL
);
"""

# the most options discord lets a dropdown have
MAX_ITEMS = 25

# the show is on wednesdays, so anything bought from thursday on is for the next one
THURSDAY = 3

WAITING = "waiting"
APPROVED = "approved"
REFUNDED = "refunded"


class ShopItem(NamedTuple):
    name: str
    description: str
    price: int
    # the bot hands this role out itself. no role means a mod has to do something
    role_id: Optional[int] = None
    # what the buyer has to type in, like their gamertag
    question: Optional[str] = None
    # how many can be sold for each show. None means as many as people want
    per_show: Optional[int] = None
    # how many are left overall, for things that run out like merch. None means it never does
    stock: Optional[int] = None


class Purchase(NamedTuple):
    id: int
    guild_id: int
    user_id: int
    item_name: str
    price: int
    ledger_id: int


def show_week_start(now):
    # when people started buying for the show that's coming up
    midnight = now.astimezone(SHOW_TZ).replace(hour=0, minute=0, second=0, microsecond=0)
    return midnight - timedelta(days=(midnight.weekday() - THURSDAY) % 7)


class ShopStore:
    def __init__(self, points):
        self.points = points
        self.db = points.db
        self.db.executescript(SCHEMA)
        self._refund_unfinished()

    def _refund_unfinished(self):
        # if the bot died halfway through a purchase, nobody got anything and mods never saw it
        rows = self.db.execute(
            "SELECT id FROM shop_purchases WHERE status = ? AND message_id IS NULL", (WAITING,)
        ).fetchall()
        for (purchase_id,) in rows:
            self.refund(purchase_id)

    def items(self, guild_id):
        # cheapest first
        rows = self.db.execute(
            """
            SELECT name, description, price, role_id, question, per_show, stock
            FROM shop_items WHERE guild_id = ? ORDER BY price, name
            """,
            (guild_id,),
        )
        return [ShopItem(*row) for row in rows]

    def item(self, guild_id, name):
        # upper and lower case don't matter
        return next((item for item in self.items(guild_id) if item.name.lower() == name.lower()), None)

    def add_item(self, guild_id, item):
        with self.db:
            self.db.execute("INSERT INTO shop_items VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (guild_id, *item))

    def set_price(self, guild_id, name, price):
        # False if there's no such item
        with self.db:
            changed = self.db.execute(
                "UPDATE shop_items SET price = ? WHERE guild_id = ? AND name = ?", (price, guild_id, name)
            )
        return changed.rowcount > 0

    def set_stock(self, guild_id, name, stock):
        # no stock means it never runs out. False if there's no such item
        with self.db:
            changed = self.db.execute(
                "UPDATE shop_items SET stock = ? WHERE guild_id = ? AND name = ?", (stock, guild_id, name)
            )
        return changed.rowcount > 0

    def remove_item(self, guild_id, name):
        # False if there's no such item. people keep what they already bought
        with self.db:
            deleted = self.db.execute("DELETE FROM shop_items WHERE guild_id = ? AND name = ?", (guild_id, name))
        return deleted.rowcount > 0

    def channel(self, guild_id):
        row = self.db.execute("SELECT channel_id FROM shop_channels WHERE guild_id = ?", (guild_id,)).fetchone()
        return row[0] if row else None

    def set_channel(self, guild_id, channel_id):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO shop_channels VALUES (?, ?)", (guild_id, channel_id))

    def is_waiting(self, guild_id, user_id, name):
        # True if they already paid for this and don't have it yet
        return self.db.execute(
            "SELECT 1 FROM shop_purchases WHERE guild_id = ? AND user_id = ? AND item_name = ? AND status = ?",
            (guild_id, user_id, name, WAITING),
        ).fetchone() is not None

    def left(self, guild_id, item, now):
        # how many more can be sold for this show, or None if there's no limit
        if item.per_show is None:
            return None
        sold = self.db.execute(
            """
            SELECT COUNT(*) FROM shop_purchases
            WHERE guild_id = ? AND item_name = ? AND status != ? AND created_at >= ?
            """,
            (guild_id, item.name, REFUNDED, show_week_start(now).timestamp()),
        ).fetchone()[0]
        return max(item.per_show - sold, 0)

    def approved_answers(self, guild_id, name, now):
        # what people typed for this show, oldest first, without repeats
        rows = self.db.execute(
            """
            SELECT answer FROM shop_purchases
            WHERE guild_id = ? AND item_name = ? AND status = ? AND answer IS NOT NULL AND created_at >= ?
            ORDER BY id
            """,
            (guild_id, name, APPROVED, show_week_start(now).timestamp()),
        )
        return list(dict.fromkeys(answer for (answer,) in rows))

    def buy(self, guild_id, user_id, item, now, answer=None):
        # takes the points and returns the purchase, or None if they can't afford it
        if self.points.balance(guild_id, user_id) < item.price:
            return None
        with self.db:
            purchase_id = self.db.execute(
                """
                INSERT INTO shop_purchases (guild_id, user_id, item_name, price, answer, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (guild_id, user_id, item.name, item.price, answer, now.timestamp()),
            ).lastrowid
            ledger_id = self.points.spend(guild_id, user_id, item.price, f"shop {purchase_id}", now.timestamp())
            self.db.execute("UPDATE shop_purchases SET ledger_id = ? WHERE id = ?", (ledger_id, purchase_id))
            self._change_stock(guild_id, item.name, -1)
        return Purchase(purchase_id, guild_id, user_id, item.name, item.price, ledger_id)

    def set_request(self, purchase_id, message_id):
        with self.db:
            self.db.execute("UPDATE shop_purchases SET message_id = ? WHERE id = ?", (message_id, purchase_id))

    def approve(self, purchase_id, mod_id=None):
        # returns the purchase, or None if it was already approved or refunded
        with self.db:
            return self._set_status(purchase_id, APPROVED, mod_id, WAITING)

    def refund(self, purchase_id, mod_id=None):
        # gives the points back, even after it was approved. returns the purchase, or None if it was already refunded
        with self.db:
            purchase = self._set_status(purchase_id, REFUNDED, mod_id, WAITING, APPROVED)
            if purchase:
                by = f" by {mod_id}" if mod_id else ""
                self.points.take_back(purchase.ledger_id, f"shop {purchase_id} refunded{by}")
                self._change_stock(purchase.guild_id, purchase.item_name, 1)
        return purchase

    def _change_stock(self, guild_id, name, change):
        # items without stock stay that way, since adding to nothing is still nothing in sql
        self.db.execute(
            "UPDATE shop_items SET stock = stock + ? WHERE guild_id = ? AND name = ?", (change, guild_id, name)
        )

    def _set_status(self, purchase_id, status, mod_id, *allowed_from):
        # checks the old status in the same step, so two mods clicking at once can't both count
        marks = ", ".join("?" * len(allowed_from))
        changed = self.db.execute(
            f"UPDATE shop_purchases SET status = ?, handled_by = ? WHERE id = ? AND status IN ({marks})",
            (status, mod_id, purchase_id, *allowed_from),
        )
        if changed.rowcount == 0:
            return None
        return Purchase(*self.db.execute(
            "SELECT id, guild_id, user_id, item_name, price, ledger_id FROM shop_purchases WHERE id = ?",
            (purchase_id,),
        ).fetchone())
