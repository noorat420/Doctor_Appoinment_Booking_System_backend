from flask import request

from route_handlers.auth_routehandler import AuthController
from route_handlers.patient_routehandler import PatientController
from route_handlers.doctor_routehandler import DoctorController
from route_handlers.manager_routehandler import ManagerController
from route_handlers.appointment_routehandler import AppointmentController
from route_handlers.slot_routehandler import SlotController

from utils.decorators import (current_user_id, require_doctor, require_manager, require_patient,
                              roles_required)
from utils.ratelimit import config_limit, failed_response, user_or_ip
from utils.validation import get_json_body, parse_int
from services.whatsapp_service import apply_status_callback, valid_twilio_signature


def register_routes(app, limiter):
    """`limiter` = this app's Flask-Limiter instance (see extensions.create_limiter).

    Access model (enforced here, per route):
      patient  - self-registers; browses active doctors, books/cancels own appointments
      manager  - no self-registration; manages doctors, slots and all appointments
      doctor   - read-only: own schedule, today up to 30 days ahead
    """

    # ---------------- HEALTH ----------------
    @app.route("/health", methods=["GET"])
    def health_check():
        return {"status": "ok"}

    # ---------------- AUTH (public) ----------------
    @app.route("/auth/register", methods=["POST"])
    @limiter.limit(config_limit("RATELIMIT_REGISTER"))
    def register():
        """Patients only."""
        data = get_json_body()
        return AuthController.register(
            name=data.get("name"),
            email=data.get("email"),
            password=data.get("password"),
            phone=data.get("phone"),
            role=data.get("role"),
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

    @app.route("/auth/password/forgot", methods=["POST"])
    @limiter.limit(config_limit("RATELIMIT_PASSWORD_FORGOT"))
    def forgot_password():
        """Any role. Sends a 6-digit code to the account's WhatsApp number (if any)."""
        data = get_json_body()
        return AuthController.forgot_password(data.get("email"), data.get("portal"))

    @app.route("/auth/password/reset", methods=["POST"])
    @limiter.limit(config_limit("RATELIMIT_PASSWORD_RESET"))
    def reset_password():
        data = get_json_body()
        return AuthController.reset_password(data.get("email"), data.get("code"),
                                             data.get("password"), data.get("portal"))

    @app.route("/auth/me", methods=["GET"])
    @roles_required("patient", "doctor", "manager")
    def me():
        return AuthController.get_current_user(current_user_id())

    # ---------------- PATIENT ----------------
    @app.route("/patient/profile/phone", methods=["PUT"])
    @require_patient
    def update_patient_phone():
        return AuthController.update_phone(current_user_id(), get_json_body().get("phone"))

    @app.route("/patient/doctors", methods=["GET"])
    @require_patient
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
    @require_patient
    def get_doctor(doctor_id):
        return PatientController.get_doctor(doctor_id)

    @app.route("/patient/doctors/<int:doctor_id>/availability", methods=["GET"])
    @require_patient
    def doctor_availability(doctor_id):
        return PatientController.get_doctor_availability(
            doctor_id,
            from_str=request.args.get("from"),
            to_str=request.args.get("to"),
        )

    @app.route("/appointments", methods=["POST"])
    @limiter.limit(config_limit("RATELIMIT_BOOKING"), key_func=user_or_ip)
    @require_patient
    def book_appointment():
        data = get_json_body()
        return AppointmentController.book(current_user_id(), data.get("slot_id"), booked_by="patient")

    @app.route("/appointments/my", methods=["GET"])
    @require_patient
    def my_appointments():
        return AppointmentController.get_patient_appointments(current_user_id())

    @app.route("/appointments/<int:appointment_id>/cancel", methods=["POST"])
    @require_patient
    def cancel_appointment(appointment_id):
        return AppointmentController.cancel(appointment_id, cancelled_by="patient",
                                            patient_id=current_user_id())

    # ---------------- DOCTOR (read-only) ----------------
    @app.route("/doctor/schedule/today", methods=["GET"])
    @require_doctor
    def doctor_today_schedule():
        # Takes no date parameter: always the clinic's today.
        return DoctorController.get_today_schedule(current_user_id())

    @app.route("/doctor/schedule", methods=["GET"])
    @require_doctor
    def doctor_schedule():
        # ?date=YYYY-MM-DD, today..today+30 (clinic time); defaults to today.
        return DoctorController.get_schedule(current_user_id(), request.args.get("date"))

    # ---------------- MANAGER: doctors ----------------
    @app.route("/manager/doctors", methods=["GET"])
    @require_manager
    def manager_list_doctors():
        return ManagerController.list_doctors(request.args.get("q"), request.args.get("status"))

    @app.route("/manager/doctors", methods=["POST"])
    @require_manager
    def manager_create_doctor():
        return ManagerController.create_doctor(get_json_body())

    @app.route("/manager/doctors/<int:doctor_id>", methods=["GET"])
    @require_manager
    def manager_get_doctor(doctor_id):
        return ManagerController.get_doctor(doctor_id)

    @app.route("/manager/doctors/<int:doctor_id>", methods=["PATCH"])
    @require_manager
    def manager_update_doctor(doctor_id):
        return ManagerController.update_doctor(doctor_id, get_json_body())

    @app.route("/manager/doctors/<int:doctor_id>/status", methods=["PATCH"])
    @require_manager
    def manager_set_doctor_status(doctor_id):
        return ManagerController.set_doctor_active(doctor_id, get_json_body())

    # ---------------- MANAGER: slots ----------------
    @app.route("/manager/doctors/<int:doctor_id>/slots", methods=["GET"])
    @require_manager
    def manager_doctor_slots_week(doctor_id):
        return SlotController.get_week(doctor_id, request.args.get("week_start"))

    @app.route("/manager/doctors/<int:doctor_id>/slots/bulk", methods=["POST"])
    @require_manager
    def manager_doctor_slots_bulk(doctor_id):
        return SlotController.bulk_create(doctor_id, get_json_body())

    @app.route("/manager/doctors/<int:doctor_id>/slots/block-day", methods=["POST"])
    @require_manager
    def manager_doctor_slots_block_day(doctor_id):
        return SlotController.block_day(doctor_id, get_json_body())

    @app.route("/manager/doctors/<int:doctor_id>/availability", methods=["GET"])
    @require_manager
    def manager_doctor_availability(doctor_id):
        """Bookable slots (same rules as the patient view) for booking on a patient's behalf."""
        return PatientController.get_doctor_availability(
            doctor_id, from_str=request.args.get("from"), to_str=request.args.get("to"))

    @app.route("/manager/slots/<int:slot_id>", methods=["PATCH"])
    @require_manager
    def manager_slot_update(slot_id):
        return SlotController.update_status(slot_id, get_json_body())

    @app.route("/manager/slots/<int:slot_id>", methods=["DELETE"])
    @require_manager
    def manager_slot_delete(slot_id):
        return SlotController.delete_slot(slot_id)

    # ---------------- MANAGER: appointments & patients ----------------
    @app.route("/manager/appointments", methods=["GET"])
    @require_manager
    def manager_list_appointments():
        return AppointmentController.search(request.args)

    @app.route("/manager/appointments", methods=["POST"])
    @limiter.limit(config_limit("RATELIMIT_BOOKING"), key_func=user_or_ip)
    @require_manager
    def manager_book_appointment():
        data = get_json_body()
        patient_id = data.get("patient_id")
        if patient_id is None or patient_id == "":
            return {"error": "patient_id is required", "fields": {"patient_id": "Select a patient"}}, 400
        return AppointmentController.book(parse_int(patient_id, "patient_id", min_value=1),
                                          data.get("slot_id"), booked_by="manager")

    @app.route("/manager/appointments/<int:appointment_id>/cancel", methods=["POST"])
    @require_manager
    def manager_cancel_appointment(appointment_id):
        return AppointmentController.cancel(appointment_id, cancelled_by="manager")

    @app.route("/manager/patients", methods=["GET"])
    @require_manager
    def manager_search_patients():
        return ManagerController.search_patients(request.args.get("q"))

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
