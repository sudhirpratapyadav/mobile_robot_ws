# fake_mobile_sim

Two ROS2 Foxy nodes for testing the `mobile_ws` backend without a real robot.

## Nodes

### `sim_node`
A CLI "game" — subscribes to `/cmd_vel`, integrates a 2D unicycle, and renders an ASCII grid in the terminal at 10 Hz. Publishes `/odom` and `/battery_state` so the backend telemetry path lights up.

```
ros2 run fake_mobile_sim sim_node
```

You'll see the robot glyph (`→↗↑↖←↙↓↘`) drift around as the backend publishes Twist commands. Built-in 0.5 s deadman: if no `/cmd_vel` arrives, the robot stops.

### `fake_camera_node`
Plays a video file in a loop and publishes each frame as `sensor_msgs/Image` (`bgr8`) on `/camera/color/image_raw`. Default video is `videos/sample.mp4` (Big Buck Bunny 360p, 10s, MIT-equivalent CC license, ~1 MB).

```
ros2 run fake_mobile_sim fake_camera_node
# or with a custom file:
ros2 run fake_mobile_sim fake_camera_node --ros-args -p video_path:=/abs/path.mp4
```

### Both at once
```
ros2 launch fake_mobile_sim fake_sim.launch.py
```
*(Tip: run `sim_node` in its own terminal for a clean ASCII display — launch logging garbles it.)*

## Build

```
cd ~/mobile_ws/ros2_ws
colcon build --packages-select fake_mobile_sim --symlink-install
source install/setup.bash
```

## End-to-end test loop

In four terminals (each with `source ~/mobile_ws/ros2_ws/install/setup.bash`):

1. `ros2 run fake_mobile_sim sim_node`
2. `ros2 run fake_mobile_sim fake_camera_node`
3. `cd ~/mobile_ws && VIDEO_SOURCE=ros python -m backend.main`
4. `cd ~/mobile_ws/frontend && npm run dev`

Open `http://<jetson-ip>:5173`, drive with WASD, and watch the ASCII robot in terminal #1 move while the BBB clip plays in the browser.
