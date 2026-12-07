CREATE TABLE IF NOT EXISTS guest_booking_attempts (
    business_id INTEGER NOT NULL,
    staff_id INTEGER NOT NULL,
    key_hash TEXT NOT NULL,
    request_digest TEXT,
    start_datetime TEXT,
    PRIMARY KEY (business_id, staff_id, key_hash),
    CHECK ((request_digest IS NULL) = (start_datetime IS NULL)),
    FOREIGN KEY (business_id, staff_id) REFERENCES staff(business_id, id) ON DELETE RESTRICT
)
