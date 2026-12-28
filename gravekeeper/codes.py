# codes.py - the short random IDs people see on goals and events, like K7M2QPX4
#
# 8 characters gives over 800 billion of them, so they never run out or need a reset

import secrets

# no 0, O, 1, I or L, since those are easy to mix up
CHARACTERS = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
LENGTH = 8


def random_code():
    return "".join(secrets.choice(CHARACTERS) for _ in range(LENGTH))


def clean_code(typed):
    # so it doesn't matter if someone types it in lowercase or copies a space with it
    return typed.strip().upper()


def new_code(db, table):
    # draws again if that one's taken
    while True:
        code = random_code()
        if db.execute(f"SELECT 1 FROM {table} WHERE code = ?", (code,)).fetchone() is None:
            return code


def add_codes(db, table):
    # gives the table a code column, and a code to every row that doesn't have one yet. safe to run on every start
    with db:
        if "code" not in {column[1] for column in db.execute(f"PRAGMA table_info({table})")}:
            db.execute(f"ALTER TABLE {table} ADD COLUMN code TEXT")
        db.execute(f"CREATE UNIQUE INDEX IF NOT EXISTS {table}_by_code ON {table} (code)")
        for (row_id,) in db.execute(f"SELECT id FROM {table} WHERE code IS NULL").fetchall():
            db.execute(f"UPDATE {table} SET code = ? WHERE id = ?", (new_code(db, table), row_id))
