CREATE TABLE IF NOT EXISTS customer_reschedules (
    id INTEGER NOT NULL,
    business_id INTEGER NOT NULL,
    appointment_id INTEGER NOT NULL,
    staff_id INTEGER NOT NULL,
    previous_start TEXT NOT NULL,
    previous_end TEXT NOT NULL,
    new_start TEXT NOT NULL,
    new_end TEXT NOT NULL,
    PRIMARY KEY (business_id, id),
    FOREIGN KEY (business_id, appointment_id)
        REFERENCES appointments(business_id, id) ON DELETE RESTRICT
)
