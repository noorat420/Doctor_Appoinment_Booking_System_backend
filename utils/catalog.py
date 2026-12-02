"""Allowed values for doctor profile fields.

Mirrors frontend/src/lib/specialties.js — keep the two lists in sync.
Patients filter doctors by exact (case-insensitive) specialization, so free text
here would make doctors unfindable.
"""

DESIGNATIONS = (
    "Dr.", "MBBS", "MD", "MS", "BDS", "MDS", "BAMS", "BHMS", "DM", "MCh", "DNB", "PhD",
)

SPECIALIZATIONS = (
    "General Practitioner", "Cardiologist", "Dermatologist", "Endocrinologist",
    "Gastroenterologist", "Neurologist", "Oncologist", "Ophthalmologist",
    "Orthopedic Surgeon", "Pediatrician", "Psychiatrist", "Pulmonologist",
    "Radiologist", "Urologist", "Gynecologist", "ENT Specialist", "Dentist",
    "Physiotherapist", "Other",
)
