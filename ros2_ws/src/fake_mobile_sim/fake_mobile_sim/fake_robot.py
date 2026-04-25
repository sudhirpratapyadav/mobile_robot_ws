"""fake_robot — single ROS node that behaves like a real robot + camera.

ROS interface (matches what a real robot would expose):
  sub /cmd_vel          (geometry_msgs/Twist)
  pub /odom             (nav_msgs/Odometry)
  pub /battery_state    (sensor_msgs/BatteryState)

Camera: NOT a ROS topic. Renders are written to /dev/video10
(v4l2loopback) so any v4l2 consumer (including our backend) sees a virtual
webcam exactly the way it would see a real RealSense at /dev/video0.

We use pyfakewebcam (libv4l write-side) instead of GStreamer v4l2sink:
v4l2sink fights with consumer-side v4l2src on the same loopback node and
errors out as soon as a consumer attaches. pyfakewebcam handles
VIDIOC_S_FMT properly for the OUTPUT side and is robust to consumers
opening / closing.

Lifecycle discipline:
  - Pidfile lock at $HOME/.cache/mobile_ws/fake_robot.pid
  - Refuse to start if /dev/video10 is held by another process
  - SIGINT/SIGTERM/SIGHUP cleanly tear down
  - rclpy.shutdown() + node.destroy_node() always called
  - File descriptor for /dev/video10 closed deterministically (pyfakewebcam.__del__)
"""
from __future__ import annotations

import logging
import math
import os
import sys
import threading
import time
from pathlib import Path

import pyfakewebcam
import rclpy
from rclpy.executors import SingleThreadedExecutor
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy, HistoryPolicy
from geometry_msgs.msg import Twist
from nav_msgs.msg import Odometry
from sensor_msgs.msg import BatteryState

from fake_mobile_sim.game import lifecycle as life
from fake_mobile_sim.game.render import Renderer
from fake_mobile_sim.game.world import RobotState, step

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(name)s %(levelname)s %(message)s",
)
logger = logging.getLogger("fake_robot")


V4L2_DEVICE = os.environ.get("FAKE_ROBOT_V4L2_DEVICE", "/dev/video10")
WIDTH = int(os.environ.get("FAKE_ROBOT_WIDTH", "640"))
HEIGHT = int(os.environ.get("FAKE_ROBOT_HEIGHT", "360"))
FPS = int(os.environ.get("FAKE_ROBOT_FPS", "30"))
PIDFILE = Path(os.environ.get(
    "FAKE_ROBOT_PIDFILE",
    str(Path.home() / ".cache/mobile_ws/fake_robot.pid"),
))
CMD_VEL_TIMEOUT = 0.5  # safety dead-man


class FakeRobotNode(Node):
    def __init__(self, state: RobotState):
        super().__init__("fake_robot")
        self._state = state
        self._last_cmd_t = 0.0

        self.create_subscription(Twist, "/cmd_vel", self._on_cmd, 10)
        qos = QoSProfile(
            reliability=ReliabilityPolicy.BEST_EFFORT,
            history=HistoryPolicy.KEEP_LAST,
            depth=1,
        )
        self._odom_pub = self.create_publisher(Odometry, "/odom", qos)
        self._batt_pub = self.create_publisher(BatteryState, "/battery_state", qos)

    def _on_cmd(self, msg: Twist):
        self._state.cmd_lin = float(msg.linear.x)
        self._state.cmd_ang = float(msg.angular.z)
        self._last_cmd_t = time.monotonic()

    def deadman_check(self) -> None:
        if self._last_cmd_t == 0.0:
            return
        if (time.monotonic() - self._last_cmd_t) > CMD_VEL_TIMEOUT:
            self._state.cmd_lin = 0.0
            self._state.cmd_ang = 0.0

    def publish_telemetry(self) -> None:
        s = self._state
        now = self.get_clock().now().to_msg()

        odom = Odometry()
        odom.header.stamp = now
        odom.header.frame_id = "odom"
        odom.child_frame_id = "base_link"
        odom.pose.pose.position.x = s.x
        odom.pose.pose.position.y = s.y
        odom.pose.pose.orientation.z = math.sin(s.theta / 2.0)
        odom.pose.pose.orientation.w = math.cos(s.theta / 2.0)
        odom.twist.twist.linear.x = s.cmd_lin
        odom.twist.twist.angular.z = s.cmd_ang
        self._odom_pub.publish(odom)

        bat = BatteryState()
        bat.header.stamp = now
        bat.percentage = float(s.battery)
        bat.voltage = 12.0 + 1.5 * s.battery
        bat.power_supply_status = 1 if s.charging else 2
        self._batt_pub.publish(bat)


def _preflight() -> None:
    if not Path(V4L2_DEVICE).exists():
        raise RuntimeError(
            f"{V4L2_DEVICE} does not exist — load v4l2loopback first "
            f"(scripts/setup-v4l2loopback.sh)"
        )
    life.assert_device_free(V4L2_DEVICE)


def main(args=None):
    latch = life.ShutdownLatch()
    life.install_signal_handlers(latch)

    cam = None
    executor = None
    node = None
    rclpy_initialized = False

    def cleanup():
        nonlocal cam, executor, node, rclpy_initialized
        if executor is not None:
            try:
                executor.shutdown(timeout_sec=1.0)
            except Exception:
                pass
            executor = None
        if node is not None:
            try:
                node.destroy_node()
            except Exception:
                pass
            node = None
        if rclpy_initialized:
            try:
                rclpy.shutdown()
            except Exception:
                pass
            rclpy_initialized = False
        if cam is not None:
            # pyfakewebcam owns the /dev/video10 fd; drop the reference and let GC close it
            try:
                del cam
            except Exception:
                pass
            cam = None

    life.install_atexit(cleanup)

    try:
        with life.pidfile(PIDFILE):
            _preflight()
            logger.info(
                "starting fake_robot: device=%s %dx%d@%dfps",
                V4L2_DEVICE, WIDTH, HEIGHT, FPS,
            )

            cam = pyfakewebcam.FakeWebcam(V4L2_DEVICE, WIDTH, HEIGHT)
            logger.info("v4l2 sink active on %s", V4L2_DEVICE)

            rclpy.init(args=args)
            rclpy_initialized = True
            state = RobotState()
            node = FakeRobotNode(state)
            renderer = Renderer(WIDTH, HEIGHT)

            executor = SingleThreadedExecutor()
            executor.add_node(node)
            spin_thread = threading.Thread(
                target=executor.spin, name="rclpy-spin", daemon=True,
            )
            spin_thread.start()

            target_dt = 1.0 / FPS
            last_t = time.monotonic()
            last_telem = 0.0
            while not latch.fired:
                t0 = time.monotonic()
                dt = t0 - last_t
                last_t = t0

                node.deadman_check()
                step(state, dt)
                frame = renderer.render(state)  # RGB ndarray
                cam.schedule_frame(frame)

                if (t0 - last_telem) >= 0.05:
                    node.publish_telemetry()
                    last_telem = t0

                elapsed = time.monotonic() - t0
                sleep = target_dt - elapsed
                if sleep > 0:
                    time.sleep(sleep)

            logger.info("shutdown reason=%s", latch.reason)
    except life.PidFileBusy as e:
        logger.error("%s", e)
        sys.exit(2)
    except Exception:
        logger.exception("fatal")
        sys.exit(1)
    finally:
        cleanup()


if __name__ == "__main__":
    main()
