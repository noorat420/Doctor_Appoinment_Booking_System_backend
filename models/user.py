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
    # Patient's mobile/WhatsApp number in E.164 (+919876543210). Null for doctors/managers and
    # for patients who registered before it was collected.
    phone = db.Column(db.String(20), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow)
