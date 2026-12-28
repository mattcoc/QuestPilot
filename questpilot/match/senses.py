"""What the entity and tile models do not see: the ball, incoming projectiles, and a way around the walls."""
import heapq
import math
import os
from concurrent.futures import ThreadPoolExecutor

import cv2
import numpy as np

from questpilot.match.learned_aim import HISTORY_SECONDS, LearnedAim
from questpilot.vision.detect import Detect

BALL_MODEL = "./models/gamemodeElements.onnx"
BALL_CONFIDENCE = 0.4
BALL_INTERVAL = 0.05
BALL_IDLE_INTERVAL = 0.5
BALL_IDLE_AFTER = 20.0
BALL_MEMORY = 0.7
ITEM_INTERVAL = 0.2
ITEM_MEMORY = 0.6
IDLE_SECONDS = 12.0
IDLE_TILES = 0.7
HOLD_DISTANCE = 1.35
KEEP_DISTANCE = 1.9
HOLD_CHECKS = 2
LOSE_CHECKS = 5
THREAT_SECONDS = 0.8
REACTION_SECONDS = 0.1
DODGE_DIRECTIONS = 24
AIM_DELAY = 0.16
LEAD = 0.9
HAZARD_COST = 8.0


def feet(box, radius):
    return (box[0] + box[2]) / 2, box[3] - radius


class BallSense:
    def __init__(self):
        self.model = Detect(BALL_MODEL, classes=["ball"]) if os.path.exists(BALL_MODEL) else None
        self.reset()

    def reset(self):
        self.position = None
        self.seen_at = self.checked_at = 0.0
        self.started_at = None
        self.holder = self.candidate = None
        self.count = 0
        self.items = {}
        self.items_at = 0.0

    def get_items(self, name, now):
        """Boxes of the "power_cube", "box" or "teammate_indicator" on screen."""
        return self.items.get(name, []) if now - self.items_at < ITEM_MEMORY else []

    def update(self, frame, now, tile, player, enemies, teammates, showdown=False):
        if self.model is None:
            return
        self.started_at = self.started_at or now
        idle = now - max(self.seen_at, self.started_at) > BALL_IDLE_AFTER
        if now - self.checked_at < (ITEM_INTERVAL if showdown else BALL_IDLE_INTERVAL if idle else BALL_INTERVAL):
            return
        self.checked_at = now
        found = self.model.detect_objects(frame, conf_tresh=BALL_CONFIDENCE)
        if showdown:
            self.items, self.items_at = {name: boxes for name, boxes in found.items() if name != "ball"}, now
            return
        balls = found.get("ball", [])
        if not balls:
            if now - self.seen_at > BALL_MEMORY:
                self.position = self.holder = self.candidate = None
            return
        points = [((b[0] + b[2]) / 2, (b[1] + b[3]) / 2) for b in balls]
        self.position = min(points, key=lambda p: math.dist(p, self.position)) if self.position else points[0]
        self.seen_at = now
        near = [(math.dist(self.position, feet(box, tile * 0.8)), name)
                for name, boxes in (("me", [player]), ("enemy", enemies), ("teammate", teammates)) for box in boxes]
        distance, name = min(near)
        if name != self.holder or distance > tile * KEEP_DISTANCE:
            kept = min((d for d, n in near if n == self.holder), default=9e9)
            if kept < tile * HOLD_DISTANCE:
                name = self.holder
            elif distance > tile * HOLD_DISTANCE:
                name = None
        self.count = self.count + 1 if name == self.candidate else 1
        self.candidate = name
        if self.count >= (HOLD_CHECKS if self.holder is None else LOSE_CHECKS):
            self.holder = name


BUMP_SECONDS = 3.0


