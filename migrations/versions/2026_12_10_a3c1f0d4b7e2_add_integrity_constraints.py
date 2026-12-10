"""add integrity constraints

The database now enforces the core business rules itself, so a bug in the
application cannot store a negative balance or two overlapping bookings.

Revision ID: a3c1f0d4b7e2
Revises: 319ef2957faf
Create Date: 2026-12-10 09:40:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "a3c1f0d4b7e2"
down_revision: str | None = "319ef2957faf"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Short names: the "ck_<table>_" prefix comes from the metadata naming convention.
CHECKS = [
    ("users", "points_not_negative", "points >= 0"),
    ("hotels", "grade_range", "grade BETWEEN 1 AND 5"),
    ("rooms", "price_not_negative", "price >= 0"),
    ("rooms", "guests_valid", "adults >= 1 AND children >= 0"),
    ("bookings", "dates_ordered", "date_from < date_to"),
    ("bookings", "total_days_match", "total_days = date_to - date_from"),
    ("bookings", "price_not_negative", "total_price >= 0"),
]


def upgrade() -> None:
    for table, name, condition in CHECKS:
        op.create_check_constraint(name, table, condition)

    # btree_gist lets one GiST index combine "=" on room_id with "&&" on dates.
    op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist")
    op.execute(
        """
        ALTER TABLE bookings
        ADD CONSTRAINT no_overlapping_bookings
        EXCLUDE USING gist (room_id WITH =, daterange(date_from, date_to, '[)') WITH &&)
        WHERE (is_active)
        """
    )


def downgrade() -> None:
    op.drop_constraint("no_overlapping_bookings", "bookings")
    for table, name, _ in reversed(CHECKS):
        op.drop_constraint(op.f(f"ck_{table}_{name}"), table, type_="check")
