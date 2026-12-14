"""Fields collected in the SCAN profile before an ICD-10 handoff check."""

SCAN_COMMON_FIELDS = (
    "chief_complaint", "onset", "frequency", "distress", "impact_work_study",
    "impact_home_self_care", "impact_social", "recovery", "treatment_history",
    "family_history", "example", "duration", "impact",
)

SCAN_BRANCH_FIELDS = {
    "gad": ("gad", "gad_course", "gad_body"),
    "panic": ("panic", "panic_episode", "panic_recurrence"),
    "social": ("social_situation", "social_reaction", "social_avoidance", "social_impact",
               "social_body", "social_expected"),
    "depression": ("depression_mood", "depression_interest", "depression_energy",
                   "depression_concentration", "depression_thinking", "depression_slowing",
                   "depression_daily_tasks", "depression_course", "depression_previous_episode"),
    "ocd": ("ocd_pattern", "ocd_resistance", "ocd_insight", "ocd_onset", "ocd_impact", "ocd_relief"),
    "ptsd": ("ptsd_event", "ptsd_timeline", "ptsd_reexperience", "ptsd_avoidance", "ptsd_arousal",
             "ptsd_cues", "ptsd_memory", "ptsd_numbing", "ptsd_impact"),
}

DIFFERENTIAL_DIRECTIONS = {
    "mania_history": {"depression"},
    "substance_or_medical": {"depression", "gad", "panic", "social"},
    "psychotic_experiences": {"depression", "social", "panic", "ocd"},
}

SCAN_DEFERRED_FIELD_PREFIX = "scan_deferred_field:"


def scan_intake_fields(branch: str, reported: set[str], *, avoid_trauma: bool) -> tuple[str, ...]:
    common = [key for key in SCAN_COMMON_FIELDS if key != "example" or not avoid_trauma]
    if branch == "ptsd" and avoid_trauma:
        return ()
    if "sleep_concern" in reported:
        common.extend(("sleep_baseline", "sleep_pattern", "sleep_course", "sleep_impact"))
        if branch == "depression":
            common.append("sleep_mood_timing")
    fields = list(SCAN_BRANCH_FIELDS[branch])
    fields.extend(field for field, directions in DIFFERENTIAL_DIRECTIONS.items() if branch in directions)
    if branch == "depression" and "mania_history" in reported:
        fields.extend(("mania_duration", "mania_activity", "mania_speech", "mania_sleep"))
    return (*common, *fields)
