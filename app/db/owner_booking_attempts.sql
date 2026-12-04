CREATE TABLE IF NOT EXISTS owner_booking_attempts (
    business_id INTEGER NOT NULL,
    owner_user_id INTEGER NOT NULL,
    attempt_key TEXT NOT NULL CHECK (length(attempt_key) = 36),
    request_digest TEXT,
    appointment_id INTEGER,
    PRIMARY KEY (business_id, owner_user_id, attempt_key),
    CHECK ((appointment_id IS NULL AND request_digest IS NULL)
        OR (appointment_id IS NOT NULL AND request_digest IS NOT NULL AND length(request_digest) = 64)),
    FOREIGN KEY (business_id, owner_user_id) REFERENCES users(business_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (business_id, appointment_id) REFERENCES appointments(business_id, id) ON DELETE RESTRICT
);
