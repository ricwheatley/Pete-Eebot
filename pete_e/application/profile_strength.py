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
        return self._dal.get_latest_training_maxes_for_profile(self.profile.id)

    def get_recent_strength_workouts(self, *, days=14, end_date=None):
        end = end_date or local_today(date.today)
        facts = self._dal.get_strength_facts_for_profile(
            self.profile.id, start_date=end - timedelta(days=days - 1), end_date=end
        )
        if facts["load_status"] != "available":
            return []
        return facts["workouts"]

    def get_recent_adherence_signal(self, **kwargs):
        # A profile without an explicit plan/window comparison has no adherence.
        return None
