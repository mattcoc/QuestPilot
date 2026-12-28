"""Turns the stick instead of jumping it: the game shows a player's walking direction to everyone, and one that jumps
between directions several times a second looks like a bot and walks slower than one that curves."""
import math

TURN_DEGREES_PER_SECOND = 900.0
# A turn this sharp goes straight there: sweeping the stick through the side would walk sideways.
REVERSAL_DEGREES = 135.0
# Longer than this without a movement: there is nothing to turn from.
FORGET_SECONDS = 0.3


class MovementSmoother:
    def __init__(self):
        self.reset()

    def reset(self):
        self.angle = None
        self.at = 0.0

    def turn(self, movement, now, direct=False):
        """The movement to send for the wanted one. direct: no smoothing, the player is getting out of danger."""
        size = math.hypot(*movement)
        if size < 1:
            self.reset()
            return movement
        wanted = math.atan2(movement[1], movement[0])
        elapsed = now - self.at
        if self.angle is None or direct or elapsed > FORGET_SECONDS:
            self.angle = wanted
        else:
            difference = math.remainder(wanted - self.angle, 2 * math.pi)
            step = math.radians(TURN_DEGREES_PER_SECOND) * max(0.0, elapsed)
            if abs(difference) <= step or abs(difference) > math.radians(REVERSAL_DEGREES):
                self.angle = wanted
            else:
                self.angle += math.copysign(step, difference)
        self.at = now
        if self.angle == wanted:
            return movement
        return size * math.cos(self.angle), size * math.sin(self.angle)
