CREATE TABLE IF NOT EXISTS staff_move_grants (
    business_id INTEGER NOT NULL,
    staff_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    enabled INTEGER NOT NULL CHECK (enabled IN (0,1)),
    generation INTEGER NOT NULL CHECK (generation > 0),
    PRIMARY KEY (business_id, staff_id),
    FOREIGN KEY (business_id, staff_id) REFERENCES staff(business_id, id),
    FOREIGN KEY (business_id, user_id) REFERENCES users(business_id, id)
);
CREATE TABLE IF NOT EXISTS staff_move_audit (
    id INTEGER PRIMARY KEY,
    business_id INTEGER NOT NULL,
    appointment_id INTEGER NOT NULL,
    staff_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    staff_name TEXT NOT NULL,
    previous_start TEXT NOT NULL,
    new_start TEXT NOT NULL,
    FOREIGN KEY (business_id, staff_id) REFERENCES staff(business_id, id),
    FOREIGN KEY (business_id, user_id) REFERENCES users(business_id, id),
    FOREIGN KEY (business_id, appointment_id) REFERENCES appointments(business_id, id)
);
