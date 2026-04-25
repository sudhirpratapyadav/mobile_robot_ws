#!/usr/bin/env python3
#
# Latch-based keyboard teleop — works over SSH.
#
# How it works:
#   - Press W/A/S/D to TOGGLE that direction on.
#   - Press the same key again (or the opposite) to turn it off.
#   - Space / X clears all movement immediately.
#
# Because keys are toggled (not held), you never need to press two keys
# simultaneously — just press W then A and the robot moves forward+left.

import sys
import tty
import termios
import select
import time
import threading
import rclpy
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy
from geometry_msgs.msg import Twist

HEADER = """
Husky Keyboard Teleop  (SSH-compatible latch mode)
─────────────────────────────────────────────────
Movement:    w / s  →  toggle forward / back
             a / d  →  toggle turn left / right
             press same key again to cancel
             space / x  →  stop all

Max speed:   +  /  -  →  linear  max up / down
             [  /  ]  →  angular max up / down
Accel:       ,  /  .  →  accel  up / down
             ;  /  '  →  decel  up / down

Quit:        ESC or q
─────────────────────────────────────────────────
"""

CLEAR_LINE  = '\033[2K\033[1G'
CURSOR_UP   = '\033[{}A'
HIDE_CURSOR = '\033[?25l'
SHOW_CURSOR = '\033[?25h'

DYNAMIC_LINES = 3
DT = 0.02   # 50 Hz control loop


def _step(current, target, rate):
    delta = target - current
    step = rate * DT
    if abs(delta) <= step:
        return target
    return current + step * (1 if delta > 0 else -1)


def render_status(lin_max, ang_max, accel, decel, cur_lin, cur_ang, latched):
    keys_str = ' + '.join(sorted(latched)) if latched else '—'
    param_line = (f'  Params  │ lin_max: {lin_max:.2f}  ang_max: {ang_max:.2f}  '
                  f'accel: {accel:.3f}  decel: {decel:.3f}')
    vel_line   = f'  Vel     │ linear: {cur_lin:+.3f}  angular: {cur_ang:+.3f}'
    keys_line  = f'  Active  │ {keys_str}'
    sys.stdout.write(
        CURSOR_UP.format(DYNAMIC_LINES)
        + CLEAR_LINE + param_line + '\n'
        + CLEAR_LINE + vel_line   + '\n'
        + CLEAR_LINE + keys_line  + '\n'
    )
    sys.stdout.flush()


class KeyReader(threading.Thread):
    """Reads single characters from stdin (raw mode). Works over SSH."""

    def __init__(self, on_key, on_quit):
        super().__init__(daemon=True)
        self._on_key  = on_key
        self._on_quit = on_quit
        self._stop    = threading.Event()

    def run(self):
        fd  = sys.stdin.fileno()
        old = termios.tcgetattr(fd)
        try:
            tty.setraw(fd)
            while not self._stop.is_set():
                if select.select([sys.stdin], [], [], 0.02)[0]:
                    ch = sys.stdin.read(1)
                    if ch in ('\x1b', 'q'):
                        self._on_quit()
                        break
                    self._on_key(ch)
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, old)

    def stop(self):
        self._stop.set()


class KeyboardTeleop(Node):

    MOVEMENT   = {'w', 's', 'a', 'd'}
    OPPOSITE   = {'w': 's', 's': 'w', 'a': 'd', 'd': 'a'}

    def __init__(self):
        super().__init__('keyboard_teleop')

        qos = QoSProfile(depth=10, reliability=ReliabilityPolicy.RELIABLE)
        self.pub = self.create_publisher(Twist, '/cmd_vel', qos)

        self.linear_max  = 0.4
        self.angular_max = 0.4
        self.accel       = 0.1
        self.decel       = 0.1

        self.cur_lin = 0.0
        self.cur_ang = 0.0

        self._latched  = set()   # currently active directions
        self._lock     = threading.Lock()
        self._running  = True

        self._timer = self.create_timer(DT, self._publish_cmd)

    # ------------------------------------------------------------------ #
    # Key events
    # ------------------------------------------------------------------ #

    def on_key(self, ch):
        if ch in ('+', '='):
            self.linear_max = min(round(self.linear_max + 0.1, 2), 2.0)
        elif ch == '-':
            self.linear_max = max(round(self.linear_max - 0.1, 2), 0.1)
        elif ch == '[':
            self.angular_max = min(round(self.angular_max + 0.1, 2), 3.0)
        elif ch == ']':
            self.angular_max = max(round(self.angular_max - 0.1, 2), 0.1)
        elif ch == ',':
            self.accel = min(round(self.accel + 0.05, 3), 5.0)
        elif ch == '.':
            self.accel = max(round(self.accel - 0.05, 3), 0.01)
        elif ch == ';':
            self.decel = min(round(self.decel + 0.05, 3), 5.0)
        elif ch == "'":
            self.decel = max(round(self.decel - 0.05, 3), 0.01)
        elif ch in (' ', 'x'):
            with self._lock:
                self._latched.clear()
        elif ch in self.MOVEMENT:
            with self._lock:
                if ch in self._latched:
                    self._latched.discard(ch)          # same key → cancel
                else:
                    self._latched.discard(self.OPPOSITE[ch])  # opposite → replace
                    self._latched.add(ch)

    def on_quit(self):
        self._running = False

    # ------------------------------------------------------------------ #
    # Control loop (50 Hz)
    # ------------------------------------------------------------------ #

    def _publish_cmd(self):
        with self._lock:
            latched = set(self._latched)

        target_lin = 0.0
        target_ang = 0.0
        if 'w' in latched: target_lin += self.linear_max
        if 's' in latched: target_lin -= self.linear_max
        if 'a' in latched: target_ang += self.angular_max
        if 'd' in latched: target_ang -= self.angular_max

        lin_rate = self.accel if abs(target_lin) >= abs(self.cur_lin) else self.decel
        ang_rate = self.accel if abs(target_ang) >= abs(self.cur_ang) else self.decel

        self.cur_lin = _step(self.cur_lin, target_lin, lin_rate)
        self.cur_ang = _step(self.cur_ang, target_ang, ang_rate)

        twist = Twist()
        twist.linear.x  = self.cur_lin
        twist.angular.z = self.cur_ang
        self.pub.publish(twist)

        render_status(self.linear_max, self.angular_max,
                      self.accel, self.decel,
                      self.cur_lin, self.cur_ang, latched)

    def stop(self):
        try:
            self.pub.publish(Twist())
        except Exception:
            pass


def _spin(node):
    try:
        rclpy.spin(node)
    except Exception:
        pass


def main(args=None):
    rclpy.init(args=args)
    node = KeyboardTeleop()

    spin_thread = threading.Thread(target=_spin, args=(node,), daemon=True)
    spin_thread.start()

    sys.stdout.write(HIDE_CURSOR)
    print(HEADER, end='')
    print()
    print()
    print()

    reader = KeyReader(on_key=node.on_key, on_quit=node.on_quit)
    reader.start()

    try:
        while node._running and rclpy.ok():
            time.sleep(0.05)
    except KeyboardInterrupt:
        pass
    finally:
        reader.stop()
        node.stop()
        render_status(node.linear_max, node.angular_max,
                      node.accel, node.decel, 0.0, 0.0, set())
        sys.stdout.write(SHOW_CURSOR)
        sys.stdout.flush()
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
