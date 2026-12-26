-- Installed only in a new, temporary synthetic database.
-- Durable for this disposable appointment: only hashes of bearer secrets.
-- The boundary is the business-local booked start (frozen at cancellation).
CREATE TABLE guest_views (
    business_id INTEGER NOT NULL,
    appointment_id INTEGER PRIMARY KEY,
    customer_id INTEGER NOT NULL,
    mobile_hash BLOB NOT NULL,
    stage TEXT NOT NULL CHECK(stage IN ('active','cancelled','revoked')),
    link_hash BLOB UNIQUE,
    link_expires TEXT NOT NULL,
    retry_at REAL,
    failures INTEGER NOT NULL DEFAULT 0,
    CHECK ((stage='revoked') = (link_hash IS NULL)),
    FOREIGN KEY (business_id, appointment_id) REFERENCES appointments(business_id,id),
    FOREIGN KEY (business_id, customer_id) REFERENCES customers(business_id,id)
);

-- One pending challenge and one proved session per appointment and browser
-- family. A new challenge cannot change a separately proved session.
CREATE TABLE guest_view_challenges (
    appointment_id INTEGER PRIMARY KEY REFERENCES guest_views(appointment_id),
    family BLOB NOT NULL UNIQUE,
    token_hash BLOB NOT NULL UNIQUE,
    csrf_hash BLOB NOT NULL,
    code_hash BLOB NOT NULL,
    expires REAL NOT NULL
);
CREATE TABLE guest_view_sessions (
    appointment_id INTEGER PRIMARY KEY REFERENCES guest_views(appointment_id),
    family BLOB NOT NULL UNIQUE,
    token_hash BLOB NOT NULL UNIQUE,
    csrf_hash BLOB NOT NULL,
    expires REAL NOT NULL
);
-- Keep only hashed predecessors, allowing delayed requests in the same
-- browser family to be serialized without resurrecting an old proof.
CREATE TABLE guest_view_generations (
    token_hash BLOB PRIMARY KEY,
    family BLOB NOT NULL
);

CREATE TABLE guest_view_audit (
    appointment_id INTEGER NOT NULL,
    event TEXT NOT NULL,
    at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- Identity invalidations are irreversible even if the prior values return.
CREATE TRIGGER guest_view_revoked AFTER UPDATE OF stage ON guest_views
WHEN NEW.stage='revoked' AND OLD.stage!='revoked'
BEGIN
    DELETE FROM guest_view_challenges WHERE appointment_id=NEW.appointment_id;
    DELETE FROM guest_view_sessions WHERE appointment_id=NEW.appointment_id;
    INSERT INTO guest_view_audit(appointment_id,event) VALUES(NEW.appointment_id,'revoked');
END;
CREATE TRIGGER guest_contact_changed AFTER UPDATE ON customers
WHEN OLD.phone IS NOT NEW.phone OR OLD.customer_type != NEW.customer_type
     OR OLD.is_active != NEW.is_active OR OLD.business_id != NEW.business_id OR OLD.id != NEW.id
BEGIN
    UPDATE guest_views SET stage='revoked', link_hash=NULL
    WHERE customer_id=OLD.id AND business_id=OLD.business_id AND stage!='revoked';
END;
CREATE TRIGGER guest_business_changed AFTER UPDATE ON businesses
WHEN OLD.is_active != NEW.is_active OR OLD.timezone != NEW.timezone OR OLD.id != NEW.id
BEGIN
    UPDATE guest_views SET stage='revoked', link_hash=NULL
    WHERE business_id=OLD.id AND stage!='revoked';
END;
-- Only domain mutations may prepare a changed start or frozen cancellation
-- receipt. Any unsynchronized write fails closed, even if later reversed.
CREATE TRIGGER guest_appointment_changed AFTER UPDATE ON appointments
WHEN OLD.customer_id != NEW.customer_id OR OLD.business_id != NEW.business_id
     OR OLD.id != NEW.id OR OLD.status != NEW.status OR OLD.start_datetime != NEW.start_datetime
     OR OLD.cancelled_at IS NOT NEW.cancelled_at
BEGIN
    UPDATE guest_views SET stage='revoked', link_hash=NULL
    WHERE appointment_id=OLD.id AND business_id=OLD.business_id AND stage!='revoked'
      AND (
        OLD.customer_id != NEW.customer_id OR OLD.business_id != NEW.business_id OR OLD.id != NEW.id
        OR NEW.start_datetime != link_expires
        OR NOT (
            (stage='active' AND OLD.status='BOOKED' AND NEW.status='BOOKED'
                AND NEW.cancelled_at IS NULL)
            OR
            (stage='cancelled' AND OLD.status='BOOKED' AND NEW.status='CANCELLED'
                AND OLD.start_datetime=NEW.start_datetime AND NEW.cancelled_at IS NOT NULL)
        )
      );
END;
