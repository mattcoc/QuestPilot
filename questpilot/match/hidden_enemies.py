"""Remembers the enemies that vanished into a bush, and moves what it remembers with the camera."""
import math

import numpy as np

REMEMBER_SECONDS = 8.0
# Seen on this many frames before: a detection that flickers once is not an enemy that hid.
MIN_SIGHTINGS = 4
# Missing for this long before it counts as hidden, not as a detection the model skipped.
GONE_SECONDS = 0.25
BUSH_MARGIN_TILES = 0.9
# A bush shows who is in it from this close.
REVEAL_TILES = 2.0
MATCH_TILES = 1.3
TILES_PER_SECOND = 2.5
FRAME_GAP_SECONDS = 0.5


def without(items, gone):
    return [item for item in items if item is not gone]


def distance_to_box(point, box):
    return math.hypot(max(box[0] - point[0], 0, point[0] - box[2]), max(box[1] - point[1], 0, point[1] - box[3]))


class HiddenEnemies:
    """Positions are kept divided by the sense scale, like the camera motion, and moved with it on every frame."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.tracks = []        # {"spot", "seen", "sightings"}
        self.hidden = []        # {"spot", "since"}
        self.updated = 0.0

    def update(self, now, motion, scale, tile, player, teammates, enemies, bushes, size):
        """player, teammates and enemies are points on the ground, bushes boxes and size the screen, all in pixels."""
        if now - self.updated > FRAME_GAP_SECONDS:
            self.reset()
        self.updated = now
        for item in self.tracks + self.hidden:
            item["spot"] = motion[:2, :2] @ item["spot"] + motion[:2, 2]
        tile = tile / scale
        fresh = [np.array(point, float) / scale for point in enemies]
        unmatched = list(self.tracks)
        for spot in fresh:
            near = min(unmatched, key=lambda t: math.dist(t["spot"], spot), default=None)
            if near and math.dist(near["spot"], spot) < tile * (MATCH_TILES + TILES_PER_SECOND * (now - near["seen"])):
                unmatched = without(unmatched, near)
                near.update(spot=spot, seen=now, sightings=near["sightings"] + 1)
            else:
                self.tracks.append({"spot": spot, "seen": now, "sightings": 1})
        # An enemy that shows up where a hidden one can have walked to is that one.
        for spot in fresh:
            back = min((h for h in self.hidden if math.dist(h["spot"], spot) < tile * (2 + TILES_PER_SECOND * (now - h["since"]))),
                       key=lambda h: math.dist(h["spot"], spot), default=None)
            if back:
                self.hidden = without(self.hidden, back)
        boxes = [[v / scale for v in box[:4]] for box in bushes]
        for track in [t for t in self.tracks if now - t["seen"] > GONE_SECONDS]:
            self.tracks = without(self.tracks, track)
            if track["sightings"] >= MIN_SIGHTINGS and any(distance_to_box(track["spot"], box) < tile * BUSH_MARGIN_TILES for box in boxes):
                self.hidden.append({"spot": track["spot"], "since": track["seen"]})
        eyes = [np.array(point, float) / scale for point in [player, *teammates]]
        width, height = size[0] / scale, size[1] / scale
        self.hidden = [h for h in self.hidden if now - h["since"] < REMEMBER_SECONDS
                       and -width * 0.3 < h["spot"][0] < width * 1.3 and -height * 0.3 < h["spot"][1] < height * 1.3
                       and all(math.dist(h["spot"], eye) > tile * REVEAL_TILES for eye in eyes)]

    def spots(self, now, scale):
        """[(point on screen, seconds since it was seen)]"""
        return [((float(h["spot"][0] * scale), float(h["spot"][1] * scale)), now - h["since"]) for h in self.hidden]


def steer_clear(movement, player, threats, keep):
    """Movements that keep the player keep pixels away from the threats, or get it away from the ones that are closer,
    nearest to the wanted one first. None when the wanted one already does."""
    ahead = keep * 0.25
    close = [spot for spot in threats if math.dist(spot, player) < keep + ahead]
    if not close:
        return None

    def keeps_clear(angle):
        end = player[0] + math.cos(angle) * ahead, player[1] + math.sin(angle) * ahead
        return all(math.dist(spot, end) >= min(keep, math.dist(spot, player) + ahead * 0.3) for spot in close)

    nearest = min(close, key=lambda spot: math.dist(spot, player))
    if math.hypot(*movement) >= 1:
        wanted = math.atan2(movement[1], movement[0])
        if keeps_clear(wanted):
            return None
    elif math.dist(nearest, player) >= keep:
        return None
    else:
        wanted = math.atan2(player[1] - nearest[1], player[0] - nearest[0])
    turns = [math.radians(22.5) * ((i + 1) // 2) * (-1 if i % 2 else 1) for i in range(16)]
    return [(math.cos(wanted + turn), math.sin(wanted + turn)) for turn in turns if keeps_clear(wanted + turn)]
