# User model
from extensions import db
from utils.timeutils import utcnow

ROLES = ("patient", "doctor", "manager")


class User(db.Model):
    __tablename__ = "users"
    __table_args__ = (
        db.CheckConstraint("role IN ('patient', 'doctor', 'manager')", name="ck_user_role"),
    )

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    # patient: self-registers · doctor: account created by a manager · manager: `flask create-manager`
    role = db.Column(db.String(20), nullable=False)
    # Mobile/WhatsApp number in E.164 (+919876543210). Required at patient sign-up; set by a
    # manager for doctors and via the CLI for managers. Used for WhatsApp notifications and
    # password-reset codes. Null for older accounts without one.
    phone = db.Column(db.String(20), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow)

    # Forgot-password: one active WhatsApp code per user (see services/password_reset.py).
    reset_code_hash = db.Column(db.String(64), nullable=True)   # HMAC-SHA256 hex, never the code
    reset_expires_at = db.Column(db.DateTime(timezone=True), nullable=True)
    reset_sent_at = db.Column(db.DateTime(timezone=True), nullable=True)
    reset_attempts = db.Column(db.Integer, nullable=False, default=0, server_default="0")
