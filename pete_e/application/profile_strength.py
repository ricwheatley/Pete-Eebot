"""Optional profile strength inputs for existing context consumers."""

from datetime import date, timedelta

from pete_e.domain.command_target import local_today


class ProfileStrengthReader:
    def __init__(self, dal, profile):
        self._dal = dal
        self.profile = profile

    def get_latest_training_maxes(self):
        if self.profile.id is None:
            return {}
        from pete_e.domain.workout_switch import switch_for
        if switch_for(self._dal,self.profile.id):
            return {}
        return self._dal.get_latest_training_maxes_for_profile(self.profile.id)

    def get_recent_strength_workouts(self, *, days=14, end_date=None):
        end = end_date or local_today(date.today)
        from pete_e.application.profile_workouts import ProfileWorkoutReader
        facts = ProfileWorkoutReader(self._dal,self.profile,end-timedelta(days=days-1),end).strength()
        if facts["load_status"] not in {"available","partial"}:
            return []
        return facts["workouts"]

    def get_recent_adherence_signal(self, **kwargs):
        # A profile without an explicit plan/window comparison has no adherence.
        return None
