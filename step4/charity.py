from clock import to_minutes


class CharityError(Exception):
    pass


class Charity:
    def __init__(self, people, fridge_space, driver_from, driver_until):
        self._people = people
        self._fridge_space = fridge_space
        self._driver_from = driver_from
        self._driver_until = driver_until
        self._pickups = {}

    def situation(self):
        pickups = self._pickups.values()
        return {
            "meals_still_needed": self._people - sum(p["portions"] for p in pickups),
            "free_fridge_portions": self._fridge_space
            - sum(p["portions"] for p in pickups if p["needs_fridge"]),
            "driver_available_from": self._driver_from,
            "driver_available_until": self._driver_until,
        }

    def check(self, portions, needs_fridge, pickup_time):
        now = self.situation()
        problems = []
        if portions < 1:
            problems.append("portions must be at least 1")
        if portions > now["meals_still_needed"]:
            problems.append(f"only {now['meals_still_needed']} more meals are needed")
        if needs_fridge and portions > now["free_fridge_portions"]:
            problems.append(f"the fridge only has space for {now['free_fridge_portions']} portions")
        minutes = to_minutes(pickup_time)
        if not to_minutes(self._driver_from) <= minutes <= to_minutes(self._driver_until):
            problems.append(f"the driver works from {self._driver_from} to {self._driver_until}")
        return problems

    def record(self, reservation_id, food_id, portions, needs_fridge, pickup_time):
        if reservation_id in self._pickups:
            raise CharityError(f"{reservation_id} is already recorded")
        problems = self.check(portions, needs_fridge, pickup_time)
        if problems:
            raise CharityError("; ".join(problems))
        pickup = {
            "reservation_id": reservation_id,
            "food_id": food_id,
            "portions": portions,
            "needs_fridge": needs_fridge,
            "pickup_time": pickup_time,
        }
        self._pickups[reservation_id] = pickup
        return dict(pickup)

    def pickups(self):
        return [dict(pickup) for pickup in self._pickups.values()]
