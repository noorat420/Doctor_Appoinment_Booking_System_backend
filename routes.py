from flask import request

from route_handlers.auth_routehandler import AuthController
from route_handlers.patient_routehandler import PatientController
from route_handlers.doctor_routehandler import DoctorController
from route_handlers.appointment_routehandler import AppointmentController
from route_handlers.availability_routehandler import AvailabilityController
from route_handlers.slot_routehandler import SlotController

from utils.decorators import roles_required, current_user_id, current_role
from utils.ratelimit import config_limit, failed_response, user_or_ip
from utils.validation import get_json_body
from services.whatsapp_service import apply_status_callback, valid_twilio_signature


def register_routes(app, limiter):
    """`limiter` = this app's Flask-Limiter instance (see extensions.create_limiter)."""

    # ---------------- HEALTH ----------------
    @app.route("/health", methods=["GET"])
    def health_check():
        return {"status": "ok"}

    # ---------------- AUTH (public) ----------------
    @app.route("/auth/register", methods=["POST"])
    @limiter.limit(config_limit("RATELIMIT_REGISTER"))
    def register():
        data = get_json_body()
        return AuthController.register(
            name=data.get("name"),
            email=data.get("email"),
            password=data.get("password"),
            role=data.get("role"),
            invitation_code=data.get("invitation_code"),
            phone=data.get("phone"),
        )

    @app.route("/auth/register/doctor", methods=["POST"])
    @limiter.limit(config_limit("RATELIMIT_REGISTER"))  # also throttles invitation-code guessing
    def register_doctor():
        data = get_json_body()
        return AuthController.register_doctor(
            name=data.get("name"),
            email=data.get("email"),
            password=data.get("password"),
            invitation_code=data.get("invitation_code")
        )

    @app.route("/auth/login", methods=["POST"])
    @limiter.limit(config_limit("RATELIMIT_LOGIN"), deduct_when=failed_response)
    def login():
        data = get_json_body()
        return AuthController.login(
            email=data.get("email"),
            password=data.get("password"),
            portal=data.get("portal")
        )

    @app.route("/auth/me", methods=["GET"])
    @roles_required("patient", "doctor")
    def me():
        return AuthController.get_current_user(current_user_id())

    # ---------------- DOCTOR ----------------
    @app.route("/doctor/dashboard", methods=["GET"])
    @roles_required("doctor")
    def doctor_dashboard():
        return DoctorController.get_dashboard()

    @app.route("/doctor/profile", methods=["GET"])
    @roles_required("doctor")
    def get_doctor_profile():
        return DoctorController.get_profile(current_user_id())

    @app.route("/doctor/profile", methods=["POST"])
    @roles_required("doctor")
    def update_doctor_profile():
        data = get_json_body()
        return DoctorController.update_profile(
            user_id=current_user_id(),
            designation=data.get("designation"),
            specialization=data.get("specialization")
        )

    @app.route("/doctor/account", methods=["DELETE"])
    @roles_required("doctor")
    def delete_doctor_account():
        return DoctorController.delete_account(current_user_id())

    # ---------------- PATIENT ----------------
    @app.route("/patient/dashboard", methods=["GET"])
    @roles_required("patient")
    def patient_dashboard():
        return PatientController.get_dashboard()

    @app.route("/patient/profile/phone", methods=["PUT"])
    @roles_required("patient")
    def update_patient_phone():
        return AuthController.update_phone(current_user_id(), get_json_body().get("phone"))

    @app.route("/patient/doctors", methods=["GET"])
    @roles_required("patient")
    def list_doctors():
        page = request.args.get("page", default=1, type=int)
        limit = request.args.get("limit", default=10, type=int)
        return PatientController.list_doctors(
            page=page,
            limit=limit,
            specialization=request.args.get("specialization"),
            q=request.args.get("q"),
        )

    @app.route("/patient/doctors/<int:doctor_id>", methods=["GET"])
    @roles_required("patient")
    def get_doctor(doctor_id):
        return PatientController.get_doctor(doctor_id)

    @app.route("/patient/doctors/<int:doctor_id>/availability", methods=["GET"])
    @roles_required("patient")
    def doctor_availability(doctor_id):
        return PatientController.get_doctor_availability(
            doctor_id,
            from_str=request.args.get("from"),
            to_str=request.args.get("to"),
        )

    # ---------------- AVAILABILITY ----------------
    @app.route("/doctor/availability", methods=["POST"])
    @roles_required("doctor")
    def create_availability():
        data = get_json_body()
        return AvailabilityController.create_slot(
            user_id=current_user_id(),
            date_str=data.get("date"),
            start_time_str=data.get("start_time"),
            end_time_str=data.get("end_time")
        )

    # ---------------- SLOT MANAGEMENT (doctor) ----------------
    @app.route("/doctor/slots", methods=["GET"])
    @roles_required("doctor")
    def doctor_slots_week():
        return SlotController.get_week(current_user_id(), request.args.get("week_start"))

    @app.route("/doctor/slots/bulk", methods=["POST"])
    @roles_required("doctor")
    def doctor_slots_bulk():
        return SlotController.bulk_create(current_user_id(), get_json_body())

    @app.route("/doctor/slots/<int:slot_id>", methods=["PATCH"])
    @roles_required("doctor")
    def doctor_slot_update(slot_id):
        return SlotController.update_status(current_user_id(), slot_id, get_json_body())

    @app.route("/doctor/slots/<int:slot_id>", methods=["DELETE"])
    @roles_required("doctor")
    def doctor_slot_delete(slot_id):
        return SlotController.delete_slot(current_user_id(), slot_id)

    @app.route("/doctor/slots/block-day", methods=["POST"])
    @roles_required("doctor")
    def doctor_slots_block_day():
        return SlotController.block_day(current_user_id(), get_json_body())

    # ---------------- APPOINTMENTS ----------------
    @app.route("/appointments", methods=["POST"])
    @limiter.limit(config_limit("RATELIMIT_BOOKING"), key_func=user_or_ip)
    @roles_required("patient")
    def book_appointment():
        data = get_json_body()
        return AppointmentController.book_appointment(
            patient_id=current_user_id(),
            slot_id=data.get("slot_id")
        )

    @app.route("/appointments/my", methods=["GET"])
    @roles_required("patient")
    def my_appointments():
        return AppointmentController.get_patient_appointments(current_user_id())

    @app.route("/appointments/doctor", methods=["GET"])
    @roles_required("doctor")
    def doctor_appointments():
        return AppointmentController.get_doctor_appointments(current_user_id())

    @app.route("/appointments/<int:appointment_id>/cancel", methods=["POST"])
    @roles_required("patient", "doctor")
    def cancel_appointment(appointment_id):
        return AppointmentController.cancel_appointment(
            appointment_id=appointment_id,
            user_id=current_user_id(),
            role=current_role()
        )

    # ---------------- WEBHOOKS (public, signature-checked) ----------------
    @app.route("/webhooks/twilio/status", methods=["POST"])
    def twilio_status_callback():
        """Twilio delivery reports for patient WhatsApp messages (incl. 63003 'not a
        WhatsApp user'). Rejected unless signed with our Twilio auth token."""
        # Validate against the exact URL we gave Twilio (proxies can change scheme/host).
        url = app.config.get("TWILIO_STATUS_CALLBACK_URL") or request.url
        if not valid_twilio_signature(url, request.form.items(multi=True),
                                      request.headers.get("X-Twilio-Signature")):
            return {"error": "Invalid signature"}, 403
        apply_status_callback(request.form.get("MessageSid"), request.form.get("MessageStatus"),
                              request.form.get("ErrorCode"))
        return "", 204
