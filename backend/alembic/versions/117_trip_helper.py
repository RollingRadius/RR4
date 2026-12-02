"""The truck's Helper (khalassi) on our trip, as RR keeps him (user, 2026-12-02; md/RR_VEHICLE_OWNERSHIP_AND_HIRE.md
section 15).

RR web's crew dialog holds a Driver and an optional Helper (an RR user, no papers of his own) and saves both with
add_vehicle_crew into vehicles.crew and trips.crew. Stage 1 now keeps the Helper's RR user id, name and phone.

Revision ID: 117
Revises: 116
"""

import sqlalchemy as sa
from alembic import op

revision = '117'
down_revision = '116'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('trips', sa.Column('s1_helper_rr_user_id', sa.String(24), nullable=True))
    op.add_column('trips', sa.Column('s1_helper_name', sa.String(100), nullable=True))
    op.add_column('trips', sa.Column('s1_helper_phone', sa.String(20), nullable=True))


def downgrade():
    op.drop_column('trips', 's1_helper_phone')
    op.drop_column('trips', 's1_helper_name')
    op.drop_column('trips', 's1_helper_rr_user_id')
