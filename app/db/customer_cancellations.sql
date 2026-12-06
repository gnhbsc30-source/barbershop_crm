CREATE TABLE IF NOT EXISTS customer_cancellations (
    business_id INTEGER NOT NULL,
    appointment_id INTEGER NOT NULL,
    cancelled_at TEXT NOT NULL,
    PRIMARY KEY (business_id, appointment_id),
    FOREIGN KEY (business_id, appointment_id)
        REFERENCES appointments(business_id, id) ON DELETE RESTRICT
)