class ProjectileSense:
    """Small fast blobs in the frame difference after the camera motion is removed, followed for a few frames."""
    SIZE = (800, 448)
    HALF_VIEW = (250, 215)
    STEP = 2
    THRESHOLD = 38
    MIN_POINTS = 5

    def __init__(self, find_shots=True):
        self.find_shots = find_shots
        self.worker = ThreadPoolExecutor(1, thread_name_prefix="camera")
        self.prepared = None
        self.reset()

    def reset(self):
        self.frames = []
        self.tracks = []
        self.projectiles = []
        self.last_frame = None
        self.trail = []
        self.push = None
        self.bumps = []

    @staticmethod
    def camera(previous, current):
        points = cv2.goodFeaturesToTrack(previous, 70, 0.02, 12)
        identity = np.eye(3)
        if points is None or len(points) < 8:
            return identity
        moved, status, _ = cv2.calcOpticalFlowPyrLK(previous, current, points, None, winSize=(15, 15), maxLevel=2)
        good = status.ravel() == 1
        if good.sum() < 8:
            return identity
        matrix, _ = cv2.estimateAffinePartial2D(points[good], moved[good], ransacReprojThreshold=0.6)
        if matrix is None or not 0.9 < matrix[0, 0] < 1.1:
            return identity
        identity[:2] = matrix
        identity[:2, 2] *= 2
        return identity

    def shrink(self, frame, previous):
        small = cv2.resize(frame, self.SIZE, interpolation=cv2.INTER_AREA)
        gray = cv2.cvtColor(cv2.resize(small, (self.SIZE[0] // 2, self.SIZE[1] // 2), interpolation=cv2.INTER_AREA),
                            cv2.COLOR_RGB2GRAY)
        return small, gray, np.eye(3) if previous is None else self.camera(previous, gray)

    def prepare(self, frame):
        """Starts on the frame in the background, while the entity model runs."""
        if frame is not self.last_frame:
            previous = self.frames[-1][1] if self.frames else None
            self.prepared = frame, previous, self.worker.submit(self.shrink, frame, previous)

    def update(self, frame, now, player, entities):
        """The camera motion since the last frame, or None when the frame is not new."""
        if frame is self.last_frame:
            return None
        self.last_frame = frame
        if self.frames and now - self.frames[-1][2] > 0.15:
            self.frames, self.tracks, self.projectiles, self.trail, self.bumps = [], [], [], [], []
        width, height = self.SIZE
        scale = frame.shape[1] / width
        previous = self.frames[-1][1] if self.frames else None
        if self.prepared and self.prepared[0] is frame and self.prepared[1] is previous:
            small, gray, motion = self.prepared[2].result()
        else:
            small, gray, motion = self.shrink(frame, previous)
        self.prepared = None
        self.frames.append((small, gray, now, motion, [[v / scale for v in box[:4]] for box in entities]))
        self.frames = self.frames[-2 * self.STEP - 1:]
        if len(self.frames) < 2 * self.STEP + 1:
            return motion
        spot = np.array([(player[0] + player[2]) / 2 / scale, player[3] / scale, 1.0])
        trail = [(t, motion @ p) for t, p in self.trail if now - t < 1.2]
        self.trail = trail + [(now, spot)]
        self.bumps = [(t, motion @ p) for t, p in self.bumps if now - t < BUMP_SECONDS]
        if not self.find_shots:
            return motion
        first, middle, last = self.frames[0], self.frames[self.STEP], self.frames[-1]
        to_middle = np.linalg.multi_dot([f[3] for f in self.frames[self.STEP:0:-1]])
        to_last = np.linalg.multi_dot([f[3] for f in self.frames[:self.STEP:-1]])
        cx, cy = (player[0] + player[2]) / 2 / scale, (player[1] + player[3]) / 2 / scale
        x0 = int(np.clip(cx - self.HALF_VIEW[0], 0, width - 2 * self.HALF_VIEW[0]))
        y0 = int(np.clip(cy - self.HALF_VIEW[1], 0, height - 2 * self.HALF_VIEW[1]))
        view = (2 * self.HALF_VIEW[0], 2 * self.HALF_VIEW[1])
        shift = np.array([[1, 0, x0], [0, 1, y0], [0, 0, 1.0]])
        base = middle[0][y0:y0 + view[1], x0:x0 + view[0]]
        mask = None
        for image, matrix in ((first[0], np.linalg.inv(to_middle) @ shift), (last[0], to_last @ shift)):
            other = cv2.warpAffine(image, matrix[:2], view, flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
                                   borderMode=cv2.BORDER_REPLICATE)
            r, g, b = cv2.split(cv2.absdiff(base, other))
            difference = cv2.max(cv2.max(r, g), b)
            mask = difference if mask is None else cv2.min(mask, difference)
        mask = cv2.threshold(mask, self.THRESHOLD, 1, cv2.THRESH_BINARY)[1]
        for box in middle[4]:
            cv2.rectangle(mask, (int(box[0] - x0) - 8, int(box[1] - y0) - 14),
                          (int(box[2] - x0) + 8, int(box[3] - y0) + 6), 0, -1)
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
        count, _, stats, centers = cv2.connectedComponentsWithStats(mask, connectivity=8)
        blobs = [(centers[i][0] + x0, centers[i][1] + y0, max(stats[i][2], stats[i][3]))
                 for i in range(1, count) if 14 < stats[i][4] < 900]
        self.follow(blobs[:60], middle[2], middle[3], scale)
        return motion

    def follow(self, blobs, now, motion, scale):
        used, kept = set(), []
        for track in self.tracks:
            points = track["p"] @ motion[:2, :2].T + motion[:2, 2]
            times = track["t"]
            step = now - times[-1]
            if len(points) > 1:
                velocity = (points[-1] - points[0]) / (times[-1] - times[0])
                target = points[-1] + velocity * step
                reach = 7 + np.hypot(*velocity) * step * 0.35
            else:
                target, reach = points[-1], 850 * step + 2
            best = min(((math.dist(blob[:2], target), i) for i, blob in enumerate(blobs) if i not in used),
                       default=(reach, None))
            if best[0] < reach:
                used.add(best[1])
                blob = blobs[best[1]]
                kept.append({"p": np.vstack([points, blob[:2]])[-8:], "t": (times + [now])[-8:], "size": blob[2],
                             "start": track["start"] @ motion[:2, :2].T + motion[:2, 2]})
            elif step < 0.05:
                kept.append(dict(track, p=points, start=track["start"] @ motion[:2, :2].T + motion[:2, 2]))
        kept += [{"p": np.array([blob[:2]]), "t": [now], "size": blob[2], "start": np.array(blob[:2])}
                 for i, blob in enumerate(blobs) if i not in used]
        self.tracks = kept[:80]
        self.projectiles = []
        for track in self.tracks:
            if len(track["t"]) < self.MIN_POINTS or track["t"][-1] != now:
                continue
            times = np.array(track["t"]) - np.mean(track["t"])
            center = track["p"].mean(0)
            velocity = (times[:, None] * (track["p"] - center)).sum(0) / (times ** 2).sum()
            error = np.abs(track["p"] - center - times[:, None] * velocity).max()
            if 220 < np.hypot(*velocity) < 1300 and error < 4.5:
                self.projectiles.append({"position": tuple(track["p"][-1] * scale), "velocity": tuple(velocity * scale),
                                         "start": tuple(track["start"] * scale), "size": track["size"] * scale,
                                         "time": now})

    def is_advancing(self, now, tile, scale):
        """The player really moved over the last second, whatever the joystick says."""
        old = [p for t, p in self.trail if 0.7 < now - t < 1.2]
        return bool(old) and math.dist(old[0][:2], self.trail[-1][1][:2]) * scale > tile * 0.8

    def feel_walls(self, now, movement, center, radius, tile, scale):
        """Remembers what stopped a player that was moving and still pushes the same way: a wall the detector does not see."""
        size = math.hypot(*movement)
        if size < 1:
            self.push = None
            return
        x, y = movement[0] / size, movement[1] / size
        if self.push is None or x * self.push[0] + y * self.push[1] < 0.8:
            self.push = x, y, now
        if now - self.push[2] < 0.5 or not self.trail:
            return
        here = self.trail[-1][1][:2]
        recent = [math.dist(p[:2], here) * scale for t, p in self.trail if now - t < 0.5]
        before = [math.dist(p[:2], here) * scale for t, p in self.trail if now - t > 0.9]
        if before and max(before) > tile * 0.4 and len(recent) > 3 and max(recent) < tile * 0.15:
            ahead = radius * 0.8 + tile * 0.4
            self.bumps = self.bumps[-5:] + [(now, np.array([(center[0] + x * ahead) / scale, (center[1] + y * ahead) / scale, 1.0]))]
            self.push = None

    def felt_walls(self, now, tile, scale):
        half = tile * 0.4
        return [[p[0] * scale - half, p[1] * scale - half, p[0] * scale + half, p[1] * scale + half]
                for t, p in self.bumps if now - t < BUMP_SECONDS]

    def threats(self, now, center, radius, tile, enemies, teammates):
        """[(offset from center, velocity, hit distance)] of the shots that may hit within THREAT_SECONDS, whatever the player does."""
        found = []
        for shot in self.projectiles:
            vx, vy = shot["velocity"]
            age = now - shot["time"]
            if age > 0.15:
                continue
            rx = shot["position"][0] + vx * age - center[0]
            ry = shot["position"][1] + vy * age - center[1]
            left = -(rx * vx + ry * vy) / (vx * vx + vy * vy)
            if not 0.04 < left < THREAT_SECONDS or math.hypot(rx + vx * left, ry + vy * left) > radius + tile * 2.5:
                continue
            start = shot["start"]
            if math.dist(start, center) < tile * 1.4:
                continue
            friend = min((math.dist(start, feet(b, radius)) for b in teammates), default=9e9)
            if friend < tile * 1.6 and friend < min((math.dist(start, feet(b, radius)) for b in enemies), default=9e9):
                continue
            found.append(((rx, ry), (vx, vy), radius + min(shot["size"], tile) / 2))
        return found


def clearance(threats, velocity):
    """How far from the nearest hit the player stays moving at velocity (px/s); below 0 a shot hits."""
    nearest = 9e9
    for (rx, ry), (vx, vy), hit in threats:
        rx, ry = rx + velocity[0] * REACTION_SECONDS, ry + velocity[1] * REACTION_SECONDS
        vx, vy = vx - velocity[0], vy - velocity[1]
        speed = vx * vx + vy * vy
        when = max(0.0, min(THREAT_SECONDS, -(rx * vx + ry * vy) / speed)) if speed else 0.0
        nearest = min(nearest, math.hypot(rx + vx * when, ry + vy * when) - hit)
    return nearest


def plan_dodge(threats, wanted, speed, tile, is_blocked, current=None):
    """Unit direction that avoids every shot, or None when the wanted movement is already safe or nothing is better.
    It stays close to the wanted movement and keeps the current direction unless another one is clearly safer."""
    size = math.hypot(*wanted)
    wanted = (wanted[0] / size, wanted[1] / size) if size else (0.0, 0.0)
    now = clearance(threats, (wanted[0] * speed, wanted[1] * speed))
    if now >= 0:
        return None
    best = None
    for i in range(DODGE_DIRECTIONS):
        angle = 2 * math.pi * i / DODGE_DIRECTIONS
        x, y = math.cos(angle), math.sin(angle)
        room = min(clearance(threats, (x * speed, y * speed)), tile * 0.4)
        if room <= now:
            continue
        score = room / tile + 0.12 * (x * wanted[0] + y * wanted[1]) + (0.15 * (x * current[0] + y * current[1]) if current else 0)
        if (best is None or score > best[0]) and not is_blocked((x, y)):
            best = score, (x, y)
    return best[1] if best else None


class EnemySense:
    """Follows the enemies once the camera motion is removed, to know where each one is going."""
    WINDOW = 0.3
    MAX_TILES_PER_SECOND = 3.8

    def __init__(self, learned=False):
        self.learned = LearnedAim() if learned else None
        self.keep = HISTORY_SECONDS if learned else self.WINDOW
        self.reset()

    def reset(self):
        self.tracks = []
        self.player = []

    def update(self, now, motion, scale, player, enemies):
        if self.player and now - self.player[-1][0] > 0.15:
            self.reset()

        def moved(points):
            return [(t, motion[:2, :2] @ p + motion[:2, 2]) for t, p in points if now - t < self.keep]

        self.player = moved(self.player) + [(now, np.array(player) / scale)]
        tracks = [track for track in map(moved, self.tracks) if track]
        fresh = [np.array(point) / scale for point in enemies]
        pairs = [(float(np.hypot(*(point - track[-1][1]))), i, j) for i, track in enumerate(tracks) for j, point in enumerate(fresh)
                 if np.hypot(*(point - track[-1][1])) < 8 + 170 * (now - track[-1][0])]
        used_tracks, used_points = set(), set()
        for _, i, j in sorted(pairs):
            if i not in used_tracks and j not in used_points:
                used_tracks.add(i)
                used_points.add(j)
                tracks[i].append((now, fresh[j]))
        self.tracks = tracks + [[(now, point)] for j, point in enumerate(fresh) if j not in used_points]

    def velocity(self, points, scale, tile):
        points = [point for point in points if points[-1][0] - point[0] < self.WINDOW]
        if len(points) < 4 or points[-1][0] - points[0][0] < 0.1:
            return 0.0, 0.0
        times = np.array([t for t, _ in points])
        places = np.array([p for _, p in points])
        times -= times.mean()
        speed = (times[:, None] * (places - places.mean(0))).sum(0) / (times ** 2).sum() * scale
        size = float(np.hypot(*speed))
        limit = tile * self.MAX_TILES_PER_SECOND
        if size > limit:
            speed = speed * limit / size
        return float(speed[0]), float(speed[1])

    def track_at(self, target, scale):
        spot = np.array(target) / scale
        track = min(self.tracks, key=lambda t: float(np.hypot(*(t[-1][1] - spot))), default=None)
        return None if track is None or np.hypot(*(track[-1][1] - spot)) > 6 else track

    def velocity_at(self, target, scale, tile):
        """Velocity in px/s of the brawler standing on target, or None when nobody is followed there."""
        track = self.track_at(target, scale)
        return None if track is None else self.velocity(track, scale, tile)

    def learned_offset(self, target, origin, shot_speed, scale, tile, longest, walls):
        track = self.track_at(target, scale) if self.learned else None
        if track is None or track[-1][0] != self.player[-1][0]:
            return None
        seconds = AIM_DELAY + min(longest, math.dist(origin, target) / shot_speed)
        return self.learned.offset([(t, p * scale) for t, p in track], [(t, p * scale) for t, p in self.player], seconds, walls, tile)

    def aim_point(self, target, origin, shot_speed, scale, tile, longest, walls=()):
        """(point to aim at, where the shot leaves from): the target's position when the shot gets there.
        shot_speed is in px/s; longest limits the prediction in seconds."""
        velocity = self.velocity_at(target, scale, tile)
        if velocity is None:
            return target, origin
        vx, vy = velocity
        px, py = self.velocity(self.player, scale, tile)
        start = origin[0] + px * AIM_DELAY, origin[1] + py * AIM_DELAY
        x, y = target
        offset = self.learned_offset(target, origin, shot_speed, scale, tile, longest, walls)
        if offset is not None:
            return (x + float(offset[0]), y + float(offset[1])), start
        for _ in range(3):
            seconds = AIM_DELAY + min(longest, math.dist(start, (x, y)) / shot_speed)
            x, y = target[0] + vx * seconds * LEAD, target[1] + vy * seconds * LEAD
        return (x, y), start


class IdleSense:
    """Teammates that have not moved on the ground for IDLE_SECONDS: away from the game, not worth following."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.known = []

    def update(self, now, motion, scale, tile, spots):
        def moved(point):
            return motion[:2, :2] @ point + motion[:2, 2]

        self.known = [dict(k, at=moved(k["at"]), anchor=moved(k["anchor"])) for k in self.known if now - k["seen"] < 20]
        free = list(self.known)
        for spot in spots:
            spot = np.array(spot) / scale
            near = min(free, key=lambda k: np.hypot(*(k["at"] - spot)), default=None)
            if near is None or np.hypot(*(near["at"] - spot)) > tile / scale:
                self.known.append({"at": spot, "anchor": spot, "since": now, "seen": now})
                continue
            free = [k for k in free if k is not near]
            near.update(at=spot, seen=now)
            if np.hypot(*(spot - near["anchor"])) > IDLE_TILES * tile / scale:
                near.update(anchor=spot, since=now)

    def is_idle(self, spot, now, scale, tile):
        spot = np.array(spot) / scale
        near = min(self.known, key=lambda k: np.hypot(*(k["at"] - spot)), default=None)
        return near is not None and np.hypot(*(near["at"] - spot)) < tile / scale and now - near["since"] > IDLE_SECONDS


def same_box(a, b):
    """The same brawler detected twice: the boxes cover almost the same area."""
    width, height = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
    if width <= 0 or height <= 0:
        return False
    shared = width * height
    return shared > 0.75 * ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - shared)


def lane_gap(start, end, speed, others):
    """How close others, [(position, velocity)], get to a ball kicked from start to end at speed (px/s)."""
    length = math.dist(start, end)
    if not length:
        return 0.0
    ball = (end[0] - start[0]) / length * speed, (end[1] - start[1]) / length * speed
    nearest = 9e9
    for (x, y), (vx, vy) in others:
        x, y, vx, vy = x - start[0], y - start[1], vx - ball[0], vy - ball[1]
        size = vx * vx + vy * vy
        when = max(0.0, min(length / speed, -(x * vx + y * vy) / size)) if size else 0.0
        nearest = min(nearest, math.hypot(x + vx * when, y + vy * when))
    return nearest


def find_pads(boxes, tile, size):
    """Centers of the healing pads. The Exit button at the bottom of the screen looks like one, so it is left out."""
    groups = []
    for box in boxes:
        x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        if abs(x / size[0] - 0.5) < 0.05 and y / size[1] > 0.86:
            continue
        near = [g for g in groups if any(box[0] <= b[2] + 4 and b[0] <= box[2] + 4 and box[1] <= b[3] + 4
                                         and b[1] <= box[3] + 4 for b in g)]
        groups = [g for g in groups if g not in near] + [[box] + [b for g in near for b in g]]
    pads = []
    for group in groups:
        x1, y1, x2, y2 = min(b[0] for b in group), min(b[1] for b in group), max(b[2] for b in group), max(b[3] for b in group)
        if min(x2 - x1, y2 - y1) >= tile * 0.6:
            pads.append(((x1 + x2) / 2, (y1 + y2) / 2))
    return pads


def read_health(frame, box):
    """Filled share of the player's health bar, 0..1, from its dark empty part (1 when the bar can't be read)."""
    x1, y1, x2 = (int(v) for v in box[:3])
    scale = frame.shape[1] / 1600
    bar = frame[max(0, y1 + round(40 * scale)):max(0, y1 + round(46 * scale)), max(0, x1):x2]
    if not bar.size:
        return 1.0
    empty = cv2.inRange(cv2.cvtColor(bar, cv2.COLOR_RGB2HSV), (110, 70, 40), (145, 255, 130)) > 0
    share = float(np.median(empty.sum(1))) / (92 * scale)
    return min(1.0, max(0.0, 1.06 - share))


def read_ammo(frame, box):
    """Loaded share of the player's ammo bar, 0..1, or None when it can't be read."""
    x1, y1, x2 = (int(v) for v in box[:3])
    scale = frame.shape[1] / 1600
    middle = (x1 + x2) / 2
    area = frame[max(0, y1 + round(48 * scale)):max(0, y1 + round(68 * scale)),
                 max(0, round(middle - 46 * scale)):max(0, round(middle + 46 * scale))]
    rows = max(3, round(7 * scale))
    if area.shape[0] < rows or not area.shape[1]:
        return None
    hsv = cv2.cvtColor(area, cv2.COLOR_RGB2HSV)
    loaded, empty, red = (cv2.inRange(hsv, *bounds) > 0 for bounds in (
        ((6, 140, 150), (17, 255, 255)), ((100, 30, 20), (130, 160, 190)), ((160, 110, 60), (179, 255, 255))))
    best = 0.7, None
    for top in range(area.shape[0] - rows + 1):
        full, other = loaded[top:top + rows].mean(0) > 0.6, (empty | red)[top:top + rows].mean(0) > 0.6
        known = (full | other).mean()
        if known > best[0]:
            best = known, float(min(1.0, full.sum() / (full | other).sum() * 1.05))
    return best[1]


BAR_FILL = {"enemy": ((168, 110, 130), (180, 255, 255)), "teammate": ((86, 120, 150), (100, 255, 255))}


def read_bar_health(frame, box, side):
    """Filled share of an enemy's or teammate's health bar, 0..1, or None when the bar can't be read."""
    scale = frame.shape[1] / 1600
    x1, y1, x2 = (int(v) for v in box[:3])
    middle = (x1 + x2) / 2
    area = frame[max(0, y1 + round(26 * scale)):max(0, y1 + round(52 * scale)),
                 max(0, round(middle - 62 * scale)):max(0, round(middle + 62 * scale))]
    if not area.size:
        return None
    hsv = cv2.cvtColor(area, cv2.COLOR_RGB2HSV)
    filled = cv2.inRange(hsv, *BAR_FILL[side]) > 0
    empty = cv2.inRange(hsv, (112, 60, 40), (140, 255, 135)) > 0
    shares = []
    for full_row, empty_row in zip(filled, empty):
        known = np.flatnonzero(full_row | empty_row)
        if len(known) < 50 * scale:
            continue
        width = known[-1] - known[0] + 1
        if width > 95 * scale or full_row.sum() < 4 * scale or len(known) < width * 0.75:
            continue
        shares.append((np.flatnonzero(full_row)[-1] - known[0] + 1) / width)
    return float(np.median(shares)) if len(shares) >= 3 else None


BAR_SHAPE = {"player": (46, 40, ((0, 90, 150), (70, 255, 255))), "enemy": (37, 32, ((172, 150, 150), (180, 255, 255)))}


def measure_bar(frame, box, side):
    """Share of a health bar left of the first other color, or None when the bar is covered, off screen or flashing."""
    half, top, fill = BAR_SHAPE[side]
    scale = frame.shape[1] / 1600
    middle, y = (box[0] + box[2]) / 2, box[1]
    x1, x2 = round(middle - half * scale), round(middle + half * scale)
    best = 0.8, None
    for shift in (0, -2, 2, -4, 4):
        y1 = round(y + (top + shift) * scale)
        bar = frame[max(0, y1):y1 + max(3, round(5 * scale)), max(0, x1):x2]
        if x1 < 0 or y1 < 0 or bar.shape[0] < 3 or bar.shape[1] < x2 - x1:
            continue
        hsv = cv2.cvtColor(bar, cv2.COLOR_RGB2HSV)
        full = (cv2.inRange(hsv, *fill) > 0).mean(0) > 0.5
        empty = (cv2.inRange(hsv, (108, 60, 40), (140, 255, 135)) > 0).mean(0) > 0.5
        known = (full | empty)[2:-2].mean()
        if known > best[0] and full[:8].any():
            best = known, round(float(min(1.0, (np.flatnonzero(full)[-1] + 1) / (len(full) - 2))), 3)
    return best[1]


def is_spectating(frame):
    """True while the blue panel of the followed brawler is shown: the player is dead."""
    height, width = frame.shape[:2]
    panel = frame[round(height * 0.878):round(height * 0.93), round(width * 0.8):round(width * 0.85)]
    return bool((np.abs(np.median(panel.reshape(-1, 3), 0) - (52, 128, 247)) < 25).all())


def find_goal(out_of_bounds, size, tile, cell=11):
    """(center x, goal line y, half width) of the goal at the top: the notch in the far edge of the field, or None."""
    columns, rows = int(size[0] // cell), int(size[1] // cell)
    outside = np.zeros((rows, columns), bool)
    for x1, y1, x2, y2 in out_of_bounds:
        outside[round(y1 / cell):round(y2 / cell), round(x1 / cell):round(x2 / cell)] = True
    top = np.where(outside.all(0), rows, (~outside).argmax(0)) * cell
    middle = columns // 2
    side = round(tile * 8 / cell)
    if middle - side < 0:
        return None
    edge = float(np.median(np.concatenate([top[middle - side:middle - side + 8], top[middle + side - 8:middle + side]])))
    notch = np.flatnonzero(top[middle - side:middle + side] < edge - tile * 0.9) + middle - side
    if edge < tile * 1.2 or edge > size[1] * 0.6 or not len(notch):
        return None
    runs = np.split(notch, np.flatnonzero(np.diff(notch) > 2) + 1)
    run = max(runs, key=len)
    if not tile * 5 < len(run) * cell < tile * 13:
        return None
    return (run[0] + run[-1] + 1) / 2 * cell, edge, len(run) * cell / 2


def path_step(start, target, walls, radius, size, cell=22, look_ahead=6, hazards=()):
    """Next point towards target around the walls on screen, or None when there is no way.
    It crosses hazards only when going around is much longer. Without a target it goes to the nearest safe ground."""
    columns, rows = int(size[0] // cell) + 1, int(size[1] // cell) + 1

    def covered(boxes, margin):
        cells = np.zeros((rows, columns), np.uint8)
        for box in boxes:
            cells[max(0, math.ceil((box[1] - margin) / cell)):max(0, math.floor((box[3] + margin) / cell) + 1),
                  max(0, math.ceil((box[0] - margin) / cell)):max(0, math.floor((box[2] + margin) / cell) + 1)] = 1
        return cells

    grid = covered(walls, radius)
    danger = covered(hazards, radius * 0.6).tolist()

    def to_cell(point):
        return (int(np.clip(round(point[1] / cell), 0, rows - 1)), int(np.clip(round(point[0] / cell), 0, columns - 1)))

    def nearest_free(point):
        if not grid[point]:
            return point
        free = np.argwhere(grid == 0)
        return tuple(free[((free - point) ** 2).sum(1).argmin()]) if len(free) else None

    source, goal = nearest_free(to_cell(start)), nearest_free(to_cell(target or start))
    if source is None or goal is None:
        return None
    source, goal = tuple(map(int, source)), tuple(map(int, goal)) if target else None
    blocked = grid.tolist()
    cost, parent, queue = {source: 0.0}, {}, [(0.0, source)]
    while queue:
        _, here = heapq.heappop(queue)
        if here == goal:
            break
        y, x = here
        if goal is None and not danger[y][x]:
            goal = here
            break
        for dy, dx in ((0, 1), (1, 0), (0, -1), (-1, 0), (1, 1), (1, -1), (-1, 1), (-1, -1)):
            ny, nx = y + dy, x + dx
            if not (0 <= ny < rows and 0 <= nx < columns) or blocked[ny][nx]:
                continue
            if dy and dx and (blocked[y][nx] or blocked[ny][x]):
                continue
            total = cost[here] + (1.414 if dy and dx else 1.0) + HAZARD_COST * danger[ny][nx]
            if total < cost.get((ny, nx), 1e9):
                cost[(ny, nx)] = total
                parent[(ny, nx)] = here
                ahead = math.hypot(goal[0] - ny, goal[1] - nx) if goal else 0.0
                heapq.heappush(queue, (total + ahead, (ny, nx)))
    if goal not in cost:
        return None
    path = [goal]
    while path[-1] != source:
        path.append(parent[path[-1]])
    path.reverse()

    inside = danger[source[0]][source[1]]

    def clear(a, b):
        steps = max(abs(b[0] - a[0]), abs(b[1] - a[1])) * 2
        cells = [(round(a[0] + (b[0] - a[0]) * i / steps), round(a[1] + (b[1] - a[1]) * i / steps))
                 for i in range(steps + 1)] if steps else []
        return all(not blocked[y][x] and (inside or not danger[y][x]) for y, x in cells)

    pick = path[min(1, len(path) - 1)]
    for point in path[2:look_ahead * 3]:
        if not clear(source, point):
            break
        pick = point
    return pick[1] * cell, pick[0] * cell
