"""Booking as RR web does it (user, 2026-12-01; md/RR_VEHICLE_OWNERSHIP_AND_HIRE.md section 13a).

- trips.rr_back_entry_date: + New Trip on an earlier date - RR's trip-level back date (create_trip `back_entry_date`,
  RR web's add-parcel "Date of parcel creation"); empty = the trip's creation time, as before.
- trip_booking_events.booking_date: the booking date used by a re-booking (RR's award_vehicle `booking_back_date`) or a
  vehicle-provider edit (RR's get_edit_booked_vehicle_details `booking_date`).
- booking amounts keep up to 5 decimals, as RR web's booking amount field (pattern \\d+(\\.\\d{1,5})?, max 99,999,999).

Revision ID: 116
Revises: 115
"""

import sqlalchemy as sa
from alembic import op

revision = '116'
down_revision = '115'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('trips', sa.Column('rr_back_entry_date', sa.TIMESTAMP(timezone=True), nullable=True))
    op.add_column('trip_booking_events', sa.Column('booking_date', sa.TIMESTAMP(timezone=True), nullable=True))
    op.alter_column('trips', 'booking_amount', type_=sa.Numeric(15, 5), existing_type=sa.Numeric(12, 2),
                    existing_nullable=True)
    op.alter_column('trip_booking_events', 'booking_amount', type_=sa.Numeric(15, 5),
                    existing_type=sa.Numeric(12, 2), existing_nullable=True)


def downgrade():
    op.alter_column('trip_booking_events', 'booking_amount', type_=sa.Numeric(12, 2),
                    existing_type=sa.Numeric(15, 5), existing_nullable=True)
    op.alter_column('trips', 'booking_amount', type_=sa.Numeric(12, 2), existing_type=sa.Numeric(15, 5),
                    existing_nullable=True)
    op.drop_column('trip_booking_events', 'booking_date')
    op.drop_column('trips', 'rr_back_entry_date')
