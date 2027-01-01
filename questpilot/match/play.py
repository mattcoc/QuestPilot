import math
import random
import time
import cv2
import numpy as np
import os
import sys

from questpilot.device.window_controller import SAFE_TAP, SAFE_TAP_SPREAD
from questpilot.match.emotes import EmotesMixin
from questpilot.match.hidden_enemies import HiddenEnemies, steer_clear
from questpilot.match.match_logger import MatchLogger
from questpilot.vision.detect import Detect
from questpilot.goals.online_stats import shot_speed
from questpilot.match.senses import BallSense, EnemySense, IdleSense, ProjectileSense, feet, find_goal, find_pads, is_spectating, lane_gap, measure_bar, path_step, plan_dodge, read_bar_health, read_ammo, read_health, same_box
from questpilot.match.smoothing import MovementSmoother
from questpilot.match.state_finder import get_state
from questpilot.utils import load_toml_as_dict, count_hsv_pixels, load_brawlers_info, interpret_pyla_code, \
    count_mask_pixels, JOYSTICK_RADIUS, clamp, config_bool, is_safe_ast


brawl_stars_width, brawl_stars_height = 1920, 1080
super_crop_area = load_toml_as_dict("./cfg/lobby_config.toml")['pixel_counter_crop_area']['super']
gadget_crop_area = load_toml_as_dict("./cfg/lobby_config.toml")['pixel_counter_crop_area']['gadget']
hypercharge_crop_area = load_toml_as_dict("./cfg/lobby_config.toml")['pixel_counter_crop_area']['hypercharge']
POISON_LOW_HSV = np.array((30, 90, 221), dtype=np.uint8)
POISON_HIGH_HSV = np.array((57, 114, 235), dtype=np.uint8)
PLAYER_HIT_CIRCLE_RADIUS = 53
UNITS_PER_TILE = 300
DEFAULT_SPEED, DEFAULT_SHOT_SPEED = 750, 3500
KICK_SPEED = 3000
AIMED_SUPERS = {"damage", "charge", "dash", "spawnable", "other_target"}
ESCAPE_SUPERS = {"piper"}
TURRET_SUPERS = {"jessie", "penny", "pam", "8bit", "mrp", "lola", "larrylawrie"}
STEADY_SECONDS = 0.35
# Fights: directions compared, tiles walked in each one, seconds the enemies are followed ahead, and how long the
# player keeps circling the same way before it may turn.
FIGHT_DIRECTIONS = 16
FIGHT_STEP = 1.5
FIGHT_LOOK_AHEAD = 0.4
FIGHT_REFRESH = 0.05
STRAFE_SECONDS = (0.7, 1.6)
# After the poison gas or dangerous ground was near: the stick turns at once.
DANGER_SECONDS = 0.3

