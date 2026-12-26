from clock import to_minutes


class RestaurantError(Exception):
    pass


class Restaurant:
    def __init__(self, foods):
        self._foods = {food["id"]: dict(food) for food in foods}
        self._reservations = []

    def surplus(self):
        return [dict(food) for food in self._foods.values() if food["portions"] > 0]

    def reserve(self, food_id, portions, pickup_time):
        food = self._foods.get(food_id)
        if food is None:
            raise RestaurantError(f"unknown food_id '{food_id}', use one of {sorted(self._foods)}")
        if portions < 1:
            raise RestaurantError("portions must be at least 1")
        if portions > food["portions"]:
            raise RestaurantError(f"only {food['portions']} portions of {food_id} are left")
        if to_minutes(pickup_time) < to_minutes(food["ready_at"]):
            raise RestaurantError(f"{food_id} is ready at {food['ready_at']}")
        if to_minutes(pickup_time) > to_minutes(food["safe_until"]):
            raise RestaurantError(f"{food_id} is only safe until {food['safe_until']}")
        food["portions"] -= portions
        reservation = {
            "reservation_id": f"R{len(self._reservations) + 1}",
            "food_id": food_id,
            "portions": portions,
            "needs_fridge": food["needs_fridge"],
            "pickup_time": pickup_time,
        }
        self._reservations.append(reservation)
        return dict(reservation)

    def reservations(self):
        return [dict(reservation) for reservation in self._reservations]
