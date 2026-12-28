"""A small network that says where a moving enemy will be when the shot gets there, trained on the paths of the enemies in
recorded matches. It sees the last 0.8 seconds of the enemy and of the player, the walls around the enemy and the time
the shot takes. Everything is in tiles, turned so that the enemy is straight ahead."""
import math

import numpy as np

from questpilot.utils import resolve_project_path

MODEL = "models/aim.npz"
HISTORY_SECONDS = 0.95
STEPS = np.arange(1, 9) * 0.1
MIN_TILES, MAX_TILES = 2.0, 10.0
MIN_SECONDS = 0.3
MAX_GAP = 0.12
VELOCITY_WINDOW = 0.3
MAX_RAY = 3.0


def _speed(times, points):
    recent = times > times[-1] - VELOCITY_WINDOW
    times, points = times[recent], points[recent]
    if len(times) < 4 or times[-1] - times[0] < 0.1:
        return np.zeros(2)
    times = times - times.mean()
    return (times[:, None] * (points - points.mean(0))).sum(0) / (times ** 2).sum()


def _past(times, points):
    """Places STEPS seconds ago, nan where the path was not seen."""
    wanted = times[-1] - STEPS
    after = np.searchsorted(times, wanted)
    known = after > 0
    after = np.maximum(after, 1)
    gap = times[after] - times[after - 1]
    part = ((wanted - times[after - 1]) / gap)[:, None]
    places = points[after - 1] * (1 - part) + points[after] * part
    places[~known | (gap > MAX_GAP)] = np.nan
    return places


def _rays(spot, angle, walls, tile):
    """Free tiles around spot in eight directions, the first one along angle."""
    boxes = np.array([box[:4] for box in walls], float).reshape(-1, 4)
    free = []
    for i in range(8):
        dx, dy = math.cos(angle + i * math.pi / 4), math.sin(angle + i * math.pi / 4)
        with np.errstate(divide="ignore", invalid="ignore"):
            x1, x2 = (boxes[:, 0] - spot[0]) / dx, (boxes[:, 2] - spot[0]) / dx
            y1, y2 = (boxes[:, 1] - spot[1]) / dy, (boxes[:, 3] - spot[1]) / dy
        near = np.maximum(np.minimum(x1, x2), np.minimum(y1, y2))
        far = np.minimum(np.maximum(x1, x2), np.maximum(y1, y2))
        hit = far >= np.maximum(near, 0)
        free.append(min(MAX_RAY, max(0.0, near[hit].min() / tile)) if hit.any() else MAX_RAY)
    return np.array(free)


class LearnedAim:
    def __init__(self):
        with np.load(resolve_project_path(MODEL)) as saved:
            self.mean, self.spread = saved["mu"], saved["sd"]
            self.layers = [(saved[f"w{i}"], saved[f"b{i}"]) for i in range(3)]

    def offset(self, enemy, player, seconds, walls, tile):
        """How far the enemy will be from here in seconds, in pixels, or None when too little is known.
        enemy and player are [(time, point in pixels)] on the ground of the current picture, the last one now."""
        times, points = np.array([t for t, _ in enemy]), np.array([p for _, p in enemy], float)
        own_times, own = np.array([t for t, _ in player]), np.array([p for _, p in player], float)
        ahead = points[-1] - own[-1]
        distance = float(np.hypot(*ahead)) / tile
        if times[-1] - times[0] < MIN_SECONDS or len(own) < 2 or not MIN_TILES < distance < MAX_TILES:
            return None
        ux, uy = ahead / (distance * tile)
        turn = np.array([[ux, uy], [-uy, ux]])
        speed = turn @ _speed(times, points) / tile
        own_speed = turn @ _speed(own_times, own) / tile
        past = (_past(times, points) - points[-1]) @ turn.T / tile
        own_past = (_past(own_times, own) - own[-1]) @ turn.T / tile
        values = np.concatenate([[distance / 8, seconds], speed, speed * seconds, own_speed / 3, np.nan_to_num(past).ravel(),
                                 np.isnan(past[:, 0]), np.nan_to_num(own_past).ravel(),
                                 _rays(points[-1], math.atan2(uy, ux), walls, tile) / 3])
        values = (values - self.mean) / self.spread
        for i, (weights, bias) in enumerate(self.layers):
            values = values @ weights + bias
            if i < 2:
                values = np.maximum(values, 0)
        return (values + speed * seconds * 0.7) @ turn * tile