class Play(EmotesMixin):
    _selected_enemy_spawnable = None


    def __init__(self, main_info_model, tile_detector_model, window_controller, pyla_code):
        bot_config = load_toml_as_dict("cfg/bot_config.toml")
        time_config = load_toml_as_dict("cfg/time_tresholds.toml")
        self.fix_movement_keys = {
            "delay_to_trigger": bot_config["unstuck_movement_delay"],
            "duration": bot_config["unstuck_movement_hold_time"],
            "toggled": False,
            "started_at": time.time(),
            "fixed": (0, 0),
            "last_direction_key": None,
            "rotation_sign": 1,
            "rotation_angle_step": 1,
            "max_rotation_angle_step": 4,
        }
        self.super_treshold = time_config["super"]
        self.gadget_treshold = time_config["gadget"]
        self.hypercharge_treshold = time_config["hypercharge"]
        self.walls_treshold = time_config["wall_detection"]
        self.last_walls_data = []
        self.last_bushes_data = []
        self.last_water_data = []
        self.last_rope_fence_data = []
        self.last_movement_obstacles = []
        self.last_goal = None
        self.last_hazards = []
        self.last_heal_pads = []
        self.keys_hold = []
        self.time_since_different_movement = time.time()
        self.time_since_gadget_checked = time.time()
        self.is_gadget_ready = False
        self.time_since_hypercharge_checked = time.time()
        self.is_hypercharge_ready = False
        self.time_since_super_checked = time.time()
        self.is_super_ready = False
        self.match_logger = MatchLogger()
        window_controller.match_logger = self.match_logger
        self.window_controller = window_controller
        self.TILE_SIZE = bot_config.get("perceived_tile_size", 54)

        bot_config = load_toml_as_dict("cfg/bot_config.toml")
        time_config = load_toml_as_dict("cfg/time_tresholds.toml")
        self.verbose_debug = config_bool(load_toml_as_dict("cfg/debug_settings.toml").get('verbose_debug'), False)
        if self.verbose_debug:
            if not os.path.exists("debug_frames"):
                os.makedirs("debug_frames")
        self.Detect_main_info = Detect(main_info_model, classes=['enemy', 'teammate', 'player'])
        self.tile_detector_model_classes = bot_config["wall_model_classes"]
        self.Detect_tile_detector =Detect(
            tile_detector_model,
            classes=self.tile_detector_model_classes
        )

        self.play_the_ball = config_bool(bot_config.get("play_the_ball"), True)
        self.collect_cubes = config_bool(bot_config.get("collect_cubes"), True)
        self.camp_bushes = config_bool(bot_config.get("camp_bushes"), False)
        self.ball_sense = BallSense() if self.play_the_ball or self.collect_cubes else None
        dodges = config_bool(bot_config.get("dodge_projectiles"), True)
        self.enemy_sense = self.make_enemy_sense(config_bool(bot_config.get("learned_aim"), False)) if config_bool(bot_config.get("lead_aim"), True) else None
        self.mate_sense = EnemySense() if self.enemy_sense else None
        self.idle_sense = IdleSense() if self.enemy_sense else None
        self.ammo = []
        self.projectile_sense = ProjectileSense(dodges) if dodges or self.enemy_sense else None
        self.avoid_hazards = config_bool(bot_config.get("avoid_hazards"), True)
        self.aim_supers = config_bool(bot_config.get("aim_supers"), True)
        self.emotes_enabled = config_bool(bot_config.get("emotes"), False)
        self.spin_enabled = config_bool(bot_config.get("spin_when_safe"), False)
        self.smoother = MovementSmoother() if config_bool(bot_config.get("movement_smoothing"), True) else None
        self.hidden_sense = HiddenEnemies() if self.projectile_sense else None
        self.danger_until = 0.0
        self.options = {}
        self.dodge = (None, 0.0)
        self.heading = (None, 0.0)
        self.strafe = (1, 0.0)
        self.fight = (0.0, False, (0.0, 0.0))
        self.health = []
        self.time_since_kick = 0.0
        self.time_since_aim = 0.0
        self.objective = "win"
        self.showdown = None
        self.tuning = {}
        self.time_since_walls_checked = 0
        self.time_since_player_last_found = time.time()
        self.current_brawler = None
        self.brawlers_info = load_brawlers_info()
        self.brawler_ranges = None
        self.time_since_detections = {
            "player": time.time(),
            "enemy": time.time(),
        }
        self.time_since_last_proceeding = time.time()
        self.safe_tapped = False    # the last blind tap was the one away from Play
        self.blind_press = (0, None)    # when Proceed was last pressed without seeing the player, and on which screen

        self.last_movement = ''
        self.last_movement_change_time = time.time()
        self.minimum_movement_delay = bot_config["minimum_movement_delay"]
        self.no_detection_proceed_delay = time_config["no_detection_proceed"]
        self.gadget_pixels_minimum = bot_config["gadget_pixels_minimum"]
        self.hypercharge_pixels_minimum = bot_config["hypercharge_pixels_minimum"]
        self.super_pixels_minimum = bot_config["super_pixels_minimum"]
        self.wall_detection_confidence = bot_config["wall_detection_confidence"]
        self.entity_detection_confidence = bot_config["entity_detection_confidence"]
        self.seconds_to_hold_attack_after_reaching_max = load_toml_as_dict("cfg/bot_config.toml")["seconds_to_hold_attack_after_reaching_max"]
        self.use_script(pyla_code)
        self.context = None
        self.frame = None

    @staticmethod
    def make_enemy_sense(learned):
        try:
            return EnemySense(learned)
        except (OSError, KeyError, ValueError) as error:
            print(f"The learned aim cannot be used ({error}): aiming by speed.")
            return EnemySense()

    @staticmethod
    def get_entity_pos(entity):
        return (entity[0] + entity[2]) / 2, (entity[1] + entity[3]) / 2

    @staticmethod
    def get_distance(enemy_coords, player_coords):
        return math.hypot(enemy_coords[0] - player_coords[0], enemy_coords[1] - player_coords[1])

    @staticmethod
    def is_there_enemy(enemy_data):
        if not enemy_data:
            return False
        return True

    def use_script(self, pyla_code):
        self.persistent_data = {"time_since_holding_attack": None}
        if isinstance(pyla_code, str):
            is_safe, error_msg = is_safe_ast(pyla_code)
            if not is_safe:
                print(f"Security/Syntax Validation Failed for playstyle: {error_msg}")
                self.pyla_code = compile("", "<string>", "exec")
            else:
                self.pyla_code = compile(pyla_code, "<pyla_script>", "exec")
        else:
            self.pyla_code = pyla_code

    @property
    def tile(self):
        return self.TILE_SIZE * (self.window_controller.scale_factor or 1)

    @property
    def movement_obstacles(self):
        """What stops the player besides the walls: seen by the detector, or felt by walking into it."""
        felt = self.projectile_sense.felt_walls(time.time(), self.tile, self.sense_scale) if self.projectile_sense else []
        return self.last_movement_obstacles + felt

    @property
    def sense_scale(self):
        return self.window_controller.width / ProjectileSense.SIZE[0]

    def update_senses(self, frame, data, now):
        player = data["player"][0]
        enemies, teammates = data.get("enemy", []), data.get("teammate", [])
        self.health = self.health[-8:] + [read_health(frame, player)]
        self.ammo = self.ammo[-4:] + [read_ammo(frame, player)]
        if self.ball_sense and (self.showdown or self.play_the_ball):
            self.ball_sense.update(frame, now, self.tile, player, enemies, teammates, bool(self.showdown))
        if self.projectile_sense:
            entities = [box for key in ("player", "enemy", "teammate", "enemy_spawnable", "teammate_spawnable")
                        for box in data.get(key, [])]
            if self.ball_sense and self.ball_sense.position:
                x, y = self.ball_sense.position
                entities.append([x - self.tile / 2, y - self.tile / 2, x + self.tile / 2, y + self.tile / 2])
            motion = self.projectile_sense.update(frame, now, player, entities)
            if self.enemy_sense and motion is not None:
                radius = self.get_player_hit_circle(player)[1]
                for sense, boxes in ((self.enemy_sense, enemies), (self.mate_sense, teammates)):
                    sense.update(now, motion, self.sense_scale, feet(player, radius), [feet(box, radius) for box in boxes])
                self.idle_sense.update(now, motion, self.sense_scale, self.tile, [feet(box, radius) for box in teammates])
            if self.hidden_sense and motion is not None:
                radius = self.get_player_hit_circle(player)[1]
                self.hidden_sense.update(now, motion, self.sense_scale, self.tile, feet(player, radius),
                                         [feet(box, radius) for box in teammates], [feet(box, radius) for box in enemies],
                                         data.get("bush") or [], (self.window_controller.width, self.window_controller.height))

    def measured_bars(self, frame, data):
        """For the match log: health and ammo of the player and [center x, top, health] of the enemies, None when not readable."""
        if not self.match_logger.active:
            return {}
        return {"health_bar": measure_bar(frame, data["player"][0], "player"), "ammo": self.ammo[-1] if self.ammo else None,
                "enemy_health": [[round(float(box[0] + box[2]) / 2), round(float(box[1])), measure_bar(frame, box, "enemy")]
                                 for box in data["enemy"]]}

    def reset_senses(self):
        self.health, self.ammo = [], []
        for sense in (self.ball_sense, self.projectile_sense, self.enemy_sense, self.mate_sense, self.idle_sense, self.hidden_sense, self.smoother):
            if sense:
                sense.reset()

    def get_ball(self):
        """(position, holder): holder is "me", "enemy", "teammate" or None; (None, None) without a ball."""
        return (self.ball_sense.position, self.ball_sense.holder) if self.ball_sense and self.play_the_ball else (None, None)

    def get_items(self, name):
        """Boxes of the "power_cube", "box" or "teammate_indicator" on screen, in Showdown; the match interface is left out."""
        if not self.ball_sense or not self.collect_cubes and name != "teammate_indicator":
            return []
        width, height = self.window_controller.width, self.window_controller.height
        items = self.ball_sense.get_items(name, time.time())
        if name == "teammate_indicator":
            return items
        return [b for b in items if 0.05 < (b[0] + b[2]) / 2 / width < 0.95 and 0.08 < (b[1] + b[3]) / 2 / height < 0.92
                and not ((b[0] + b[2]) / 2 > width * 0.72 and (b[1] + b[3]) / 2 > height * 0.62)]

    def is_box_hittable(self, box):
        """Nothing stands between the player and a box to break; the box itself may be taken for a wall."""
        center = self.get_player_hit_circle(self.context["player_data"])[0]
        walls = [w for w in self.context["walls"] or [] if w[2] < box[0] or w[0] > box[2] or w[3] < box[1] or w[1] > box[3]]
        return self.is_enemy_hittable(center, self.get_entity_pos(box), walls, "attack")

    def active_teammates(self):
        """The teammates worth following: without those who stand still for a long time."""
        teammates = self.context["teammate_data"]
        if not self.idle_sense:
            return teammates
        radius, now = self.get_player_hit_circle(None)[1], time.time()
        return [box for box in teammates if not self.idle_sense.is_idle(feet(box, radius), now, self.sense_scale, self.tile)]

    def get_ammo(self):
        """Loaded share of the ammo, 0..1; 1 when it can't be read."""
        known = [value for value in self.ammo if value is not None]
        return float(np.median(known)) if known else 1.0

    def path_toward(self, target):
        """Joystick movement towards target around the walls, or None when no way is found on screen."""
        center, radius = self.get_player_hit_circle(self.context["player_data"])
        if center is None or not self.window_controller.width:
            return None
        walls = list(self.context["walls"] or []) + self.movement_obstacles
        step = path_step(center, target, walls, radius * 0.8, (self.window_controller.width, self.window_controller.height),
                         hazards=self.last_hazards)
        if step is None or math.dist(step, center) < 1:
            return None
        return self.normalize_move(step[0] - center[0], step[1] - center[1])

    def is_hazard(self, start, end):
        """Dangerous ground on the way from start to end."""
        return self.walls_block_swept_circle(start, end, self.get_player_hit_circle(None)[1] * 0.6, self.last_hazards)

    def leave_hazard(self):
        """Movement to the nearest safe ground, or None when the player is not on dangerous ground."""
        center, radius = self.get_player_hit_circle(self.context["player_data"])
        if not any(self.point_rect_distance_sq(center, box) < (radius * 0.6) ** 2 for box in self.last_hazards):
            return None
        self.move_now()
        return self.path_toward(None)

    def avoid_hazard(self, movement):
        """Movement closest to the wanted one that does not walk into dangerous ground, or None when it is already safe."""
        size = math.hypot(*movement)
        if not self.last_hazards or size < 1:
            return None
        player, walls = self.context["player_data"], self.context["walls"]
        center = self.get_player_hit_circle(player)[0]
        reach = self.tile * 1.3
        for degrees in (0, 30, -30, 60, -60, 90, -90, 130, -130, 180):
            x, y = self.rotate_movement(movement, math.radians(degrees))
            end = center[0] + x / size * reach, center[1] + y / size * reach
            if not self.is_hazard(center, end) and (not degrees or not self.is_path_blocked(player, (x, y), walls)):
                return (x, y) if degrees else None
        return 0.0, 0.0

    def get_heal_pad(self):
        """Position of the nearest healing pad on screen, or None."""
        center = self.get_player_hit_circle(self.context["player_data"])[0]
        return min(self.last_heal_pads, key=lambda pad: math.dist(pad, center), default=None)

    def move_now(self):
        """Send this frame's movement at once, without turning the stick smoothly."""
        self.danger_until = time.time() + DANGER_SECONDS

    def hidden_enemies(self):
        """Enemies that vanished into a bush in the last seconds and are probably still there, the nearest first:
        [{"point": (x, y), "distance": pixels from the player, "age": seconds}]."""
        if not self.hidden_sense:
            return []
        center = self.get_player_hit_circle(self.context["player_data"])[0]
        found = [{"point": point, "distance": math.dist(point, center), "age": age}
                 for point, age in self.hidden_sense.spots(time.time(), self.sense_scale)]
        return sorted(found, key=lambda enemy: enemy["distance"])

    def avoid_hidden_enemies(self, movement, keep):
        """movement, changed when it leads within keep pixels of a hidden enemy: around it, or away when already closer."""
        wanted = self.movement_to_vector(movement) or (0.0, 0.0)
        player = self.context["player_data"]
        center = self.get_player_hit_circle(player)[0]
        ways = steer_clear(wanted, center, [enemy["point"] for enemy in self.hidden_enemies()], keep)
        for way in ways or []:
            move = self.normalize_move(*way)
            end = center[0] + way[0] * self.tile, center[1] + way[1] * self.tile
            if not self.is_path_blocked(player, move, self.context["walls"]) and not self.is_hazard(center, end):
                return move
        return movement

    def is_in_bush(self, point):
        return any(box[0] <= point[0] <= box[2] and box[1] <= point[1] <= box[3] for box in self.context["bushes"])

    def nearest_bush(self, point):
        """(center of the nearest bush, its distance in pixels) or (None, None)."""
        spot = min(map(self.get_entity_pos, self.context["bushes"]), key=lambda bush: math.dist(bush, point), default=None)
        return (spot, math.dist(spot, point)) if spot else (None, None)

    def escape_poison_gas(self):
        """Movement away from the poison gas around the walls, or None when there is none near the player."""
        player = self.context["player_data"]
        gas = self.is_there_poison_gas(player)
        away = gas["left"] - gas["right"], gas["up"] - gas["down"]
        if not any(gas.values()):
            return None
        center = self.get_player_hit_circle(player)[0]
        if math.hypot(*away) < 1:
            away = self.window_controller.width / 2 - center[0], self.window_controller.height / 2 - center[1]
        x, y = self.normalize_move(*away, radius=1)
        for degrees in (0, 45, -45, 90, -90):
            way = self.rotate_movement((x, y), math.radians(degrees))
            if not self.is_path_blocked(player, self.normalize_move(*way), self.context["walls"]):
                return self.normalize_move(*way)
        return self.path_toward((center[0] + x * self.tile * 4, center[1] + y * self.tile * 4)) or self.normalize_move(x, y)

    def get_dodge_movement(self, wanted=(0, 0)):
        """Movement that avoids the incoming projectiles, as close as possible to the wanted one, or None."""
        if not self.projectile_sense or not self.projectile_sense.find_shots:
            return None
        now = time.time()
        player = self.context["player_data"]
        center, radius = self.get_player_hit_circle(player)
        current = self.dodge[0] if now < self.dodge[1] else None
        threats = self.projectile_sense.threats(now, center, radius, self.tile, self.context["enemy_brawler_data"],
                                                self.context["teammate_data"])
        if not threats:
            return self.normalize_move(*current) if current else None
        walls = self.context["walls"]
        speed = self.brawlers_info.get(self.current_brawler, {}).get("speed") or DEFAULT_SPEED
        move = plan_dodge(threats, wanted, speed / UNITS_PER_TILE * self.tile, self.tile,
                          lambda way: self.is_path_blocked(player, self.normalize_move(*way), walls)
                          or self.is_hazard(center, (center[0] + way[0] * self.tile, center[1] + way[1] * self.tile)), current)
        self.dodge = (move, now + 0.12 if move else 0.0)
        return self.normalize_move(*move) if move else None

    def outnumbered(self, reach):
        """Enemies minus allies, the player included, within reach pixels of the player."""
        center = self.get_player_hit_circle(self.context["player_data"])[0]

        def near(boxes):
            return sum(math.dist(self.get_entity_pos(box), center) < reach for box in boxes)
        return near(self.context["enemy_brawler_data"]) - near(self.context["teammate_data"]) - 1

    def fight_movement(self, target, near, far, cover=False):
        """Movement that keeps target between near and far pixels away and the other enemies out of reach, moving
        sideways to be harder to hit, towards teammates when outnumbered and never into a dead end. With cover it
        also looks for a wall to stand behind. None when every way is blocked."""
        player, walls, tile = self.context["player_data"], self.context["walls"] or [], self.tile
        center, radius = self.get_player_hit_circle(player)
        now = time.time()
        if now - self.fight[0] < FIGHT_REFRESH and self.fight[1] == cover and not self.is_path_blocked(player, self.fight[2], walls):
            return self.fight[2]
        if now >= self.strafe[1]:
            self.strafe = (random.choice((-1, 1)), now + random.uniform(*STRAFE_SECONDS))
        body = self.ground_point(target)
        reach = self.get_brawler_range(self.current_brawler)[1]
        others, main = [], body
        for (x, y), (vx, vy) in self.moving(self.context["enemy_brawler_data"], self.enemy_sense):
            spot = x + vx * FIGHT_LOOK_AHEAD, y + vy * FIGHT_LOOK_AHEAD
            if math.dist((x, y), body) < 1:
                main = spot
            else:
                others.append(spot)
        mates = [feet(box, radius) for box in self.active_teammates()]
        alone = self.outnumbered(reach * 1.1) > 0
        away = math.dist(body, center) or 1
        ahead = (body[0] - center[0]) / away, (body[1] - center[1]) / away
        last = self.heading[0]
        best = None
        for i in range(FIGHT_DIRECTIONS):
            angle = 2 * math.pi * i / FIGHT_DIRECTIONS
            x, y = math.cos(angle), math.sin(angle)
            spot = center[0] + x * tile * FIGHT_STEP, center[1] + y * tile * FIGHT_STEP
            if self.is_path_blocked(player, self.normalize_move(x, y), walls) or self.is_hazard(center, spot):
                continue
            distance = math.dist(spot, main)
            cost = 1.5 * max(0.0, near - distance) / tile + max(0.0, distance - far) / tile
            cost += sum(0.8 * max(0.0, min(near, reach * 0.8) - math.dist(spot, other)) / tile for other in others)
            if mates:
                cost += (0.35 if alone or cover else 0.05) * min(math.dist(spot, mate) for mate in mates) / tile
            end = center[0] + x * tile * 3, center[1] + y * tile * 3
            if self.walls_block_swept_circle(center, end, radius * 0.6, walls):
                cost += 0.5
            if cover and self.walls_block_line_of_sight(spot, main, walls):
                cost -= 1.0
            cost -= 0.5 * self.strafe[0] * (ahead[0] * y - ahead[1] * x)
            if last:
                cost -= 0.2 * (x * last[0] + y * last[1]) / (math.hypot(*last) or 1)
            if best is None or cost < best[0]:
                best = cost, (x, y)
        if best is None:
            return None
        self.fight = now, cover, self.normalize_move(*best[1])
        return self.fight[2]

    def steady(self, movement, now):
        """Keep going the same way for a moment instead of turning back and forth."""
        last, since = self.heading
        turned = last is None or movement[0] * last[0] + movement[1] * last[1] < 0
        if (turned and last is not None and now - since < STEADY_SECONDS and now >= self.dodge[1]
                and not self.is_path_blocked(self.context["player_data"], last, self.context["walls"])):
            return last
        self.heading = (movement if movement[0] or movement[1] else None, now if turned else since)
        return movement

    def kick_ball(self, target):
        """Kick the carried ball towards target with an aimed shot; False while the last kick is still going."""
        now = time.time()
        if now - self.time_since_kick < 0.6:
            return False
        center, _ = self.get_player_hit_circle(self.context["player_data"])
        dx, dy = target[0] - center[0], target[1] - center[1]
        length = math.hypot(dx, dy) or 1
        x, y = self.window_controller.press_position("attack")
        reach = 170 * (self.window_controller.scale_factor or 1)
        self.window_controller.swipe(x, y, x + dx / length * reach, y + dy / length * reach, duration=0.08, aimed=True)
        self.time_since_kick = now
        return True

    def moving(self, boxes, sense):
        """[(position on the ground, velocity)] of the brawlers in boxes."""
        radius = self.get_player_hit_circle(None)[1]
        spots = [feet(box, radius) for box in boxes]
        return [(spot, (sense and sense.velocity_at(spot, self.sense_scale, self.tile)) or (0.0, 0.0)) for spot in spots]

    def kick_gap(self, target):
        """Tiles between a ball kicked at target now and the enemy who gets closest to it."""
        center = self.get_player_hit_circle(self.context["player_data"])[0]
        enemies = self.moving(self.context["enemy_brawler_data"], self.enemy_sense)
        return lane_gap(center, target, KICK_SPEED / UNITS_PER_TILE * self.tile, enemies) / self.tile

    def find_pass(self):
        """Where to kick the ball so that a free teammate further ahead gets it, or None."""
        center = self.get_player_hit_circle(self.context["player_data"])[0]
        speed = KICK_SPEED / UNITS_PER_TILE * self.tile
        enemies = self.moving(self.context["enemy_brawler_data"], self.enemy_sense)
        best = None
        for (x, y), (vx, vy) in self.moving(self.context["teammate_data"], self.mate_sense):
            when = math.dist((x, y), center) / speed
            spot = x + vx * when, y + vy * when
            ahead, length = center[1] - spot[1], math.dist(spot, center)
            if ahead < self.tile * 2.5 or length > self.tile * 9 or not self.is_shot_clear(spot, self.context["walls"]):
                continue
            space = min((math.dist(spot, enemy) for enemy, _ in enemies), default=9e9)
            if space < self.tile * 2 or lane_gap(center, spot, speed, enemies) < self.tile * 1.2:
                continue
            if best is None or ahead > best[0]:
                best = ahead, spot
        return best and best[1]

    def lead_attack(self, target):
        """Attack where a moving enemy will be when the shot gets there; False when auto-aim is good enough."""
        if not self.enemy_sense:
            return False
        if time.time() - self.time_since_aim < 0.4:
            return True
        attack_range = self.get_brawler_range(self.current_brawler)[1]
        if attack_range < self.tile * 3:
            return False
        center, _ = self.get_player_hit_circle(self.context["player_data"])
        body = self.ground_point(target)
        speed = shot_speed(self.current_brawler, self.brawlers_info) or DEFAULT_SHOT_SPEED
        aim, start = self.enemy_sense.aim_point(body, center, speed / UNITS_PER_TILE * self.tile,
                                                self.sense_scale, self.tile, 0.9, self.context["walls"])
        dx, dy = aim[0] - start[0], aim[1] - start[1]
        length = math.hypot(dx, dy)
        if not 1 < length <= attack_range:
            return False
        beside = abs((body[0] - center[0]) * dy - (body[1] - center[1]) * dx) / length
        if beside < self.tile * 0.35 or not self.is_enemy_hittable(start, aim, self.context["walls"], "attack"):
            return False
        return self.aim_attack(aim, start)

    def ground_point(self, target):
        """Where the brawler whose box is centered on target stands."""
        for box in self.context["enemy_brawler_data"] + self.context["teammate_data"]:
            if math.dist(self.get_entity_pos(box), target) < 1:
                return feet(box, self.get_player_hit_circle(None)[1])
        return target

    def aim_attack(self, target, origin=None):
        """Attack towards target instead of the nearest enemy; False while the last aimed attack is still going."""
        now = time.time()
        if now - self.time_since_aim < 0.4:
            return False
        center = origin or self.get_player_hit_circle(self.context["player_data"])[0]
        target = self.ground_point(target)
        dx, dy = target[0] - center[0], target[1] - center[1]
        length = math.hypot(dx, dy) or 1
        attack_range = self.get_brawler_range(self.current_brawler)[1] or length
        x, y = self.window_controller.press_position("attack")
        reach = 170 * (self.window_controller.scale_factor or 1) * min(1, max(0.35, length / attack_range))
        self.window_controller.swipe(x, y, x + dx / length * reach, y + dy / length * reach, duration=0.08, aimed=True)
        self.time_since_aim = now
        return True

    def get_health(self, box):
        """Health of an enemy or a teammate, 0..1, or None when its bar can't be read."""
        side = "teammate" if box in self.context["teammate_data"] else "enemy"
        return None if self.frame is None else read_bar_health(self.frame, box, side)

    def is_shot_clear(self, target, walls):
        """No wall between the player and target, with room for the ball."""
        center, radius = self.get_player_hit_circle(self.context["player_data"])
        return not self.walls_block_swept_circle(center, target, radius * 0.45, walls)

    def attack(self, touch_up=True, touch_down=True):
        self.window_controller.press("attack", touch_up=touch_up, touch_down=touch_down)

    def use_hypercharge(self):
        if not self.can_use_ability_on_enemy():
            return False
        print("Using hypercharge")
        self.window_controller.press("hypercharge")
        self.time_since_hypercharge_checked = time.time()
        self.is_hypercharge_ready = False

    def use_gadget(self):
        if not self.can_use_ability_on_enemy():
            return False
        print("Using gadget")
        self.window_controller.press("gadget")
        self.time_since_gadget_checked = time.time()
        self.is_gadget_ready = False

    def use_super(self):
        if not self.can_use_ability_on_enemy():
            return False
        print("Using super")
        self.window_controller.press("super")
        self.time_since_super_checked = time.time()
        self.is_super_ready = False

    def aim_super(self, target, teammate=False):
        """Use the Super on target in the way that suits the brawler; a tap when the game aims it well enough."""
        if not teammate and not self.can_use_ability_on_enemy():
            return False
        spot = self.super_spot(target, teammate) if self.aim_supers else None
        if spot is None and not teammate:
            return self.use_super()
        print("Using super")
        x, y = self.window_controller.press_position("super")
        if spot is None:
            self.window_controller.press("super")
        else:
            center = self.get_player_hit_circle(self.context["player_data"])[0]
            dx, dy = spot[0] - center[0], spot[1] - center[1]
            length = math.hypot(dx, dy) or 1
            super_range = self.get_brawler_range(self.current_brawler)[2]
            reach = 170 * (self.window_controller.scale_factor or 1) * min(1, max(0.35, length / super_range))
            self.window_controller.swipe(x, y, x + dx / length * reach, y + dy / length * reach, duration=0.08, aimed=True)
        self.time_since_super_checked = time.time()
        self.is_super_ready = False
        return True

    def super_spot(self, target, teammate):
        """Point to aim the Super at, or None to leave it to the game."""
        name, info = self.current_brawler, self.brawlers_info.get(self.current_brawler, {})
        super_range = self.get_brawler_range(name)[2]
        if super_range < self.tile * 4:
            return None
        body = self.ground_point(target)
        if teammate:
            return body
        if info.get("super_type") not in AIMED_SUPERS:
            return None
        center, radius = self.get_player_hit_circle(self.context["player_data"])
        if name in ESCAPE_SUPERS:
            return self.landing_spot(center, body, super_range * 0.95, radius)
        dx, dy = body[0] - center[0], body[1] - center[1]
        if name in TURRET_SUPERS:
            for part in (0.45, 0.3, 0.6):
                part *= min(1, super_range / (math.hypot(dx, dy) or 1))
                spot = center[0] + dx * part, center[1] + dy * part
                if self.is_free(spot, radius):
                    return spot
            return None
        if not self.enemy_sense:
            return body
        speed = (info.get("super_projectile_speed") or DEFAULT_SHOT_SPEED) / UNITS_PER_TILE * self.tile
        aim, start = self.enemy_sense.aim_point(body, center, speed, self.sense_scale, self.tile, 0.6)
        spot = center[0] + aim[0] - start[0], center[1] + aim[1] - start[1]
        far = math.dist(spot, center) > super_range
        return body if far or not self.is_enemy_hittable(center, spot, self.context["walls"], "super") else spot

    def is_free(self, spot, radius):
        """Ground on screen where a brawler can stand without being hurt."""
        width, height = self.window_controller.width, self.window_controller.height
        if not (radius < spot[0] < width - radius and radius < spot[1] < height - radius):
            return False
        taken = list(self.context["walls"] or []) + self.movement_obstacles + self.last_hazards
        return all(self.point_rect_distance_sq(spot, box) > (radius * 0.8) ** 2 for box in taken)

    def landing_spot(self, center, enemy, distance, radius):
        """Free ground at distance from the player, as far as possible from the enemies, or None."""
        away = math.atan2(center[1] - enemy[1], center[0] - enemy[0])
        enemies = [feet(box, radius) for box in self.context["enemy_brawler_data"]] or [enemy]
        spots = [(center[0] + math.cos(away + math.radians(turn)) * distance * part,
                  center[1] + math.sin(away + math.radians(turn)) * distance * part)
                 for part in (1, 0.7) for turn in (0, 25, -25, 50, -50, 80, -80)]
        return max((spot for spot in spots if self.is_free(spot, radius)),
                   key=lambda spot: min(math.dist(spot, other) for other in enemies), default=None)

    @staticmethod
    def get_random_movement():
        random_movement = random.randint(-75, 75), random.randint(-75, 75)
        return random_movement

    @staticmethod
    def movement_to_vector(movement):
        if not isinstance(movement, (tuple, list)) or len(movement) != 2:
            return None

        x, y = movement
        if x is None or y is None:
            return None

        try:
            return float(x), float(y)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def rotate_movement(movement, angle_radians):
        x, y = movement
        cos_angle = math.cos(angle_radians)
        sin_angle = math.sin(angle_radians)
        return (
            x * cos_angle - y * sin_angle,
            x * sin_angle + y * cos_angle,
        )

    @staticmethod
    def movement_direction_key(movement):
        x, y = movement
        magnitude = math.hypot(x, y)
        if magnitude < 1:
            return None

        angle = math.atan2(y, x)
        return round(angle / (math.pi / 8)) % 16

    def unstuck_movement_if_needed(self, movement, current_time=None):
        if current_time is None:
            current_time = time.time()

        movement_vector = self.movement_to_vector(movement)
        if movement_vector is None:
            self.fix_movement_keys["toggled"] = False
            self.fix_movement_keys["last_direction_key"] = None
            self.fix_movement_keys["rotation_sign"] = 1
            self.fix_movement_keys["rotation_angle_step"] = 1
            self.time_since_different_movement = current_time
            return movement

        direction_key = self.movement_direction_key(movement_vector)
        if direction_key is None:
            self.fix_movement_keys["toggled"] = False
            self.fix_movement_keys["last_direction_key"] = None
            self.fix_movement_keys["rotation_sign"] = 1
            self.fix_movement_keys["rotation_angle_step"] = 1
            self.time_since_different_movement = current_time
            return movement_vector

        if self.fix_movement_keys['toggled']:
            if current_time - self.fix_movement_keys['started_at'] > self.fix_movement_keys['duration']:
                self.fix_movement_keys['toggled'] = False
                self.fix_movement_keys["last_direction_key"] = direction_key
                self.time_since_different_movement = current_time
                return movement_vector

            return self.fix_movement_keys['fixed']

        if self.fix_movement_keys["last_direction_key"] != direction_key:
            self.fix_movement_keys["last_direction_key"] = direction_key
            self.fix_movement_keys["rotation_sign"] = 1
            self.fix_movement_keys["rotation_angle_step"] = 1
            self.time_since_different_movement = current_time

        if self.projectile_sense and self.projectile_sense.is_advancing(current_time, self.tile, (self.window_controller.width or 800) / 800):
            self.time_since_different_movement = current_time
            return movement_vector

        if current_time - self.time_since_different_movement > self.fix_movement_keys["delay_to_trigger"]:
            self.fix_movement_keys["rotation_sign"] *= -1
            angle_step = self.fix_movement_keys["rotation_angle_step"]
            rotated_movement = self.rotate_movement(
                movement_vector,
                self.fix_movement_keys["rotation_sign"] * angle_step * math.pi / 4
            )
            if self.fix_movement_keys["rotation_sign"] > 0:
                self.fix_movement_keys["rotation_angle_step"] += 1
                if self.fix_movement_keys["rotation_angle_step"] > self.fix_movement_keys["max_rotation_angle_step"]:
                    self.fix_movement_keys["rotation_angle_step"] = 1

            self.fix_movement_keys['fixed'] = rotated_movement
            self.fix_movement_keys['toggled'] = True
            self.fix_movement_keys['started_at'] = current_time
            return rotated_movement

        return movement_vector

    def load_brawler_ranges(self, brawlers_info=None):
        if not brawlers_info:
            brawlers_info = load_brawlers_info()
        screen_size_ratio = self.window_controller.scale_factor
        ranges = {}
        for brawler, info in brawlers_info.items():
            attack_range = info['attack_range']
            safe_range = info['safe_range']
            super_range = info['super_range']
            v = [safe_range, attack_range, super_range]
            ranges[brawler] = [int(v[0] * screen_size_ratio), int(v[1] * screen_size_ratio), int(v[2] * screen_size_ratio)]
        return ranges

    @staticmethod
    def can_attack_through_walls(brawler, skill_type, brawlers_info=None):
        if not brawlers_info: brawlers_info = load_brawlers_info()
        if skill_type == "attack":
            return brawlers_info[brawler]['ignore_walls_for_attacks']
        elif skill_type == "super":
            return brawlers_info[brawler]['ignore_walls_for_supers']
        raise ValueError("skill_type must be either 'attack' or 'super'")

    @staticmethod
    def must_brawler_hold_attack(brawler, brawlers_info=None):
        if not brawlers_info: brawlers_info = load_brawlers_info()
        return brawlers_info[brawler]['hold_attack'] > 0

    @staticmethod
    def walls_block_line_of_sight(p1, p2, walls):
        if not walls:
            return False

        p1_t = (int(p1[0]), int(p1[1]))
        p2_t = (int(p2[0]), int(p2[1]))
        min_x, max_x = min(p1_t[0], p2_t[0]), max(p1_t[0], p2_t[0])
        min_y, max_y = min(p1_t[1], p2_t[1]), max(p1_t[1], p2_t[1])
        for wall in walls:
            x1, y1, x2, y2 = wall

            if max_x < x1 or min_x > x2 or max_y < y1 or min_y > y2:
                continue

            rect = (int(x1), int(y1), int(x2 - x1), int(y2 - y1))
            if cv2.clipLine(rect, p1_t, p2_t)[0]:
                return True
        return False

    def get_player_hit_circle(self, player_box):
        radius = PLAYER_HIT_CIRCLE_RADIUS * (self.window_controller.scale_factor or 1)
        if player_box and len(player_box) >= 4:
            x1, y1, x2, y2 = player_box[:4]
            return ((x1 + x2) / 2, y2 - radius), radius

        return None, radius

    def get_actual_player_box(self, player_box):
        center, radius = self.get_player_hit_circle(player_box)
        if center is None:
            return None
        return [
            center[0] - radius,
            center[1] - radius,
            center[0] + radius,
            center[1] + radius,
        ]

    @staticmethod
    def point_rect_distance_sq(point, rect):
        x, y = point
        x1, y1, x2, y2 = rect
        dx = max(x1 - x, 0, x - x2)
        dy = max(y1 - y, 0, y - y2)
        return dx * dx + dy * dy

    @staticmethod
    def walls_block_swept_circle(p1, p2, radius, walls):
        if not walls:
            return False

        p1_t = (int(p1[0]), int(p1[1]))
        p2_t = (int(p2[0]), int(p2[1]))
        min_x, max_x = min(p1_t[0], p2_t[0]), max(p1_t[0], p2_t[0])
        min_y, max_y = min(p1_t[1], p2_t[1]), max(p1_t[1], p2_t[1])
        radius = int(math.ceil(radius))

        for wall in walls:
            x1, y1, x2, y2 = wall[:4]
            wall_rect = (x1, y1, x2, y2)
            expanded_x1 = int(x1 - radius)
            expanded_y1 = int(y1 - radius)
            expanded_x2 = int(x2 + radius)
            expanded_y2 = int(y2 + radius)

            if max_x < expanded_x1 or min_x > expanded_x2 or max_y < expanded_y1 or min_y > expanded_y2:
                continue

            rect = (
                expanded_x1,
                expanded_y1,
                max(1, expanded_x2 - expanded_x1),
                max(1, expanded_y2 - expanded_y1),
            )
            if cv2.clipLine(rect, p1_t, p2_t)[0]:
                radius_sq = radius * radius
                start_distance_sq = Play.point_rect_distance_sq(p1, wall_rect)
                end_distance_sq = Play.point_rect_distance_sq(p2, wall_rect)
                if start_distance_sq <= radius_sq and end_distance_sq > start_distance_sq:
                    continue
                return True

        return False

    def is_enemy_hittable(self, player_pos, enemy_pos, walls, skill_type):
        if self.can_attack_through_walls(self.current_brawler, skill_type, self.brawlers_info):
            return True
        if self.walls_block_line_of_sight(player_pos, enemy_pos, walls):
            return False
        return True

    @staticmethod
    def enemy_targets(data):
        """Same candidate list for the playstyle's attacks and movement, with no brawler priority."""
        return list(data.get('enemy') or []) + list(data.get('enemy_spawnable') or [])

    @staticmethod
    def is_there_enemy_spawnable(spawnable_data):
        return bool(spawnable_data)

    def find_closest_enemy_spawnable(self, spawnable_data, player_coords, walls):
        target = self.find_closest_enemy(spawnable_data, player_coords, walls, 'attack')
        self._selected_enemy_spawnable = True if target[0] is not None else None
        return target

    def is_enemy_spawnable(self, enemy_box):
        """Whether this box belongs to the current frame's hostile spawnable detections."""
        if enemy_box is None:
            return False
        return any(tuple(enemy_box[:4]) == tuple(box[:4])
                   for box in (getattr(self, 'context', None) or {}).get('enemy_spawnable_data', []))

    def select_enemy_target(self, enemy_box):
        """Remember the kind selected by find_closest_enemy; normal attacks stay unchanged."""
        self._selected_enemy_spawnable = None if enemy_box is None else self.is_enemy_spawnable(enemy_box)

    def can_use_ability_on_enemy(self):
        """Abilities follow the selected target, even when other brawlers are visible elsewhere."""
        if self._selected_enemy_spawnable is not None:
            return not self._selected_enemy_spawnable
        # A custom script may call an ability without first calling find_closest_enemy.
        context = getattr(self, 'context', None) or {}
        return not (context.get('enemy_spawnable_data') and not context.get('enemy_brawler_data'))

    def find_closest_enemy(self, enemy_data, player_coords, walls, skill_type):
        player_pos_x, player_pos_y = player_coords
        closest_hittable_distance = float('inf')
        closest_unhittable_distance = float('inf')
        closest_hittable = None
        closest_unhittable = None
        for enemy in enemy_data:
            enemy_pos = self.get_entity_pos(enemy)
            distance = self.get_distance(enemy_pos, player_coords)
            if self.is_enemy_hittable((player_pos_x, player_pos_y), enemy_pos, walls, skill_type):
                if distance < closest_hittable_distance:
                    closest_hittable_distance = distance
                    closest_hittable = [enemy_pos, distance, enemy]
            else:
                if distance < closest_unhittable_distance:
                    closest_unhittable_distance = distance
                    closest_unhittable = [enemy_pos, distance, enemy]
        if closest_hittable:
            self.select_enemy_target(closest_hittable[2])
            return closest_hittable[:2]
        elif closest_unhittable:
            self.select_enemy_target(closest_unhittable[2])
            return closest_unhittable[:2]

        self.select_enemy_target(None)
        return None, None

    def find_closest_teammate(self, teammate_data, player_coords, walls):
        closest_distance = float('inf')
        closest_teammate = None
        for teammate in teammate_data:
            teammate_pos = self.get_entity_pos(teammate)
            distance = self.get_distance(teammate_pos, player_coords)
            if distance < closest_distance:
                closest_distance = distance
                closest_teammate = teammate_pos
        return closest_teammate, closest_distance

    def is_there_poison_gas(self, player_data, threshold=7000, area_from_player_checked=1.5):
        actual_player_box = self.get_actual_player_box(player_data) or player_data
        px1, py1, px2, py2 = actual_player_box
        player_width = max(px2 - px1, 1)
        player_height = max(py2 - py1, 1)
        min_x = int(max(px1 - player_width*area_from_player_checked, 0))
        max_x = int(min(px2 + player_width*area_from_player_checked, self.window_controller.width))
        min_y = int(max(py1 - player_height*area_from_player_checked, 0))
        max_y = int(min(py2 + player_height*area_from_player_checked, self.window_controller.height))

        if min_x >= max_x or min_y >= max_y:
            return {
                "up": 0,
                "down": 0,
                "left": 0,
                "right": 0,
            }

        roi = self.frame[min_y:max_y, min_x:max_x]
        hsv_roi = cv2.cvtColor(roi, cv2.COLOR_RGB2HSV)

        mask = cv2.inRange(hsv_roi, POISON_LOW_HSV, POISON_HIGH_HSV)
        x, y = self.get_entity_pos(actual_player_box)
        roi_w = int(max_x - min_x)
        roi_h = int(max_y - min_y)
        local_px = int(clamp(x - min_x, 0, roi_w))
        local_py = int(clamp(y - min_y, 0, roi_h))

        counts = {
            "up": count_mask_pixels(mask, 0, 0, roi_w, local_py),
            "down": count_mask_pixels(mask, 0, local_py, roi_w, roi_h),
            "left": count_mask_pixels(mask, 0, 0, local_px, roi_h),
            "right": count_mask_pixels(mask, local_px, 0, roi_w, roi_h),
        }

        result = {
            direction: count if count > threshold else 0
            for direction, count in counts.items()
        }
        if any(result.values()):
            self.move_now()

        if self.verbose_debug:
            print("Poison gas pixels:", counts)

            ts = int(time.time())

            debug_regions = {
                "up": roi[0:local_py, 0:roi_w],
                "down": roi[local_py:roi_h, 0:roi_w],
                "left": roi[0:roi_h, 0:local_px],
                "right": roi[0:roi_h, local_px:roi_w],
            }

            for direction, img in debug_regions.items():
                if img.size > 0:
                    cv2.imwrite(
                        f"debug_frames/poison_gas_{direction}_debug_{ts}.png",
                        cv2.cvtColor(img, cv2.COLOR_RGB2BGR)
                    )

        return result

    def get_main_data(self, frame, detect=True):
        """Entity detections of the frame; detect=False (a recognised menu screen): the model does not run."""
        if not detect:
            return {}
        data = self.Detect_main_info.detect_objects(frame, conf_tresh=self.entity_detection_confidence)
        return data

    def is_path_blocked(self, player_box, move_direction, walls, distance=None):
        if distance is None:
            distance = self.TILE_SIZE*self.window_controller.scale_factor
        movement = self.movement_to_vector(move_direction)
        if movement is None:
            return False

        magnitude = math.hypot(movement[0], movement[1])
        if magnitude < 1:
            return False

        dx = movement[0] / magnitude * distance
        dy = movement[1] / magnitude * distance
        hit_circle_center, hit_circle_radius = self.get_player_hit_circle(player_box)
        if hit_circle_center is None:
            return False

        new_pos = (hit_circle_center[0] + dx, hit_circle_center[1] + dy)
        obstacles = list(walls or []) + self.movement_obstacles
        # Against a wall the circle already overlaps it a little: walking along it is still free.
        nearest = min((self.point_rect_distance_sq(hit_circle_center, wall[:4]) for wall in obstacles), default=math.inf) ** 0.5
        hit_circle_radius = max(hit_circle_radius * 0.6, min(hit_circle_radius, nearest - 2))
        return self.walls_block_swept_circle(hit_circle_center, new_pos, hit_circle_radius, obstacles)

    @staticmethod
    def validate_game_data(data):
        incomplete = False
        if "player" not in data.keys():
            incomplete = True  # This is required so track_no_detections can also keep track if enemy is missing

        if "enemy" not in data.keys():
            data['enemy'] = []

        if "teammate" not in data.keys():
            data['teammate'] = []

        if not incomplete and data["player"]:
            for key in ("enemy", "teammate"):
                data[key] = [box for box in data[key] if not same_box(box, data["player"][0])]

        if 'wall' not in data.keys() or not data['wall']:
            data['wall'] = []

        if 'bush' not in data.keys() or not data['bush']:
            data['bush'] = []

        return False if incomplete else data

    def track_no_detections(self, data):
        if not data:
            data = {
                "enemy": None,
                "player": None
            }
        for key in self.time_since_detections:
            if key in data and data[key]:
                self.time_since_detections[key] = time.time()

    def do_movement(self, movement):
        movement_vector = self.movement_to_vector(movement)
        if movement_vector is None:
            self.window_controller.release_movement()
            return
        self.window_controller.move(*movement_vector)

    def get_brawler_range(self, brawler):
        if self.brawler_ranges is None:
            self.brawler_ranges = self.load_brawler_ranges(self.brawlers_info)
        return self.brawler_ranges[brawler]

    @staticmethod
    def normalize_move(x, y, radius=JOYSTICK_RADIUS):
        length = math.hypot(x, y)
        if length <= 0:
            return (0.0, 0.0)
        scale = radius / length
        return (x * scale, y * scale)

    def clamp_movement(self, movement):
        x, y = movement
        length = math.hypot(x, y)
        if length <= 0:
            return (0.0, 0.0)
        scale = JOYSTICK_RADIUS / length
        target_x = x * scale * self.window_controller.width_ratio
        target_y = y * scale * self.window_controller.height_ratio
        return target_x, target_y

    def loop(self, brawler, data, current_time):
        if brawler != self.current_brawler:
            # An attack the previous brawler was still charging would keep the next one from using its Super and gadget.
            self.persistent_data["time_since_holding_attack"] = None
        self.current_brawler = brawler
        self.context = {
                'player_data': data['player'][0],
                'enemy_data': self.enemy_targets(data),
                'enemy_brawler_data': data.get('enemy', []),
                'enemy_spawnable_data': data.get('enemy_spawnable', []),
                'teammate_spawnable_data': data.get('teammate_spawnable', []),
                'ignored_spawnable_data': data.get('ignored_spawnable', []),
                'teammate_data': data['teammate'],
                'brawler': brawler,
                'walls': data['wall'],
                'bushes': data['bush'],
                'brawlers_info': self.brawlers_info,
                'must_brawler_hold_attack': self.must_brawler_hold_attack,
                'is_gadget_ready': self.is_gadget_ready,
                'is_hypercharge_ready': self.is_hypercharge_ready,
                'is_super_ready': self.is_super_ready,
                'TILE_SIZE': self.TILE_SIZE*self.window_controller.scale_factor,
                'get_entity_pos': self.get_entity_pos,
                'get_distance': self.get_distance,
                'get_actual_player_box': self.get_actual_player_box,
                'get_brawler_range': self.get_brawler_range,
                'is_there_enemy': self.is_there_enemy,
                'is_there_enemy_spawnable': self.is_there_enemy_spawnable,
                'find_closest_enemy_spawnable': self.find_closest_enemy_spawnable,
                'is_enemy_spawnable': self.is_enemy_spawnable,
                'attack': self.attack,
                'use_hypercharge': self.use_hypercharge,
                'use_super': self.use_super,
                'use_gadget': self.use_gadget,
                'get_random_movement': self.get_random_movement,
                'current_brawler': self.current_brawler,
                'last_movement': self.last_movement,
                'last_movement_change_time': self.last_movement_change_time,
                'seconds_to_hold_attack_after_reaching_max': self.seconds_to_hold_attack_after_reaching_max,
                "width": brawl_stars_width,
                "height": brawl_stars_height,
                'find_closest_enemy': self.find_closest_enemy,
                'find_closest_teammate': self.find_closest_teammate,
                'is_there_poison_gas': self.is_there_poison_gas,
                'is_path_blocked': self.is_path_blocked,
                'is_enemy_hittable': self.is_enemy_hittable,
                'get_ball': self.get_ball,
                'goal': self.last_goal,
                'player_health': float(np.median(self.health)) if self.health else 1.0,
                'player_ammo': self.get_ammo(),
                'get_items': self.get_items,
                'is_box_hittable': self.is_box_hittable,
                'active_teammates': self.active_teammates,
                'camp_bushes': self.camp_bushes,
                'path_toward': self.path_toward,
                'get_dodge_movement': self.get_dodge_movement,
                'leave_hazard': self.leave_hazard,
                'avoid_hazard': self.avoid_hazard,
                'get_heal_pad': self.get_heal_pad,
                'hidden_enemies': self.hidden_enemies,
                'avoid_hidden_enemies': self.avoid_hidden_enemies,
                'is_in_bush': self.is_in_bush,
                'nearest_bush': self.nearest_bush,
                'escape_poison_gas': self.escape_poison_gas,
                'move_now': self.move_now,
                'options': dict(self.options),
                'kick_ball': self.kick_ball,
                'outnumbered': self.outnumbered,
                'fight_movement': self.fight_movement,
                'kick_gap': self.kick_gap,
                'find_pass': self.find_pass,
                'aim_super': self.aim_super,
                'super_escapes': self.aim_supers and brawler in ESCAPE_SUPERS,
                'aim_attack': self.aim_attack,
                'lead_attack': self.lead_attack,
                'get_health': self.get_health,
                'objective': self.objective,
                'showdown': self.showdown,
                'tuning': self.tuning,
                'is_shot_clear': self.is_shot_clear,
                'screen_width': self.window_controller.width,
                'screen_height': self.window_controller.height,
                'time': time,
                'random': random,
                "persistent_data": self.persistent_data,
                'debug': self.verbose_debug,
                'JOYSTICK_RADIUS': JOYSTICK_RADIUS,
                'rotate_movement': self.rotate_movement,
                'normalize_move': self.normalize_move,
                'width_ratio': self.window_controller.width_ratio,
                'height_ratio': self.window_controller.height_ratio
            }
        movement = self.get_movement()
        movement_vector = self.movement_to_vector(movement)
        spin = self.spin_movement(movement_vector)
        if spin is not None:
            self.unstuck_movement_if_needed(None)
            self.last_movement = self.clamp_movement(spin)
            return self.last_movement
        if movement_vector is None:
            self.window_controller.release_movement()
            self.last_movement = ''
            return None
        current_time = time.time()
        movement = self.steady(self.clamp_movement(movement_vector), current_time)
        if movement != self.last_movement:
            if current_time - self.last_movement_change_time >= self.minimum_movement_delay or current_time < self.dodge[1]:
                self.last_movement = movement
                self.last_movement_change_time = current_time
            else:
                movement = self.last_movement
        else:
            self.last_movement_change_time = current_time
        movement = self.unstuck_movement_if_needed(movement, current_time)
        if self.smoother:
            urgent = current_time < max(self.dodge[1], self.danger_until) or self.fix_movement_keys["toggled"]
            movement = self.smoother.turn(movement, current_time, urgent)
        if self.projectile_sense:
            center, radius = self.get_player_hit_circle(self.context["player_data"])
            self.projectile_sense.feel_walls(current_time, movement, center, radius, self.tile, self.sense_scale)
        return movement

    def check_if_hypercharge_ready(self, frame):
        wr, hr = self.window_controller.width_ratio, self.window_controller.height_ratio
        x1, y1 = int(hypercharge_crop_area[0] * wr), int(hypercharge_crop_area[1] * hr)
        x2, y2 = int(hypercharge_crop_area[2] * wr), int(hypercharge_crop_area[3] * hr)
        screenshot = frame[y1:y2, x1:x2]
        purple_pixels = count_hsv_pixels(screenshot, (137, 158, 159), (179, 255, 255), self.window_controller)
        if self.verbose_debug:
            print("hypercharge purple pixels:", purple_pixels, "(if > ", self.hypercharge_pixels_minimum, " then hypercharge is ready)")
            try:
                cv2.imwrite(f"debug_frames/hypercharge_debug_{purple_pixels}_{int(time.time())}.png", cv2.cvtColor(screenshot, cv2.COLOR_RGB2BGR))
            except Exception:
                pass

        if purple_pixels > self.hypercharge_pixels_minimum:
            return True
        return False

    def check_if_gadget_ready(self, frame):
        wr, hr = self.window_controller.width_ratio, self.window_controller.height_ratio
        x1, y1 = int(gadget_crop_area[0] * wr), int(gadget_crop_area[1] * hr)
        x2, y2 = int(gadget_crop_area[2] * wr), int(gadget_crop_area[3] * hr)
        screenshot = frame[y1:y2, x1:x2]
        green_pixels = count_hsv_pixels(screenshot, (57, 219, 165), (62, 255, 255), self.window_controller)
        if self.verbose_debug:
            print("gadget green pixels:", green_pixels, "(if > ", self.gadget_pixels_minimum, " then gadget is ready)")
            try:
                cv2.imwrite(f"debug_frames/gadget_debug_{green_pixels}_{int(time.time())}.png", cv2.cvtColor(screenshot, cv2.COLOR_RGB2BGR))
            except Exception:
                pass

        if green_pixels > self.gadget_pixels_minimum:
            return True
        return False

    def check_if_super_ready(self, frame):
        wr, hr = self.window_controller.width_ratio, self.window_controller.height_ratio
        x1, y1 = int(super_crop_area[0] * wr), int(super_crop_area[1] * hr)
        x2, y2 = int(super_crop_area[2] * wr), int(super_crop_area[3] * hr)
        screenshot = frame[y1:y2, x1:x2]
        yellow_pixels = count_hsv_pixels(screenshot, (17, 170, 200), (27, 255, 255), self.window_controller)
        if self.verbose_debug:
            print("super yellow pixels:", yellow_pixels, "(if > ", self.super_pixels_minimum, " then super is ready)")
            try:
                cv2.imwrite(f"debug_frames/super_debug_{yellow_pixels}_{int(time.time())}.png", cv2.cvtColor(screenshot, cv2.COLOR_RGB2BGR))
            except Exception:
                pass

        if yellow_pixels > self.super_pixels_minimum:
            return True
        return False

    @staticmethod
    def offset_tile_data(tile_data, offset_x, offset_y):
        if not offset_x and not offset_y:
            return tile_data

        offset_data = {}
        for class_name, boxes in tile_data.items():
            offset_data[class_name] = [
                [box[0] + offset_x, box[1] + offset_y, box[2] + offset_x, box[3] + offset_y]
                for box in boxes
            ]
        return offset_data

    def get_tile_data(self, frame, player_data=None):
        tile_size = self.TILE_SIZE * (self.window_controller.scale_factor or 1)
        self.Detect_tile_detector.tile_size = tile_size
        tile_data = self.Detect_tile_detector.detect_objects(frame, conf_tresh=self.wall_detection_confidence)
        return tile_data

    def process_tile_data(self, tile_data):
        walls = []
        bushes = []
        water = []
        rope_fences = []
        self.last_movement_obstacles = (tile_data.get('rope_fence', []) + tile_data.get('water', [])
                                        + tile_data.get('out_of_bounds', []))
        self.last_goal = find_goal(tile_data.get('out_of_bounds', []),
                                   (self.window_controller.width, self.window_controller.height),
                                   self.tile) if self.window_controller.width else None
        self.last_hazards = tile_data.get('hazard', []) if self.avoid_hazards else []
        self.last_heal_pads = find_pads(
            tile_data.get('heal_pad', []), self.tile,
            (self.window_controller.width, self.window_controller.height)) if self.avoid_hazards and self.window_controller.width else []
        for class_name, boxes in tile_data.items():
            if class_name in ('out_of_bounds', 'hazard', 'heal_pad'):
                continue
            if 'bush' in class_name:
                bushes.extend(boxes)
            elif 'water' in class_name:
                water.extend(boxes)
            elif 'fence' in class_name:
                rope_fences.extend(boxes)
            else:
                walls.extend(boxes)
        self.last_water_data = water
        self.last_rope_fence_data = rope_fences
        return walls, bushes, water, rope_fences

    def get_movement(self):
        self._selected_enemy_spawnable = None
        movement, updated_globals = interpret_pyla_code(self.pyla_code, self.context)
        return movement

    def publish_debug_view(self, frame, data, state, movement=None):
        if not hasattr(self.window_controller, "debug_view"):
            return

        self.frame = frame
        advanced_visuals = bool(getattr(self.window_controller.debug_view, "advanced_visuals", False))
        debug_data = {
            "state": state,
            "player": [],
            "enemy": [],
            "teammate": [],
            "wall": [],
            "bush": [],
            "water": [],
            "attack_range": 0,
            "super_range": 0,
            "poison_gas": {},
            "movement": None,
            "joystick": [self.window_controller.movement_joystick_x, self.window_controller.movement_joystick_y],
            "advanced_visuals": advanced_visuals,
            "joystick_radius": int(JOYSTICK_RADIUS * (self.window_controller.scale_factor or 1)),
            "joystick_directions": [],
            "enemy_los_lines": [],
            "teammate_los_lines": [],
            "player_hit_circle": None,
        }

        if data:
            for key in ["player", "enemy", "teammate", "wall", "bush", "water"]:
                debug_data[key] = [[int(v) for v in box[:4]] for box in (data.get(key) or []) if len(box) >= 4]
            try:
                _, attack_range, super_range = self.get_brawler_range(self.current_brawler)
                debug_data["attack_range"] = int(attack_range)
                debug_data["super_range"] = int(super_range)
            except Exception:
                pass
            if debug_data["player"]:
                try:
                    debug_data["poison_gas"] = self.is_there_poison_gas(debug_data["player"][0])
                except Exception:
                    pass

        if movement is not None:
            debug_data["movement"] = [float(movement[0]), float(movement[1])]

        self.window_controller.debug_view.publish(frame, debug_data)

    def main(self, frame, brawler, main):
        current_time = time.time()
        state = main.get_latest_state()
        if state == "match" and self.match_logger.enabled and not self.match_logger.active:
            self.match_logger.start({"brawler": brawler, "resolution": list(frame.shape[:2]),
                                     "playstyle": main.Stage_manager.playstyle_info,
                                     "objective": main.Stage_manager.quests.focus,
                                     "tuning": main.Stage_manager.coach.values})
        # A screen the state checker recognised (lobby, matchmaking, end screen, ...): there is nothing to play, and
        # what the models found would be thrown away below, so they do not run. "match" is also the state of any
        # screen no template matches (loading, VS), where everything still runs.
        recognised_screen = state is not None and state != "match"
        if recognised_screen:
            self.reset_senses()
        elif self.projectile_sense:
            self.projectile_sense.prepare(frame)
        data = self.get_main_data(frame, detect=not recognised_screen)
        # Walls are only used while the player is played: not updated once it has been missing for a second (dead,
        # spectating, loading); a player seen on this frame updates them at once.
        player_present = bool(data.get("player")) or current_time - self.time_since_player_last_found < 1.0
        if (not recognised_screen and player_present
                and current_time - self.time_since_walls_checked > self.walls_treshold):
            tile_data = self.get_tile_data(frame, data.get("player"))
            walls, bushes, water, rope_fence = self.process_tile_data(tile_data)
            self.time_since_walls_checked = (time.time() if sys.platform == "linux"
                                             and self.Detect_tile_detector.device == "CPUExecutionProvider"
                                             else current_time)
            self.last_walls_data = walls
            data['wall'] = walls
            self.last_bushes_data = bushes
            data['bush'] = bushes
            data['water'] = water
            data['rope_fence'] = rope_fence
        else:
            data['wall'] = self.last_walls_data
            data['bush'] = self.last_bushes_data
            data['water'] = self.last_water_data
            data['rope_fence'] = self.last_rope_fence_data

        self.match_logger.log_frame(t=time.perf_counter(), state=main.get_latest_state(), detections=data,
                                    spectating=self.match_logger.active and is_spectating(frame))
        self.match_logger.log_banner(frame)
        data = self.validate_game_data(data)
        self.track_no_detections(data)
        if data:
            self.time_since_player_last_found = time.time()
            if state != "match":
                data = None

        if not data:
            if current_time - self.time_since_player_last_found > 1.0:
                self.window_controller.release_movement()
                self.reset_senses()
            if current_time - self.time_since_last_proceeding > self.no_detection_proceed_delay:
                current_state = get_state(frame)
                if current_state != "match":
                    main.handle_detected_state(current_state)
                    state = current_state
                    self.time_since_last_proceeding = current_time
                    self.safe_tapped = False
                else:
                    # Before a pause no match may start: a screen on its way to the lobby gets the safe tap, and
                    # Proceed is pressed only on one that is still there at the next turn.
                    self.safe_tapped = (main.should_pause() or main.should_rest()) and not self.safe_tapped
                    if self.safe_tapped:
                        if self.window_controller.can_proceed():
                            print("Unknown screen before a pause, tapping to go on")
                            self.window_controller.click(*SAFE_TAP, already_include_ratio=False, spread=SAFE_TAP_SPREAD)
                    elif self.window_controller.press("proceed"):
                        print("haven't detected the player in a while proceeding")
                        self.blind_press = (time.time(), frame)
                    self.time_since_last_proceeding = time.time()
            self.publish_debug_view(frame, data, state)
            return
        self.time_since_last_proceeding = time.time()
        self.safe_tapped = False
        if current_time - self.time_since_hypercharge_checked > self.hypercharge_treshold:
            self.is_hypercharge_ready = self.check_if_hypercharge_ready(frame)
            self.time_since_hypercharge_checked = current_time
        if current_time - self.time_since_gadget_checked > self.gadget_treshold:
            self.is_gadget_ready = self.check_if_gadget_ready(frame)
            self.time_since_gadget_checked = current_time
        if current_time - self.time_since_super_checked > self.super_treshold:
            self.is_super_ready = self.check_if_super_ready(frame)
            self.time_since_super_checked = current_time
        self.frame = frame
        self.update_senses(frame, data, current_time)
        self.objective = main.Stage_manager.quests.focus
        self.showdown = main.Stage_manager.quests.showdown
        self.in_showdown = self.showdown is not None
        self.tuning = main.Stage_manager.coach.values
        movement = self.loop(brawler, data, current_time)
        self.update_emotes(frame)
        self.match_logger.log("decision", t=time.perf_counter(), movement=movement,
                              super_ready=self.is_super_ready, gadget_ready=self.is_gadget_ready,
                              hypercharge_ready=self.is_hypercharge_ready,
                              health=round(self.health[-1], 3) if self.health else None, **self.measured_bars(frame, data))
        self.publish_debug_view(frame, data, state, movement)
        if movement is not None:
            self.do_movement(movement)
