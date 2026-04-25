# mobile_ws

Web-controlled P3DX with live RealSense video, running on a Jetson Nano.

See `docs/v1.md` for the full design and rationale.

## Layout

```
backend/       FastAPI + aiortc + rclpy (one Python process)
frontend/      Vite + React + TypeScript (teleop UI)
scripts/       Jetson tuning + dev runner
docs/v1.md     Architecture + plan
```

## Quick start

One-time tuning (run once, reboot to persist the udev rule):

```
sudo scripts/tune-jetson.sh
sudo scripts/install-udev-rules.sh
```

Install (apt + pip + npm + colcon, idempotent):

```
source /opt/ros/foxy/setup.bash    # so the script also builds fake_mobile_sim
scripts/setup-deps.sh
```

Run (both processes):

```
scripts/run-dev.sh
```

Open `http://<jetson-ip>:5173`.

## Build order (see `docs/v1.md` §9)

Verify each step before moving on:

1. Tuning + udev applied, `cat /sys/bus/usb-serial/devices/ttyUSB0/latency_timer` = 1
2. `curl http://localhost:8080/health` returns ok
3. Keyboard drives the robot via DataChannel; deadman fires when tab paused
4. `tegrastats` shows NVENC load when video is streaming
5. Video renders in browser
6. Telemetry bar updates (pose, battery)
7. Polish (joystick, gamepad, reconnect)

## Testing without a real robot

`ros2_ws/src/fake_mobile_sim/` contains a CLI sim and a fake camera node that plays an mp4 in a loop. Build it, then run the backend with `VIDEO_SOURCE=ros`:

```
cd ros2_ws && colcon build --packages-select fake_mobile_sim --symlink-install
source install/setup.bash
ros2 launch fake_mobile_sim fake_sim.launch.py     # terminal 1
VIDEO_SOURCE=ros python -m backend.main            # terminal 2
cd frontend && npm run dev                         # terminal 3
```

See `ros2_ws/src/fake_mobile_sim/README.md` for the full loop.

## What's deferred

Nav2, auth, DB, mission state, and the Rust/PREEMPT_RT optimizations are all out of scope for v1. See `docs/v1.md` §11.
