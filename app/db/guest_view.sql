-- Installed only in a new, temporary synthetic database.
CREATE TABLE guest_views (
    business_id INTEGER NOT NULL,
    appointment_id INTEGER PRIMARY KEY,
    customer_id INTEGER NOT NULL,
    mobile TEXT NOT NULL,
    stage TEXT NOT NULL CHECK(stage IN ('link','challenge','session','revoked')),
    link_hash BLOB UNIQUE,
    link_expires REAL NOT NULL,
    retry_at REAL,
    family BLOB,
    token_hash BLOB UNIQUE,
    csrf_hash BLOB,
    code_hash BLOB,
    expires REAL NOT NULL,
    failures INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY (business_id, appointment_id) REFERENCES appointments(business_id,id),
    FOREIGN KEY (business_id, customer_id) REFERENCES customers(business_id,id)
);

-- Keep only hashed predecessors for the lifetime of this disposable database.
CREATE TABLE guest_view_generations (
    token_hash BLOB PRIMARY KEY,
    family BLOB NOT NULL
);
CREATE UNIQUE INDEX guest_view_active_family ON guest_views(family)
    WHERE stage IN ('challenge','session');

CREATE TABLE guest_view_audit (
    appointment_id INTEGER NOT NULL,
    event TEXT NOT NULL,
    at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TRIGGER guest_view_issued AFTER INSERT ON guest_views BEGIN
    INSERT INTO guest_view_audit(appointment_id,event) VALUES(NEW.appointment_id,NEW.stage);
END;
CREATE TRIGGER guest_view_transition AFTER UPDATE ON guest_views BEGIN
    INSERT INTO guest_view_audit(appointment_id,event)
    VALUES(NEW.appointment_id,CASE WHEN NEW.failures > OLD.failures THEN 'failed_code' ELSE NEW.stage END);
END;
-- Invalidate permanently even if the previous contact or status is restored.
CREATE TRIGGER guest_contact_changed AFTER UPDATE ON customers
WHEN OLD.phone IS NOT NEW.phone OR OLD.customer_type != NEW.customer_type OR OLD.is_active != NEW.is_active
BEGIN
    UPDATE guest_views SET stage='revoked', link_hash=NULL, token_hash=NULL, csrf_hash=NULL, code_hash=NULL
    WHERE customer_id=OLD.id AND business_id=OLD.business_id;
END;
CREATE TRIGGER guest_appointment_changed AFTER UPDATE ON appointments
WHEN OLD.customer_id != NEW.customer_id OR OLD.status != NEW.status
BEGIN
    UPDATE guest_views SET stage='revoked', link_hash=NULL, token_hash=NULL, csrf_hash=NULL, code_hash=NULL
    WHERE appointment_id=OLD.id AND business_id=OLD.business_id;
END;
