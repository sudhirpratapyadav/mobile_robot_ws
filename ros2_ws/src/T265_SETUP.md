# T265 Setup on Jetson Nano — ROS2 Foxy

Tested against: **L4T 32.6.1 / JetPack 4.6 / Ubuntu 20.04 / ROS2 Foxy**

> Sources: JetsonHacksNano repos, diyrobocars.com, JetsonHacks YouTube

---

## What's already cloned in this workspace (src/)

| Folder | Purpose |
|---|---|
| `installLibrealsense/` | JetsonHacksNano scripts to build librealsense from source |
| `installRealSenseROS/` | Contains `setupNano.sh` to fix USB autosuspend |
| `realsense-ros/` | Intel RealSense ROS2 wrapper (ros2-legacy v3.2.3) |
| `t265_reader/` | Python subscriber node (images + IMU) |

---

## Step 1 — Fix USB autosuspend (critical — T265 drops off USB without this)

```bash
cd ~/mobile_robot_ws/src/installRealSenseROS
./setupNano.sh
sudo reboot
```

---

## Step 2 — Build librealsense v2.50.0 from source

**Why from source?** Intel's apt repo may install a version newer than 2.50.0 which dropped T265 support.
**Why --no_cuda?** T265 is a tracking camera; CUDA only helps D435/depth cameras.

```bash
# Add swap if you haven't (prevents OOM during build on 4GB Nano)
cd ~/mobile_robot_ws/src
git clone https://github.com/jetsonhacksnano/installSwapfile
cd installSwapfile && ./installSwapfile.sh && cd ..

# Build librealsense v2.50.0 (last version with T265 support)
cd ~/mobile_robot_ws/src/installLibrealsense
./buildLibrealsense.sh --version v2.50.0 --no_cuda

# Reboot after build (required)
sudo reboot
```

Build takes ~20-40 min with 1 job on Jetson Nano. After reboot, verify:

```bash
realsense-viewer    # connect T265 via USB3, should appear as "T265"
```

---

## Step 3 — Install ROS2 package dependencies

```bash
source /opt/ros/foxy/setup.bash
cd ~/mobile_robot_ws

# Install deps for realsense-ros
sudo apt-get install -y \
  ros-foxy-cv-bridge \
  ros-foxy-image-transport \
  ros-foxy-diagnostic-updater \
  ros-foxy-tf2-ros

rosdep update
rosdep install --from-paths src/realsense-ros --ignore-src -r -y --rosdistro foxy
```

---

## Step 4 — Build the workspace

```bash
cd ~/mobile_robot_ws
source /opt/ros/foxy/setup.bash

# Exclude the JetsonHacksNano scripts (not ROS packages) and ros2aria if not needed now
colcon build \
  --packages-select realsense2_camera_msgs realsense2_camera realsense2_description t265_reader \
  --symlink-install

source install/setup.bash
```

---

## Step 5 — Launch the T265 node

```bash
source ~/mobile_robot_ws/install/setup.bash

ros2 launch realsense2_camera rs_t265_launch.py \
  enable_accel:=true \
  enable_gyro:=true \
  unite_imu_method:=linear_interpolation
```

`unite_imu_method:=linear_interpolation` merges accel + gyro into a single `/t265/imu` topic.

### Topics published by the T265 node

| Topic | Type | Notes |
|---|---|---|
| `/t265/fisheye1/image_raw` | `sensor_msgs/Image` | Left fisheye, mono8, 848x800 |
| `/t265/fisheye2/image_raw` | `sensor_msgs/Image` | Right fisheye, mono8, 848x800 |
| `/t265/imu` | `sensor_msgs/Imu` | Merged accel+gyro (if unite_imu_method set) |
| `/t265/accel/sample` | `sensor_msgs/Imu` | Raw accelerometer |
| `/t265/gyro/sample` | `sensor_msgs/Imu` | Raw gyroscope |
| `/t265/odom/sample` | `nav_msgs/Odometry` | 6-DOF pose (VIO) |

---

## Step 6 — Run the Python subscriber node

In a new terminal:

```bash
source ~/mobile_robot_ws/install/setup.bash
ros2 run t265_reader t265_reader_node
```

This opens two OpenCV windows (fisheye left/right) and logs IMU + pose to the terminal.

---

## Troubleshooting

**Camera not detected:**
```bash
lsusb | grep Intel   # should show "Intel Corp. RealSense T265"
rs-enumerate-devices # lists all connected RealSense devices
```

**No data on topics (subscription silent):**
- The T265 publishes with `BEST_EFFORT` QoS — the subscriber already handles this, but check with:
```bash
ros2 topic info /t265/fisheye1/image_raw --verbose
```

**OpenCV window doesn't open (headless):**
- Remove the `cv2.imshow` calls in the node and just log the image shape instead.

**Build fails: cannot find librealsense2:**
```bash
pkg-config --modversion realsense2   # should print 2.50.0
# If missing, check /usr/local/lib and add to PKG_CONFIG_PATH:
export PKG_CONFIG_PATH=/usr/local/lib/pkgconfig:$PKG_CONFIG_PATH
```

**USB autosuspend not applied:**
```bash
cat /boot/extlinux/extlinux.conf | grep autosuspend
# Should show: usbcore.autosuspend=-1
```
